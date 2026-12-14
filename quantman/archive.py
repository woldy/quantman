"""研究工作区的归档与清理：列表只解决「看着乱」，这里解决「占着地方」。

设计约束：
- **绝不真删**：归档 = 移进 ``research/.archive/<时间戳>/``，与删除的回收站（``.trash/``）分开——
  归档是「以后可能还要翻」，回收站是「删了但留个反悔的机会」。
- **只按可判定的规则动手**：保留最近 N 个 + 只动超过 D 天的。两条同时满足才归档，
  避免把昨天刚跑完的、或者近期高频访问的挪走。
- **默认 dry-run**：不带 ``--apply`` 只打印会动哪些，不动文件。清理是不可逆感很强的操作，
  先看清单再决定。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ARCHIVE_DIR = ".archive"


@dataclass
class Item:
    slug: str
    workspace: str
    started_at: str
    has_report: bool
    verdict: str
    size_mb: float
    action: str = ""          # keep | archive


def _size_mb(path: Path) -> float:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
        except OSError:
            continue
    return round(total / 1024 / 1024, 2)


def _started(ws: Path) -> str:
    p = ws / "work" / "session.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return str(d.get("started_at") or "")
    except (OSError, ValueError):
        return ""


def _report(ws: Path) -> tuple[bool, str]:
    has = any((ws / "artifacts").glob("*.md")) if (ws / "artifacts").is_dir() else False
    verdict = ""
    try:
        d = json.loads((ws / "work" / "verdict.json").read_text(encoding="utf-8"))
        verdict = "通过" if d.get("passed") else "不通过"
    except (OSError, ValueError):
        pass
    return has, verdict


def items(research: Path) -> list[Item]:
    """列出研究工作区（按开始时间倒序）。跳过 .trash / .archive 等隐藏目录。"""
    if not research.is_dir():
        return []
    out: list[Item] = []
    for ws in sorted(research.iterdir(), reverse=True):
        if not ws.is_dir() or ws.name.startswith("."):
            continue
        has, verdict = _report(ws)
        out.append(Item(slug=ws.name, workspace=str(ws), started_at=_started(ws),
                        has_report=has, verdict=verdict, size_mb=_size_mb(ws)))
    out.sort(key=lambda x: x.started_at, reverse=True)
    return out


def plan(research: Path, *, keep: int = 20, older_than_days: int = 30,
         now: float | None = None) -> list[Item]:
    """标出哪些会被归档：**排名在 keep 之外**且**开始时间早于 older_than_days 天前**。"""
    now = time.time() if now is None else now
    cutoff = now - max(0, older_than_days) * 86400
    out = items(research)
    for i, it in enumerate(out):
        if i < max(0, keep):
            it.action = "keep"
            continue
        ts = 0.0
        try:
            ts = time.mktime(time.strptime(it.started_at[:19], "%Y-%m-%dT%H:%M:%S")) if it.started_at else 0.0
        except ValueError:
            ts = 0.0
        # 没有开始时间的（手工建的工作区）按「不知道多老」处理——不动它
        it.action = "archive" if (ts and ts < cutoff) else "keep"
    return out


def apply(research: Path, planned: list[Item], *, dry_run: bool = True) -> dict:
    """按计划归档。返回 {archived: [...], kept: n, archive_dir: str}。"""
    todo = [x for x in planned if x.action == "archive"]
    if dry_run:
        return {"dry_run": True, "archived": [asdict(x) for x in todo],
                "kept": sum(1 for x in planned if x.action == "keep"), "archive_dir": ""}
    if not todo:
        return {"dry_run": False, "archived": [], "kept": len(planned), "archive_dir": ""}
    dest_root = research / ARCHIVE_DIR / time.strftime("%Y%m%d-%H%M%S")
    dest_root.mkdir(parents=True, exist_ok=True)
    done = []
    for it in todo:
        src = Path(it.workspace)
        if not src.is_dir():
            continue
        dest = dest_root / src.name
        os.replace(src, dest)
        done.append(it.slug)
    return {"dry_run": False, "archived": done,
            "kept": sum(1 for x in planned if x.action == "keep"), "archive_dir": str(dest_root)}


def render(planned: list[Item], result: dict | None = None) -> str:
    lines = []
    for it in planned:
        mark = "归档" if it.action == "archive" else "保留"
        flag = "研报" if it.has_report else "—"
        lines.append(f"[{mark}] {it.slug:44s} {it.started_at:19s} {flag} {it.verdict or '—':4s} {it.size_mb:7.2f} MB")
    n_arc = sum(1 for x in planned if x.action == "archive")
    mb = sum(x.size_mb for x in planned if x.action == "archive")
    lines.append("")
    lines.append(f"共 {len(planned)} 个工作区：归档 {n_arc} 个（{mb:.1f} MB），保留 {len(planned) - n_arc} 个")
    if result and result.get("archive_dir"):
        lines.append(f"已移到 {result['archive_dir']}")
    if result and result.get("dry_run") and n_arc:
        lines.append("这是预演（--dry-run）；确认后加 --apply 才会真的动")
    return "\n".join(lines)
