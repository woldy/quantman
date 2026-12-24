"""数值栈运行时与命令行入口：定位解释器、子进程执行配方、JSON 进 JSON 出、失败如实回原因。"""
from __future__ import annotations

import json
import subprocess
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
    # 显式指定的解释器自己没有数值栈：当场报错、不换人，也不靠 PYTHONPATH 借来的库静默跑（2026-12-22 净室复查）
    runtime.missing_libs.cache_clear()
    with pytest.raises(LabUnavailable, match="没有 numpy / pandas.*不替你换") as e:
        runtime.run("pricing", PAYOFF, cwd=tmp_path, python=str(fake))
    assert "[lab]" in str(e.value) and not (tmp_path / ".lab").exists(), "报错发生在起子进程之前"
    assert "导不进 numpy / pandas" in runtime.describe(str(fake))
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
    # 重复导入同一个文件：rows_total 是去重后的行数、rows_added 是真实新增（此前 rows_total 是去重前的行数，
    # 脚本会把它当成库里真有那么多——2026-12-24 终验复验 F1-N2）
    assert cli.main(["data", "import-options", "--file", str(src), "--home", str(home)]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["imported"] == 1 and again["rows_total"] == 1 and again["rows_added"] == 0, again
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


# ───────── 数据源库：finhack 是一个配置项，环境穿透 ─────────
def _fake_finhack(tmp_path: Path, lab_py: str) -> tuple[Path, Path]:
    """一个假的 finhack 环境：bin/finhack 是个可执行文件，bin/python 是转调真实数值解释器的壳，
    壳里往 PYTHONPATH 塞一个只在那儿能 import 的库（zz_source_dep）——代表随 finhack 环境装的数据源库。"""
    libs = tmp_path / "finhack-libs"
    libs.mkdir()
    (libs / "zz_source_dep.py").write_text("__version__ = '0'\n", encoding="utf-8")
    bin_dir = tmp_path / "fh" / "bin"
    bin_dir.mkdir(parents=True)
    finhack = bin_dir / "finhack"
    finhack.write_text("#!/bin/sh\necho finhack 0.0\n", encoding="utf-8")
    finhack.chmod(0o755)
    shell = bin_dir / "python"
    shell.write_text("#!/bin/sh\n" + f'PYTHONPATH={libs}:"${{PYTHONPATH:-}}" exec "{lab_py}" "$@"\n', encoding="utf-8")
    shell.chmod(0o755)
    return finhack, shell


def test_needs_borrows_the_finhack_interpreter_when_the_own_one_lacks_the_lib(tmp_path, lab_py, monkeypatch):
    """自己的环境没有数据源库、finhack 的环境有：借用 finhack 的解释器跑同一份配方，并如实标 borrowed。"""
    finhack, shell = _fake_finhack(tmp_path, lab_py)
    monkeypatch.setenv("QUANTMAN_FINHACK_BIN", str(finhack))
    monkeypatch.delenv("QUANTMAN_LAB_PYTHON", raising=False)
    monkeypatch.setattr(runtime, "lab_python", lambda explicit=None: lab_py)
    runtime.has_libs.cache_clear()
    runtime.has_modules.cache_clear()
    assert runtime.finhack_python() == str(shell)
    assert runtime.has_modules(lab_py, ("zz_source_dep",)) is False and runtime.has_modules(str(shell), ("zz_source_dep",)) is True
    assert runtime.for_needs(lab_py, ("zz_source_dep",)) == str(shell), "自己没有、finhack 有：借 finhack 的"
    assert runtime.for_needs(lab_py, ()) == lab_py, "不要额外库的配方照旧"
    res = runtime.run("pricing", PAYOFF, cwd=tmp_path, needs=("zz_source_dep",))
    assert res.ok and res.borrowed is True and res.python == str(shell) and res.data["breakevens"] == pytest.approx([2.57])
    monkeypatch.setattr(runtime, "has_modules", lambda py, names: True)      # 自己也有：不借
    res = runtime.run("pricing", PAYOFF, cwd=tmp_path, needs=("zz_source_dep",))
    assert res.ok and res.borrowed is False and res.python == lab_py


def test_needs_never_swaps_a_pinned_interpreter_and_says_what_is_missing(tmp_path, lab_py, monkeypatch):
    """两边都没有、或解释器是显式指定的：如实说缺什么、怎么补——不悄悄换环境。"""
    real_finhack_python = runtime.finhack_python
    monkeypatch.delenv("QUANTMAN_LAB_PYTHON", raising=False)
    monkeypatch.setattr(runtime, "lab_python", lambda explicit=None: explicit or lab_py)
    monkeypatch.setattr(runtime, "has_modules", lambda py, names: False)
    monkeypatch.setattr(runtime, "finhack_python", lambda: None)
    with pytest.raises(LabUnavailable, match="zz_source_dep") as e:
        runtime.run("pricing", PAYOFF, cwd=tmp_path, needs=("zz_source_dep",))
    assert "配置 finhack" in str(e.value) and "[open-data]" not in str(e.value), "没配 finhack：指路配置它"
    # 按库给人话的安装提示
    with pytest.raises(LabUnavailable, match="open-data"):
        runtime.run("pricing", PAYOFF, cwd=tmp_path, needs=("akshare",))
    finhack, _shell = _fake_finhack(tmp_path, lab_py)
    monkeypatch.setenv("QUANTMAN_FINHACK_BIN", str(finhack))
    monkeypatch.setattr(runtime, "finhack_python", real_finhack_python)
    # 配了 finhack 但它的环境里也没有：两边都点名
    with pytest.raises(LabUnavailable, match="finhack 的解释器"):
        runtime.run("pricing", PAYOFF, cwd=tmp_path, needs=("zz_source_dep",))
    monkeypatch.setattr(runtime, "has_modules", lambda py, names: py != lab_py)
    assert runtime.for_needs(lab_py, ("zz_source_dep",), pinned=True) is None, "显式指定的解释器不换人"
    with pytest.raises(LabUnavailable, match="显式指定"):
        runtime.run("pricing", PAYOFF, cwd=tmp_path, python=lab_py, needs=("zz_source_dep",))
    monkeypatch.setenv("QUANTMAN_LAB_PYTHON", lab_py)
    with pytest.raises(LabUnavailable, match="显式指定"):
        runtime.run("pricing", PAYOFF, cwd=tmp_path, needs=("zz_source_dep",))
    monkeypatch.delenv("QUANTMAN_LAB_PYTHON")
    monkeypatch.setattr(runtime, "lab_python", lambda explicit=None: None)
    monkeypatch.setattr(runtime, "finhack_python", lambda: None)
    # 连数值栈都没有：也说上要的库
    with pytest.raises(LabUnavailable, match="没有带 numpy / pandas 的解释器.*zz_source_dep"):
        runtime.run("pricing", PAYOFF, cwd=tmp_path, needs=("zz_source_dep",))
    monkeypatch.setattr(runtime, "finhack_python", real_finhack_python)
    # 自己没有数值栈、finhack 的环境齐全：本来就是用 finhack 的解释器（不算「借用」）
    res = runtime.run("pricing", PAYOFF, cwd=tmp_path, needs=("zz_source_dep",))
    assert res.ok and res.python == str(_shell) and res.borrowed is True


# ------------------------------------------------------------------ 2026-12-22 净室复查：显式解释器、参数名、严格 JSON
def test_bare_interpreter_from_env_is_refused_not_silently_used(tmp_path, monkeypatch):
    """QUANTMAN_LAB_PYTHON 指向没装 numpy 的 venv（净室 D2b-21 的原样复现）：此前 rc=0、正常出结果、一字不提——
    执行时 PYTHONPATH 指向 quantman 所在的 site-packages，同版本的解释器借到了那边的 numpy。"""
    bare = tmp_path / "bare"
    made = subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(bare)], capture_output=True, text=True, timeout=300, check=False)
    if made.returncode != 0:
        pytest.skip(f"这台机器上建不了裸 venv：{made.stderr[-200:]}")
    py = str(bare / "bin" / "python")
    assert subprocess.run([py, "-c", "import numpy"], capture_output=True, check=False).returncode != 0
    monkeypatch.setenv("QUANTMAN_LAB_PYTHON", py)
    runtime.missing_libs.cache_clear()
    runtime.has_libs.cache_clear()
    with pytest.raises(LabUnavailable, match="显式指定的数值解释器 .* 没有 numpy / pandas.*不替你换") as e:
        runtime.run("pricing", PAYOFF, cwd=tmp_path)
    assert "[lab]" in str(e.value), "给安装提示"
    assert "导不进 numpy / pandas" in runtime.describe(py)


