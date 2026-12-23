"""MCP stdio 服务的对赌用例：握手、工具清单（不得含取消 / 删除 / 审批类）、只读工具、下发的守卫、协议层的错误码。零 token。"""
from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

from quantman import mcp_server as M


def _rpc(i: int, method: str, params: dict | None = None) -> dict:
    return {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}


def _ws(root: Path, slug: str, report: str = "# 研报\n\n## 结论先行\n\n1. **年化 12.3%。**\n") -> Path:
    ws = root / "research" / slug
    (ws / "work").mkdir(parents=True)
    (ws / "artifacts").mkdir()
    (ws / "artifacts" / "report.md").write_text(report, encoding="utf-8")
    (ws / "work" / "session.history.jsonl").write_text(json.dumps(
        {"idea": "问题", "started_at": "2026-01-01T00:00:00+0800", "finished_at": "2026-01-01T00:01:00+0800",
         "result": {"num_turns": 2, "usage": {"input_tokens": 10, "output_tokens": 5}}}) + "\n", encoding="utf-8")
    return ws


def test_handshake_and_tool_catalog(tmp_path):
    init = M.handle_message(_rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}), root=tmp_path)
    assert init["result"]["protocolVersion"] == "2025-06-18" and init["result"]["serverInfo"]["name"] == "quantman"
    assert init["result"]["capabilities"] == {"tools": {}}
    assert M.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None, "notification 不回"
    assert M.handle_message(_rpc(2, "ping"), root=tmp_path)["result"] == {}
    tools = M.handle_message(_rpc(3, "tools/list"), root=tmp_path)["result"]["tools"]
    names = [t["name"] for t in tools]
    assert names == [t["name"] for t in M.TOOLS] and len(names) == 6
    for t in tools:
        low = (t["name"] + t["description"]).lower()
        for banned in ("cancel", "delete", "approv", "finhack", "shell", "bash", "remove"):
            assert banned not in low, f"MCP 工具面不得出现 {banned}：{t['name']}"
        assert t["inputSchema"]["type"] == "object"
    # 读 / 写在协议层靠 annotations 表达（文档里的分类与它一致）；引擎用现名，不写旧名
    assert [t["annotations"]["readOnlyHint"] for t in tools] == [True] * 5 + [False]
    assert "loadn" not in tools[0]["description"] and "HelmOPC" in tools[0]["description"]


def test_readonly_tools_and_run_task_guard(tmp_path, monkeypatch):
    _ws(tmp_path, "20260101-000000-mcpq")
    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / "demo-x.md").write_text("---\nid: demo-x\ntitle: 演示\ngate: none\nwrites: read-only\n---\n正文\n", encoding="utf-8")
    for name in ("quantman_health", "quantman_list_tasks", "quantman_list_runs"):
        text, err = M.call_tool(name, {}, root=tmp_path)
        assert not err and json.loads(text) is not None
    assert [t["id"] for t in json.loads(M.call_tool("quantman_list_tasks", {}, root=tmp_path)[0])] == ["demo-x"]
    d = json.loads(M.call_tool("quantman_get_run", {"slug": "20260101-000000-mcpq"}, root=tmp_path)[0])
    assert "年化 12.3%" in d["headline"] and "steps" not in d and "report" not in d
    report, err = M.call_tool("quantman_get_run_report", {"slug": "20260101-000000-mcpq", "max_chars": 200}, root=tmp_path)
    assert not err and "年化 12.3%" in report and len(report) < 400
    text, err = M.call_tool("quantman_get_run_report", {"slug": "../../etc"}, root=tmp_path)
    assert err and "路径分隔符" in text and "'../../etc'" in text, "带路径的 slug 一律拒绝，并说出是被哪条规则拒的"
    text, err = M.call_tool("quantman_get_run", {"slug": "nope-000000-x"}, root=tmp_path)
    assert err
    seen = {}

    def fake_launch(task_id, **kw):
        seen.update(task_id=task_id, **kw)
        return SimpleNamespace(token="tok", log="/x.log", started_at="now")

    from quantman import launcher

    monkeypatch.setattr(launcher, "launch", fake_launch)
    text, err = M.call_tool("quantman_run_task", {"task_id": "demo-xx"}, root=tmp_path)
    assert err and "demo-x" in text and "最接近" in text, "不在库里：只点名名字最接近的几个（与网页下发同一句话）"
    text, err = M.call_tool("quantman_run_task", {"task_id": "zzzzzzzz"}, root=tmp_path)
    assert err and "'zzzzzzzz'" in text and "可用：" not in text, "没有相近的就只说没有，不把整库灌进一条报错"
    assert M.call_tool("quantman_run_task", {"task_id": "demo-x", "max_turns": 0}, root=tmp_path)[1] is True
    assert M.call_tool("quantman_run_task", {"task_id": "demo-x", "max_turns": True}, root=tmp_path)[1] is True
    text, err = M.call_tool("quantman_run_task", {"task_id": "demo-x", "yolo": True, "note": "x" * 5000, "max_turns": 30}, root=tmp_path)
    assert not err and json.loads(text)["token"] == "tok"
    assert seen["allowed_ids"] == ["demo-x"] and seen["yolo"] is True and len(seen["note"]) == 4000 and seen["max_turns"] == 30
    assert M.call_tool("quantman_cancel", {}, root=tmp_path)[1] is True, "没登记的工具一律拒绝"


