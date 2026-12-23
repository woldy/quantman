"""任务库的对赌用例：内置任务可解析且元数据自洽；task list / show / run 的退出码契约。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from quantman import tasks as tk
from quantman.bootstrap import init
from quantman.cli import main

BUILTIN = {"data-health", "buyhold-benchmark", "low-vol-factor", "independent-review", "account-snapshot"}


def test_builtin_tasks_are_well_formed(tmp_path):
    ts = tk.load_tasks(tmp_path / "no-data-root")   # 不存在的数据根 → 读仓库 packs/ 里的内置任务
    ids = [t.id for t in ts]
    assert BUILTIN <= set(ids), ids
    assert ids == sorted(set(ids))
    for t in ts:
        assert t.title and len(t.body) > 80, t.id
        assert t.gate in tk.GATES and t.writes in tk.WRITES, t.id
        assert "{{" not in t.body and "/data/ssd2" not in t.body and "/root/anaconda3" not in t.body
    by = {t.id: t for t in ts}
    assert by["data-health"].gate == "none" and by["data-health"].writes == "read-only"
    assert by["account-snapshot"].gate == "none" and by["account-snapshot"].writes == "read-only"
    assert by["buyhold-benchmark"].gate == "required" and by["buyhold-benchmark"].writes == "finhack-project"
    assert by["low-vol-factor"].gate == "required" and by["low-vol-factor"].writes == "workspace"
    assert "evidence" in by["low-vol-factor"].body, "因子任务必须要求登记证据，否则门禁过不了"
    assert "000300.SH" in by["buyhold-benchmark"].body


def test_init_installs_the_task_library(tmp_path):
    init(tmp_path, skip_finhack=True)
    assert (tmp_path / "tasks" / "data-health.md").is_file()
    assert [t.id for t in tk.load_tasks(tmp_path)] == [t.id for t in tk.load_tasks(tmp_path / "elsewhere")]


def test_data_root_tasks_take_precedence_over_the_pack(tmp_path):
    """用户在数据根 tasks/ 下增删改：以数据根为准（整目录覆盖，不做合并——避免同名任务两份正文）。"""
    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / "mine.md").write_text(
        "---\nid: mine\ntitle: 我的任务\nneeds: []\ngate: none\nwrites: read-only\n---\n只回复 ok\n",
        encoding="utf-8")
    assert [t.id for t in tk.load_tasks(tmp_path)] == ["mine"]


@pytest.mark.parametrize("text, why", [
    ("没有 front-matter 的正文", "front-matter"),
    ("---\nid: Bad_ID\ntitle: x\ngate: none\nwrites: read-only\n---\n正文", "id"),
    ("---\ntitle: x\ngate: none\nwrites: read-only\n---\n正文", "id"),
    ("---\nid: ok\ngate: none\nwrites: read-only\n---\n正文", "title"),
    ("---\nid: ok\ntitle: x\ngate: maybe\nwrites: read-only\n---\n正文", "gate"),
    ("---\nid: ok\ntitle: x\ngate: none\nwrites: anywhere\n---\n正文", "writes"),
    ("---\nid: ok\ntitle: x\ngate: none\nwrites: read-only\n---\n   \n", "正文"),
    ("---\n- a\n- b\n---\n正文", "映射"),
    ("---\nid: [unclosed\n---\n正文", "YAML"),
])
def test_bad_task_files_are_rejected(text, why):
    with pytest.raises(tk.TaskError, match=why):
        tk.parse_task(text, source="x.md")


def test_filename_must_match_id(tmp_path):
    d = tmp_path / "tasks"
    d.mkdir()
    (d / "a.md").write_text(
        "---\nid: b\ntitle: t\nneeds: []\ngate: none\nwrites: read-only\n---\n正文\n", encoding="utf-8")
    assert tk.load_tasks(tmp_path) == [] and any("文件名与 id 不一致" in p for p in tk.task_problems(tmp_path))


def test_one_bad_file_does_not_take_the_whole_library_down(tmp_path, capsys):
    """实测过的事故：一份标题里带半角冒号的任务书（由「存为任务」手拼 YAML 写出）让 load_tasks 整体抛错，
    任务列表、下发接口、研究列表全部 500，直到有人手工删文件。现在：坏的那份跳过并点名，其余照常。"""
    d = tmp_path / "tasks"
    d.mkdir()
    for i in range(3):
        (d / f"good-{i}.md").write_text(
            f"---\nid: good-{i}\ntitle: 任务 {i}\ngate: none\nwrites: read-only\n---\n正文 {i}\n", encoding="utf-8")
    (d / "colon.md").write_text("---\nid: colon\ntitle: 收益: 年化 20%\ngate: none\nwrites: read-only\n---\n正文\n",
                                encoding="utf-8")
    (d / "mismatch.md").write_text(
        "---\nid: other\ntitle: t\ngate: none\nwrites: read-only\n---\n正文\n", encoding="utf-8")
    (d / "bytes.md").write_bytes(b"---\nid: bytes\xff\xfe\n---\n\x00\n")
    ts, problems = tk.scan_tasks(tmp_path)
    assert [t.id for t in ts] == ["good-0", "good-1", "good-2"], "坏文件不拖垮其余任务"
    assert len(problems) == 3
    assert any("colon.md" in p and "YAML" in p for p in problems)
    assert any("mismatch.md" in p and "文件名与 id 不一致" for p in problems)
    assert any("bytes.md" in p for p in problems), "连文件都读不出来的也要点名"
    assert tk.load_tasks(tmp_path) == ts and tk.task_problems(tmp_path) == problems
    assert tk.get_task("good-1", tmp_path) is not None and tk.get_task("colon", tmp_path) is None
    capsys.readouterr()
    assert main(["task", "list", "--home", str(tmp_path)]) == 1, "有写错的：退出码 1，但列表照常给出"
    out, err = capsys.readouterr()
    assert "good-0" in out and "任务库为空" not in out
    assert "3 份任务书写错了" in err and "✗" in err and "colon.md" in err
    assert main(["task", "show", "colon", "--home", str(tmp_path)]) == 2
    assert "另有 3 份写错的任务书没有加载" in capsys.readouterr().err
    assert main(["task", "show", "good-2", "--home", str(tmp_path)]) == 0, "好的任务照常可用"
    assert "正文 2" in capsys.readouterr().out


@pytest.mark.parametrize("title", [
    "收益: 年化 20%",            # 半角冒号：手拼时写出非法 YAML
    "# 以井号开头的标题",          # 手拼时被当成注释，标题丢失
    "第一行\nid: injected\n第三行",   # 换行：手拼时可以覆盖前面的 id 键
    "很长的标题" * 3000,          # 一万字：原样接受
    "  多个   空白\t与制表符  ",
    "'引号' 与 \"双引号\" 和 \\ 反斜杠",
    "true",                      # 会被 YAML 当成布尔的字符串
    "2026-12-16",                # 会被当成日期的字符串
])
def test_render_task_file_round_trips_hostile_titles(title):
    body = "检验一个想法。\n\n- 要点一\n"
    got = tk.render_task_file(task_id="mine", title=title, gate="required", writes="workspace", domain="ops",
                              budget={"max_turns": 120, "max_backtests": 20}, body=body)
    t = tk.parse_task(got, source="mine.md")
    assert t.id == "mine" and t.gate == "required" and t.writes == "workspace" and t.body == body.strip()
    assert t.max_turns == 120 and t.max_backtests == 20
    assert t.title == tk.normalize_title(title) and "\n" not in t.title and len(t.title) <= tk.TITLE_MAX
    assert got.startswith("---\nid: mine\n"), "id 在第一行，不受标题影响"
    if "injected" in title:
        assert t.title.startswith("第一行 id: injected"), "标题里的换行被压成空格：造不出第二个键（id 回读仍是 mine）"


def test_render_task_file_refuses_what_cannot_be_read_back(tmp_path):
    """回读不回来的不出厂：非法 gate / 空 id / 正文为空，都在写文件之前抛出来。"""
    for kw, why in (({"gate": "maybe"}, "gate"), ({"task_id": "Bad_ID"}, "id"),
                    ({"writes": "anywhere"}, "writes"), ({"title": "  "}, "title")):
        with pytest.raises(tk.TaskError, match=why):
            tk.render_task_file(task_id=kw.get("task_id", "x"), title=kw.get("title", "t"),
                                gate=kw.get("gate", "none"), writes=kw.get("writes", "read-only"), body="正文")
    with pytest.raises(tk.TaskError, match="正文"):
        tk.render_task_file(task_id="x", title="t", gate="none", writes="read-only", body="   ")
    assert tk.normalize_title(" 甲\t乙\n丙 ") == "甲 乙 丙" and tk.normalize_title(None, fallback="缺省") == "缺省"


def test_cli_task_list_and_show(capsys, tmp_path):
    empty = str(tmp_path / "no-data-root")
    assert main(["task", "list", "--home", empty]) == 0
    out = capsys.readouterr().out
    assert "data-health" in out and "low-vol-factor" in out and "门禁：required" in out
    assert main(["task", "show", "data-health", "--home", empty]) == 0
    assert "数据体检" in capsys.readouterr().out
    assert main(["task", "show", "nope", "--home", empty]) == 2
    assert "没有任务" in capsys.readouterr().err
    assert main(["task"]) == 2
    (tmp_path / "empty" / "tasks").mkdir(parents=True)      # 用户把任务库清空了：不是成功，也不是回落到内置
    assert main(["task", "list", "--home", str(tmp_path / "empty")]) == 1, "空任务库不是成功"
    assert "任务库为空" in capsys.readouterr().err


def test_cli_task_run_read_only_task_with_fake_provider(tmp_path, capsys):
    rc = main(["task", "run", "independent-review", "--home", str(tmp_path), "--provider", "fake"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[任务] independent-review" in out and "提示：这个任务要写文件" in out
    ws = next((tmp_path / "research").iterdir())
    assert ws.name.endswith("-independent-review")
    assert "独立审稿人" in (ws / "CLAUDE.md").read_text(encoding="utf-8")


def test_cli_task_run_required_gate_fails_closed_when_nothing_was_produced(tmp_path, capsys):
    """fake 引擎不会真做研究：gate=required 的任务必须以门禁不通过收口，不能因为引擎成功就报成功。

    缺省两轮：第一轮门禁不过 → 把逐门结果回灌给同一个会话续跑 → 仍不过才判失败；事件流追加、审计链不断。"""
    rc = main(["task", "run", "buyhold-benchmark", "--home", str(tmp_path), "--provider", "fake"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "[续跑 2/2]" in out and "门禁结论：不通过" in out
    ws = next((tmp_path / "research").iterdir())
    events = [json.loads(x) for x in (ws / "work/stream.jsonl").read_text(encoding="utf-8").splitlines()
              if x.startswith("{")]
    assert sum(1 for e in events if e.get("type") == "result") == 2, "两轮各一条 result"
    fed = [e for e in events if "研究门禁未通过" in json.dumps(e, ensure_ascii=False)]
    assert fed, "门禁结果必须作为新一轮指令回灌"
    meta = json.loads((ws / "work/session.json").read_text(encoding="utf-8"))
    hist = [json.loads(x) for x in (ws / "work/session.history.jsonl").read_text(encoding="utf-8").splitlines()]
    assert meta["resumed"] is True and [h["resumed"] for h in hist] == [False, True], "审计链两轮都在"
    assert {h["session_id"] for h in hist} == {meta["session_id"]}, "续跑必须是同一个会话"


def test_cli_task_run_attempts_one_does_not_resume(tmp_path, capsys):
    rc = main(["task", "run", "low-vol-factor", "--home", str(tmp_path), "--provider", "fake",
               "--attempts", "1"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "门禁结论：不通过" in out and "续跑" not in out
    ws = next((tmp_path / "research").iterdir())
    assert len((ws / "work/session.history.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def _make_compliant(ws, *, with_run: bool = True) -> None:
    """把工作区补成能过门禁的样子（声明齐全、versioned 回测记录、无小数数字的研报）。"""
    import json as _json

    ws.joinpath("attestations.json").write_text(_json.dumps({
        "lookahead": "买入持有，不构造特征", "survivorship": "股票池取自 panel.parquet，含退市股",
        "rule_mode": "回测经 QuantMan 执行，FINHACK_RULE_MODE=versioned"}), encoding="utf-8")
    if with_run:
        d = ws / "work" / "finhack_runs"
        d.mkdir(parents=True, exist_ok=True)
        d.joinpath("r.json").write_text(_json.dumps({
            "returncode": 0, "cmd": ["finhack", "trader", "run", "--vendor=backtest", "cash=1000000"],
            "env": {"FINHACK_RULE_MODE": "versioned"}, "saved_result": ""}), encoding="utf-8")
    ws.joinpath("artifacts", "report.md").write_text("# 研报\n\n已完成，无小数数字。\n", encoding="utf-8")


def test_cli_task_run_resume_verdicts_existing_work_then_feeds_back(tmp_path, capsys):
    home = tmp_path / "home"
    assert main(["task", "run", "buyhold-benchmark", "--home", str(home), "--provider", "fake",
                 "--attempts", "1"]) == 1
    ws = next((home / "research").iterdir())
    first = json.loads((ws / "work" / "session.json").read_text(encoding="utf-8"))
    assert first["tag"] == "buyhold-benchmark", "会话元数据带任务 id：运行表按任务 id 命名"
    capsys.readouterr()
    # 上一轮的产物已经能过门禁：续跑不再花一个 token，直接判通过，裁决落盘；运行表以裁决为准
    _make_compliant(ws)
    assert main(["task", "run", "buyhold-benchmark", "--home", str(home), "--resume"]) == 0
    assert json.loads((ws / "work" / "verdict.json").read_text(encoding="utf-8"))["verdict"] == "pass"
    out = capsys.readouterr().out
    assert "[续跑] 工作区" in out and "先看上一轮的产物" in out and "门禁结论：通过" in out
    assert main(["sessions", "--home", str(home)]) == 0
    sessions_out = capsys.readouterr().out
    assert "buyhold-benchmark" in sessions_out and "通过" in sessions_out
    assert json.loads((ws / "work" / "session.json").read_text(encoding="utf-8")) == first, "没起引擎就不该改元数据"
    # 不过：把逐门结果回灌给同一个会话续跑，仍不过才判失败
    (ws / "work" / "finhack_runs" / "r.json").unlink()
    assert main(["task", "run", "buyhold-benchmark", "--home", str(home), "--provider", "fake",
                "--resume"]) == 1
    out = capsys.readouterr().out
    assert "先看上一轮的产物" in out and "[续跑 2/2]" in out and "门禁结论：不通过" in out
    meta = json.loads((ws / "work" / "session.json").read_text(encoding="utf-8"))
    assert meta["session_id"] == first["session_id"] and meta["resumed"] is True
    events = [json.loads(x) for x in (ws / "work" / "stream.jsonl").read_text(encoding="utf-8").splitlines()
              if x.startswith("{")]
    assert sum(1 for e in events if e.get("type") == "result") == 3, "首轮 1 + 两次续跑各 1，事件流只追加"


def test_cli_task_run_resume_without_a_workspace_is_a_usage_error(tmp_path, capsys):
    (tmp_path / "research").mkdir()
    assert main(["task", "run", "buyhold-benchmark", "--home", str(tmp_path), "--resume"]) == 2
    assert "没有任务" in capsys.readouterr().err


def test_cli_task_run_resume_read_only_task_just_wraps_up(tmp_path, capsys):
    home = tmp_path / "home"
    assert main(["task", "run", "independent-review", "--home", str(home), "--provider", "fake"]) == 0
    capsys.readouterr()
    assert main(["task", "run", "independent-review", "--home", str(home), "--provider", "fake", "--resume"]) == 0
    out = capsys.readouterr().out
    assert "[续跑] 工作区" in out and "收尾" in out
    assert len(list((home / "research").iterdir())) == 1, "续跑不新建工作区"


def _fake_engine(calls, outcomes, make=None):
    """假的 research()：按顺序返回 outcomes 里的 (rc, result)；make(ws) 在返回前布置工作区产物。"""
    from quantman import agent

    def fake(idea, **kw):
        calls.append({"idea": idea, "resume": kw.get("resume"), "ws": kw.get("workspace")})
        rc, result = outcomes[min(len(calls), len(outcomes)) - 1]
        if make is not None:
            make(kw["workspace"])
        return rc, result

    return agent, fake


ERR = (1, {"subtype": "error_during_execution", "error": "HTTP 429: 已达到 5 小时的使用上限"})


def test_engine_error_with_complete_products_is_judged_by_the_gate(tmp_path, capsys, monkeypatch):
    """2026-12-12 实测：任务三补完证据后被网关 429 打断（引擎退出码 1），但产物齐全、门禁五道全过——
    required 任务的裁决归门禁：直接判通过，不再花一个 token 续跑。"""
    agent, fake = _fake_engine(calls := [], [ERR], make=lambda ws: _make_compliant(ws))
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "buyhold-benchmark", "--home", str(tmp_path), "--provider", "fake"])
    assert rc == 0 and len(calls) == 1
    out = capsys.readouterr()
    assert "异常中断" in out.err and "门禁结论：通过" in out.out
    ws = calls[0]["ws"]
    verdict = json.loads((ws / "work" / "verdict.json").read_text(encoding="utf-8"))
    judged = [g for g in verdict["gates"] if not g["gate"].startswith("diag:")]
    warned = [g for g in verdict["gates"] if g.get("severity")]
    assert verdict["verdict"] == "pass" and len(judged) == 5 and all(g["passed"] for g in judged)
    assert verdict["by"] == "quantman task run"
    assert warned and all(g["passed"] and g["gate"].startswith("diag:decl:") for g in warned), \
        "研究声明的缺项作为警告落盘（不参与裁决）——这份合规工作区没有写五个声明键"
    assert "[!]" in out.out, "终端里也能看到提醒"
    assert not (ws / "work" / "verdict.json.tmp").exists()


def test_engine_error_without_passing_products_feeds_back_and_resumes(tmp_path, capsys, monkeypatch):
    agent, fake = _fake_engine(calls := [], [ERR, (0, {"subtype": "success"})])
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "low-vol-factor", "--home", str(tmp_path), "--provider", "fake", "--attempts", "3"])
    assert rc == 1 and len(calls) == 3, "两轮都不过门禁：第三轮用完才判失败"
    assert calls[1]["resume"] is not None and "异常中断" in calls[1]["idea"] and "研究门禁未通过" in calls[1]["idea"]
    out = capsys.readouterr()
    assert "[续跑 2/3]" in out.out and "[续跑 3/3]" in out.out and "门禁结论：不通过" in out.out
    assert main(["task", "run", "low-vol-factor", "--home", str(tmp_path), "--provider", "fake",
                 "--attempts", "1"]) == 1


def test_engine_error_on_a_read_only_task_just_wraps_up(tmp_path, capsys, monkeypatch):
    agent, fake = _fake_engine(calls := [], [ERR, (0, {"subtype": "success"})])
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "account-snapshot", "--home", str(tmp_path), "--provider", "fake"])
    assert rc == 0 and len(calls) == 2
    assert calls[1]["resume"] and calls[1]["ws"] == calls[0]["ws"], "续跑同一个会话、同一个工作区"
    assert "异常中断" in calls[1]["idea"] and "从中断处继续" in calls[1]["idea"]
    # 只给一次机会：异常中断就按引擎退出码如实返回
    calls.clear()
    assert main(["task", "run", "account-snapshot", "--home", str(tmp_path / "b"), "--provider", "fake",
                 "--attempts", "1"]) == 1


# ------------------------------------------------------------------ 实验预算与新手路径（G4 / G8）
def test_budget_is_parsed_and_shown_in_summary(tmp_path):
    from quantman.tasks import parse_task
    t = parse_task(
        "---\nid: demo-budget\ntitle: 预算演示\ngate: required\nwrites: workspace\n"
        "budget:\n  max_turns: 120\n  max_backtests: 20\n---\n正文\n")
    assert (t.max_turns, t.max_backtests) == (120, 20)
    assert "预算：120 轮 / 20 次回测" in t.summary()


def test_budget_rejects_negative_and_missing_is_unlimited(tmp_path):
    import pytest

    from quantman.tasks import TaskError, parse_task
    with pytest.raises(TaskError, match="不能为负"):
        parse_task("---\nid: x\ntitle: t\ngate: none\nwrites: read-only\n"
                   "budget:\n  max_turns: -1\n---\n正文\n")
    t = parse_task("---\nid: y\ntitle: t\ngate: none\nwrites: read-only\n---\n正文\n")
    assert (t.max_turns, t.max_backtests) == (0, 0), "缺省 0 = 不限，保持向后兼容"
    assert "预算" not in t.summary()


def test_beginner_flag_and_list_filter(tmp_path):
    from quantman.tasks import parse_task
    b = parse_task("---\nid: b\ntitle: t\ngate: none\nwrites: read-only\nbeginner: true\n---\n正文\n")
    assert b.beginner is True
    n = parse_task("---\nid: n\ntitle: t\ngate: none\nwrites: read-only\n---\n正文\n")
    assert n.beginner is False


def test_task_list_track_beginner_only_shows_marked(tmp_path, capsys, monkeypatch):
    from quantman import cli
    d = tmp_path / "tasks"
    d.mkdir()
    (d / "a.md").write_text("---\nid: a\ntitle: 甲\ngate: none\nwrites: read-only\nbeginner: true\n---\n正文\n", encoding="utf-8")
    (d / "b.md").write_text("---\nid: b\ntitle: 乙\ngate: none\nwrites: read-only\n---\n正文\n", encoding="utf-8")
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    assert cli.main(["task", "list", "--track", "beginner", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "甲" in out and "乙" not in out
    assert cli.main(["task", "list", "--track", "nope", "--home", str(tmp_path)]) == 2, "未知路径要报错而不是静默列全部"


def test_needs_finhack_and_no_finhack_filter(tmp_path, capsys, monkeypatch):
    from quantman import cli
    from quantman.tasks import parse_task
    t = parse_task("---\nid: a\ntitle: 甲\ngate: required\nwrites: workspace\nneeds: [finhack]\n---\n正文\n")
    assert t.needs_finhack is True
    t2 = parse_task("---\nid: b\ntitle: 乙\ngate: required\nwrites: workspace\nneeds: [market]\n---\n正文\n")
    assert t2.needs_finhack is False

    d = tmp_path / "tasks"
    d.mkdir()
    (d / "a.md").write_text("---\nid: a\ntitle: 甲\ngate: required\nwrites: workspace\nneeds: [finhack]\n---\n正文\n", encoding="utf-8")
    (d / "b.md").write_text("---\nid: b\ntitle: 乙\ngate: required\nwrites: workspace\nneeds: [market]\n---\n正文\n", encoding="utf-8")
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    cli.main(["task", "list", "--no-finhack", "--home", str(tmp_path)])
    out = capsys.readouterr().out
    assert "乙" in out and "甲" not in out, "没装 finhack 的机器要能一眼看出哪些任务跑得动"


def test_task_list_data_open_and_summary(tmp_path, capsys, monkeypatch):
    """净室实测：「没装 finhack 时 27 个任务照常能跑」对只有开源数据的机器是过度承诺——其中 6 个还要面板 / 期权库 / 账户网关。
    按数据依赖分级：--data open 只列有开源行情就能跑的；不带筛选时末尾给全景（几个能跑、其余卡在什么上）。"""
    from quantman import cli

    d = tmp_path / "tasks"
    d.mkdir()

    def w(i: str, title: str, needs: str) -> None:
        (d / f"{i}.md").write_text(f"---\nid: {i}\ntitle: {title}\ngate: required\nwrites: workspace\nneeds: [{needs}]\n---\n正文\n",
                                   encoding="utf-8")

    w("open-a", "甲", "market, analysis-python")
    w("open-b", "乙", "market")
    w("panel-c", "丙", "panel, analysis-python")
    w("opt-d", "丁", "market, analysis-python, options-data")
    w("fin-e", "戊", "finhack, market")
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    assert cli.main(["task", "list", "--data", "open", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "甲" in out and "乙" in out and "丙" not in out and "丁" not in out and "戊" not in out
    assert "开源行情就能跑" not in out, "带筛选时只列清单，不再附全景"
    assert cli.main(["task", "list", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "其中 2 个只要有开源行情就能跑" in out
    assert "A 股面板" in out and "期权行情库" in out and "finhack 环境" in out, "其余的卡在什么上要逐项点名"
    assert cli.main(["task", "list", "--data", "bogus", "--home", str(tmp_path)]) == 2, "不认识的取值报错，不静默列全部"
    cli.main(["task", "list", "--no-finhack", "--home", str(tmp_path)])
    out = capsys.readouterr().out
    assert "戊" not in out and "丙" in out and "开源行情就能跑" not in out, "--no-finhack 只管 finhack，不替用户判断数据"


def test_builtin_library_reports_how_many_run_on_open_data():
    """内置任务库的真实数字：33 个里 13 个有开源行情就能跑（写死数字——任务书改了依赖，这里要跟着看一眼）。"""
    from quantman import tasks as tk
    from quantman.paths import packs_dir

    ts = tk.load_tasks(root=packs_dir())  # 内置库：从 packs 读，不看本机数据根里可能过期的副本
    assert len(ts) == 33 and sum(t.open_data_ready for t in ts) == 13
    assert {t.id for t in ts if t.id in ("factor-ic-decay", "portfolio-cvar-vs-variance", "ma-signal-warmup")
            and t.open_data_ready} == {"factor-ic-decay", "portfolio-cvar-vs-variance", "ma-signal-warmup"}, \
        "三个新任务只要开源行情就能跑"
    assert all(t.needs_finhack or t.open_data_ready or set(t.needs) - tk.OPEN_DATA_NEEDS for t in ts)


# ------------------------------------------------------------------ needs 词表、生效的上限落盘
def test_needs_outside_the_vocabulary_is_rejected_like_a_bad_gate(tmp_path, monkeypatch, capsys):
    """needs 写了词表外的值点名拒绝加载（与 gate / writes 写错同一口径）——此前任务照常加载，只是悄悄掉出
    `--data open` 清单，没有任何提示（2026-12-22 文档验证 D10-06）。词表内的全量都认。"""
    d = tmp_path / "tasks"
    d.mkdir()
    (d / "typo.md").write_text(
        "---\nid: typo\ntitle: 笔误\ngate: none\nwrites: read-only\nneeds: [market, analysis-pyton]\n---\n正文\n", encoding="utf-8")
    ts, problems = tk.scan_tasks(tmp_path)
    assert ts == [] and len(problems) == 1
    assert "typo.md" in problems[0] and "needs 里有词表外的值：analysis-pyton" in problems[0], problems
    assert "analysis-python" in problems[0], "词表一并给出，笔误一眼看得出"
    all_needs = ", ".join(sorted(tk.NEEDS))
    assert tk.parse_task(f"---\nid: all\ntitle: 全\ngate: none\nwrites: read-only\nneeds: [{all_needs}]\n---\n正文\n").needs == sorted(tk.NEEDS)
    assert tk.NEEDS == tk.OPEN_DATA_NEEDS | tk.NEED_DESC.keys(), "词表 = 开源可跑的两项 ∪ NEED_DESC 的键，没有第三处清单"
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    assert main(["task", "list", "--home", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "typo.md" in err and "needs 里有词表外的值：analysis-pyton" in err, "命令行如实点名——库里只有这一份、"
    " 它被拒后列表是空的，也不能只说「任务库为空」让人去重装内置任务"
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "tasks").mkdir()                      # 有 tasks/ 目录才算数据根自己的任务库；没有这个目录会退回内置任务库
    capsys.readouterr()
    assert main(["task", "list", "--home", str(empty)]) == 1, "库真的是空的：照旧退出码 1（不再提前收口，这条语义靠最后一句保住）"
    assert "任务库为空" in capsys.readouterr().err


_STUB_ENGINE = (
    "import json,sys\n"
    "print(json.dumps({'type':'system','subtype':'init','session_id':'sid-stub'}))\n"
    "print(json.dumps({'type':'result','subtype':'success','result':'ok','session_id':'sid-stub'}))\n"
)


def _stub_engine(monkeypatch) -> None:
    from quantman import agent

    monkeypatch.setattr(agent, "resolve_engine_bin", lambda: [sys.executable, "-c", _STUB_ENGINE])
    monkeypatch.setattr(agent, "analysis_python", lambda: None)


def _limit_root(root: Path, budget: str = "") -> Path:
    (root / "tasks").mkdir(parents=True)
    (root / "tasks" / "tt.md").write_text(
        f"---\nid: tt\ntitle: 上限\ngate: none\nwrites: read-only{budget}\n---\n正文\n", encoding="utf-8")
    return root


def _session(root: Path) -> dict:
    return json.loads(next((root / "research").glob("*/work/session.json")).read_text(encoding="utf-8"))


def test_task_run_records_the_effective_limits_in_session_json(tmp_path, monkeypatch):
    """这一轮生效的上限写进 work/session.json，事后能核对：max_turns（命令行 > 任务书）、max_backtests（任务书的提示值）、
    task_timeout_s 三层都记并注明来自哪层——此前环境变量层记的是 null，max_backtests 运行记录里不出现
    （2026-12-22 文档验证 D10-05 / D10-07）。"""
    from quantman import cli

    _stub_engine(monkeypatch)
    monkeypatch.delenv("HELMOPC_TASK_TIMEOUT_S", raising=False)
    monkeypatch.delenv("LOADN_TASK_TIMEOUT_S", raising=False)
    budget = "\nbudget: {max_turns: 60, max_backtests: 6, task_timeout_s: 900}"
    assert main(["task", "run", "tt", "--home", str(_limit_root(tmp_path / "a", budget)), "--provider", "fake"]) == 0
    s = _session(tmp_path / "a")
    assert (s["max_turns"], s["max_backtests"], s["task_timeout_s"], s["task_timeout_source"]) == (60, 6, 900, "task")
    root = tmp_path / "b"                                   # 命令行给了就以命令行为准
    assert main(["task", "run", "tt", "--home", str(_limit_root(root, budget)), "--provider", "fake",
                 "--max-turns", "7", "--task-timeout", "60"]) == 0
    s = _session(root)
    assert (s["max_turns"], s["max_backtests"], s["task_timeout_s"], s["task_timeout_source"]) == (7, 6, 60.0, "flag")
    root = tmp_path / "c"                                   # 环境变量层：引擎自己读，此前这里记的是 null
    monkeypatch.setenv("HELMOPC_TASK_TIMEOUT_S", "123")
    assert main(["task", "run", "tt", "--home", str(_limit_root(root)), "--provider", "fake"]) == 0
    s = _session(root)
    assert (s["max_turns"], s["max_backtests"], s["task_timeout_s"], s["task_timeout_source"]) == (
        cli._engine_constant("MAX_TURNS_DEFAULT", None), None, 123.0, "env")
    root = tmp_path / "d"                                   # 环境变量写坏 / 都没给：引擎告警后回缺省，照实记缺省
    monkeypatch.setenv("HELMOPC_TASK_TIMEOUT_S", "abc")
    assert main(["task", "run", "tt", "--home", str(_limit_root(root)), "--provider", "fake"]) == 0
    s = _session(root)
    assert s["task_timeout_s"] == cli._engine_constant("TASK_TIMEOUT_S", 3600.0) and s["task_timeout_source"] == "default"
    monkeypatch.delenv("HELMOPC_TASK_TIMEOUT_S", raising=False)
    root = tmp_path / "e"                                   # config.yaml 引擎段也算环境变量这一层
    _limit_root(root, budget)
    (root / "config.yaml").write_text("engines:\n  helmopc:\n    task_timeout_s: 2400\n", encoding="utf-8")
    assert main(["task", "run", "tt", "--home", str(root), "--provider", "fake", "--task-timeout", "300"]) == 0
    assert _session(root)["task_timeout_source"] == "flag", "显式给了就不看环境"


def test_task_run_without_a_session_file_does_not_break_on_the_limits_note(tmp_path, monkeypatch):
    """research 被替身、没落 session.json 时（不少用例就是这样）：补记这一步静默跳过，不影响退出码。"""
    agent, fake = _fake_engine(calls := [], [(0, {"subtype": "success"})])
    monkeypatch.setattr(agent, "research", fake)
    assert main(["task", "run", "tt", "--home", str(_limit_root(tmp_path))]) == 0 and len(calls) == 1
