"""上下文构成遥测的对赌用例：字节与次数用手算真值对，异常输入不得抛异常。"""
from __future__ import annotations

import json
from pathlib import Path

from quantman import ctxstats as C


def _ev(kind: str, blocks: list[dict], mid: str = "msg_20261213191615000000") -> dict:
    return {"type": kind, "message": {"id": mid, "content": blocks}}


def _write(ws: Path, events: list[dict], history: list[dict] | None = None) -> None:
    (ws / "work").mkdir(parents=True, exist_ok=True)
    with (ws / C.STREAM).open("w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    if history is not None:
        with (ws / C.HISTORY).open("w", encoding="utf-8") as fh:
            for h in history:
                fh.write(json.dumps(h, ensure_ascii=False) + "\n")


def _usage(i: int, cr: int, cc: int, o: int) -> dict:
    return {"input_tokens": i, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cc, "output_tokens": o}


def test_two_rounds_bytes_and_tokens(tmp_path):
    events = [
        # 轮次 1：引擎第 1 轮发起两个工具调用，结果分别是 30 字符与 10 字符
        _ev("assistant", [{"type": "text", "text": "先看数据。"},             # 5 字符
                          {"type": "tool_use", "name": "Bash", "input": {}},
                          {"type": "tool_use", "name": "QuantMarketData", "input": {}}]),
        _ev("user", [{"type": "tool_result", "content": "x" * 30}]),
        _ev("user", [{"type": "tool_result", "content": [{"type": "text", "text": "y" * 10}]}]),
        # 引擎第 2 轮：思考 8 字符，没有工具调用
        _ev("assistant", [{"type": "thinking", "thinking": "z" * 8}, {"type": "text", "text": "结论。"}]),   # 3 字符
        {"type": "result", "subtype": "success"},
        # 轮次 2：一个流事件（要跳过）、一次插话、一次工具调用
        {"type": "stream_event", "event": {"delta": "t" * 999}},
        _ev("assistant", [{"type": "tool_use", "name": "Bash", "input": {}}]),
        {"type": "steer", "text": "注意用复权价"},                          # 6 字符
        _ev("user", [{"type": "tool_result", "content": "q" * 100}]),
        {"type": "result", "subtype": "success"},
    ]
    history = [{"result": {"usage": _usage(1000, 400, 100, 50), "num_turns": 2, "duration_ms": 1200}},
               {"result": {"usage": _usage(2000, 1500, 0, 80), "num_turns": 1, "duration_ms": 800}}]
    _write(tmp_path, events, history)
    s = C.summarize(tmp_path)
    assert [r["input_tokens"] for r in s["rounds"]] == [1000, 2000]
    assert [r["cache_read"] for r in s["rounds"]] == [400, 1500]
    assert [x["i"] for x in s["turns"]] == [1, 2, 1] and [x["round"] for x in s["turns"]] == [1, 1, 2]
    t1a, t1b, t2 = s["turns"]
    assert (t1a["tool_calls"], t1a["tool_result_bytes"], t1a["assistant_bytes"]) == (2, 40, 5)
    assert t1a["biggest_tool"] == {"name": "Bash", "bytes": 30}
    assert (t1b["tool_calls"], t1b["thinking_bytes"], t1b["assistant_bytes"]) == (0, 8, 3)
    assert (t2["tool_result_bytes"], t2["user_bytes"]) == (100, 6)
    assert s["by_round"][0] == {"round": 1, "tool_calls": 2, "tool_result_bytes": 40, "assistant_bytes": 8, "thinking_bytes": 8}
    assert s["totals"]["tool_calls"] == 3 and s["totals"]["tool_result_bytes"] == 140
    assert s["totals"]["input_tokens"] == 3000 and s["totals"]["cache_read"] == 1900 and s["totals"]["output_tokens"] == 130
    assert s["totals"]["rounds"] == 2 and s["totals"]["user_bytes"] == 6
    assert [(x["name"], x["calls"], x["bytes"]) for x in s["top_tools"]] == [("Bash", 2, 130), ("QuantMarketData", 1, 10)]
    assert C.usage_so_far(tmp_path) == {"input_tokens": 3000, "cache_read": 1900, "cache_creation": 100,
                                        "output_tokens": 130, "total": 5130}


def test_no_stream_is_all_zero_not_an_error(tmp_path):
    assert C.usage_so_far(tmp_path / "nowhere")["total"] == 0
    s = C.summarize(tmp_path / "nowhere")
    assert s["rounds"] == [] and s["turns"] == [] and s["top_tools"] == [] and not any(s["totals"].values())
    assert C.render(s) == "没有可统计的事件流"


def test_malformed_lines_are_skipped(tmp_path):
    _write(tmp_path, [])
    with (tmp_path / C.STREAM).open("a", encoding="utf-8") as fh:
        fh.write("not json at all\n")
        fh.write(json.dumps({"type": "assistant", "message": "不是字典"}) + "\n")
        fh.write(json.dumps(_ev("assistant", [{"type": "tool_use", "name": "Read", "input": {}}])) + "\n")
        fh.write(json.dumps({"type": "user", "message": {"content": "字符串而不是列表"}}) + "\n")
        fh.write(json.dumps(_ev("user", [{"type": "tool_result", "content": "a" * 7}])) + "\n")
        fh.write('{"type": "assistant", "truncated": ')          # 半行
    with (tmp_path / C.HISTORY).open("w", encoding="utf-8") as fh:
        fh.write("garbage\n")
        fh.write(json.dumps({"result": {"usage": {"input_tokens": "not-a-number"}}}) + "\n")
    s = C.summarize(tmp_path)
    assert s["totals"]["tool_calls"] == 1 and s["totals"]["tool_result_bytes"] == 7
    assert C.usage_so_far(tmp_path)["total"] == 0
    assert "合计" in C.render(s) and "Read" in C.render(s)


def test_top_tools_capped_at_ten(tmp_path):
    events = []
    for n in range(12):
        events.append(_ev("assistant", [{"type": "tool_use", "name": f"T{n:02d}", "input": {}}]))
        events.append(_ev("user", [{"type": "tool_result", "content": "k" * (n + 1)}]))
    _write(tmp_path, events)
    s = C.summarize(tmp_path)
    assert len(s["top_tools"]) == 10 and s["top_tools"][0]["name"] == "T11" and s["top_tools"][-1]["name"] == "T02"
