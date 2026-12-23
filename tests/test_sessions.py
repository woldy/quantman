"""sessions / cost / status 的对赌用例：读的是落盘的会话元数据与审计链，不调模型。"""
from __future__ import annotations

import json

from quantman import sessions as ss
from quantman.cli import main


def _fake_run(ws, *, rounds: int = 1, subtype: str = "success", turns: int = 3, tokens=(1200, 300)) -> None:
    """写一份与 research() 落盘格式一致的会话元数据（含审计链），不真跑引擎。"""
    (ws / "work").mkdir(parents=True, exist_ok=True)
    hist = ws / "work" / "session.history.jsonl"
    with open(hist, "a", encoding="utf-8") as f:
        for i in range(rounds):
            meta = {"idea": "测试想法", "session_id": "sid-1", "workspace": str(ws),
                    "started_at": "2026-12-12T18:00:00+0800", "finished_at": f"2026-12-12T18:0{rounds}:00+0800",
                    "exit_code": 0, "resumed": i > 0,
                    "result": {"subtype": subtype, "num_turns": turns, "duration_ms": 8000,
                               "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1],
                                         "cache_read_input_tokens": 5000}}}
            f.write(json.dumps(meta, ensure_ascii=False) + "\n")
            (ws / "work" / "session.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def test_load_runs_aggregates_rounds_and_names_the_task(tmp_path):
    a = tmp_path / "research" / "20261212-180000-buyhold-benchmark"
    _fake_run(a, rounds=2, turns=4, tokens=(1000, 100))       # 续跑一轮：轮次与 token 相加
    b = tmp_path / "research" / "20261212-181500-data-health"
    _fake_run(b, rounds=1, turns=9, subtype="error_max_turns", tokens=(700, 50))
    (tmp_path / "research" / "not-a-run").mkdir()             # 没有元数据的目录不算运行
    runs = ss.load_runs(tmp_path)
    assert [r.name for r in runs] == ["data-health", "buyhold-benchmark"], "按开始时间倒序"
    r = runs[1]
    assert r.rounds == 2 and r.turns == 8 and r.input_tokens == 2000 and r.output_tokens == 200
    assert r.cache_read_tokens == 10000 and r.duration_s == 16.0
    assert runs[0].subtype == "error_max_turns" and runs[0].turns == 9
    assert [r.name for r in ss.load_runs(tmp_path, limit=1)] == ["data-health"]
    assert ss.load_runs(tmp_path / "empty") == []


def test_old_workspace_without_summary_falls_back_to_the_stream(tmp_path):
    ws = tmp_path / "research" / "20261212-170000-smoke"
    (ws / "work").mkdir(parents=True)
    (ws / "work" / "session.json").write_text(json.dumps({
        "idea": "x", "session_id": "s", "started_at": "2026-12-12T17:00:00+0800",
        "finished_at": "2026-12-12T17:01:00+0800"}), encoding="utf-8")
    (ws / "work" / "stream.jsonl").write_text(
        '{"type": "assistant", "message": {}}\n'
        '{"type": "result", "subtype": "success", "num_turns": 2, "duration_ms": 1500, '
        '"usage": {"input_tokens": 40, "output_tokens": 4}}\n', encoding="utf-8")
    runs = ss.load_runs(tmp_path)
    assert len(runs) == 1 and runs[0].subtype == "success" and runs[0].turns == 2 and runs[0].input_tokens == 40


def test_renderers_say_so_when_nothing_has_run(tmp_path):
    assert "还没有研究运行" in ss.render_sessions([])
    assert "还没有研究运行" in ss.render_cost([])
    assert "还没有运行" in ss.render_status(tmp_path, [], [], gate_of=lambda ws: "—")


def test_cli_sessions_cost_status_after_a_fake_run(tmp_path, capsys):
    home = tmp_path / "home"
    assert main(["research", "smoke", "--home", str(home), "--provider", "fake"]) == 0
    capsys.readouterr()
    assert main(["sessions", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "smoke" in out and "success" in out and "1/1k" in out or "smoke" in out
    assert str(home / "research") in out
    assert main(["cost", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "合计 1 次运行" in out and "只计 token" in out
    assert main(["status", "--home", str(home), "--finhack-bin", "/nonexistent/finhack",
                 "--finhack-server", "http://127.0.0.1:9"]) == 1, "必需项（finhack）失败 → 退出码 1"
    out = capsys.readouterr().out
    assert "QuantMan 状态" in out and "[✗] finhack" in out and "smoke" in out and "未声明" in out
    # 续跑一轮：审计链两行，轮次与 token 相加
    ws = next((home / "research").iterdir())
    first = json.loads((ws / "work" / "session.json").read_text(encoding="utf-8"))
    assert main(["research", "继续", "--home", str(home), "--provider", "fake", "--resume",
                 first["session_id"], "--workspace", str(ws)]) == 0
    assert len((ws / "work" / "session.history.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert main(["sessions", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert " 2 " in out, "rounds = 2"


def test_status_shows_gate_verdict_for_declared_research(tmp_path, capsys):
    home = tmp_path / "home"
    ws = home / "research" / "20261212-180000-buyhold-benchmark"
    _fake_run(ws)
    (ws / "attestations.json").write_text('{"lookahead": "x"}', encoding="utf-8")   # 声明不全 → 不过
    assert main(["status", "--home", str(home), "--finhack-bin", "/nonexistent/finhack"]) == 1
    out = capsys.readouterr().out
    assert "不通过（attestations" in out and "rule_mode" in out and "通过" not in out.split("不通过")[0][-6:]
    (ws / "attestations.json").unlink()
    assert main(["status", "--home", str(home), "--finhack-bin", "/nonexistent/finhack"]) == 1
    assert "未声明" in capsys.readouterr().out


def test_recorded_verdict_wins_over_engine_exit_and_names_the_task(tmp_path, capsys):
    """2026-12-12 实测：required 任务在 --resume 预检里过了门禁（不启动引擎），会话记录里只有上一轮的
    「异常中断」——运行表必须以落盘的门禁裁决为准，并按任务 id 命名。"""
    ws = tmp_path / "research" / "20261212-194300-low-vol-factor"
    _fake_run(ws, rounds=2, subtype="error_during_execution", turns=100)
    (ws / "work" / "session.history.jsonl").write_text(
        json.dumps({"idea": "x", "tag": "low-vol-factor", "started_at": "2026-12-12T19:43:00+0800"}) + "\n"
        + json.dumps({"idea": "y", "tag": "low-vol-factor", "resumed": True}) + "\n", encoding="utf-8")
    assert ss.recorded_verdict(ws) == ("", "")
    (ws / "work" / "verdict.json").write_text(json.dumps({
        "verdict": "pass", "code": 0, "at": "2026-12-12T21:24:00+0800", "by": "quantman task run",
        "gates": [{"gate": "numbers", "passed": True, "detail": "可溯源"}]}), encoding="utf-8")
    assert ss.recorded_verdict(ws) == ("通过", "2026-12-12T21:24:00+0800")
    (ws / "work" / "verdict.json.tmp").write_text("garbage", encoding="utf-8")      # 残留的临时文件不算
    runs = ss.load_runs(tmp_path)
    assert runs[0].name == "low-vol-factor" and runs[0].outcome == "通过" and runs[0].verdict_at
    assert "通过" in ss.render_sessions(runs) and "low-vol-factor" in ss.render_sessions(runs)
    (ws / "work" / "verdict.json").write_text(json.dumps({
        "verdict": "fail", "code": 1, "at": "t", "gates": [{"gate": "numbers", "passed": False},
                                                       {"gate": "rule_mode", "passed": True}]}), encoding="utf-8")
    assert ss.recorded_verdict(ws)[0] == "不通过（numbers）"
    (ws / "work" / "verdict.json").write_text("{broken", encoding="utf-8")
    assert ss.recorded_verdict(ws) == ("", "") and ss.load_runs(tmp_path)[0].outcome == "error_during_execution"


def test_status_and_sessions_use_the_same_gate_column(tmp_path, capsys):
    """2026-12-22 净室实测（D6-10）：同一个工作区有落盘的裁决、没有声明文件时，sessions 写「通过」、status 写「—（未声明）」。
    两处同一判据：有落盘裁决先认它，没有才现算，既没裁决也没声明才是「未声明」。"""
    home = tmp_path / "home"
    ws = home / "research" / "20260101-000000-demo-x"
    _fake_run(ws)
    assert ss.has_attestations(ws) is False
    (ws / "work" / "verdict.json").write_text(json.dumps({
        "verdict": "pass", "code": 0, "at": "2026-12-22T21:24:00+0800", "by": "x",
        "gates": [{"gate": "numbers", "passed": True, "detail": "可溯源"}]}), encoding="utf-8")
    assert main(["status", "--home", str(home), "--finhack-bin", "/nonexistent/finhack"]) == 1
    line = [ln for ln in capsys.readouterr().out.splitlines() if "demo-x" in ln][0]
    assert "通过*（已落盘）" in line and "未声明" not in line
    main(["sessions", "--home", str(home)])
    assert "通过" in capsys.readouterr().out
    (ws / "work" / "verdict.json").unlink()
    assert main(["status", "--home", str(home), "--finhack-bin", "/nonexistent/finhack"]) == 1
    assert "未声明" in capsys.readouterr().out, "没有裁决也没有声明：才是「未声明」"