def test_protocol_errors_and_serve_loop(tmp_path):
    assert M.handle_message({"jsonrpc": "2.0", "id": 1, "params": {}})["error"]["code"] == -32600, "缺 method = 无效请求"
    assert M.handle_message(_rpc(1, "nope/method"))["error"]["code"] == -32601
    assert M.handle_message(_rpc(1, "tools/call", {}))["error"]["code"] == -32602
    assert M.handle_message("not a dict")["error"]["code"] == -32600
    big = "x" * (M.MAX_LINE + 10)
    lines = ["not json", json.dumps(_rpc(1, "ping")), big, json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
             json.dumps(_rpc(2, "tools/list"))]
    out = io.StringIO()
    assert M.serve(io.StringIO("\n".join(lines) + "\n"), out, root=tmp_path) == 0
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [None, 1, None, 2], "坏行回 id=null、notification 不回"
    assert [r["error"]["code"] for r in replies if "error" in r] == [-32700, -32600]
    # main() 读真实 stdin 的端到端握手在 tests/e2e/test_mcp_handshake.py（用官方客户端 SDK）


def _task(root: Path) -> None:
    (root / "tasks").mkdir(exist_ok=True)
    (root / "tasks" / "demo-x.md").write_text("---\nid: demo-x\ntitle: 演示\ngate: none\nwrites: workspace\n---\n正文\n", encoding="utf-8")


def test_run_task_takes_yolo_only_as_a_boolean_and_bounds_max_turns(tmp_path, monkeypatch):
    """`yolo: "false"` 此前被 bool() 成 true：无人值守下发并把文件写进去（2026-12-22 净室实测）。只认布尔值；max_turns 上限 500 服务端也校验。"""
    from quantman import launcher

    _task(tmp_path)
    seen: list = []

    def fake_launch(task_id, **kw):
        seen.append(kw)
        return SimpleNamespace(token="tok", log="/x.log", started_at="now")

    monkeypatch.setattr(launcher, "launch", fake_launch)
    for bad in ("false", "true", "yes", 0, 1, None, [], {}):
        text, err = M.call_tool("quantman_run_task", {"task_id": "demo-x", "yolo": bad}, root=tmp_path)
        assert err and "yolo" in text and "true" in text and "false" in text, bad
    assert seen == [], "被拒的下发不得起进程"
    text, err = M.call_tool("quantman_run_task", {"task_id": "demo-x", "yolo": False}, root=tmp_path)
    assert not err and json.loads(text)["yolo"] is False and seen[-1]["yolo"] is False
    text, err = M.call_tool("quantman_run_task", {"task_id": "demo-x", "yolo": True}, root=tmp_path)
    assert not err and json.loads(text)["yolo"] is True and seen[-1]["yolo"] is True
    for bad in (501, 1000, 0, -1, True, 1.5, "5"):
        text, err = M.call_tool("quantman_run_task", {"task_id": "demo-x", "max_turns": bad}, root=tmp_path)
        assert err and "max_turns" in text and "500" in text, bad
        assert len(seen) == 2, f"max_turns={bad!r} 不得下发"
    assert M.call_tool("quantman_run_task", {"task_id": "demo-x", "max_turns": 500}, root=tmp_path)[1] is False
    assert seen[-1]["max_turns"] == 500


