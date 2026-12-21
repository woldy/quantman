"""dashboard 展示对象：研究运行的头条结论、过程时间线、领域归类、能力页。

这些是把工作区里的文件拼成「一眼能看懂」的对象——头条抓错、过程漏步、领域归错都会直接误导用户，所以逐条对赌。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from quantman import capabilities as cap
from quantman import runs as rw

REPORT = """# 某策略研报

> 口径说明。

## 一、结论先行

1. **没有发现统计显著的 carry 溢价。** 扣掉成本后年化 `2.18%`，NW t=0.12。
2. **阈值换一下就亏**：1.5 / 2.5 的夏普 0.031 / -0.125。

## 二、数据
正文。
"""


def _ws(tmp_path: Path, report: str = REPORT) -> Path:
    ws = tmp_path / "20260101-000000-futures-term-structure"
    (ws / "artifacts").mkdir(parents=True)
    (ws / "work").mkdir()
    (ws / "artifacts" / "futures-term-structure.md").write_text(report, encoding="utf-8")
    (ws / "artifacts" / "notes.md").write_text("# 附注\n\n很短", encoding="utf-8")
    return ws


def test_headline_takes_the_conclusion_section_and_strips_markdown(tmp_path):
    h = rw.headline(_ws(tmp_path))
    assert h["report"] == "artifacts/futures-term-structure.md" and h["invalidated"] is False
    assert h["points"][0].startswith("没有发现统计显著的 carry 溢价。") and "**" not in h["points"][0] and "`" not in h["points"][0]
    assert len(h["points"]) == 2 and h["text"] == h["points"][0]
    assert all(len(p) <= rw._POINT_MAX for p in h["points"])


def test_headline_flags_invalidated_reports_and_falls_back_without_conclusion(tmp_path):
    ws = _ws(tmp_path, "> **【作废·2026-12-13】数据口径有错。**\n\n# 研报\n\n## 一、结论先行\n\n1. 悬崖 −2.25pp。\n")
    h = rw.headline(ws)
    assert h["invalidated"] is True and len(h["points"]) == 1 and h["points"][0].startswith("悬崖")
    ws2 = _ws(tmp_path / "b", "# 研报\n\n这段是开头的说明文字，足够长 enough to be shown as fallback.\n\n更多。").parent / "20260101-000000-futures-term-structure"
    h2 = rw.headline(ws2)
    assert h2["points"] and "开头的说明文字" in h2["points"][0]
    assert rw.headline(tmp_path / "nowhere") == {"text": "", "points": [], "report": None, "invalidated": False}


def test_steps_keep_tool_calls_and_text_skip_token_stream_and_cap(tmp_path):
    ws = _ws(tmp_path)
    lines = [
        json.dumps({"type": "system", "subtype": "init", "tools": ["Bash"]}),
        json.dumps({"type": "assistant", "message": {"id": "msg_20260101091615deadbeef", "role": "assistant", "content": [
            {"type": "text", "text": "先看数据。"},
            {"type": "tool_use", "id": "call_1", "name": "QuantMarketData",
             "input": {"action": "kline", "params": {"market": "cn_future", "underlying": "RB"}}},
            {"type": "tool_use", "id": "call_2", "name": "Write", "input": {"file_path": "/x/work/a.py"}},
            {"type": "tool_use", "id": "call_3", "name": "Bash", "input": {"command": "echo hi"}},
        ]}}),
        json.dumps({"type": "stream_event", "event": {"type": "content_block_delta"}}),
        json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "call_2", "is_error": True, "content": "[QuantMan] 越出研究工作区"},
        ]}}),
        "not json at all",
    ]
    (ws / "work" / "stream.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    st = rw.steps(ws)
    assert [(s["kind"], s["name"]) for s in st] == [
        ("text", "研究员"), ("tool", "QuantMarketData"), ("tool", "Write"), ("tool", "Bash"), ("error", "工具报错")]
    assert st[1]["summary"] == "kline cn_future RB" and st[1]["ts"] == "09:16:15"
    assert st[2]["summary"] == "/x/work/a.py" and st[3]["summary"] == "echo hi"
    assert "越出研究工作区" in st[4]["summary"]
    ls = rw.last_step(ws)
    assert ls["name"] == "Bash" and ls["summary"] == "echo hi" and ls["ts"] == "09:16:15", "在跑的研究：最新一步取事件流末尾的最后一次工具调用"
    # 超过上限：保留开头与结尾，中间用省略标记
    many = [json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": f"第 {i} 步"}]}}) for i in range(40)]
    (ws / "work" / "stream.jsonl").write_text("\n".join(many) + "\n", encoding="utf-8")
    st = rw.steps(ws, cap=10)
    assert len(st) == 11 and st[5]["kind"] == "marker" and "省略 30 步" in st[5]["name"]
    assert st[0]["summary"] == "第 0 步" and st[-1]["summary"] == "第 39 步"
    assert rw.steps(tmp_path / "none") == []
    assert rw.last_step(tmp_path / "none") == {}


def test_last_step_skips_messages_whose_content_is_not_a_list(tmp_path):
    """事件流末尾的消息里 content 可能是空的、纯文本，或者整条消息没有 content：这些行要跳过，
    最新一步仍是往前最近的一次工具调用（不是列表的 content 一律当「没有工具调用」）。"""
    ws = _ws(tmp_path)
    lines = [
        json.dumps({"type": "assistant", "message": {"id": "msg_1", "content": [
            {"type": "tool_use", "id": "call_1", "name": "Bash", "input": {"command": "echo hi"}}]}}),
        json.dumps({"type": "assistant", "message": {"content": None}}),
        json.dumps({"type": "assistant", "message": {"content": "先看数据。"}}),
        json.dumps({"type": "assistant", "message": {}}),
        json.dumps({"type": "assistant", "message": None}),
        json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "call_1", "content": "hi"}]}}),
    ]
    (ws / "work" / "stream.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    ls = rw.last_step(ws)
    assert ls["name"] == "Bash" and ls["summary"] == "echo hi"
    # 只有不是列表的 content：没有可报的最新一步
    (ws / "work" / "stream.jsonl").write_text(lines[1] + "\n" + lines[2] + "\n", encoding="utf-8")
    assert rw.last_step(ws) == {}


def test_domain_comes_from_front_matter_then_falls_back_by_id():
    assert rw.domain_of(SimpleNamespace(id="x", domain="options")) == "options"
    assert rw.domain_of(SimpleNamespace(id="option-iv-surface", domain="")) == "options"
    assert rw.domain_of(SimpleNamespace(id="my-futures-thing", domain="")) == "futures"
    assert rw.domain_of(SimpleNamespace(id="low-vol-factor", domain="")) == "equity-factor"
    assert rw.domain_of(SimpleNamespace(id="whatever", domain="bogus")) == "equity-timing"
    tasks = {"futures-term-structure": SimpleNamespace(id="futures-term-structure", title="期限结构")}
    r = SimpleNamespace(name="futures-term-structure", slug="20260101-000000-futures-term-structur")
    assert rw._task_for(r, tasks) is tasks["futures-term-structure"], "slug 截断后仍按前缀对上任务书"
    r2 = SimpleNamespace(name="nope", slug="20260101-000000-nope")
    assert rw._task_for(r2, tasks) is None


def test_tool_catalog_matches_the_engine_tool_surface():
    """能力页的 17 个工具必须与引擎实际加载的扩展工具面一致：少一个是黑盒，多一个是骗人。"""
    import importlib.util

    from quantman.paths import packs_dir

    p = packs_dir() / "extensions" / "quant_tools.py"
    spec = importlib.util.spec_from_file_location("quant_tools_for_catalog", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    engine = {cls.name for cls in mod.TOOLS}
    c = cap.capabilities()
    assert {t["name"] for t in c["tools"]} == engine
    assert {c_ for _, c_, *_ in cap.TOOLS} == set(cap.TOOL_CATEGORIES) and {t["category"] for t in c["tools"]} == set(cap.TOOL_CATEGORIES)
    assert all(t["category_label"] == cap.TOOL_CATEGORIES[t["category"]] and t["desc"] and t["example"] for t in c["tools"])
    assert [t["name"] for t in c["tools"] if t["read_only"]] == ["FinhackAPI", "QuantBacktest", "QuantTrade"], "只读标记与引擎工具面一致"
    assert [g["gate"] for g in c["gates"]] == ["attestations", "rule_mode", "universe", "lookahead", "numbers"]
    assert len(c["workflow"]) == 4 and c["skills"] and c["agents"]
    assert {s["id"] for s in c["skills"]} >= {"derivatives-pricing", "multi-asset-research"}
    assert all(s["description"] for s in c["skills"]) and all("description" in a for a in c["agents"])
    assert c["data"]["status"] in ("loading", "ready", "unavailable", "error") and c["env"]["status"] in ("loading", "ready")


def test_capabilities_background_cache_reports_loading_then_ready(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(cap.time, "time", lambda: clock["t"])
    monkeypatch.setattr(cap, "_CACHE", {})
    monkeypatch.setattr(cap, "_RUNNING", set())
    calls: list[int] = []

    def fn():
        calls.append(1)
        return {"ok": True}

    ready, val = cap._background("t-key", 60, fn)
    assert ready is False and val is None, "首屏不阻塞：后台起线程，先回未就绪"
    for _ in range(100):
        if "t-key" in cap._CACHE:
            break
        import time

        time.sleep(0.05)
    clock["t"] += 1
    ready, val = cap._background("t-key", 60, fn)
    assert ready is True and val == {"ok": True} and calls == [1], "就绪后直接读缓存，不重算"
    clock["t"] += 500
    ready, stale = cap._background("t-key", 60, fn)
    assert ready is False and stale == {"ok": True}, "过期后后台重算，这次先回旧值"
    for _ in range(100):
        if len(calls) == 2:
            break
        import time

        time.sleep(0.05)
    clock["t"] += 1
    assert cap._background("t-key", 60, fn)[0] is True and calls == [1, 1]
    # 后台算炸了：缓存成错误值，不抛给请求
    def boom():
        raise RuntimeError("x")
    cap._CACHE.pop("t-key")
    cap._background("t-key", 60, boom)
    for _ in range(100):
        if "t-key" in cap._CACHE:
            break
        import time

        time.sleep(0.05)
    assert "error" in cap._CACHE["t-key"][1]


def test_unfinished_workspaces_are_filled_in_from_the_launch_stamp(tmp_path):
    """在跑的研究还没写会话记录：按下发记录的时间戳找它的工作区，补一条进行中的运行（否则「进行中」卡没有标题和进度）。"""
    (tmp_path / "research" / "20260101-093000-my-task").mkdir(parents=True)
    (tmp_path / "research" / "20260101-093000-my-task" / "work").mkdir()
    (tmp_path / "research" / "20260102-000000-done").mkdir(parents=True)
    known = {tmp_path / "research" / "20260102-000000-done"}
    running = SimpleNamespace(running=True, task_id="my-task", started_at="2026-01-01T09:30:00+0800")
    finished = SimpleNamespace(running=False, task_id="my-task", started_at="2026-01-01T09:30:00+0800")
    weird = SimpleNamespace(running=True, task_id="x", started_at="bad")
    out = rw._unfinished_workspaces([running, finished, weird], known, tmp_path)
    assert [r.slug for r in out] == ["20260101-093000-my-task"] and out[0].tag == "my-task"
    assert rw._unfinished_workspaces([running], {out[0].workspace}, tmp_path) == [], "已有运行记录的不重复补"


def test_runs_scans_the_research_dir_once_and_returns_the_same_payload(tmp_path, monkeypatch):
    """实测过的问题：合成 1,000 个工作区下一次列表请求 552 毫秒，「加载研究记录」被调 3 次（2 次不带 limit 的全量扫描），
    只为了算 total 与在跑研究的集合差。修法：一次请求只扫一遍，切片与计数都从同一份结果上取，返回内容逐字段不变。"""
    import os

    from quantman.launcher import launches as list_launches

    root = tmp_path / "root"
    for i in range(400):
        ws = root / "research" / f"2026{1 + i % 12:02d}{1 + i % 28:02d}-{i % 86400:06d}-task-{i:04d}"
        (ws / "work").mkdir(parents=True)
        (ws / "work" / "session.json").write_text(json.dumps({
            "idea": f"想法 {i}", "session_id": f"s{i}", "started_at": "2026-01-01T00:00:00+0800",
            "finished_at": "2026-01-01T00:01:00+0800", "exit_code": 0,
            "result": {"subtype": "success", "num_turns": 2, "duration_ms": 1200,
                       "usage": {"input_tokens": 10, "output_tokens": 5}}}), encoding="utf-8")
    (root / "research" / "20261231-235959-live-task" / "work").mkdir(parents=True)      # 在跑：还没写会话记录
    (root / "var" / "task-runs").mkdir(parents=True)
    (root / "var" / "task-runs" / "20261231-235959-live-task-abc.json").write_text(json.dumps({
        "token": "20261231-235959-live-task-abc", "task_id": "live-task", "pid": os.getpid(),
        "started_at": "2026-12-31T23:59:59+0800", "log": "", "args": []}), encoding="utf-8")
    real = rw.load_runs
    calls: list = []

    def counting(*a, **k):
        calls.append(k.get("limit"))
        return real(*a, **k)

    monkeypatch.setattr(rw, "load_runs", counting)
    out = rw.runs(limit=40, root=root)
    assert calls == [None], "一次请求只加载一遍（不带 limit），切片从它上面取"
    assert out["total"] == 401 and len(out["runs"]) == 40 and out["runs"][0]["running"] is True
    # 与修复前的算法（带 limit 的一遍 + 为算 total 再全量扫两遍）逐字段相同
    monkeypatch.setattr(rw, "load_runs", real)
    ls, tasks = list_launches(root), rw.task_index(root)
    old_rs = real(limit=40, root=root)
    old_rs = rw._unfinished_workspaces(ls, {r.workspace for r in old_rs}, root) + old_rs
    everything = real(root=root)
    old = {"total": len(everything) + len(rw._unfinished_workspaces(ls, {r.workspace for r in everything}, root)),
           "runs": [rw.enrich(r, tasks, ls) for r in old_rs[:40]]}
    dump = lambda d: json.dumps(d, ensure_ascii=False, sort_keys=True, default=str)  # noqa: E731
    assert dump(out) == dump(old)


@pytest.mark.parametrize("slug", ["..", "a b", "x/y", ""])
def test_run_detail_rejects_unsafe_slugs_before_touching_the_disk(slug):
    assert rw.run_detail(slug, root=Path("/nonexistent")) is None


# ---------------------------------------------------------------- 删除研究（回收站）
def _mk_run(root, slug: str, idea: str = "测试想法") -> None:
    import json as _json
    ws = root / "research" / slug
    (ws / "work").mkdir(parents=True)
    (ws / "artifacts").mkdir(parents=True)
    (ws / "work" / "session.json").write_text(_json.dumps({
        "idea": idea, "session_id": "s1", "started_at": "2026-12-14T00:00:00+0800",
        "finished_at": "2026-12-14T00:01:00+0800", "exit_code": 0}), encoding="utf-8")


def test_delete_run_moves_workspace_to_trash_instead_of_rmtree(tmp_path, monkeypatch):
    from quantman import api

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    _mk_run(tmp_path, "20261214-000000-demo")
    assert (tmp_path / "research" / "20261214-000000-demo").is_dir()
    out = api.delete_run("20261214-000000-demo")
    assert out["ok"] and "moved_to" in out
    assert not (tmp_path / "research" / "20261214-000000-demo").exists()
    trash = list((tmp_path / "research" / ".trash").iterdir())
    assert len(trash) == 1 and trash[0].name.startswith("20261214-000000-demo-")
    assert (trash[0] / "artifacts").is_dir(), "整个工作区搬走，不是删文件"


def test_delete_run_404_and_refuses_hidden_or_missing(tmp_path, monkeypatch):
    import pytest
    from fastapi import HTTPException

    from quantman import api

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    (tmp_path / "research").mkdir(parents=True)
    for bad in ("nope", "../nope", ".trash"):
        with pytest.raises(HTTPException) as e:
            api.delete_run(bad)
        assert e.value.status_code == 404


def test_trashed_runs_do_not_show_up_in_the_list(tmp_path, monkeypatch):
    from quantman import api
    from quantman.runs import runs

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    _mk_run(tmp_path, "20261214-000000-a")
    _mk_run(tmp_path, "20261214-000000-b")
    assert len(runs(root=tmp_path)["runs"]) == 2
    api.delete_run("20261214-000000-a")
    slugs = [r["slug"] for r in runs(root=tmp_path)["runs"]]
    assert slugs == ["20261214-000000-b"], slugs


# ---------------------------------------------------------------- 实验对比
def _mk_run_rich(root, slug: str, idea: str, gate: bool = False, csv: str | None = None) -> None:
    import json as _json
    ws = root / "research" / slug
    (ws / "work").mkdir(parents=True, exist_ok=True)
    (ws / "artifacts").mkdir(parents=True, exist_ok=True)
    (ws / "work" / "session.json").write_text(_json.dumps({
        "idea": idea, "session_id": "s", "started_at": "2026-12-14T00:00:00+0800",
        "finished_at": "2026-12-14T00:01:00+0800", "exit_code": 0}), encoding="utf-8")
    (ws / "artifacts" / "report.md").write_text(
        "# 结论先行\n\n1. 年化 12.3%。\n\n2. 回撤 -8.1%。\n", encoding="utf-8")
    if gate:
        (ws / "attestations.json").write_text("{}", encoding="utf-8")
        (ws / "work" / "verdict.json").write_text(_json.dumps(
            {"gates": [{"gate": "declared", "passed": True, "detail": "声明齐全"}]}), encoding="utf-8")
    if csv:
        (ws / "work" / "nav.csv").write_text(csv, encoding="utf-8")


def test_compare_puts_runs_side_by_side_and_finds_common_csv(tmp_path, monkeypatch):
    from quantman.runs import compare

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    _mk_run_rich(tmp_path, "20261214-000000-a", "参数甲", gate=True, csv="t,nav\n1,1.0\n2,1.1\n")
    _mk_run_rich(tmp_path, "20261214-000000-b", "参数乙", gate=False, csv="t,nav\n1,1.0\n2,0.9\n")
    out = compare(["20261214-000000-a", "20261214-000000-b"], root=tmp_path)
    assert [r["slug"] for r in out["runs"]] == ["20261214-000000-a", "20261214-000000-b"]
    assert out["runs"][0]["points"] and out["runs"][0]["gates"], "结论与门禁都要带出来"
    assert out["runs"][1]["gates"] == []
    assert out["common_files"]["csv"] == ["work/nav.csv"], "两边都有的同名 CSV 才是可比的曲线"
    assert out["missing"] == []


def test_compare_rejects_fewer_than_two_and_reports_missing(tmp_path, monkeypatch):
    import pytest

    from quantman.runs import compare

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    with pytest.raises(ValueError, match="至少要 2 次"):
        compare(["only-one"], root=tmp_path)
    _mk_run_rich(tmp_path, "20261214-000000-a", "x")
    out = compare(["20261214-000000-a", "nope", "20261214-000000-a"], root=tmp_path)
    assert out["missing"] == ["nope"] and len(out["runs"]) == 1


# ------------------------------------------------------------------ 存为任务书（G5）
def _mk_run_with_report(root, slug: str, idea: str = "检验低波动因子") -> None:
    import json as _json
    ws = root / "research" / slug
    (ws / "work").mkdir(parents=True)
    (ws / "artifacts").mkdir(parents=True)
    (ws / "work" / "session.json").write_text(_json.dumps({
        "idea": idea, "session_id": "s1", "started_at": "2026-12-14T00:00:00+0800",
        "finished_at": "2026-12-14T00:01:00+0800", "exit_code": 0}), encoding="utf-8")
    (ws / "artifacts" / "report.md").write_text(
        "# 结论先行\n\n1. 年化 12.3%。\n\n2. 回撤 -8.1%。\n", encoding="utf-8")
    (ws / "attestations.json").write_text("{}", encoding="utf-8")


def test_save_run_as_task_writes_a_reusable_task_file(tmp_path, monkeypatch):
    from quantman import api
    from quantman import tasks as tk

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    _mk_run_with_report(tmp_path, "20261214-000000-lowvol")
    out = api.save_run_as_task("20261214-000000-lowvol", {})
    assert out["ok"] and out["id"] == "20261214-000000-lowvol"
    dest = tmp_path / "tasks" / "20261214-000000-lowvol.md"
    assert dest.is_file()
    t = tk.parse_task(dest.read_text(encoding="utf-8"))
    assert t.gate == "required" and t.max_turns == 120 and t.max_backtests == 20
    assert "年化 12.3%" in t.body, "把上次的结论带进去，下一个人知道做到什么程度算做完"
    assert out["gate"] == "required"


def test_save_run_as_task_survives_hostile_titles_and_keeps_the_library_readable(tmp_path, monkeypatch):
    """实证过的事故（R4 / R5）：标题「收益: 年化 20%」经手拼 YAML 写出的任务书读不回来，一份坏文件让整个任务库
    （任务列表、下发接口、研究列表）读不出来，直到有人手工删文件。四种恶意输入：要么 422，要么写出的文件回读正确；
    任务库始终可读。"""
    import pytest
    from fastapi import HTTPException

    from quantman import api
    from quantman import runs as rw
    from quantman import tasks as tk

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    monkeypatch.setattr("quantman.tasks.data_root", lambda: tmp_path)     # tasks 模块按名字持有 data_root：不带 root 的调用也落到这里
    _mk_run_with_report(tmp_path, "20261214-000000-a")
    hostile = ["收益: 年化 20%", "# 以井号开头", "第一行\nid: injected\n第三行", "很长的标题" * 3000]
    for i, title in enumerate(hostile):
        out = api.save_run_as_task("20261214-000000-a", {"id": f"hostile-{i}", "title": title})
        t = tk.parse_task((tmp_path / "tasks" / f"hostile-{i}.md").read_text(encoding="utf-8"))
        assert t.id == f"hostile-{i}" and t.title == out["title"] == tk.normalize_title(title)
        assert t.gate == "required" and t.writes == "workspace" and "\n" not in t.title and len(t.title) <= tk.TITLE_MAX
    ids = [f"hostile-{i}" for i in range(4)]
    assert [x.id for x in tk.load_tasks(tmp_path)] == ids and tk.task_problems(tmp_path) == []
    assert rw.runs(root=tmp_path)["total"] == 1, "研究列表照常（它也读任务库）"
    for body in ({"budget": {"max_turns": "many"}}, {"budget": {"max_backtests": -1}}, {"gate": "maybe"}):
        with pytest.raises(HTTPException) as e:
            api.save_run_as_task("20261214-000000-a", {"id": "rejected", **body})
        assert e.value.status_code == 422, body
    assert not (tmp_path / "tasks" / "rejected.md").exists(), "被拒的输入不落文件"
    # 第二层防护：任务库里混进一份坏文件（手工编辑写坏的），其余任务与各接口照常，坏的那份被点名
    (tmp_path / "tasks" / "zz-broken.md").write_text("---\nid: zz-broken\ntitle: 坏: 标题\n---\n正文\n", encoding="utf-8")
    assert [x.id for x in tk.load_tasks(tmp_path)] == ids
    problems = tk.task_problems(tmp_path)
    assert len(problems) == 1 and "zz-broken.md" in problems[0]
    listed = api.list_tasks()
    assert [t["id"] for t in listed["tasks"]] == ids and len(listed["problems"]) == 1
    assert api._task_ids() == ids, "下发接口的「库内任务」核对照常"
    assert rw.runs(root=tmp_path)["total"] == 1, "研究列表不受坏任务书影响"


def test_save_run_as_task_refuses_bad_id_and_existing_file(tmp_path, monkeypatch):
    import pytest
    from fastapi import HTTPException

    from quantman import api

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    _mk_run_with_report(tmp_path, "20261214-000000-a")
    with pytest.raises(HTTPException) as e:
        api.save_run_as_task("20261214-000000-a", {"id": "Bad_ID"})
    assert e.value.status_code == 422
    api.save_run_as_task("20261214-000000-a", {"id": "good-id"})
    with pytest.raises(HTTPException) as e2:
        api.save_run_as_task("20261214-000000-a", {"id": "good-id"})
    assert e2.value.status_code == 409, "已存在时不许静默覆盖"
    api.save_run_as_task("20261214-000000-a", {"id": "good-id", "overwrite": True})


# ---------------------------------------------------------------- 端点拒绝：一步没走的研究要说清为什么
def _mk_run_provider_error(root, slug: str, line: str | None, *, num_turns: int = 0) -> None:
    _mk_run(root, slug, idea="密钥填错的研究")
    ws = root / "research" / slug
    rec = json.loads((ws / "work" / "session.json").read_text(encoding="utf-8"))
    rec["result"] = {"subtype": "success", "num_turns": num_turns, "duration_ms": 1000}
    (ws / "work" / "session.json").write_text(json.dumps(rec), encoding="utf-8")
    if line is not None:
        # 引擎退出后 httpx 还会补一行请求日志：错误行不在最后一行
        (ws / "work" / "stderr.log").write_text(
            "2026-12-15 05:32:35 httpx INFO HTTP Request: POST https://api.deepseek.com/v1/chat/completions \"HTTP/1.1 401\"\n"
            + line + "\n2026-12-15 05:32:36 httpx INFO HTTP Request: POST https://api.deepseek.com/v1/chat/completions \"HTTP/1.1 401\"\n",
            encoding="utf-8")


DEEPSEEK_401 = ("provider error: HTTPStatusError: HTTP 401: Authentication Fails, Your api key: ****-key is invalid "
                "(request_id: 11942a0b-8653-47c0-a0b4-8e501a270b94)")


def test_endpoint_error_names_why_a_run_never_started(tmp_path, monkeypatch):
    """净室实测：密钥填错的人下发的任务，详情页只写着「这次研究没有产出研报」——原因（HTTP 401）埋在工作区的
    stderr.log 里。运行记录要把「端点拒绝」提出来并翻译成人话；一步没走（turns == 0）才算。"""
    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    _mk_run_provider_error(tmp_path, "20261215-000000-authfail", DEEPSEEK_401)
    _mk_run_provider_error(tmp_path, "20261215-000000-midway", DEEPSEEK_401, num_turns=5)   # 中途被拒、后来跑成功
    _mk_run_provider_error(tmp_path, "20261215-000000-nolog", None)                          # 没有日志
    by = {r["slug"]: r for r in rw.runs(root=tmp_path)["runs"]}
    assert by["20261215-000000-authfail"]["turns"] == 0
    err = by["20261215-000000-authfail"]["endpoint_error"]
    assert err["kind"] == "auth" and err["status"] == "HTTP 401"
    assert "密钥" in err["hint"] and "401" in err["detail"] and "****-key is invalid" in err["detail"]
    assert by["20261215-000000-midway"]["endpoint_error"] is None, "走过步的研究不判端点拒绝"
    assert by["20261215-000000-nolog"]["endpoint_error"] is None
    assert rw.run_detail("20261215-000000-authfail", root=tmp_path)["endpoint_error"]["kind"] == "auth"


@pytest.mark.parametrize("line,kind,status", [
    ("provider error: HTTPStatusError: HTTP 403 Permission denied", "forbidden", "HTTP 403"),
    ("provider error: HTTPStatusError: HTTP 402 Insufficient Balance", "quota", "HTTP 402"),
    ("provider error: Error code: 404 - {'error': {'message': 'Model Not Found'}}", "not_found", "HTTP 404"),
    ("provider error: HTTPStatusError: HTTP 429 [1308] 账户速率限制", "rate_limited", "HTTP 429"),
    ("provider error: APIConnectionError: Connection error.", "unreachable", ""),
    ("provider error: ReadTimeout: timed out", "unreachable", ""),
    ("provider error: HTTPStatusError: HTTP 500 internal server error", "server", "HTTP 500"),
    ("provider error: something odd happened", "other", ""),
])
def test_endpoint_error_classification(tmp_path, monkeypatch, line, kind, status):
    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    _mk_run_provider_error(tmp_path, "20261215-000000-x", line)
    err = rw.runs(root=tmp_path)["runs"][0]["endpoint_error"]
    assert err["kind"] == kind and err["status"] == status and err["hint"], line
