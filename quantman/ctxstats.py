"""研究工作区的「上下文构成」遥测：上下文被什么吃掉了——只统计长度与次数，不保存任何内容。

为什么只统计长度（2026-12-13 实测）：事件流里每条消息的 ``message.usage`` 恒为 0，不能拿它算 token；每个轮次
结束的 ``result`` 事件里的 ``usage`` 才是真的，``quantman.agent`` 已经把它落进 ``work/session.history.jsonl``。
所以 token 用量取自历史文件，字节构成取自事件流 ``work/stream.jsonl``（续跑时追加，一个文件里有多个轮次）。

长研究为什么撞轮数上限、哪一步把上下文撑爆的，以前只能事后翻十几 MB 的事件流靠眼睛看；这里按轮、按引擎轮次
把「工具结果 / 助手输出 / 用户文字」的字节数摆出来。参照 ARTEX 的 context telemetry：size-only，先量再谈压缩。
"""
from __future__ import annotations

import json
from pathlib import Path

STREAM = "work/stream.jsonl"
HISTORY = "work/session.history.jsonl"
MAX_LINE = 2_000_000          # 单行超过它多半是巨大的工具结果，按截断长度计入并标记 oversize


def _len(content: object) -> int:
    """一段内容的字符数：字符串直接算，列表把其中 text 块拼起来算，其余（图片等）记 0。"""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(len(str(b.get("text") or "")) for b in content if isinstance(b, dict))
    return 0


def _tool_result_len(block: dict) -> int:
    return _len(block.get("content"))


def _num(value: object) -> int:
    """用量字段转整数：缺失、None、非数字字符串、布尔都记 0——遥测对脏数据宽容，不为一条坏记录丢掉整份统计。"""
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def usage_so_far(ws: Path) -> dict:
    """累计用量（预算判断用）：四项 token 与合计。没有历史文件时全 0，不抛异常。"""
    out = {"input_tokens": 0, "cache_read": 0, "cache_creation": 0, "output_tokens": 0}
    p = ws / HISTORY
    if p.is_file():
        try:
            with p.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        meta = json.loads(line)
                    except ValueError:
                        continue
                    usage = (meta.get("result") or {}).get("usage") if isinstance(meta, dict) else None
                    if isinstance(usage, dict):
                        out["input_tokens"] += _num(usage.get("input_tokens"))
                        out["cache_read"] += _num(usage.get("cache_read_input_tokens"))
                        out["cache_creation"] += _num(usage.get("cache_creation_input_tokens"))
                        out["output_tokens"] += _num(usage.get("output_tokens"))
        except OSError:
            pass
    out["total"] = sum(out.values())
    return out


def _rounds(ws: Path) -> list[dict]:
    p = ws / HISTORY
    rows: list[dict] = []
    if not p.is_file():
        return rows
    try:
        with p.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    meta = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(meta, dict):
                    continue
                res = meta.get("result") if isinstance(meta.get("result"), dict) else {}
                usage = res.get("usage") if isinstance(res.get("usage"), dict) else {}
                rows.append({"round": len(rows) + 1,
                             "input_tokens": _num(usage.get("input_tokens")),
                             "cache_read": _num(usage.get("cache_read_input_tokens")),
                             "cache_creation": _num(usage.get("cache_creation_input_tokens")),
                             "output_tokens": _num(usage.get("output_tokens")),
                             "num_turns": _num(res.get("num_turns")),
                             "duration_ms": _num(res.get("duration_ms")),
                             "exit_code": meta.get("exit_code"),
                             "finished_at": meta.get("finished_at") or ""})
    except OSError:
        return rows
    return rows


