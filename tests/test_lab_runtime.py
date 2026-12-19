"""数值栈运行时与命令行入口：定位解释器、子进程执行配方、JSON 进 JSON 出、失败如实回原因。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from quantman import cli
from quantman.lab import LabUnavailable, runtime

PAYOFF = {"action": "payoff", "legs": [{"kind": "stock", "K": 0, "qty": 1, "premium": 2.6},
                                       {"kind": "call", "K": 2.8, "qty": -1, "premium": 0.03}],
          "spot_min": 2.3, "spot_max": 3.1, "points": 5}


@pytest.fixture(scope="module")
def lab_py() -> str | None:
    """本会话可用的数值解释器（装了 [lab] 才是当前解释器；CI 不装 [lab] 时整组跳过）。"""
    py = runtime.lab_python()
    if py is None:
        pytest.skip("没有带 numpy / pandas 的解释器（pip install -e '.[lab]'）")
    return py


def test_explicit_python_wins_and_bad_python_is_unavailable(tmp_path, monkeypatch):
    assert runtime.lab_python("/opt/lab/bin/python") == "/opt/lab/bin/python"
    monkeypatch.delenv("QUANTMAN_LAB_PYTHON", raising=False)
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    assert runtime.has_libs(str(fake)) is None
    # 显式指定的解释器不替调用方探测：没有数值库的解释器跑不出结果，如实报「没有产出结果」而不是悄悄换人
    res = runtime.run("pricing", PAYOFF, cwd=tmp_path, python=str(fake))
    assert not res.ok and "没有产出结果" in res.data["error"]
    monkeypatch.delenv("QUANTMAN_LAB_PYTHON", raising=False)
    monkeypatch.setattr(runtime, "lab_python", lambda explicit=None: None)
    with pytest.raises(LabUnavailable):
        runtime.run("pricing", PAYOFF, cwd=tmp_path)


def test_run_recipe_in_subprocess_and_clean_up(tmp_path, lab_py):
    res = runtime.run("pricing", PAYOFF, cwd=tmp_path, python=lab_py, home=tmp_path)
    assert res.ok and res.returncode == 0
    # 2.6 买入标的、收 0.03 权利金卖 2.8 的认购：盈亏平衡 2.57，最大盈利 2.8 − 2.6 + 0.03
    assert res.data["breakevens"] == pytest.approx([2.57]) and res.data["payoff_at_expiry"]["max"] == pytest.approx(0.23)
    assert not (tmp_path / ".lab").exists()  # 参数与结果文件是临时的，跑完即删


def test_recipe_error_comes_back_as_json(tmp_path, lab_py):
    res = runtime.run("pricing", {"action": "price", "kind": "call", "S": 100}, cwd=tmp_path, python=lab_py)
    assert not res.ok and res.returncode == 1
    assert "K" in res.data["error"] and res.data["type"] == "LabError"
    bad = runtime.run("no-such-recipe", {}, cwd=tmp_path, python=lab_py)
    assert not bad.ok and "没有产出结果" in bad.data["error"]


def test_main_entry_rejects_non_object_params(tmp_path, lab_py, capsys):
    from quantman.lab.__main__ import main

    pin, pout = tmp_path / "p.json", tmp_path / "o.json"
    pin.write_text("[]", encoding="utf-8")
    assert main(["pricing", "--params", str(pin), "--out", str(pout)]) == 2
    assert "JSON 对象" in json.loads(pout.read_text(encoding="utf-8"))["error"]
    assert main(["pricing", "--params", str(tmp_path / "missing.json"), "--out", str(pout)]) == 2


def test_cli_lab_prints_json_and_sets_exit_code(tmp_path, lab_py, capsys):
    rc = cli.main(["lab", "pricing", "--json", json.dumps(PAYOFF), "--cwd", str(tmp_path), "--home", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0 and json.loads(out)["payoff_at_expiry"]["max"] == pytest.approx(0.23)
    rc = cli.main(["lab", "pricing", "--json", '{"action":"bond"}', "--cwd", str(tmp_path), "--lab-python", lab_py])
    err = capsys.readouterr().err
    assert rc == 1 and "settlement" in err and "maturity" in err
    assert cli.main(["lab", "pricing", "--json", "{}", "--params-file", "/dev/null"]) == 2
    assert cli.main(["lab", "nope", "--json", "{}"]) == 2
    assert cli.main(["lab", "pricing", "--json", "[]", "--cwd", str(tmp_path)]) == 2


def test_cli_data_options_status_creates_store_under_home(tmp_path, lab_py, capsys):
    rc = cli.main(["data", "options-status", "--home", str(tmp_path)])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["dir"] == str(tmp_path / "data" / "options") and data["files"] == []


def test_cli_data_import_options_roundtrip(tmp_path, lab_py, capsys):
    src = tmp_path / "daily.csv"
    src.write_text("ts_code,trade_date,exchange,close,settle,vol,amount,oi\n10000001.SH,20250225,SSE,0.05,0.05,10,1,1\n",
                   encoding="utf-8")
    home = tmp_path / "home"
    assert cli.main(["data", "import-options", "--file", str(src), "--home", str(home)]) == 0
    assert json.loads(capsys.readouterr().out)["imported"] == 1
    rc = cli.main(["data", "options-status", "--home", str(home)])
    files = {f["file"]: f for f in json.loads(capsys.readouterr().out)["files"]}
    assert rc == 0 and files["opt_daily_SSE.parquet"]["rows"] == 1
    assert files["opt_daily_SSE.parquet"]["range"] == ["20250225", "20250225"]


def test_ext_tools_route_to_lab_and_report_errors(tmp_path, lab_py):
    import asyncio

    from quantman.engine import tools_base

    ToolContext = tools_base().ToolContext

    from tests.test_ext import _ext_path, _load_module

    mod = _load_module(_ext_path())
    tools = {cls.name: cls() for cls in mod.TOOLS}
    out = asyncio.run(tools["QuantPricing"].execute({"action": "payoff", "params": PAYOFF}, ToolContext(cwd=tmp_path)))
    assert "breakevens" in out and "[QuantMan]" not in out
    out = asyncio.run(tools["QuantPricing"].execute({"action": "price", "params": {"kind": "call", "S": 1}}, ToolContext(cwd=tmp_path)))
    assert out.startswith("[QuantMan]") and "K" in out
    out = asyncio.run(tools["QuantMarketData"].execute({"action": "catalog", "params": {}}, ToolContext(cwd=tmp_path)))
    assert "markets" in out


def test_lab_unavailable_message(monkeypatch, tmp_path):
    import asyncio

    from quantman.engine import tools_base

    ToolContext = tools_base().ToolContext

    from tests.test_ext import _ext_path, _load_module

    mod = _load_module(_ext_path())
    monkeypatch.setenv("QUANTMAN_LAB_PYTHON", "/nonexistent/lab-python")
    out = asyncio.run(mod.QuantVolTool().execute({"action": "ewma", "params": {"returns": [0.01, -0.02]}},
                                                 ToolContext(cwd=tmp_path)))
    assert out.startswith("[QuantMan]") and "[lab]" in out  # 提示装数值栈，而不是崩


def test_describe_mentions_optional_libs(lab_py):
    text = runtime.describe(lab_py)
    assert lab_py in text and "numpy" in text


def test_run_passes_only_allowlisted_env(tmp_path, lab_py, monkeypatch):
    """子进程只拿到 QUANTMAN_ / TUSHARE_TOKEN 与基础环境：别的宿主变量不继承（与控制面起引擎同一个思路）。"""
    import subprocess

    captured: dict = {}
    real = subprocess.run

    def fake(cmd, **kw):
        captured["env"] = kw["env"]
        return real(cmd, **kw)

    monkeypatch.setattr(runtime.subprocess, "run", fake)
    monkeypatch.setenv("QM_SECRET_LEAK", "1")
    monkeypatch.setenv("TUSHARE_TOKEN", "tok")
    monkeypatch.setenv("QUANTMAN_LAB_PYTHON", lab_py)
    runtime.run("pricing", PAYOFF, cwd=tmp_path, python=lab_py, home=tmp_path)
    env = captured["env"]
    assert env["TUSHARE_TOKEN"] == "tok" and env["QUANTMAN_HOME"] == str(tmp_path)
    assert "QM_SECRET_LEAK" not in env and env["PYTHONDONTWRITEBYTECODE"] == "1" and env["PYTHONPATH"]


def test_unwritable_cwd_gives_a_plain_message(monkeypatch, tmp_path):
    """容器里缺省在只读的 /app 下执行 `quantman lab …`：要说「目录不可写、换地方」，不是一串 PermissionError。"""
    def boom(self, *a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(runtime, "lab_python", lambda explicit=None: sys.executable)
    monkeypatch.setattr(Path, "mkdir", boom)
    with pytest.raises(LabUnavailable, match="当前目录不可写"):
        runtime.run("pricing", {}, cwd=tmp_path)
