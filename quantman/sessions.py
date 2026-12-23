"""quantman sessions / cost / status：跑过什么、花了多少 token、门禁过没过。

数据来源是研究工作区的 ``work/session.json``（最新一轮）与 ``work/session.history.jsonl``（每一轮一行，
续跑也在内）。老工作区没有结果摘要时，回退到事件流里最后一条 result 事件（文件大，只给最近几条用）。
全部只读，不调模型。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ._cache import BoundedCache
from .paths import data_root


@dataclass
class RunInfo:
    workspace: Path
    slug: str = ""
    session_id: str = ""
    idea: str = ""
    started_at: str = ""
    finished_at: str = ""
    subtype: str = ""          # success / error_max_turns / …（没有 result 事件为空）
    rounds: int = 0            # 这个工作区跑了几轮（含续跑）
    turns: int = 0             # 各轮轮次之和
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    duration_s: float = 0.0
    gate: str = ""              # 落盘的门禁裁决（work/verdict.json）：通过 / 不通过（…）；没有为空
    verdict_at: str = ""
    tag: str = ""               # 最近一轮的任务 id（task run 下发时才有）

    @property
    def name(self) -> str:
        """任务 id（task run 下发的）或工作区目录名去掉时间戳前缀：20261212-182906-buyhold-benchmark → buyhold-benchmark。"""
        if self.tag:
            return self.tag
        parts = self.slug.split("-", 2)
        return parts[2] if len(parts) == 3 and parts[0].isdigit() else self.slug

    @property
    def outcome(self) -> str:
        """一行结论：有落盘的门禁裁决以它为准（required 任务在 --resume 预检里过门禁时引擎并没有 success）。"""
        return self.gate if self.gate else (self.subtype or "-")

    @property
    def when(self) -> str:
        return self.started_at[5:16].replace("T", " ") if len(self.started_at) >= 16 else self.started_at


def _rounds(ws: Path) -> list[dict]:
    metas: list[dict] = []
    for name in ("session.prev.json", "session.history.jsonl"):   # 前者是早期版本的轮换文件
        path = ws / "work" / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                metas.append(json.loads(line))
            except ValueError:
                continue
    latest = ws / "work" / "session.json"
    if latest.is_file():
        try:
            last = json.loads(latest.read_text(encoding="utf-8"))
        except ValueError:
            last = {}
        if not metas or metas[-1].get("finished_at") != last.get("finished_at"):
            metas.append(last)
    return [m for m in metas if m]


_RESULT_PREFIX = b'{"type": "result"'
# 每条只存事件流里的 result 事件（每个会话收尾一条，几个字典）：上限放到一万个工作区也占不了多少内存。
# 2026-12-16 前是「超过 500 条整体清空」——一千个工作区时命中率 0%。
_RESULTS_CACHE = BoundedCache(10_000)


def _results_from_stream(ws: Path) -> list[dict]:
    """事件流里全部 result 事件（每个会话收尾一条）：没有审计链文件的老工作区用它还原各轮。

    事件流一份几十 MB、每次请求要读几十份（dashboard 每 10 秒轮询）：按 (路径, 大小, 修改时间) 缓存；
    扫描时只按行首字节判断、命中的才解码（逐行 decode 要多花一倍时间）。命中一次就刷新它在缓存里的位置。
    """
    stream = ws / "work" / "stream.jsonl"
    if not stream.is_file():
        return []
    try:
        st = stream.stat()
        key = (str(stream), st.st_size, int(st.st_mtime))
    except OSError:
        return []
    hit = _RESULTS_CACHE.get(key)
    if hit is not None:
        return hit
    out: list[dict] = []
    with open(stream, "rb") as f:
        for line in f:
            if line.startswith(_RESULT_PREFIX):
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    _RESULTS_CACHE[key] = out
    return out


def _add(out: dict, res: dict) -> None:
    usage = res.get("usage") or {}
    out["rounds"] += 1
    out["turns"] += int(res.get("num_turns") or 0)
    out["in"] += int(usage.get("input_tokens") or 0)
    out["out"] += int(usage.get("output_tokens") or 0)
    out["cache"] += int(usage.get("cache_read_input_tokens") or 0)
    out["dur"] += float(res.get("duration_ms") or 0) / 1000
    out["subtype"] = str(res.get("subtype") or "")


def _judged(res: dict, meta: dict | None) -> dict:
    """引擎自报 success、而 QuantMan 的收尾不是 0 的那一轮：以 ``timed_out`` / ``exit_code`` 为准，不列为 success。

    2026-12-20 独立评审 D1：端点连不上时引擎发了一条 0 轮的 success 然后被墙钟掐掉——事件流里是 success、
    ``session.json`` 记的是 ``exit_code: 124, timed_out: true``，列表却跟着引擎写 success。
    引擎的 ``subtype`` 是它的原话；做没做完看 QuantMan 的退出码（124 墙钟超时 / 6 退化或空结果）。
    """
    if not meta or res.get("subtype") != "success":
        return res
    code = meta.get("exit_code")
    code = int(code) if isinstance(code, (int, float)) and not isinstance(code, bool) else 0
    if code == 0 and not meta.get("timed_out"):
        return res
    honest = "超时(124)" if meta.get("timed_out") or code == 124 else ("退化(6)" if code == 6 else f"未完成({code})")
    return {**res, "subtype": honest}


def _agg(metas: list[dict], ws: Path) -> dict:
    """各轮合计。事件流是主记录（每个收尾的会话恰有一条 result 事件）；流不在时才用元数据里的结果摘要。"""
    out = {"rounds": 0, "turns": 0, "in": 0, "out": 0, "cache": 0, "dur": 0.0, "subtype": ""}
    streamed = _results_from_stream(ws)
    if streamed:
        judged_metas = [m for m in metas if m.get("result")]   # 流里有 result 事件的轮，元数据里才有结果摘要
        same_len = len(judged_metas) == len(streamed)
        for i, res in enumerate(streamed):
            # 两份文件在同一处追加，第 i 条 result 就是第 i 份带摘要的元数据。数量对不上（早期版本截过流、
            # 或手工改过）就只认能确定的最后一轮——列表显示的正是它
            meta = (judged_metas[i] if same_len
                    else judged_metas[-1] if i == len(streamed) - 1 and judged_metas and judged_metas[-1] is metas[-1]
                    else None)
            _add(out, _judged(res, meta))
        return out
    for m in metas:
        res = m.get("result")
        if res:
            _add(out, _judged(res, m))
    return out


def recorded_verdict(ws: Path) -> tuple[str, str]:
    """工作区里落盘的门禁裁决 → (结论文本, 时间)；没有记录返回 ("", "")。"""
    p = ws / "work" / "verdict.json"
    if not p.is_file():
        return "", ""
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", ""
    if not isinstance(rec, dict) or rec.get("verdict") not in ("pass", "fail"):
        return "", ""
    if rec["verdict"] == "pass":
        return "通过", str(rec.get("at") or "")
    failing = ", ".join(str(g.get("gate")) for g in (rec.get("gates") or []) if not g.get("passed"))
    return "不通过" + (f"（{failing}）" if failing else ""), str(rec.get("at") or "")


def has_attestations(ws: Path) -> bool:
    """工作区有没有研究声明（attestations.json 或 notes/attestations.json）：sessions 与 status 写「未声明」用同一判据。"""
    return (ws / "attestations.json").is_file() or (ws / "notes" / "attestations.json").is_file()


def load_runs(root: Path | None = None, *, limit: int | None = None) -> list[RunInfo]:
    """读出研究运行（按开始时间倒序）。有会话元数据的都列；没有 result 的（进行中、或审计流被早期版本截掉）结果栏为空。"""
    base = Path(root) if root is not None else data_root()
    runs: list[RunInfo] = []
    research = base / "research"
    if not research.is_dir():
        return []
    for ws in sorted(research.iterdir(), reverse=True):
        if not ws.is_dir() or ws.name.startswith("."):
            continue                                  # .trash/ 是删除暂存区，不是研究
        metas = _rounds(ws)
        if not metas:
            continue
        agg = _agg(metas, ws)
        first, last = metas[0], metas[-1]
        gate, verdict_at = recorded_verdict(ws)
        tags = [str(m.get("tag")) for m in metas if m.get("tag")]
        runs.append(RunInfo(
            workspace=ws, slug=ws.name, session_id=str(last.get("session_id") or ""),
            idea=str(first.get("idea") or ""), started_at=str(first.get("started_at") or ""),
            finished_at=str(last.get("finished_at") or ""), subtype=agg["subtype"],
            rounds=agg["rounds"], turns=agg["turns"], input_tokens=agg["in"], output_tokens=agg["out"],
            cache_read_tokens=agg["cache"], duration_s=round(agg["dur"], 1),
            gate=gate, verdict_at=verdict_at, tag=tags[-1] if tags else ""))
        if limit and len(runs) >= limit:
            break
    return runs


def _k(n: int) -> str:
    return f"{n / 1000:.0f}k" if n >= 1000 else str(n)


def render_sessions(runs: list[RunInfo]) -> str:
    if not runs:
        return "还没有研究运行：`quantman task list` 看内置任务，`quantman task run <id> --yolo` 下发。"
    lines = ["时间           任务                      结果 / 门禁               轮次  轮数  tokens(入/出)    耗时    工作区"]
    for r in runs:
        lines.append(f"{r.when:14s} {r.name:25s} {r.outcome:26s} {r.turns:5d} {r.rounds:5d} "
                     f"{_k(r.input_tokens) + '/' + _k(r.output_tokens):16s} {r.duration_s:7.0f}  {r.workspace}")
    return "\n".join(lines)


def render_cost(runs: list[RunInfo]) -> str:
    if not runs:
        return "还没有研究运行。"
    lines = ["时间           任务                      轮次  输入     输出    缓存读    耗时(s)"]
    for r in runs:
        lines.append(f"{r.when:14s} {r.name:25s} {r.turns:5d} {_k(r.input_tokens):>7s} {_k(r.output_tokens):>7s} "
                     f"{_k(r.cache_read_tokens):>8s} {r.duration_s:9.0f}")
    tot_in = sum(r.input_tokens for r in runs)
    tot_out = sum(r.output_tokens for r in runs)
    lines.append(f"合计 {len(runs)} 次运行：输入 {_k(tot_in)} / 输出 {_k(tot_out)} / 缓存读 "
                 f"{_k(sum(r.cache_read_tokens for r in runs))}，引擎耗时 {sum(r.duration_s for r in runs) / 60:.0f} 分钟")
    lines.append("金额取决于模型端点的单价，这里只计 token。")
    return "\n".join(lines)


def render_status(root: Path | None, probes: list, runs: list[RunInfo], *, gate_of) -> str:
    """一屏概览：环境、最近几次研究与门禁。``gate_of(workspace) -> str`` 给出每个工作区的门禁结论。"""
    marks = "  ".join(f"[{'✓' if p.ok else '!' if p.status == 'warn' else '✗'}] {p.name}" for p in probes)
    lines = [f"QuantMan 状态   数据根 {root}", f"环境   {marks}"]
    if not runs:
        lines.append("研究   还没有运行：`quantman task list` 看内置任务。")
        return "\n".join(lines)
    lines.append(f"研究   最近 {len(runs)} 次（共 {len(load_runs(root))} 次）")
    lines.append("  时间          任务                      引擎结果          轮次  tokens(入/出)    门禁")
    for r in runs:
        lines.append(f"  {r.when:12s} {r.name:25s} {r.subtype or '-':18s} {r.turns:5d} "
                     f"{_k(r.input_tokens) + '/' + _k(r.output_tokens):16s} {gate_of(r.workspace)}")
    return "\n".join(lines)
