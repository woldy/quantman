"""「问题」聚合的对赌用例：同一问题的多次运行归到一处、血缘逐轮可读、用到的数据从工具调用参数里抽出来；
不是同一个问题的不得混进来；接口的首回在后台算。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from quantman import topics as T


def _run(root: Path, slug: str, idea: str, *, tools: list[tuple[str, dict]] | None = None, rounds: list[dict] | None = None,
         verdict: str = "pass") -> Path:
    ws = root / "research" / slug
    (ws / "work").mkdir(parents=True)
    (ws / "artifacts").mkdir()
    (ws / "artifacts" / "report.md").write_text("# 研报\n\n## 结论先行\n\n1. **年化 3.2%。** 结论。\n", encoding="utf-8")
    hist = rounds or [{"idea": idea, "started_at": "2026-01-01T00:00:00+0800", "finished_at": "2026-01-01T00:10:00+0800",
                       "resumed": False, "exit_code": 0, "result": {"num_turns": 5, "usage": {"input_tokens": 100, "output_tokens": 20}}}]
    (ws / "work" / "session.history.jsonl").write_text("".join(json.dumps(h, ensure_ascii=False) + "\n" for h in hist), encoding="utf-8")
    (ws / "work" / "session.json").write_text(json.dumps(hist[-1]), encoding="utf-8")
    if verdict:
        (ws / "work" / "verdict.json").write_text(json.dumps({"verdict": verdict, "code": 0 if verdict == "pass" else 1, "at": "2026-01-01T00:11:00+0800", "gates": []}),
                                                  encoding="utf-8")
    lines = []
    for name, inp in tools or []:
        lines.append(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "c", "name": name, "input": inp}]}},
                                ensure_ascii=False))
    lines.append(json.dumps({"type": "stream_event", "event": {"delta": {"type": "tool_use", "partial_json": "{\"market\":\"nope\"}"}}}))
    (ws / "work" / "stream.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ws


TOOLS = [("QuantMarketData", {"action": "kline", "market": "cn_stock", "codes": ["600036.SH", "600036.SH", "000001.SZ"]}),
         ("FinhackCLI", {"args": ["trader", "run", "market=cn_stock", "strategy=buyhold", "freq=1d"]}),
         ("Read", {"file_path": "/home/x/.quantman/data/open/cn_stock/1d/2024.parquet"})]


def test_runs_of_one_question_are_grouped_with_lineage_and_data(tmp_path):
    base = "低波动因子在 A 股还有没有溢价？请用 2015 年以后的日线数据，按行业中性处理后做分层检验"
    assert len(base) > 40
    r1 = {"idea": base + "，样本到 2023 年", "started_at": "2026-01-01T00:00:00+0800", "resumed": False, "exit_code": 0,
          "result": {"num_turns": 5, "usage": {"input_tokens": 100, "output_tokens": 20}}}
    r2 = {"idea": "你上一轮停下来等用户回答。回答如下：用复权价", "started_at": "2026-01-01T00:20:00+0800", "resumed": True, "exit_code": 0,
          "result": {"num_turns": 8, "usage": {"input_tokens": 300, "cache_read_input_tokens": 900, "output_tokens": 50}}}
    _run(tmp_path, "20260101-000000-volq", r1["idea"], tools=TOOLS, rounds=[r1, r2])
    _run(tmp_path, "20260102-000000-volq", base + "，样本延长到 2025 年", tools=TOOLS[:1], verdict="fail")
    _run(tmp_path, "20260103-000000-other", "完全不同的另一个问题：可转债双低", tools=[], verdict="")
    d = T.topics(root=tmp_path)
    assert d["total_runs"] == 3
    key = "free:" + T._norm(base)[:T.FREE_KEY_CHARS]          # 研究想法的前 40 个字相同 = 同一个问题
    low = next(t for t in d["topics"] if t["key"] == key)
    assert low["attempts"] == 2 and low["passed"] == 1 and low["latest_slug"] == "20260102-000000-volq"
    assert low["latest_verdict"] == "不通过" and low["tokens"] == 590
    names = {x["name"] for x in low["data"]}
    assert {"cn_stock", "600036.SH", "strategy=buyhold", "2024.parquet"} <= names and "nope" not in names, "流事件里的半截参数不算"
    assert sum(1 for t in d["topics"] if "可转债" in t["title"]) == 1, "别的问题不得混进来"
    one = T.topic(key, root=tmp_path)
    assert one is not None and len(one["attempts"]) == 2 and one["passed"] == 1
    first = next(a for a in one["attempts"] if a["slug"] == "20260101-000000-volq")
    assert [r["round"] for r in first["rounds_detail"]] == [1, 2] and first["rounds_detail"][1]["resumed"] is True
    assert first["rounds_detail"][1]["instruction"].startswith("你上一轮停下来等用户回答")
    assert first["rounds_detail"][1]["tokens"] == 1250
    by = {x["name"]: x for x in one["data"]}
    assert by["600036.SH"]["calls"] == 4 and by["cn_stock"]["attempts"] == 2 and by["2024.parquet"]["calls"] == 1
    assert T.topic("free:不存在", root=tmp_path) is None


def test_read_data_files_are_counted_wherever_they_live(tmp_path):
    """「用到的数据」原先只认 Read / Grep 读到的 /data/ 路径——那是开发机数据中枢的目录名，别人的行情放在别处就统计不到。
    改成看后缀：读脚本、读笔记不算数据；读 parquet / sqlite 不管在哪个目录都算。"""
    tools = [("Read", {"file_path": "/Users/me/market/2024.parquet"}), ("Read", {"file_path": "work/analysis.py"}),
             ("Read", {"file_path": "/tmp/notes.md"}), ("Read", {"file_path": "/x/panel.sqlite"})]
    _run(tmp_path, "20260101-000000-elsewhere", "行情放在别的目录里的一个研究问题，写得长一点以便聚合成同一个问题键", tools=tools)
    first = T.topics(root=tmp_path)["topics"][0]
    assert {x["name"] for x in T.topic(first["key"], root=tmp_path)["data"] if x["kind"] == "file"} == {"2024.parquet", "panel.sqlite"}


def test_library_and_bench_runs_get_their_own_keys(tmp_path):
    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / "low-vol-factor.md").write_text(
        "---\nid: low-vol-factor\ntitle: 低波动因子\ngate: required\nwrites: workspace\n---\n正文\n", encoding="utf-8")
    _run(tmp_path, "20260101-000000-low-vol-factor", "正文")
    _run(tmp_path, "20260101-000000-bench-momentum-effect", "基准题", rounds=[
        {"idea": "基准题", "started_at": "2026-01-01T00:00:00+0800", "finished_at": "", "result": {}, "tag": "bench:momentum-effect"}])
    d = T.topics(root=tmp_path)
    keys = {t["key"]: t for t in d["topics"]}
    assert keys["task:low-vol-factor"]["title"] == "低波动因子" and keys["bench:momentum-effect"]["title"].startswith("基准")
    assert "free:" not in "".join(keys)


def test_snapshot_computes_in_background(tmp_path):
    _run(tmp_path, "20260101-000000-a", "问题一", tools=TOOLS)
    T._SNAP.clear()
    first = T.snapshot(root=tmp_path)
    assert first["computing"] is True and first["topics"] == []
    for _ in range(100):
        time.sleep(0.05)
        snap = T.snapshot(root=tmp_path)
        if not snap["computing"]:
            break
    assert snap["computing"] is False and len(snap["topics"]) == 1 and snap["topics"][0]["attempts"] == 1
    assert T.snapshot(root=tmp_path)["computed_at"] == snap["computed_at"], "15 秒内直接回快照"