def test_unknown_params_are_rejected_by_the_entry_not_ignored(tmp_path):
    """拼错 / 不存在的参数此前被静默忽略（净室 D2b-11）：入口按每个配方登记的 KNOWN_PARAMS 核对。"""
    from quantman.lab import performance as PF
    from quantman.lab import pricing as PR
    from quantman.lab import signals as SG
    from quantman.lab.__main__ import main, unknown_params

    pin, pout = tmp_path / "p.json", tmp_path / "o.json"

    def run(recipe, params):
        pin.write_text(json.dumps(params), encoding="utf-8")
        rc = main([recipe, "--params", str(pin), "--out", str(pout)])
        return rc, json.loads(pout.read_text(encoding="utf-8"))

    rc, data = run("pricing", {"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.05, "sigma": 0.2,
                               "model": "heston", "xi": 0.02, "zzz_unknown_key": 1})
    assert rc == 1 and data["type"] == "UsageError" and data["unknown_params"] == ["xi", "zzz_unknown_key"]
    assert data["error"].startswith("不认识的参数：xi、zzz_unknown_key；action 'price' 认的是：") and "kappa" in data["error"]
    assert "trace" not in data and "price" not in data, "不留下半截结果"
    rc, data = run("performance", {"action": "stats", "engine": "quantstats"})
    assert rc == 1 and data["unknown_params"] == ["engine"], "stats 不认 engine（那是 tearsheet 的）：此前给了就是没生效"
    rc, data = run("pricing", {"action": "nope", "zzz": 1})
    assert rc == 1 and "action 须是" in data["error"], "action 本身不认识：交给配方报它认哪些 action"
    rc, data = run("pricing", PAYOFF)
    assert rc == 0 and data["breakevens"] == pytest.approx([2.57]), "登记过的参数照常通过"
    # 没手工登记参数面的配方按源码静态读出（D2b-11 第二轮）：signals 的 indicators 只读 indicators / specs，names 此前被静默忽略
    assert unknown_params(SG, {"action": "indicators", "file": "x.csv", "names": ["boll(20,2)"]}) == ["names"]
    assert set(PR.KNOWN_PARAMS) == {"price", "implied_vol", "surface", "sabr", "bond", "curve", "payoff"}
    assert set(PF.KNOWN_PARAMS) == {"stats", "tearsheet"}


def test_cli_stdout_is_strict_json_when_a_value_is_undefined(tmp_path, lab_py, capsys):
    """隐含波动率越界：此前 stdout 是 {"implied_vol": NaN}（JS 的 JSON.parse 整段拒绝），且分不出「无解」与「算出来了」。"""
    rc = cli.main(["lab", "pricing", "--json",
                   json.dumps({"action": "implied_vol", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.05, "q": 0, "price": 4.0}),
                   "--cwd", str(tmp_path), "--home", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out, parse_constant=_reject_constant)  # 严格解析器：遇到 NaN / Infinity 字面量就抛
    assert data["implied_vol"] is None and data["solved"] is False and "下界" in data["note"]
    assert data["non_finite"]["values"] == ["implied_vol=NaN"]


def _reject_constant(name):
    raise ValueError(f"不是合法 JSON 数值: {name}")
