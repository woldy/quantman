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