def test_errors_are_plain_words_without_exception_class_names(tmp_path, monkeypatch):
    from quantman import launcher
    from quantman import runs as R

    _task(tmp_path)

    def busy(*a, **k):
        raise launcher.LaunchError("任务 'demo-x' 已有一份下发在跑（pid 3025），等它结束或先取消")

    monkeypatch.setattr(launcher, "launch", busy)
    text, err = M.call_tool("quantman_run_task", {"task_id": "demo-x", "yolo": True}, root=tmp_path)
    assert err and "LaunchError" not in text and "已有一份下发在跑" in text
    _ws(tmp_path, "20260101-000000-mcpq")
    monkeypatch.setattr(R, "runs", lambda limit, root: {"runs": []})
    for bad in ("abc", 2.7, True, [1]):
        text, err = M.call_tool("quantman_list_runs", {"limit": bad}, root=tmp_path)
        assert err and "limit 要是 1–100 的整数" == text, bad
    text, err = M.call_tool("quantman_get_run_report", {"slug": "20260101-000000-mcpq", "max_chars": "x"}, root=tmp_path)
    assert err and "max_chars 要是 200–20000 的整数" == text
    # 越界的整数按边界取、不报错（缺省 limit=20、max_chars=6000）
    lim = {}
    monkeypatch.setattr(R, "runs", lambda limit, root: lim.update(limit=limit) or {"runs": []})
    for given, want in ((0, 1), (-5, 1), (101, 100), (1000, 100), (None, 20)):
        assert M.call_tool("quantman_list_runs", {"limit": given}, root=tmp_path)[1] is False and lim["limit"] == want


def test_list_runs_blanks_finished_at_while_running(tmp_path, monkeypatch):
    from quantman import runs as R

    row = {"slug": "s", "running": True, "finished_at": "2026-01-01T00:01:00+0800", "result": "success"}
    monkeypatch.setattr(R, "runs", lambda limit, root: {"runs": [dict(row), dict(row, running=False)]})
    text, err = M.call_tool("quantman_list_runs", {}, root=tmp_path)
    rows = json.loads(text)
    assert [x["finished_at"] for x in rows] == [None, "2026-01-01T00:01:00+0800"], "在跑时结束时间置空：别让客户端误判已结束"


def test_bad_slugs_and_task_ids_say_why_they_were_rejected(tmp_path):
    _ws(tmp_path, "20260101-000000-mcpq")
    _task(tmp_path)
    for bad, why in (("../x", "'/'"), ("a/b", "'/'"), ("a\\b", "'\\\\'"), (".", "."), ("..", "."), ("x" * 201, "200 个字符"),
                     ("   ", "空"), (12, "字符串"), (None, "没给")):
        text, err = M.call_tool("quantman_get_run", {"slug": bad}, root=tmp_path)
        assert err and why in text, (bad, text)
    text, err = M.call_tool("quantman_run_task", {"task_id": "../x"}, root=tmp_path)
    assert err and "任务 id" in text and "'../x'" in text
    # 首尾空白先去掉：带空格的真 slug 找得到
    text, err = M.call_tool("quantman_get_run", {"slug": "  20260101-000000-mcpq  "}, root=tmp_path)
    assert not err and json.loads(text)["slug"] == "20260101-000000-mcpq"
    text, err = M.call_tool("quantman_get_run", {"slug": "nope-000000-x"}, root=tmp_path)
    assert err and "没有这次研究：'nope-000000-x'" == text


def test_report_truncation_counts_the_omission_note_inside_the_limit(tmp_path):
    body = "# 研报\n\n" + ("研报正文。" * 10 + "\n\n") * 800
    _ws(tmp_path, "20260101-000000-mcpq", report=body)
    for lim in (200, 6000, 20000):
        text, err = M.call_tool("quantman_get_run_report", {"slug": "20260101-000000-mcpq", "max_chars": lim}, root=tmp_path)
        assert not err and len(text) <= lim and "省略" in text, lim
        assert text.startswith("# 研报") and text.rstrip().endswith("研报正文。"), "首尾与原文逐字一致"
    short, err = M.call_tool("quantman_get_run_report", {"slug": "20260101-000000-mcpq", "max_chars": 20000}, root=tmp_path)
    assert len(short) <= 20000
