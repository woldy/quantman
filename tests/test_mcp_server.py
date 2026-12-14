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
    assert err and "没有这次研究" in text, "带路径的 slug 一律拒绝"
    text, err = M.call_tool("quantman_get_run", {"slug": "nope-000000-x"}, root=tmp_path)
    assert err
    seen = {}

    def fake_launch(task_id, **kw):
        seen.update(task_id=task_id, **kw)
        return SimpleNamespace(token="tok", log="/x.log", started_at="now")

    from quantman import launcher

    monkeypatch.setattr(launcher, "launch", fake_launch)
    text, err = M.call_tool("quantman_run_task", {"task_id": "ghost"}, root=tmp_path)
    assert err and "demo-x" in text, "不在库里：列出可用的"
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
