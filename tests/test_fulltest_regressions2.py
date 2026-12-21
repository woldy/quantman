"""全面测试班第二轮的对赌用例（负责人会话）：每条对应一处确定性缺陷——未修前红，修后绿。

- 复现接口给 ``max_turns: 1e999``（JSON 合法、解析成 inf）：上一班的修复只接了 TypeError/ValueError，
  ``int(inf)`` 抛的是 OverflowError——不是 ValueError 的子类，照样冒出去。
- ``model set`` 遇到解析不了的 ``config.yaml``：此前报成功并把预设缺省写进去；现在拒绝、原文件一个字节不动。
- 命令行入口：用户给的路径 / 文件名不可用（目录建不出来、文件名过长）不再吐 Traceback，一句话报错、退出码 2。
- ``bs_price``：参数不是数 / 非有限 / 非正 / 大到溢出，一律 LabError（人话），不再是 TypeError / OverflowError / nan。
- 对比：超过上限不再悄悄截断。
"""
from __future__ import annotations

import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantman import api, llm
from quantman import runs as R
from quantman import tasks as T
from quantman.bench import runner
from quantman.cli import main
from quantman.lab import LabError
from quantman.lab.pricing import bs_price

BENCH_SLUG = "20260101-000000-bench-annualization-trap"


def _home(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    monkeypatch.delenv("QUANTMAN_PACKS", raising=False)
    monkeypatch.delenv("QUANTMAN_WEB_DIST", raising=False)
    monkeypatch.setenv("HELMOPC_PROVIDER", "fake")
    (tmp_path / "config.yaml").write_text(
        "engines:\n  helmopc:\n    provider: \"\"\n    base_url: \"\"\n    api_key: \"\"\n    model: \"\"\n", encoding="utf-8")


def _bench_client(tmp_path, monkeypatch) -> TestClient:
    _home(tmp_path, monkeypatch)
    (tmp_path / "research" / BENCH_SLUG / "work").mkdir(parents=True)
    monkeypatch.setattr(runner, "start", lambda cases, max_turns=40: {"state": "queued"})
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app, raise_server_exceptions=True)


