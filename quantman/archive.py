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

import hashlib
import json
import os
import tarfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ARCHIVE_DIR = ".archive"
# 导出包默认不带的文件名——按名字在整个工作区里认（任意层级）：导出包会被拷走、发给别人，密钥文件不该跟着走
SECRET_FILES = ("secrets.yaml",)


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
    from .sessions import recorded_verdict

    has = any((ws / "artifacts").glob("*.md")) if (ws / "artifacts").is_dir() else False
    # 与 gate check / sessions 同一份记录、同一个读法（verdict.json 的键是 verdict: pass | fail）。
    # 此前这里读的是文件里并不存在的 passed 键：所有研究在 archive list 里都显示「不通过」，
    # 同一时刻 gate check 与 sessions 都是「通过」（2026-12-24 终验复验 F2-cli-N1）
    verdict, _at = recorded_verdict(ws)
    return has, verdict.split("（", 1)[0]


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


# ------------------------------------------------------------------ 导出与释放：归档只搬不删，磁盘并不回收
def dir_digest(ws: Path) -> dict[str, str]:
    """目录内每个文件的 sha256（相对路径 → 哈希）。导出清单与释放前的核对都用它。"""
    out: dict[str, str] = {}
    for p in sorted(ws.rglob("*")):
        if p.is_file() and not p.is_symlink():
            h = hashlib.sha256()
            with p.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            out[str(p.relative_to(ws))] = h.hexdigest()
    return out


def archived(research: Path) -> list[Path]:
    root = research / ARCHIVE_DIR
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("*/*") if p.is_dir())


def secret_files(ws: Path) -> list[str]:
    """工作区里各层级的密钥文件（相对路径，写法与 :func:`dir_digest` 的键一致，按路径排序）。

    按文件名认、不看类型：``work/secrets.yaml``、更深一层的、叫这个名字的符号链接一样不带——此前只剔除工作区
    顶层那一份，挪进 ``work/`` 的密钥照常进包（2026-12-22 实测）。
    """
    return sorted(str(p.relative_to(ws)) for p in ws.rglob("*") if p.name in SECRET_FILES)


