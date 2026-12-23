"""QuantMan 作为 MCP（Model Context Protocol）stdio 服务：让外部客户端与 IDE 直接用 QuantMan。

为什么要它：此前 QuantMan 只能经 dashboard 或命令行用——别人想在 Claude Code / Cursor / 自己的 agent 里
「列一下任务、看那次研究的结论、下发一个任务」，得自己包一层。这里是官方的那一层。

边界（参照 ARTEX 的 artex-mcp-server，只借思路）：
- 只读：健康、任务库、运行记录、单次研究、研报正文；操作：下发任务库里的一个任务（无人值守要显式 ``yolo``，只认布尔值）。
- **不暴露**：取消、删除、审批、finhack 透传、任意命令——这些留在 dashboard 里，由人做。
- 传输：stdio、按行分隔的 JSON-RPC 2.0；stdout 上只有协议消息，日志走 stderr；单行输入上限 1,048,576 个字符（按字符数判）；
  slug / 任务 id 严格校验（不得带路径分隔符，最长 200 字符，首尾空白先去掉），被拒时说出是哪条规则。
  凭据不涉及：它以当前用户身份读本机数据根。
- 不少客户端不按 inputSchema 校验入参：服务端自己核（``yolo`` 只认布尔值、``max_turns`` 1–500、``limit`` / ``max_chars`` 的类型），
  错误一律回人话，不带异常类名。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from . import __version__

PROTOCOL_DEFAULT = "2024-11-05"
MAX_LINE = 1 << 20
ID_MAX = 200
ERROR_PARSE, ERROR_INVALID, ERROR_METHOD, ERROR_PARAMS = -32700, -32600, -32601, -32602

# 读 / 写在协议层靠 annotations 表达（文档里的分类与它一致）：客户端据此决定要不要逐个确认
_READ: dict[str, Any] = {"readOnlyHint": True}
_WRITE: dict[str, Any] = {"readOnlyHint": False}

TOOLS: list[dict[str, Any]] = [
    {"name": "quantman_health", "description": "QuantMan 是否可用：数据根、版本、研究工作区数量、HelmOPC 引擎是否找得到。",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": dict(_READ)},
    {"name": "quantman_list_tasks", "description": "任务库里的研究任务（模板）：id / 标题 / 领域 / 门禁 / 依赖。",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": dict(_READ)},
    {"name": "quantman_list_runs", "description": "最近的研究运行：结论头条、门禁、状态、起止时间、花费。",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}}},
     "annotations": dict(_READ)},
    {"name": "quantman_get_run", "description": "一次研究的概况：结论、门禁逐关、任务书、花费、是否在等你回答。",
     "inputSchema": {"type": "object", "properties": {"slug": {"type": "string"}}, "required": ["slug"]},
     "annotations": dict(_READ)},
    {"name": "quantman_get_run_report", "description": "一次研究的主研报正文（Markdown，超长保留首尾，回文不超过 max_chars）。",
     "inputSchema": {"type": "object", "properties": {"slug": {"type": "string"}, "max_chars": {"type": "integer", "minimum": 200, "maximum": 20000}},
                     "required": ["slug"]}, "annotations": dict(_READ)},
    {"name": "quantman_run_task", "description": "下发任务库里的一个任务（后台独立进程）。只有布尔值 yolo=true 才能无人值守地写文件"
                                                 "（不带 yolo 照样下发，写文件会被引擎拦下）；返回令牌与日志路径。",
     "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}, "yolo": {"type": "boolean", "default": False},
                                                       "max_turns": {"type": "integer", "minimum": 1, "maximum": 500},
                                                       "note": {"type": "string"}}, "required": ["task_id"]},
     "annotations": dict(_WRITE)},
]


def _root(root: Path | None) -> Path:
    if root is not None:
        return Path(root)
    from .paths import data_root

    return data_root()


def _id_arg(args: dict, name: str, label: str) -> tuple[str, str]:
    """slug / 任务 id：去掉首尾空白后的值，与人话的拒绝原因（通过时原因为空串）。

    此前不合规的值被悄悄换成空串，错误文本只剩「没有这次研究：''」——看不出是被哪条规则拒的（2026-12-22 净室实测）。
    """
    v = args.get(name)
    if v is None:
        return "", f"{label} 没给"
    if not isinstance(v, str):
        return "", f"{label} 要是字符串（给了 {type(v).__name__}）"
    s = v.strip()
    if not s:
        return "", f"{label} 不能为空（去掉首尾空白后什么都没剩）"
    bad = next((c for c in ("/", "\\", "\x00") if c in s), None)
    if bad is not None:
        return "", f"{label} 不得含路径分隔符（{bad!r}）：{s!r}"
    if s in (".", ".."):
        return "", f"{label} 不能是 . 或 ..：{s!r}"
    if len(s) > ID_MAX:
        return "", f"{label} 太长（最多 {ID_MAX} 个字符，给了 {len(s)} 个）"
    return s, ""


def _int_arg(args: dict, name: str, lo: int, hi: int, default: int) -> tuple[int, str]:
    """整数入参：不给用缺省；越界的整数按边界取（不报错）；类型不对回人话。"""
    v = args.get(name)
    if v is None:
        return default, ""
    if isinstance(v, bool) or not isinstance(v, int):
        return 0, f"{name} 要是 {lo}–{hi} 的整数"
    return max(lo, min(v, hi)), ""


def _truncate(text: str, limit: int) -> str:
    """超长保留首尾；省略提示算在上限里（回文不超过 ``limit`` 个字符——此前提示的十几个字加在上限之外）。"""
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head - 20
    for _ in range(4):   # 提示里的字数取决于尾巴留多少：迭代几轮就稳定
        marker = f"\n\n…（省略 {len(text) - head - tail} 字）…\n\n"
        tail = max(1, limit - head - len(marker))
    return text[:head] + marker + text[-tail:]


def call_tool(name: str, arguments: dict, *, root: Path | None = None) -> tuple[str, bool]:
    """执行一个工具，返回 (文本, 是否错误)。错误用人话回给客户端，不用协议层错误代替。"""
    args = arguments if isinstance(arguments, dict) else {}
    r = _root(root)
    try:
        if name == "quantman_health":
            from .doctor import resolve_engine_bin
            from .paths import packs_dir

            research = r / "research"
            n = len([p for p in research.iterdir() if p.is_dir() and not p.name.startswith(".")]) if research.is_dir() else 0
            return json.dumps({"ok": True, "version": __version__, "data_root": str(r), "research_workspaces": n,
                               "engine": resolve_engine_bin()[0],
                               "packs": str(packs_dir()) if packs_dir() else None}, ensure_ascii=False), False
        if name == "quantman_list_tasks":
            from . import tasks as tk

            return json.dumps([{"id": t.id, "title": t.title, "domain": t.domain, "gate": t.gate, "needs": t.needs,
                                "writes": t.writes} for t in tk.load_tasks(r)], ensure_ascii=False), False
        if name == "quantman_list_runs":
            from . import runs as R

            lim, why = _int_arg(args, "limit", 1, 100, 20)
            if why:
                return why, True
            keep = ("slug", "task_id", "title", "domain", "started_at", "finished_at", "result", "rounds", "turns",
                    "duration_s", "input_tokens", "output_tokens", "headline", "invalidated", "verdict", "verdict_at",
                    "running", "waiting", "has_report")
            rows = [{k: x.get(k) for k in keep} for x in R.runs(limit=lim, root=r)["runs"]]
            # 在跑时结束时间置空：那是上一轮的结束时间，只看 finished_at 的客户端会误判已结束（2026-12-22 净室实测）
            for x in rows:
                if x.get("running"):
                    x["finished_at"] = None
            return json.dumps(rows, ensure_ascii=False), False
        if name in ("quantman_get_run", "quantman_get_run_report"):
            from . import research_files as rf
            from . import runs as R

            slug, why = _id_arg(args, "slug", "slug")
            limit = 0
            if not why and name == "quantman_get_run_report":
                limit, why = _int_arg(args, "max_chars", 200, 20000, 6000)
            if why:
                return why, True
            ws = rf.workspace(r / "research", slug)
            d = R.run_detail(slug, root=r) if ws else None
            if not ws or not d:
                return f"没有这次研究：{slug!r}", True
            if name == "quantman_get_run":
                for k in ("steps", "files", "data_files", "report", "log_tail"):
                    d.pop(k, None)
                d["ask_excerpt"] = (d.get("ask") or {}).get("text", "")[:800] if d.get("ask") else ""
                d.pop("ask", None)
                if d.get("running"):
                    d["finished_at"] = None
                return json.dumps(d, ensure_ascii=False, default=str), False
            report = d.get("report")
            if not report:
                return "这次研究没有产出研报", True
            p = rf.resolve(ws, report)
            if p is None:
                return f"研报不可读（不在可读面内）：{report}", True
            text = p.read_text(encoding="utf-8", errors="replace")
            return _truncate(text, limit), False
        if name == "quantman_run_task":

            from . import launcher
            from . import tasks as tk

            tid, why = _id_arg(args, "task_id", "任务 id")
            if why:
                return why, True
            yolo = args.get("yolo", False)
            if not isinstance(yolo, bool):   # bool("false") 是 True：字符串 / 数字一律不认，此前 "false" 会被当成无人值守
                return f"yolo 只认布尔值 true / false（给了 {yolo!r}）；要无人值守写文件就给 yolo: true", True
            max_turns = args.get("max_turns")
            if max_turns is not None:
                if isinstance(max_turns, bool) or not isinstance(max_turns, int):
                    return "max_turns 要是 1–500 的整数", True
                if not 1 <= max_turns <= 500:   # 与 inputSchema 的 maximum 一致：客户端不一定按 schema 校验
                    return f"max_turns 要在 1–500 之间（给了 {max_turns}）", True
            ids = [t.id for t in tk.load_tasks(r)]
            if tid not in ids:
                # 与网页下发同一句话：只点名名字最接近的两三个，不把整库灌进一条报错（2026-12-23 终验复验 F6b-N3）
                return launcher._unknown_task(tid, ids), True
            rec = launcher.launch(tid, yolo=yolo, root=r, max_turns=max_turns, allowed_ids=ids,
                                  note=(str(args.get("note") or "").strip()[:4000] or None), source="mcp")
            return json.dumps({"token": rec.token, "log": rec.log, "started_at": rec.started_at, "yolo": yolo,
                               "hint": "几十秒后用 quantman_list_runs 看它；在等你回答时用 dashboard 回答"}, ensure_ascii=False), False
        return f"没有这个工具：{name}", True
    except Exception as e:  # noqa: BLE001 — 工具内的任何异常都转成给客户端看的错误，不炸服务；不带异常类名
        return str(e) or f"工具执行失败（{type(e).__name__}）", True


def handle_message(msg: dict, *, root: Path | None = None) -> dict | None:
    """处理一条已解析的消息：返回应答；notification（没有 id）返回 None。"""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": ERROR_INVALID, "message": "消息必须是 JSON 对象"}}
    if "id" not in msg:                                   # notification / response：不回
        return None
    rid = msg.get("id")
    method = msg.get("method")
    if not isinstance(method, str):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": ERROR_INVALID, "message": "请求缺 method"}}
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    if method == "initialize":
        want = str(params.get("protocolVersion") or PROTOCOL_DEFAULT)
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": want if want.startswith("20") else PROTOCOL_DEFAULT,
            "capabilities": {"tools": {}}, "serverInfo": {"name": "quantman", "version": __version__}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str):
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": ERROR_PARAMS, "message": "tools/call 缺 name"}}
        text, is_err = call_tool(name, params.get("arguments") or {}, root=root)
        return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}], "isError": is_err}}
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": ERROR_METHOD, "message": f"未知方法：{method}"}}


def serve(stdin=None, stdout=None, *, root: Path | None = None) -> int:
    """主循环：逐行读请求、逐行写应答；EOF 退出。stdout 只写协议消息。"""
    inp = stdin if stdin is not None else sys.stdin
    out = stdout if stdout is not None else sys.stdout
    for raw in inp:
        line = raw.strip()
        if not line:
            continue
        if len(line) > MAX_LINE:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": ERROR_INVALID, "message": "单行超过 1 MiB，已拒绝"}}
        else:
            try:
                msg = json.loads(line)
            except ValueError:
                msg = None
            if msg is None:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": ERROR_PARSE, "message": "不是合法的 JSON"}}
            else:
                resp = handle_message(msg, root=root)
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="quantman mcp", description="把 QuantMan 作为 MCP stdio 服务暴露给外部客户端与 IDE")
    ap.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）")
    a = ap.parse_args(argv)
    root = Path(a.home).expanduser() if a.home else None
    print(f"[quantman-mcp] 启动：数据根 {_root(root)}；只读 + 下发任务，不暴露取消 / 删除 / 审批", file=sys.stderr)
    return serve(root=root)
