"""退化输出接到流程里的对赌用例：识别（乱码 / 空转）、task run 当异常中断续跑并换端点、运行记录与基准各记一笔。零 token。"""
from __future__ import annotations

import json
from pathlib import Path

from quantman import agent
from quantman import runs as R
from quantman.bench import cases as C
from quantman.bench import runner as BR
from quantman.cli import main
from tests.test_degenerate import MULTILINGUAL, NORMAL
from tests.test_task_run_control import POOL, Fake, _root, _session


def test_detect_degenerate_garbled_and_empty_run(tmp_path):
    ws = tmp_path / "ws"
    (ws / "work").mkdir(parents=True)
    garbled = agent.detect_degenerate(ws, {"subtype": "success", "num_turns": 12, "result": MULTILINGUAL[0]})
    assert garbled and garbled["garbled"] and "退化" in garbled["why"]
    empty = agent.detect_degenerate(ws, {"subtype": "success", "num_turns": 2, "result": NORMAL[0]})
    assert empty and empty["empty_run"] and "没写任何文件" in empty["why"]
    assert agent.detect_degenerate(ws, {"subtype": "success", "num_turns": 12, "result": NORMAL[0]}) is None, "正常收尾不误判"
    (ws / "artifacts").mkdir()
    (ws / "artifacts" / "report.md").write_text("# 研报\n", encoding="utf-8")
    assert agent.detect_degenerate(ws, {"subtype": "success", "num_turns": 2, "result": NORMAL[0]}) is None, "写了文件就不算空转"
    ws2 = tmp_path / "ws2"
    (ws2 / "work").mkdir(parents=True)
    (ws2 / "work" / "stream.jsonl").write_text("{}\n", encoding="utf-8")
    (ws2 / "work" / "steer.jsonl").write_text("", encoding="utf-8")
    assert agent.detect_degenerate(ws2, {"subtype": "success", "num_turns": 1, "result": "好的。"})["empty_run"], "引擎自己的事件流不算研究员写的文件"


RESULT_SHORT = ('{"type": "result", "subtype": "success", "result": "pong", "session_id": "fake", "total_cost_usd": 0.0, '
                '"usage": {}, "modelUsage": {}, "num_turns": 2, "duration_ms": 5}')
EMPTY_RUN_WHY_2 = "引擎报成功，但只跑了 2 轮、没写任何文件——像是没做研究就收工了"


def test_empty_run_reason_is_not_masked_by_a_short_last_text(tmp_path):
    """只命中「空转收工」、且末段文本不足 80 字：原因是空转的原因（2026-12-24 终验复验 F6a-N1）。
    此前 detect_degenerate 取 `deg["why"] or empty["why"]`，而 score() 对短文本 flag=False 却带着 why=「太短，不判」——
    说不判、却按退化处理，真实的空转原因看不到。没有命中（flag=False）的判定不贡献文案。"""
    from quantman import degenerate as D

    ws = tmp_path / "ws"
    (ws / "work").mkdir(parents=True)
    hit = agent.detect_degenerate(ws, {"subtype": "success", "num_turns": 2, "result": "好的。"})
    assert hit and hit["empty_run"] is True and hit["garbled"] is False
    assert hit["why"] == EMPTY_RUN_WHY_2 and "太短" not in hit["why"], hit
    # 同样短的文本、但不是空转：行为不变——score() 照旧说「太短，不判」，不判退化
    assert D.score("好的。") == {"flag": False, "rare": {}, "rare_share": 0.0, "why": "太短，不判", "chars": 3}
    assert agent.detect_degenerate(ws, {"subtype": "success", "num_turns": 12, "result": "好的。"}) is None
    # 边界（文档「不超过 3 轮」= EMPTY_RUN_TURNS）：恰好 3 轮、没写文件照判空转；多一轮就不判
    assert D.EMPTY_RUN_TURNS == 3
    edge = agent.detect_degenerate(ws, {"subtype": "success", "num_turns": D.EMPTY_RUN_TURNS, "result": "好的。"})
    assert edge and edge["empty_run"] is True and f"只跑了 {D.EMPTY_RUN_TURNS} 轮" in edge["why"]
    assert agent.detect_degenerate(ws, {"subtype": "success", "num_turns": D.EMPTY_RUN_TURNS + 1, "result": "好的。"}) is None
    # 两个都命中：乱码的原因在前（与此前一致）
    both = agent.detect_degenerate(ws, {"subtype": "success", "num_turns": 1, "result": MULTILINGUAL[0]})
    assert both["garbled"] is True and both["empty_run"] is True and "退化" in both["why"]