def export(ws: Path, out_dir: Path, *, when: str = "", include_secrets: bool = False) -> dict:
    """把一个（已归档的）工作区打成 tar.gz + 清单（每个文件的 sha256）。

    缺省不带 ``SECRET_FILES``（工作区里**任意层级**的 ``secrets.yaml``，见 :func:`secret_files`）：导出包会被拷走、发给别人。
    清单里 ``excluded`` 记下没带的（相对路径），:func:`purge_plan` 核对时同样跳过它们。返回 {archive, manifest, files, excluded, size_mb}。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = when or time.strftime("%Y%m%d-%H%M%S")
    base = out_dir / f"{ws.name}-{stamp}"
    excluded = [] if include_secrets else secret_files(ws)
    digest = dir_digest(ws)
    for name in excluded:
        digest.pop(name, None)

    def _keep(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
        # 按成员的文件名认（任意层级，不看类型）：目录成员被剔除时整棵子树都不进包；.lock 是引擎的锁文件。
        # --include-secrets 时密钥文件照常进包（冷备份）
        if ti.name.endswith(".lock") or (not include_secrets and ti.name.rpartition("/")[2] in SECRET_FILES):
            return None
        return ti

    with tarfile.open(base.with_suffix(".tar.gz"), "w:gz") as tf:
        tf.add(ws, arcname=ws.name, filter=_keep)
    manifest = {"slug": ws.name, "exported_at": stamp, "source": str(ws), "files": digest,
                "excluded": excluded, "archive": base.with_suffix(".tar.gz").name}
    base.with_suffix(".manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    size = base.with_suffix(".tar.gz").stat().st_size
    with base.with_suffix(".tar.gz.sha256").open("w", encoding="utf-8") as fh:
        h = hashlib.sha256()
        with base.with_suffix(".tar.gz").open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        fh.write(f"{h.hexdigest()}  {base.with_suffix('.tar.gz').name}\n")
    return {"archive": str(base.with_suffix(".tar.gz")), "manifest": str(base.with_suffix(".manifest.json")),
            "files": len(digest), "excluded": excluded, "size_mb": round(size / 1048576, 2)}


def export_all(research: Path, out_dir: Path, *, only_archived: bool = True,
               include_secrets: bool = False) -> list[dict]:
    """导出全部已归档的工作区（``only_archived=False`` 连未归档的一起）；缺省不带各工作区的 ``secrets.yaml``。"""
    items = archived(research) if only_archived else [p for p in research.iterdir() if p.is_dir() and not p.name.startswith(".")]
    return [export(ws, out_dir, include_secrets=include_secrets) for ws in items]


def _exported_manifests(out_dir: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for p in sorted(out_dir.glob("*.manifest.json")) if out_dir.is_dir() else []:
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.setdefault(str(m.get("source")), []).append(m)
    return out


def purge_plan(research: Path, out_dir: Path) -> list[dict]:
    """哪些归档可以真的删了：有导出、导出清单与当前内容逐文件一致、导出包本身还在。缺省只给计划。"""
    manifests = _exported_manifests(out_dir)
    plan = []
    for ws in archived(research):
        row = {"slug": ws.name, "workspace": str(ws), "ok": False, "why": "", "size_mb": _size_mb(ws)}
        ms = manifests.get(str(ws))
        if not ms:
            row["why"] = "没有导出"
        else:
            m = ms[-1]
            tgz = out_dir / str(m.get("archive"))
            if not tgz.is_file():
                row["why"] = "导出包不在了"
            elif m.get("files") != {k: v for k, v in dir_digest(ws).items() if k not in (m.get("excluded") or [])}:
                row["why"] = "导出之后归档内容变过（或不完整）"
            else:
                row.update(ok=True, why=f"导出包 {tgz.name}", export=str(tgz))
        plan.append(row)
    return plan


def purge(research: Path, out_dir: Path, plan: list[dict] | None = None, *, apply: bool = False) -> dict:
    """真的删掉「导出核对得上」的归档目录。这是整个产品里唯一会真删研究产物的地方：
    必须同时满足——在归档区、有导出、清单逐文件一致、显式 ``apply``（命令行还要 ``--yes``）。"""
    plan = plan if plan is not None else purge_plan(research, out_dir)
    todo = [x for x in plan if x["ok"]]
    if not apply:
        return {"dry_run": True, "deleted": [], "kept": len(plan) - len(todo), "would_delete": [x["slug"] for x in todo],
                "freed_mb": round(sum(x["size_mb"] for x in todo), 2)}
    import shutil

    deleted = []
    for x in todo:
        shutil.rmtree(x["workspace"])
        deleted.append(x["slug"])
    for parent in sorted({Path(x["workspace"]).parent for x in todo}):
        if parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
    return {"dry_run": False, "deleted": deleted, "kept": len(plan) - len(todo), "would_delete": deleted,
            "freed_mb": round(sum(x["size_mb"] for x in todo), 2)}


def _size_mb(p: Path) -> float:
    return round(sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink()) / 1048576, 2)


def render_purge(plan: list[dict], result: dict) -> str:
    lines = []
    for x in plan:
        lines.append(f"[{'可释放' if x['ok'] else '保留'}] {x['slug']:44s} {x['size_mb']:8.2f} MB  {x['why']}")
    if result.get("dry_run"):
        lines.append(f"\n预演：可释放 {len(result['would_delete'])} 个归档（{result['freed_mb']:.1f} MB）——加 --apply --yes 才会真的删")
    else:
        lines.append(f"\n已删除 {len(result['deleted'])} 个归档，释放约 {result['freed_mb']:.1f} MB（导出包保留）")
    return "\n".join(lines)
