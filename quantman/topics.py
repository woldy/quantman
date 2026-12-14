"""「问题」页：按研究问题把多次运行聚在一起——试过什么、结论是什么、每一轮是谁让谁做的、用过哪些数据。

为什么要有它（对标 ARTEX 的资产图 + 探索图）：此前每次研究是一个孤立目录，同一个问题的几次尝试只能手选两三个并排看；
「这个问题还试过哪些口径 / 窗口 / 参数、各自结论是什么、哪次过了门禁」没有地方看。

这里不另造存储，全部从现有的运行记录与事件流里读出来：
- 问题键：任务库里的研究按任务 id；自由研究按研究想法的前 40 个字；基准按用例；
- 血缘：同一工作区的每一轮（``work/session.history.jsonl``）带着那一轮的指令摘要与用量——续跑、回灌、回答提问都在里面；
- 用到的数据：事件流里工具调用的参数（市场 / 代码 / 文件 / 关键参数），按出现次数排。
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

from . import runs as R
from .evidence import looks_like_data_path
from .paths import data_root

HISTORY = "work/session.history.jsonl"
FREE_KEY_CHARS = 40


def _passed(run: dict[str, Any]) -> bool:
    """过门禁且没被作废（口径与 dashboard 的徽标一致：verdict 文本以「通过」开头）。"""
    return str(run.get("verdict") or "").startswith("通过") and not run.get("invalidated")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def topic_key(run: dict[str, Any], tasks: dict[str, Any]) -> tuple[str, str]:
    """(问题键, 标题)。"""
    tid = str(run.get("task_id") or "")
    slug = str(run.get("slug") or "")
    if tid.startswith(("bench-", "bench:")):
        case = tid.split(":", 1)[1] if tid.startswith("bench:") else tid[6:]
        return f"bench:{case}", f"基准：{run.get('title') or case}"
    if tid in tasks:
        return f"task:{tid}", str(run.get("title") or tid)
    idea = _norm(run.get("brief") or run.get("title") or slug)      # 自由研究：按研究想法的前几十个字归成一个问题
    return f"free:{idea[:FREE_KEY_CHARS]}", run.get("title") or slug


def _rounds(ws: Path) -> list[dict]:
    p = ws / HISTORY
    out: list[dict] = []
    if not p.is_file():
        return out
    try:
        with p.open(encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(m, dict):
                    continue
                usage = ((m.get("result") or {}).get("usage") or {}) if isinstance(m.get("result"), dict) else {}
                total = sum(int(v or 0) for v in usage.values() if isinstance(v, (int, float)))
                out.append({"round": i + 1, "resumed": bool(m.get("resumed")), "started_at": m.get("started_at") or "",
                            "finished_at": m.get("finished_at") or "", "exit_code": m.get("exit_code"),
                            "turns": (m.get("result") or {}).get("num_turns") if isinstance(m.get("result"), dict) else None,
                            "tokens": total, "endpoint": m.get("endpoint") or "",
                            "instruction": _norm(m.get("idea"))[:160]})
    except OSError:
        return out
    return out


_DATA_TOOLS = {"QuantMarketData", "FinhackCLI", "FinhackAPI", "QuantPanel", "QuantBacktest", "QuantReport", "Read", "Grep"}


def _entities(ws: Path) -> dict[str, Counter]:
    """事件流里的工具调用参数 → 用到的数据实体（市场 / 代码 / 文件 / 参数）。按事件流文件的戳缓存。"""
    p = ws / "work" / "stream.jsonl"
    if not p.is_file():
        return {}
    return R._cached(("entities", _stamp_key(p)), lambda: _scan_entities(p))


def _stamp_key(p: Path) -> tuple:
    try:
        st = p.stat()
        return (st.st_size, st.st_mtime)
    except OSError:
        return (0, 0.0)


def _scan_entities(p: Path) -> dict[str, Counter]:
    markets, codes, files, params = Counter(), Counter(), Counter(), Counter()
    try:
        with p.open("rb") as fh:
            for raw in fh:
                if not raw.startswith(b"{") or b'"tool_use"' not in raw or b'"stream_event"' in raw[:80]:
                    continue                       # 没有完整工具调用的行（逐 token 的流事件、纯文本）不解析
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                msg = e.get("message") if isinstance(e.get("message"), dict) else {}
                content = msg.get("content")
                if e.get("type") != "assistant" or not isinstance(content, list):
                    continue
                for b in content:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    name = str(b.get("name") or "")
                    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                    if name == "QuantMarketData":
                        if inp.get("market"):
                            markets[str(inp["market"])] += 1
                        for c in (inp.get("codes") or []):
                            codes[str(c)] += 1
                        if inp.get("path"):
                            files[Path(str(inp["path"])).name] += 1
                    elif name in ("FinhackCLI", "FinhackAPI"):
                        for a in (inp.get("args") or [] if name == "FinhackCLI" else [inp.get("path")]):
                            a = str(a or "")
                            if a.startswith("market="):
                                markets[a[7:]] += 1
                            elif "=" in a and not a.startswith("-") and a.split("=", 1)[0] in (
                                    "strategy", "start_time", "end_time", "freq", "rebalance", "code", "codes"):
                                params[a] += 1
                            elif re.fullmatch(r"\d{6}\.(SH|SZ|BJ)|[A-Z]{1,3}\.SHF|\d{5}\.HK", a):
                                codes[a] += 1
                    elif name == "QuantPanel" and inp.get("path"):
                        files[Path(str(inp["path"])).name] += 1
                    elif name in ("Read", "Grep") and looks_like_data_path(str(inp.get("file_path") or "")):
                        files[Path(str(inp["file_path"])).name] += 1
    except OSError:
        pass
    return {"market": markets, "code": codes, "file": files, "param": params}


def _top(counter: Counter, n: int) -> list[dict]:
    return [{"name": k, "calls": v} for k, v in counter.most_common(n)]


def topics(limit: int = 200, root: Path | None = None) -> dict[str, Any]:
    """全部问题：每个问题几次尝试、几次过门禁、最新结论与时间、常用的数据。"""
    base = Path(root) if root is not None else data_root()
    tasks = R.task_index(base)
    rs = R.runs(limit=limit, root=base)["runs"]
    groups: dict[str, list[dict]] = {}
    titles: dict[str, str] = {}
    for r in rs:
        k, title = topic_key(r, tasks)
        groups.setdefault(k, []).append(r)
        titles[k] = title
    out = []
    for k, items in groups.items():
        items.sort(key=lambda x: x.get("started_at") or "", reverse=True)
        latest = items[0]
        c = Counter()
        for it in items:
            for kind, ctr in _entities(Path(it["workspace"])).items():
                c.update({f"{kind}:{name}": n for name, n in ctr.items()})
        out.append({"key": k, "title": titles[k], "domain": latest.get("domain") or "ops",
                    "attempts": len(items), "passed": sum(1 for x in items if _passed(x)),
                    "running": any(x.get("running") for x in items), "waiting": any(x.get("waiting") for x in items),
                    "latest_at": latest.get("started_at") or "", "latest_slug": latest["slug"],
                    "latest_headline": latest.get("headline") or "", "latest_verdict": latest.get("verdict") or "",
                    "tokens": sum(int(x.get("input_tokens") or 0) + int(x.get("output_tokens") or 0) for x in items),
                    "data": [{"kind": a, "name": b, "calls": n} for (a, b), n in
                             [(tuple(s.split(":", 1)), n) for s, n in c.most_common(6)]]})
    out.sort(key=lambda x: x["latest_at"], reverse=True)
    return {"topics": out, "total_runs": len(rs)}


def topic(key: str, root: Path | None = None) -> dict[str, Any] | None:
    """一个问题的全部尝试：每次的时间 / 门禁 / 结论 / 花费，逐轮血缘（指令摘要），用到的数据。"""
    base = Path(root) if root is not None else data_root()
    tasks = R.task_index(base)
    rs = [r for r in R.runs(limit=300, root=base)["runs"] if topic_key(r, tasks)[0] == key]
    if not rs:
        return None
    rs.sort(key=lambda x: x.get("started_at") or "", reverse=True)
    c: Counter = Counter()
    used_by: dict[str, set[str]] = {}
    attempts = []
    for r in rs:
        ws = Path(r["workspace"])
        ents = _entities(ws)
        for kind, ctr in ents.items():
            for name, n in ctr.items():
                c[f"{kind}:{name}"] += n
                used_by.setdefault(f"{kind}:{name}", set()).add(r["slug"])
        args = list((r.get("launch") or {}).get("args") or [])
        attempts.append({**{k: v for k, v in r.items() if k not in ("points", "launch")},
                         "launch_args": args, "rounds_detail": _rounds(ws)})
    first = rs[-1]
    return {"key": key, "title": topic_key(first, tasks)[1], "domain": first.get("domain") or "ops",
            "attempts": attempts, "passed": sum(1 for x in rs if _passed(x)),
            "data": [{"kind": s.split(":", 1)[0], "name": s.split(":", 1)[1], "calls": n, "attempts": len(used_by[s])}
                     for s, n in c.most_common(30)]}


# ------------------------------------------------------------------ 列表页的后台快照
_SNAP: dict[str, list] = {}          # root → [computed_at, thread|None, payload|None]
_SNAP_LOCK = threading.Lock()
SNAP_TTL_S = 15.0


def snapshot(limit: int = 200, root: Path | None = None, ttl: float = SNAP_TTL_S) -> dict[str, Any]:
    """问题列表：第一次（或过期后）在后台线程里算，先回上一份快照并标 ``computing``——四十几份事件流头一回要读几秒，
    页面不能干等。"""
    key = str(Path(root) if root is not None else data_root())
    now = time.time()
    with _SNAP_LOCK:
        ent = _SNAP.get(key) or [0.0, None, None]
        fresh = ent[2] is not None and now - ent[0] < ttl
        busy = ent[1] is not None and ent[1].is_alive()
        if fresh and not busy:
            return {**ent[2], "computing": False, "computed_at": ent[0]}
        if busy:
            return {**(ent[2] or {"topics": [], "total_runs": 0}), "computing": True, "computed_at": ent[0] or None}

        def work() -> None:
            try:
                payload = topics(limit=limit, root=Path(key))
            except Exception:  # noqa: BLE001 — 列表页不能因为一次统计失败而白屏
                payload = {"topics": [], "total_runs": 0, "error": "统计失败，稍后自动重试"}
            with _SNAP_LOCK:
                _SNAP[key] = [time.time(), None, payload]

        th = threading.Thread(target=work, name="qm-topics", daemon=True)
        _SNAP[key] = [ent[0], th, ent[2]]
        th.start()
        return {**(ent[2] or {"topics": [], "total_runs": 0}), "computing": True, "computed_at": ent[0] or None}
