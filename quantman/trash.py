"""回收站：文件与数据集的删除一律先进这里，能恢复、能看清是从哪删的。

<数据根>/.trash/<区域>/<时间戳>-<名字>/ 里放被删的东西（就叫 item）和一份 manifest.json（原路径、删除时间、大小、
是文件还是目录）。恢复就是按 manifest 搬回原处（原处已经有东西时不覆盖）。清空回收站是另一个显式动作（purge）。

研究运行另有一个回收站（research/.trash，见删除研究记录的接口），这里不管它。
数据根里这几个顶梁柱目录不许整个删（数据区、研究区、任务书、回收站自己）——要清理里面的东西请点到具体文件。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

AREA_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
# 回收站里实际会出现的区域 → 那个目录的名字。建目录只用这里的常量：区域名是从调用方传来的，只拿它查表，不拿它拼路径
AREA_DIRS = {"data": "data", "research": "research", "sessions": "sessions"}
PROTECTED = {"data", "research", "tasks", ".trash", "bench", "workspace", "engine_home", "var"}


class TrashError(ValueError):
    """这次删除或恢复做不了：说清原因，不动文件。"""


def root(home: Path | str) -> Path:
    return Path(home).expanduser() / ".trash"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _under(root: str) -> str:
    """``root`` 之下的路径共有的前缀：根目录本身加路径分隔符（根目录自己不算在其内）。"""
    return root if root.endswith(os.sep) else root + os.sep


def size_of(target: Path) -> int:
    if target.is_symlink():
        return 0
    if target.is_file():
        return target.stat().st_size
    total = 0
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()]
        for fn in filenames:
            p = Path(dirpath) / fn
            if not p.is_symlink():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    return total


def put(home: Path | str, area: str, target: Path, *, rel: str) -> dict[str, Any]:
    """把 target（数据根下的文件或目录）移进回收站。rel 是它相对数据根的路径（恢复时用）。

    路径核对分三步，全在碰文件系统之前：① 按字面看它在数据根之下；② 取真实位置，与「数据根的真实位置 + 同样的相对路径」
    逐字对账——``..``、自己或途中的目录是符号链接、被指到别处的，都对不上账；③ 真实位置必须还在数据根的真实位置之下。
    数据根本身带着符号链接没关系（两边都按它的真实位置比）。
    """
    if not AREA_RE.match(area):
        raise TrashError(f"区域名不对：{area!r}")
    area_dir = AREA_DIRS.get(area)
    if area_dir is None:
        raise TrashError(f"区域 {area!r} 没有回收站目录（有的是：{'、'.join(sorted(AREA_DIRS))}）")
    home_abs = os.path.abspath(os.path.expanduser(str(home)))
    raw = os.path.abspath(os.path.expanduser(str(target)))
    if not raw.startswith(_under(home_abs)):
        raise TrashError(f"要删的东西不在数据根里：{rel}")
    base = os.path.realpath(home_abs)
    real = os.path.realpath(raw)
    if real != os.path.join(base, raw[len(home_abs) + len(os.sep):]) or not os.path.exists(real):
        raise TrashError(f"要删的东西不存在，或是符号链接 / 隔着符号链接：{rel}")
    if not real.startswith(_under(base)):
        raise TrashError(f"要删的东西不在数据根里：{rel}")
    if os.path.dirname(real) == base and os.path.basename(real) in PROTECTED:
        raise TrashError(f"{rel} 是数据根的顶梁柱目录，不整个删：要清理请点到里面的具体文件")
    target = Path(real)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    trash_dir = Path(base) / ".trash" / area_dir
    entry = trash_dir / f"{stamp}-{target.name}"
    n = 0
    while entry.exists():
        n += 1
        entry = trash_dir / f"{stamp}-{target.name}-{n}"
    entry.mkdir(parents=True)
    size = size_of(target)
    manifest = {"id": f"{area}/{entry.name}", "area": area, "original": rel, "deleted_at": _now(),
                "kind": "dir" if target.is_dir() else "file", "size": size}
    try:
        os.rename(target, entry / "item")          # 同一个文件系统里是原子的；跨文件系统才走复制
    except OSError:
        shutil.move(str(target), str(entry / "item"))
    (entry / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def _manifests(home: Path | str, area: str | None) -> list[tuple[Path, dict[str, Any]]]:
    out = []
    base = root(home)
    for areas in sorted(p for p in base.iterdir() if p.is_dir()) if base.is_dir() else []:
        if area and areas.name != area:
            continue
        for entry in sorted(p for p in areas.iterdir() if p.is_dir()):
            try:
                data = json.loads((entry / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict) and data.get("id") and (entry / "item").exists():
                out.append((entry, data))
    return out


def list_items(home: Path | str, area: str | None = None) -> list[dict[str, Any]]:
    """回收站里的东西，按删除时间新的在前。"""
    rows = [dict(m) for _entry, m in _manifests(home, area)]
    rows.sort(key=lambda m: str(m.get("deleted_at")), reverse=True)
    return rows


def _entry(home: Path, item_id: str) -> tuple[Path, dict[str, Any]]:
    area, _, name = str(item_id).partition("/")
    if not area or not name or "/" in name or not AREA_RE.match(area) or name.startswith("."):
        raise TrashError(f"回收站条目的编号不对：{item_id!r}（形如 区域/时间戳-名字）")
    for entry, manifest in _manifests(home, area):
        if entry.name == name:
            return entry, manifest
    raise TrashError(f"回收站里没有 {item_id}")


def restore(home: Path | str, item_id: str) -> Path:
    """搬回原处。原处已经有东西时不覆盖（两个都留着，由人决定）。"""
    home = Path(home).expanduser()
    entry, manifest = _entry(home, item_id)
    dest = home / str(manifest["original"])
    if dest.exists() or dest.is_symlink():
        raise TrashError(f"原来的位置已经有东西了（{manifest['original']}）：不覆盖；要恢复请先把它挪开")
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.rename(entry / "item", dest)
    shutil.rmtree(entry, ignore_errors=True)
    return dest


def purge(home: Path | str, item_id: str) -> int:
    """真的删掉回收站里的一个条目（不可恢复）。只由显式动作调用。返回腾出的字节数。"""
    home = Path(home).expanduser()
    entry, manifest = _entry(home, item_id)
    size = size_of(entry / "item")
    shutil.rmtree(entry)
    return size