@pytest.mark.parametrize("raw", ['{"max_turns": 1e999}', '{"max_turns": Infinity}', '{"max_turns": -Infinity}'])
def test_reproduce_max_turns_infinity_is_422_not_an_unhandled_overflow(tmp_path, monkeypatch, raw):
    c = _bench_client(tmp_path, monkeypatch)
    r = c.post(f"/api/qm/runs/{BENCH_SLUG}/reproduce", content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    assert "max_turns" in r.json()["detail"]


def test_model_set_refuses_a_config_it_cannot_parse_and_leaves_it_untouched(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    broken = "engines:\n  helmopc:\n    provider: [unclosed\n    model: \"old\"\n"
    (tmp_path / "config.yaml").write_text(broken, encoding="utf-8")
    with pytest.raises(ValueError, match="没有改动"):
        llm.set_config(tmp_path, model="new-model")
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8") == broken, "坏文件必须一个字节不动"
    assert main(["model", "set", "--model", "new-model", "--home", str(tmp_path)]) == 2
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8") == broken


@pytest.mark.parametrize("argv", [
    ["init", "--home", "/proc/nope/cannot-create-here", "--skip-finhack"],
    ["ctx", "x" * 5000],
    ["research", "用一句话说明什么是市盈率", "--workspace", "/proc/nope/cannot-create-here/x", "--provider", "fake"],
    ["archive", "export", "--all", "--out", "/proc/nope/cannot-create-here/deep/a.zip"],
])
def test_cli_turns_unusable_user_paths_into_a_clean_error(tmp_path, monkeypatch, capsys, argv):
    _home(tmp_path, monkeypatch)
    if argv[0] == "archive":
        # 导出要有东西可导：先种演示数据（否则没有研究记录时直接退出 0，走不到建目录那一步）
        assert main(["demo", "seed", "--home", str(tmp_path)]) == 0
    rc = main([*argv, *([] if "--home" in argv else ["--home", str(tmp_path)])])
    err = capsys.readouterr().err
    assert rc == 2, (rc, err[-400:])
    assert "Traceback" not in err, err[-400:]
    assert err.strip(), "要有报错原因"


def _bs_call(S, K, T, r, q, sigma):
    return bs_price(S, K, T, r, q, sigma, "call")


@pytest.mark.parametrize("args", [
    ([2.6], 2.5, 1.0, 0.01, 0.0, 0.2),          # 列表
    ({"S": 1}, 2.5, 1.0, 0.01, 0.0, 0.2),        # 字典
    ("abc", 2.5, 1.0, 0.01, 0.0, 0.2),           # 非数字字符串
    (float("nan"), 2.5, 1.0, 0.01, 0.0, 0.2),    # nan
    (float("inf"), 2.5, 1.0, 0.01, 0.0, 0.2),    # inf
    (0.0, 2.5, 1.0, 0.01, 0.0, 0.2),             # S=0：log 无定义
    (-1.0, 2.5, 1.0, 0.01, 0.0, 0.2),            # 负标的
    (2.6, 0.0, 1.0, 0.01, 0.0, 0.2),             # K=0
    (2.6, 2.5, -1.0, 0.01, 0.0, 0.2),            # 负期限
    (2.6, 2.5, 1.0, -1e308, 0.0, 0.2),          # 贴现因子大到溢出
    (None, 2.5, 1.0, 0.01, 0.0, 0.2),            # None
])
def test_bs_price_rejects_bad_input_with_a_lab_error(args):
    with pytest.raises(LabError):
        _bs_call(*args)


def test_bs_price_still_prices_valid_inputs_and_degrades_at_zero():
    px = _bs_call(2.6, 2.5, 1.0, 0.01, 0.0, 0.2)
    assert math.isfinite(px) and px > 0.10 - 1e-9
    assert _bs_call(2.6, 2.5, 0.0, 0.01, 0.0, 0.2) == pytest.approx(0.1)
    assert _bs_call(2.6, 2.5, 1.0, 0.01, 0.0, 0.0) == pytest.approx(2.6 - 2.5 * math.exp(-0.01))
    assert bs_price(2.6, 2.5, 1.0, 0.01, 0.0, 0.2, "put") > 0


def test_compare_refuses_more_than_the_limit_instead_of_dropping_runs(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    slugs = [f"20260101-000000-run-{i}" for i in range(8)]
    for s in slugs:
        (tmp_path / "research" / s / "artifacts").mkdir(parents=True)
    with pytest.raises(ValueError, match="最多比较"):
        R.compare(slugs, root=tmp_path)
    out = R.compare(slugs[: R.COMPARE_MAX], root=tmp_path)
    assert len(out.get("runs", out.get("items", []))) <= R.COMPARE_MAX
    c = _bench_client(tmp_path, monkeypatch)
    r = c.get("/api/qm/runs/compare?slugs=" + ",".join(slugs))
    assert r.status_code == 422 and "最多比较" in r.text, r.text   # 与「少于 2 次」同一个状态码


def test_scan_tasks_safety_net_turns_any_parse_error_into_a_problem(tmp_path, monkeypatch):
    """契约：一份坏文件不拖垮整个任务库——哪怕 parse_task 以后又漏接了某种异常，兜底那一层也要接住。"""
    _home(tmp_path, monkeypatch)
    (tmp_path / "tasks").mkdir()          # 数据根里没有 tasks/ 时 tasks_dir 会回落到包内置的任务库——测试不许往源码树里写
    tdir = T.tasks_dir(tmp_path)
    bid = next((T.packs_dir() / "tasks").glob("*.md")).stem      # 照一份内置任务书改 id（我手写的最小形态过不了校验）
    built_in = (T.packs_dir() / "tasks" / f"{bid}.md").read_text(encoding="utf-8")
    for i in range(3):
        (tdir / f"n{i}.md").write_text(built_in.replace(f"id: {bid}", f"id: n{i}", 1), encoding="utf-8")
    real = T.parse_task

    def leaky(text, source=""):
        if "id: n1" in text:
            raise ValueError("模拟：parse_task 将来又漏接了一种字段类型错误")
        return real(text, source=source)

    monkeypatch.setattr(T, "parse_task", leaky)
    tasks, problems = T.scan_tasks(tmp_path)   # 没有兜底时这里直接抛 ValueError
    assert "n0" in [t.id for t in tasks] and "n2" in [t.id for t in tasks], [t.id for t in tasks]
    assert len(problems) == 1 and "n1" in problems[0], problems