def _turns(ws: Path) -> tuple[list[dict], list[dict], dict[str, dict]]:
    """事件流 → (轮内每一引擎轮次一行, 每轮合计, 工具汇总)。

    切法：一个 ``assistant`` 事件 = 引擎的一轮（与 ``quantman.runs._count_turns`` 同口径）；它之后到下一个
    ``assistant`` 之前的 ``user`` 事件里是这一轮工具调用的结果，记到这一轮名下；``result`` 事件结束一个轮次。
    ``stream_event``（逐 token 的流事件）不是完整消息，跳过。
    """
    p = ws / STREAM
    turns: list[dict] = []
    by_round: list[dict] = []
    tools: dict[str, dict] = {}
    if not p.is_file():
        return turns, by_round, tools
    rnd, i, cur, agg = 1, 0, None, None
    pending: list[str] = []          # 上一轮里发起的工具名，按顺序对应接下来的工具结果
    try:
        with p.open("rb") as fh:
            for raw in fh:
                if len(raw) > MAX_LINE or not raw.startswith(b"{"):
                    continue
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                t = e.get("type")
                if t == "result":
                    if cur is not None:
                        turns.append(cur)
                    if agg is not None:
                        by_round.append(agg)
                    rnd, i, cur, agg, pending = rnd + 1, 0, None, None, []
                    continue
                msg = e.get("message") if isinstance(e.get("message"), dict) else {}
                content = msg.get("content")
                if t == "assistant" and isinstance(content, list):
                    if cur is not None:
                        turns.append(cur)
                    i += 1
                    if agg is None:
                        agg = {"round": rnd, "tool_calls": 0, "tool_result_bytes": 0, "assistant_bytes": 0, "thinking_bytes": 0}
                    cur = {"round": rnd, "i": i, "tool_calls": 0, "tool_result_bytes": 0, "assistant_bytes": 0,
                           "user_bytes": 0, "thinking_bytes": 0, "biggest_tool": None}
                    for b in content:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "text":
                            n = len(str(b.get("text") or ""))
                            cur["assistant_bytes"] += n
                            agg["assistant_bytes"] += n
                        elif b.get("type") == "thinking":
                            n = len(str(b.get("thinking") or ""))
                            cur["thinking_bytes"] += n
                            agg["thinking_bytes"] += n
                        elif b.get("type") == "tool_use":
                            cur["tool_calls"] += 1
                            agg["tool_calls"] += 1
                            pending.append(str(b.get("name") or "?"))
                elif t == "user" and isinstance(content, list) and cur is not None:
                    for b in content:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "tool_result":
                            n = _tool_result_len(b)
                            name = pending.pop(0) if pending else "?"
                            cur["tool_result_bytes"] += n
                            agg["tool_result_bytes"] += n
                            st = tools.setdefault(name, {"name": name, "calls": 0, "bytes": 0})
                            st["calls"] += 1
                            st["bytes"] += n
                            big = cur["biggest_tool"]
                            if big is None or n > big["bytes"]:
                                cur["biggest_tool"] = {"name": name, "bytes": n}
                        elif b.get("type") == "text":
                            n = _len(b.get("text"))
                            cur["user_bytes"] += n
                elif t == "steer" and cur is not None:
                    n = len(str(e.get("text") or ""))
                    cur["user_bytes"] += n
        if cur is not None:
            turns.append(cur)
        if agg is not None:
            by_round.append(agg)
    except OSError:
        pass
    return turns, by_round, tools


def summarize(ws: Path) -> dict:
    """一个研究工作区的上下文构成。任何异常路径都返回结构完整的空结果，不抛。"""
    ws = Path(ws)
    turns, by_round, tools = _turns(ws)
    rounds = _rounds(ws)
    use = usage_so_far(ws)
    totals = {"rounds": len(rounds) if rounds else (by_round[-1]["round"] if by_round else 0),
              "tool_calls": sum(x["tool_calls"] for x in turns),
              "tool_result_bytes": sum(x["tool_result_bytes"] for x in turns),
              "assistant_bytes": sum(x["assistant_bytes"] for x in turns),
              "user_bytes": sum(x["user_bytes"] for x in turns),
              "thinking_bytes": sum(x["thinking_bytes"] for x in turns),
              "input_tokens": use["input_tokens"], "cache_read": use["cache_read"],
              "cache_creation": use["cache_creation"], "output_tokens": use["output_tokens"]}
    top = sorted(tools.values(), key=lambda x: x["bytes"], reverse=True)[:10]
    return {"workspace": str(ws), "rounds": rounds, "turns": turns, "by_round": by_round,
            "totals": totals, "top_tools": top}


def _human(n: int) -> str:
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f} MiB"
    if n >= 1 << 10:
        return f"{n / (1 << 10):.1f} KiB"
    return f"{n} B"


def render(summary: dict) -> str:
    """人看的文本表：每轮一行 + 合计 + 吃上下文最多的工具。"""
    t = summary.get("totals") or {}
    if not t.get("rounds") and not t.get("tool_calls"):
        return "没有可统计的事件流"
    lines = [f"{'轮次':>4}  {'引擎轮':>6}  {'工具调用':>8}  {'工具结果':>10}  {'助手输出':>10}  {'思考':>9}  "
             f"{'输入token':>11}  {'缓存读':>11}  {'输出token':>10}"]
    rounds = summary.get("rounds") or []
    by = {x["round"]: x for x in summary.get("by_round") or []}
    for n in range(1, max([t["rounds"], *(r["round"] for r in rounds), *(by.keys())]) + 1):
        r = rounds[n - 1] if n - 1 < len(rounds) else {}
        b = by.get(n, {})
        lines.append(f"{n:>4}  {int(r.get('num_turns') or 0):>6}  {int(b.get('tool_calls') or 0):>8}  "
                     f"{_human(int(b.get('tool_result_bytes') or 0)):>10}  {_human(int(b.get('assistant_bytes') or 0)):>10}  "
                     f"{_human(int(b.get('thinking_bytes') or 0)):>9}  {int(r.get('input_tokens') or 0):>11,}  "
                     f"{int(r.get('cache_read') or 0):>11,}  {int(r.get('output_tokens') or 0):>10,}")
    lines.append(f"合计  轮次 {t['rounds']}｜工具调用 {t['tool_calls']}｜工具结果 {_human(t['tool_result_bytes'])}｜"
                 f"助手输出 {_human(t['assistant_bytes'])}｜用户文字 {_human(t['user_bytes'])}｜"
                 f"token 输入 {t['input_tokens']:,}（缓存读 {t['cache_read']:,}）/ 输出 {t['output_tokens']:,}")
    big = (summary.get("top_tools") or [])[:5]
    if big:
        lines.append("吃上下文最多的工具：" + "、".join(f"{x['name']}（{x['calls']} 次 / {_human(x['bytes'])}）" for x in big))
    return "\n".join(lines)