def test_unattended_run_with_a_short_last_text_exits_6_with_the_empty_run_reason(tmp_path, monkeypatch):
    """端到端（假引擎脚本，零 token）：无人值守的运行（带 tag）只跑 2 轮、没写文件、末段只有一句短话——退出码 6，
    终端与 session.json 的 degenerate.why 都是空转的原因，不是「太短，不判」。"""
    from tests.test_research_honesty import _engine, _py

    _engine(monkeypatch, tmp_path, f"print({_py(RESULT_SHORT)}, flush=True)\n")
    lines: list[str] = []
    rc, _ = agent.research("x", root=tmp_path, provider="openai_compat", tag="bench:unit", out=lines.append)
    assert rc == 6, lines
    assert any(f"[退化输出] {EMPTY_RUN_WHY_2}" in x for x in lines), lines
    assert not any("太短，不判" in x for x in lines), lines
    meta = json.loads(next((tmp_path / "research").glob("*/work/session.json")).read_text(encoding="utf-8"))
    assert meta["exit_code"] == 6, meta
    assert meta["degenerate"] == {"why": EMPTY_RUN_WHY_2, "garbled": False, "empty_run": True}, meta["degenerate"]


def test_task_run_treats_degenerate_as_interrupt_and_switches_endpoint(tmp_path, capsys, monkeypatch):
    root = _root(tmp_path, endpoints=POOL)

    def degenerate_then_ok(n, idea, kw):
        ws = Path(kw["workspace"])
        _session(ws)
        if n == 1:
            return 6, {"subtype": "success", "num_turns": 2, "result": "x"}
        return 0, {"subtype": "success", "num_turns": 5, "result": "做完了"}

    fake = Fake(degenerate_then_ok)
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "ctrl-demo", "--home", str(root)])
    assert rc == 0 and [c["endpoint_name"] for c in fake.calls] == ["main", "spare"], "退化输出：换端点续跑"
    out = capsys.readouterr()
    assert "输出退化" in out.err and "[续跑 2/2]" in out.out
    ev = [json.loads(x) for x in (root / "var" / "endpoint_events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ev[-1]["endpoint"] == "main" and ev[-1]["reason"] == "degenerate"
    cd = json.loads((root / "var" / "endpoint_cooldown.json").read_text(encoding="utf-8"))
    assert "main" in cd
    assert fake.calls[1]["resume"] == fake.calls[0]["session_id"], "换端点也接着同一个会话"


def test_runs_and_bench_record_degenerate(tmp_path, monkeypatch):
    root = _root(tmp_path, endpoints=POOL)
    ws = root / "research" / "20260101-000000-ctrl-demo"
    _session(ws)
    (ws / "work" / "session.json").write_text(json.dumps({
        "session_id": "s", "idea": "x", "started_at": "2026-01-01T00:00:00+0800", "finished_at": "2026-01-01T00:01:00+0800",
        "exit_code": 6, "result": {"subtype": "success", "num_turns": 2, "usage": {}},
        "degenerate": {"why": "模型输出退化", "garbled": True, "empty_run": False}}), encoding="utf-8")
    (ws / "work" / "session.history.jsonl").write_text(
        json.dumps({"idea": "x", "started_at": "2026-01-01T00:00:00+0800", "finished_at": "2026-01-01T00:01:00+0800", "result": {}}) + "\n",
        encoding="utf-8")
    d = R.run_detail("20260101-000000-ctrl-demo", root=root)
    assert d["degenerate"]["garbled"] is True

    case = C.get("duplicate-ingestion")
    seen = {}

    def fake(prompt, *, root, workspace, **kw):
        w = Path(workspace)
        _session(w)
        (w / "work" / "session.json").write_text(json.dumps({
            "session_id": "s", "result": {"subtype": "success", "num_turns": 2}, "exit_code": 6,
            "degenerate": {"why": "引擎报成功，但只跑了 2 轮、没写任何文件", "garbled": False, "empty_run": True}}), encoding="utf-8")
        seen["endpoint"] = kw.get("endpoint_name")
        return 6, {"subtype": "success", "num_turns": 2, "result": "x"}

    from quantman.bench import synth

    synth.build_duplicates(BR.case_root(root, case.id))
    res = BR.run_case(root, case, provider="fake", research_fn=fake)
    assert res["degenerate"]["empty_run"] is True and res["all_pass"] is False and res["rate_limited"] == "", "退化不算限流，单独记"
    assert res["rc"] == 6
