"""全局文件索引：跨研究运行、会话、数据区、任务书统一检索与预览，能下载、能删（进回收站、可恢复）、能上传到数据区、能看占用。

为什么要它：此前文件只能在一个研究运行的详情页里看；会话上传的文件、数据根里的数据、任务书各在各处——
「那个 CSV 放哪了」「哪次研究把磁盘占满了」没有一个地方能回答。

**读取面是白名单，不是「整个数据根」**（与 dashboard 原有的文件读取面同一口径，见 quantman/research_files.py）：

  研究产物  research/<工作区>/   artifacts/、notes/、work/ 里的数据文件、attestations.json
  会话文件  workspace/<会话>/    artifacts/（交付物）、inputs/（用户上传的）
  数据      data/                开源日线、期权、用户文件与缓存；下载任务目录（data/jobs）不在这里管
  任务书    tasks/               只读

系统目录（engine_home、var、profiles、prompts、skills、bench）、配置与密钥文件、隐藏文件、符号链接一律不索引、不提供下载。
删除一律移进回收站（quantman.trash），在跑的研究不删；数据区里开源日线与期权按数据集整体删（不拆分片），
走数据集目录那套规则（quantman.datasets）。
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

from . import trash as _trash_module
from .paths import data_root
from .trash import TrashError

AREAS: dict[str, dict[str, Any]] = {
    "research": {"label": "研究产物", "dir": "research", "deletable": True},
    "sessions": {"label": "会话文件", "dir": "workspace", "deletable": True},
    "data": {"label": "数据", "dir": "data", "deletable": True},
    "tasks": {"label": "任务书", "dir": "tasks", "deletable": False},
}
RESEARCH_GROUPS = ("artifacts", "notes", "work")
SESSION_GROUPS = ("artifacts", "inputs")
DATA_SUFFIXES = {".csv", ".tsv", ".json", ".parquet", ".xlsx", ".txt", ".md", ".html", ".png", ".jpg", ".jpeg", ".gif",
                 ".svg", ".webp", ".pdf"}
WORK_SKIP_NAMES = {"session.json"}
NEVER_NAMES = {"config.yaml", "secrets.yaml", ".env"}
NEVER_SUFFIXES = {".key", ".pem", ".p12"}
SKIP_DIRS = {"node_modules", "__pycache__", ".ruff_cache", ".pytest_cache", ".mypy_cache", ".git", ".venv", "venv",
             "logs", ".agent", ".claude", ".loadn", ".helmopc", "jobs"}
DATASET_DIRS = ("open", "options")
MAX_PER_AREA = 20000
MAX_DEPTH = 14
WALK_BUDGET_S = 20.0
UPLOAD_DIR = "uploads"
MAX_UPLOAD_BYTES = 500 * 1024 * 1024
NAME_RE = re.compile(r"^[^/\\\x00]{1,120}$")
LEGACY_PREFIX = "research-legacy/"
# import 进数据区后哪些格式会出现在数据集总目录里：与 quantman.lab.datasets.FILE_SUFFIXES 同值
# （那边要数值栈，这里不 import 它；用例 test_catalog_formats_match_the_dataset_catalog 守着两头一致）
CATALOG_FORMATS = frozenset({".parquet", ".csv", ".tsv"})


class FileError(ValueError):
    """这个文件看不了、下不了或删不了：说清原因，不动文件。"""


def _home(home: Path | str | None) -> Path:
    return Path(home or data_root()).expanduser()


def area_root(home: Path | str | None, area: str) -> Path:
    if area not in AREAS:
        raise FileError(f"没有这个区域：{area!r}（有：{'、'.join(AREAS)}）")
    return _home(home) / AREAS[area]["dir"]


def _parts(rel: str) -> list[str] | None:
    """相对路径拆成逐段都干净的列表；任何一段不该出现就返回 None（路径穿越、隐藏文件、反斜杠、空段）。"""
    parts = str(rel).split("/")
    if not parts or any(p in ("", ".", "..") or p.startswith(".") or "\\" in p or "\x00" in p for p in parts):
        return None
    return parts


def _forbidden(name: str) -> bool:
    return name in NEVER_NAMES or name.endswith(tuple(NEVER_SUFFIXES)) or name.startswith(".env.")


def _walk(base: Path, budget: list[float], depth: int = 0) -> list[tuple[str, Path, os.stat_result]]:
    """base 下的普通文件（不跟符号链接、跳过隐藏与系统目录），第一个值是相对 base 的路径；超过条数、深度或时间就停。"""
    out: list[tuple[str, Path, os.stat_result]] = []
    if not base.is_dir() or base.is_symlink() or depth > MAX_DEPTH:
        return out
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for name in names:
        if len(out) >= MAX_PER_AREA or time.monotonic() > budget[0]:
            break
        if name.startswith(".") or name in SKIP_DIRS:
            continue
        p = base / name
        try:
            st = p.lstat()
        except OSError:
            continue
        if os.path.isdir(p) and not p.is_symlink():
            out += [(f"{name}/{sub}", q, s) for sub, q, s in _walk(p, budget, depth + 1)]
        elif os.path.isfile(p) and not p.is_symlink():
            out.append((name, p, st))
    return out


def _entry(area: str, rel: str, st: os.stat_result, *, ws: str = "", group: str = "", why: str = "") -> dict[str, Any]:
    p = Path(rel)
    if not AREAS[area]["deletable"]:
        why = why or f"{AREAS[area]['label']}只读"
    deletable = bool(AREAS[area]["deletable"]) and not why
    return {"area": area, "path": rel, "name": p.name, "ws": ws, "group": group, "ext": p.suffix.lower().lstrip("."),
            "size": int(st.st_size), "mtime": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(st.st_mtime)),
            "deletable": deletable, "why": why}


def index(home: Path | str | None, area: str) -> dict[str, Any]:
    """一个区域里的全部可索引文件；没列全时 truncated 为真。"""
    root = area_root(home, area)
    budget = [time.monotonic() + WALK_BUDGET_S]
    items: list[dict[str, Any]] = []
    if area in ("research", "sessions"):
        groups = RESEARCH_GROUPS if area == "research" else SESSION_GROUPS
        spaces = sorted((p for p in root.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")),
                        key=lambda p: p.name) if root.is_dir() else []
        for ws in spaces:
            for group in groups:
                for sub, p, st in _walk(ws / group, budget):
                    if area == "research" and group == "work" and (p.suffix.lower() not in DATA_SUFFIXES or p.name in WORK_SKIP_NAMES):
                        continue          # work/ 里只认数据文件：会话记账、事件流、日志不是给人看的文件
                    if _forbidden(p.name):
                        continue
                    items.append(_entry(area, f"{ws.name}/{group}/{sub}", st, ws=ws.name, group=group))
            att = ws / "attestations.json"
            if area == "research" and att.is_file() and not att.is_symlink():
                items.append(_entry(area, f"{ws.name}/attestations.json", att.stat(), ws=ws.name, group="attestations"))
    else:
        for sub, p, st in _walk(root, budget):
            if _forbidden(p.name):
                continue
            why = "开源日线与期权按数据集整体删（quantman data remove），不拆分片" \
                if area == "data" and sub.split("/")[0] in DATASET_DIRS and sub.count("/") >= 2 else ""
            items.append(_entry(area, sub, st, group=sub.split("/")[0], why=why))
    items.sort(key=lambda e: (e["mtime"], e["path"]), reverse=True)
    truncated = len(items) >= MAX_PER_AREA or time.monotonic() > budget[0]
    return {"area": area, "label": AREAS[area]["label"], "items": items[:MAX_PER_AREA], "count": min(len(items), MAX_PER_AREA),
            "truncated": truncated}


def list_files(home: Path | str | None = None, *, area: str | None = None, q: str = "", ext: str = "", ws: str = "",
               group: str = "", limit: int = 100, offset: int = 0, sort: str = "mtime") -> dict[str, Any]:
    """跨区域（或指定一个区域）检索：关键字（路径里的子串，不分大小写）、扩展名、工作区 / 会话、分组；分页。"""
    if sort not in ("mtime", "size", "name"):
        raise FileError("sort 须是 mtime / size / name")
    areas = [area] if area else list(AREAS)
    needle, want_ext = q.strip().lower(), ext.strip().lower().lstrip(".")
    hits: list[dict[str, Any]] = []
    truncated: list[str] = []
    total_bytes = 0
    for name in areas:
        block = index(home, name)
        if block["truncated"]:
            truncated.append(name)
        for e in block["items"]:
            total_bytes += int(e["size"])
            if needle and needle not in e["path"].lower():
                continue
            if want_ext and e["ext"] != want_ext:
                continue
            if ws and e["ws"] != ws:
                continue
            if group and e["group"] != group:
                continue
            hits.append(e)
    reverse = sort != "name"
    hits.sort(key=lambda e: (e[sort], e["path"]), reverse=reverse)
    offset = max(0, int(offset))
    limit = max(1, min(int(limit), 1000))
    return {"total": len(hits), "items": hits[offset:offset + limit], "offset": offset, "limit": limit,
            "truncated": truncated, "indexed_bytes": total_bytes}


def usage(home: Path | str | None = None, top: int = 10) -> dict[str, Any]:
    """各区域占多少、最大的几个工作区 / 会话、最大的几个文件。"""
    areas: dict[str, Any] = {}
    by_ws: dict[str, dict[str, Any]] = {}
    biggest: list[dict[str, Any]] = []
    for name in AREAS:
        block = index(home, name)
        areas[name] = {"label": block["label"], "files": block["count"], "bytes": sum(int(e["size"]) for e in block["items"]),
                       "truncated": block["truncated"]}
        for e in block["items"]:
            if e["ws"]:
                slot = by_ws.setdefault(f"{name}/{e['ws']}", {"area": name, "ws": e["ws"], "files": 0, "bytes": 0})
                slot["files"] += 1
                slot["bytes"] += int(e["size"])
            biggest.append({"area": name, "path": e["path"], "size": int(e["size"]), "mtime": e["mtime"]})
    top = max(1, min(int(top), 100))
    biggest.sort(key=lambda e: e["size"], reverse=True)
    return {"areas": areas,
            "biggest_workspaces": sorted(by_ws.values(), key=lambda w: w["bytes"], reverse=True)[:top],
            "biggest_files": biggest[:top]}


def resolve(home: Path | str | None, area: str, rel: str) -> Path:
    """区域 + 相对路径 → 磁盘上的文件。只认白名单里的位置，并且逐段核对（符号链接、路径穿越、隐藏文件都过不了）。"""
    parts = _parts(rel)
    if not parts:
        raise FileError(f"路径不对：{rel!r}")
    root = area_root(home, area)
    if area in ("research", "sessions"):
        groups = RESEARCH_GROUPS if area == "research" else SESSION_GROUPS
        if area == "research" and len(parts) == 2 and parts[1] == "attestations.json":
            pass
        elif len(parts) < 3 or parts[1] not in groups:
            raise FileError(f"{AREAS[area]['label']}只开放 {'、'.join(groups)}"
                            + (" 与 attestations.json" if area == "research" else ""))
        elif area == "research" and parts[1] == "work":
            name = parts[-1]
            if Path(name).suffix.lower() not in DATA_SUFFIXES or name in WORK_SKIP_NAMES:
                raise FileError("work/ 里只开放数据文件（表格、JSON、图片、文本）")
    if _forbidden(parts[-1]) or any(p in SKIP_DIRS for p in parts[:-1]):
        raise FileError("这个位置不开放")
    path = root.joinpath(*parts)
    if path.is_symlink():
        raise FileError(f"这个文件是符号链接：{rel!r}")
    if not path.is_file():
        raise FileError(f"没有这个文件：{rel!r}")
    try:
        inside = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError as e:
        raise FileError(f"这个文件不在 {AREAS[area]['label']}里（隔着符号链接，或被挪走了）：{rel!r}") from e
    if inside != "/".join(parts):
        raise FileError(f"这个文件隔着符号链接：{rel!r}")
    return path


def _research_running(slug: str) -> bool:
    from .api import _ws_running

    return bool(_ws_running(slug))


def _is_there(home: Path | str | None, area: str, rel: str) -> bool:
    """这个相对路径在区域根下有没有东西（普通文件，或符号链接——后者留给 resolve 逐项点名）。只回答「在不在」，
    白名单、隐藏文件、符号链接仍由 resolve 核对。"""
    parts = _parts(rel)
    if not parts:
        return False
    p = area_root(home, area).joinpath(*parts)
    return p.is_symlink() or p.is_file()


def delete(home: Path | str | None, items: list[dict[str, str]]) -> dict[str, Any]:
    """删一批文件：能删的进回收站，不能删的逐条说原因（不动它）。数据区走数据集目录的规则。"""
    home = _home(home)
    moved, refused = [], []
    for item in items:
        area, rel = str(item.get("area") or ""), str(item.get("path") or "")
        try:
            if area not in AREAS:
                raise FileError(f"没有这个区域：{area!r}")
            if not AREAS[area]["deletable"]:
                raise FileError(f"{AREAS[area]['label']}只读")
            parts = _parts(rel)
            if not parts:
                raise FileError(f"路径不对：{rel!r}")
            if area == "data":
                from . import datasets

                head = parts[0]
                if head in DATASET_DIRS and len(parts) > 2:
                    raise FileError("开源日线与期权按数据集整体删（quantman data remove），不拆分片")
                if head == "open":
                    dataset_id = f"open:{parts[1]}"                       # 整个市场目录是一个数据集
                elif head == "options":
                    dataset_id = f"options:{Path(parts[1]).stem}"
                else:
                    dataset_id = "file:" + "/".join(parts)
                manifest = datasets.remove(home, dataset_id)
                moved.append({"area": area, "path": rel, "trash": manifest["id"]})
                continue
            if not _is_there(home, area, rel):
                # 先说没这个文件，再说白名单：此前不存在的路径报的是「只开放 artifacts、notes、work…」
                raise FileError(f"没有这个文件：{rel!r}")
            target = resolve(home, area, rel)
            entry = next((e for e in index(home, area)["items"] if e["path"] == rel), None)
            if entry is None or not entry["deletable"]:
                raise FileError(entry["why"] if entry else "这个文件不在可删的范围里")
            if area == "research" and _research_running(parts[0]):
                raise FileError(f"研究 {parts[0]} 还在跑：先取消再删")
            manifest = _trash_module.put(home, area, target, rel=f"{AREAS[area]['dir']}/{rel}")
            moved.append({"area": area, "path": rel, "trash": manifest["id"]})
        except (FileError, TrashError, ValueError) as e:
            refused.append({"area": area, "path": rel, "reason": str(e)})
    return {"moved": moved, "refused": refused}


def upload(home: Path | str | None, filename: str, data: bytes) -> dict[str, Any]:
    """把一个文件放进数据区（data/uploads/）：放进来的 CSV / TSV / parquet（CATALOG_FORMATS）会出现在数据集总目录里，
    别的格式只落在数据区。不覆盖已有的同名文件。"""
    home = _home(home)
    name = Path(str(filename).replace("\\", "/")).name.strip()
    if not name or not NAME_RE.match(name) or name.startswith(".") or _forbidden(name):
        raise FileError(f"文件名不行：{filename!r}")
    if Path(name).suffix.lower() not in DATA_SUFFIXES:
        raise FileError(f"只收这些格式：{'、'.join(sorted(DATA_SUFFIXES))}")
    if len(data) > MAX_UPLOAD_BYTES:
        raise FileError(f"文件太大（上限 {MAX_UPLOAD_BYTES // 1024 // 1024} MB）")
    if not data:
        raise FileError("文件是空的")
    dest = area_root(home, "data") / UPLOAD_DIR / name
    if dest.exists() or dest.is_symlink():
        raise FileError(f"data/{UPLOAD_DIR}/ 里已经有 {name}：不覆盖，换个名字再传")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return _entry("data", f"{UPLOAD_DIR}/{name}", dest.stat(), group=UPLOAD_DIR)


def trash_list(home: Path | str | None = None) -> list[dict[str, Any]]:
    """回收站：新式的（能按编号恢复）与研究区旧式的（research/.trash，只能手工挪回）都列出来。"""
    home = _home(home)
    rows = [dict(m) for m in _trash_module.list_items(home)]
    legacy = home / "research" / ".trash"
    for p in sorted((x for x in legacy.iterdir() if x.is_dir() and not x.is_symlink()), key=lambda x: x.name, reverse=True) \
            if legacy.is_dir() else []:
        rows.append({"id": f"{LEGACY_PREFIX}{p.name}", "area": "research", "original": f"research/{p.name}",
                     "deleted_at": "", "kind": "dir", "size": _trash_module.size_of(p), "legacy": True})
    rows.sort(key=lambda m: str(m.get("deleted_at") or ""), reverse=True)
    return rows


def purge(home: Path | str | None, item_id: str) -> int:
    """真的删掉回收站里的一个条目（不可恢复）。只由显式动作调用；旧式研究回收站不在这里删。返回腾出的字节数。"""
    if str(item_id).startswith(LEGACY_PREFIX):
        raise FileError("这是旧式回收站里的整次研究（research/.trash/<名字>）：要清掉请直接删那个目录")
    try:
        return _trash_module.purge(_home(home), str(item_id))
    except TrashError as e:
        raise FileError(str(e)) from e


def restore(home: Path | str | None, item_id: str) -> Path:
    if str(item_id).startswith(LEGACY_PREFIX):
        raise FileError("这是旧式回收站里的整次研究（research/.trash/<名字>）：要捞回就把它挪回 research/ 下")
    try:
        return _trash_module.restore(_home(home), str(item_id))
    except TrashError as e:
        raise FileError(str(e)) from e
