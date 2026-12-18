"""研究工作区的产物读取（只读、白名单子树）：dashboard 预览 ``quantman task run`` 落下的研报、图表与复核意见。

研究工作区（``<数据根>/research/<slug>/``）是命令行研究的落点，不是控制面的会话——控制面的产物接口
只扫会话工作区的 ``artifacts/``，管不到它。这里只放行 ``artifacts/`` 与 ``notes/`` 两个子树和顶层
``attestations.json``；逐级解析后必须仍落在白名单子树内（符号链接逃逸一律拒，子树根本身是符号链接也拒），
单文件有大小上限。Markdown 预览经 loadn 的导出器转成消毒过的自包含 HTML，但图片内联由本模块按白名单
先做一遍——导出器自带的内联不设边界。
"""
from __future__ import annotations

import base64
import os
import re
from pathlib import Path

ALLOWED_ROOTS = ("artifacts", "notes")
# 数值序列的可读面：work/ 里是研究员落下的中间结果（净值、IC、拟合曲线……），dashboard 据此画图。
# 只读、只认 .csv，路径穿越与符号链接的判定与产物读取同一套。
SERIES_ROOTS = ("artifacts", "notes", "work")
MAX_SERIES_ROWS = 5000
MAX_SERIES_COLS = 12
MAX_SERIES_BYTES = 4 * 1024 * 1024
ALLOWED_FILES = ("attestations.json",)
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_MD_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_INLINE_IMAGE_BYTES = 20 * 1024 * 1024
MAX_FILES = 200

_IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_URL_LIKE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_IMAGE_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif", ".webp": "webp",
                ".svg": "svg+xml"}
_TYPES = {".md": "text/markdown", ".markdown": "text/markdown", ".txt": "text/plain",
          ".log": "text/plain", ".csv": "text/csv", ".json": "application/json",
          ".yaml": "text/plain", ".yml": "text/plain", ".toml": "text/plain",
          ".py": "text/plain", ".sh": "text/plain", ".html": "text/plain", ".htm": "text/plain",
          ".svg": "image/svg+xml"}


class FileError(Exception):
    """带 HTTP 状态码的读取失败（文件过大 / 环境缺渲染器）。"""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def workspace(research_root: Path, slug: str) -> Path | None:
    """``research_root`` 的直接子目录；slug 含路径分隔符、指向别处或不是目录都算没有。"""
    if (not slug or len(slug) > 200 or slug in (".", "..")
            or any(c in slug for c in ("/", "\\", "\x00"))):
        return None
    # 解析后再核前缀（符号链接、``..`` 都在 realpath 之后现形）；对照的是「根目录 + 分隔符」，
    # 所以根目录自己与名字相近的兄弟目录都不算在其内。最后仍要求是根目录的直接子目录。
    root = os.path.realpath(research_root)
    ws = os.path.realpath(os.path.join(root, slug))
    if not ws.startswith(_under(root)):
        return None
    return Path(ws) if os.path.dirname(ws) == root and os.path.isdir(ws) else None


def _under(root: str) -> str:
    """``root`` 之下的路径共有的前缀：根目录本身加路径分隔符（根目录自己不算在其内）。"""
    return root if root.endswith(os.sep) else root + os.sep


def _parts(rel: str) -> list[str]:
    return [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]


def resolve(ws: Path, rel: str, roots: tuple[str, ...] = ALLOWED_ROOTS) -> Path | None:
    """白名单内的相对路径 → 真实文件；越界、缺失、目录、隐藏文件、符号链接逃逸一律 ``None``。

    可读面与 :func:`list_files` 的可见面一致：清单里不列的（隐藏文件、符号链接）这里也读不到。
    """
    parts = _parts(rel)
    if (not parts or any(p == ".." for p in parts) or any("\x00" in p for p in parts)
            or any(p.startswith(".") for p in parts)):
        return None
    top, rest = parts[0], parts[1:]
    if not ((top in ALLOWED_FILES and not rest) or (top in roots and rest)):
        return None
    # 解析后再核前缀：``..``、绝对路径、符号链接把路径指到别处，都在 realpath 之后现形
    home = os.path.realpath(ws)
    root = os.path.join(home, top)
    target = os.path.realpath(os.path.join(root, *rest))
    if not target.startswith(_under(home)):
        return None
    # 顶层白名单文件必须就是它本身（attestations.json -> secrets.yaml 这类符号链接拒）；
    # 子树根本身必须是工作区里的真实目录（notes -> /etc 这类符号链接整棵拒），目标仍在其下
    inside = (target == root if not rest
              else os.path.realpath(root) == root and target.startswith(_under(root)))
    if not inside or not os.path.isfile(target):
        return None
    return Path(target)


def content_type(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if "." + ext in _IMAGE_TYPES:
        return f"image/{_IMAGE_TYPES['.' + ext]}"
    return _TYPES.get("." + ext, "application/octet-stream")


def list_files(ws: Path) -> list[dict]:
    """白名单子树下的文件清单（路径相对工作区，POSIX 分隔）；隐藏文件与符号链接不列。"""
    out: list[dict] = []
    try:
        home = ws.resolve(strict=True)
    except (OSError, RuntimeError):
        return out
    for top in ALLOWED_ROOTS:
        base = ws / top
        try:
            root = base.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if root != home / top or not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                p = Path(dirpath) / name
                if name.startswith(".") or p.is_symlink() or not p.is_file():
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                rel = p.relative_to(home).as_posix()
                out.append({"path": rel, "size": st.st_size, "mtime": st.st_mtime,
                            "kind": kind_of(rel)})
    return out


def list_data_files(ws: Path) -> list[dict]:
    """工作区里可供预览/画图的数据文件（``work/`` 与 ``artifacts/`` 下的 csv/json，一层深）。

    产物清单（:func:`list_files`）刻意不扫 ``work/``——那里是脚本与事件流；但研究员把中间结果落成的
    CSV 恰恰是最该被看见的东西（净值、IC、拟合曲线），单独给一份清单。
    """
    out: list[dict] = []
    for top in ("work", "artifacts", "notes"):
        base = ws / top
        if not base.is_dir():
            continue
        for p in sorted(base.iterdir()):
            if not p.is_file() or p.is_symlink() or p.name.startswith("."):
                continue
            if p.suffix.lower() not in (".csv", ".json"):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            rel = p.relative_to(ws).as_posix()
            out.append({"path": rel, "size": st.st_size, "mtime": st.st_mtime, "kind": "csv" if p.suffix.lower() == ".csv" else "json"})
    return out


def read_series(ws: Path, rel: str) -> dict:
    """把一份 CSV 读成「列 + 行」给 dashboard 画图（只读、有行列上限、非数字列保留为标签）。

    只放行 ``artifacts/`` ``notes/`` ``work/`` 三个子树下的 ``.csv``。第一列若是日期/整数/浮点，
    作为 x 轴；其余列里能转数字的才当序列，转不了的（比如代码列）保留为文本。
    """
    path = resolve(ws, rel, roots=SERIES_ROOTS)
    if path is None or path.suffix.lower() != ".csv":
        raise FileError(404, "没有这个数据文件（只放行 artifacts/ notes/ work/ 下的 .csv）")
    raw = read_bytes(path, cap=MAX_SERIES_BYTES).decode("utf-8-sig", errors="replace")
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    if len(lines) < 2:
        raise FileError(422, "CSV 至少要有表头和一行数据")
    import csv as _csv
    rows = list(_csv.reader(lines[: MAX_SERIES_ROWS + 1]))
    header = [h.strip() for h in rows[0]][:MAX_SERIES_COLS]
    body = [r[:MAX_SERIES_COLS] for r in rows[1:] if len(r) == len(rows[0])]
    if not body:
        raise FileError(422, "CSV 没有数据行")
    # 逐列判定：全列可转数字 → 数值列；否则当文本
    numeric = []
    for i in range(len(header)):
        ok = True
        for r in body:
            v = r[i].strip() if i < len(r) else ""
            if v == "":
                continue
            try:
                float(v.replace(",", ""))
            except ValueError:
                ok = False
                break
        numeric.append(ok)
    out_rows = []
    for r in body:
        out_rows.append([float(r[i].replace(",", "")) if numeric[i] and r[i].strip() != "" else
                         (r[i] if i < len(r) else "") for i in range(len(header))])
    return {"path": rel, "columns": header, "numeric": numeric, "rows": out_rows,
            "truncated": len(lines) - 1 > MAX_SERIES_ROWS}


def kind_of(rel: str) -> str:
    ext = "." + rel.rsplit(".", 1)[-1].lower() if "." in rel.rsplit("/", 1)[-1] else ""
    if ext in _IMAGE_TYPES:
        return "image"
    return {".md": "md", ".markdown": "md", ".csv": "csv", ".json": "json", ".txt": "txt",
            ".pdf": "pdf", ".docx": "docx", ".html": "html", ".htm": "html"}.get(ext, "other")


def read_bytes(path: Path, cap: int = MAX_FILE_BYTES) -> bytes:
    try:
        size = path.stat().st_size
    except OSError as e:
        raise FileError(404, "文件读不到") from e
    if size > cap:
        raise FileError(413, f"文件 {size // 1024} KB 超过预览上限 {cap // 1024} KB")
    try:
        with open(path, "rb") as f:
            data = f.read(cap + 1)
    except OSError as e:
        raise FileError(404, "文件读不到") from e
    if len(data) > cap:
        raise FileError(413, f"文件超过预览上限 {cap // 1024} KB")
    return data


def render_html(ws: Path, path: Path) -> str:
    """Markdown → 消毒过的自包含 HTML（控制面的导出器）。环境里没有渲染器时如实报 501。"""
    try:
        from .engine import exporter
        md_to_html = exporter("md_to_html")
    except ImportError as e:
        raise FileError(501, "当前环境没有 Markdown 渲染器") from e
    text = read_bytes(path, cap=MAX_MD_BYTES).decode("utf-8", errors="replace")
    return md_to_html.convert(_confine_images(text, ws, path.parent), title=path.name,
                              base_dir=None, prerender=False)


def _placeholder(alt: str) -> str:
    return f"*［图片未内联：{alt or '引用的文件'} 在工作区白名单之外或不是图片］*"


def _confine_images(md: str, ws: Path, md_dir: Path) -> str:
    """本地图片引用 → data URI，但只内联白名单子树内的小图片。

    导出器自带的内联不设边界（``base_dir`` 之外的相对路径照样读进 data URI）——研究工作区的
    Markdown 是 agent 写的，不能让它借一张「图片」把工作区外的文件带进预览。越界引用换成占位符，
    再交给导出器（``base_dir=None`` 关掉它的内联）；外链图片由导出器阻断。
    """
    try:
        here = md_dir.resolve().relative_to(ws.resolve()).parts
    except (OSError, RuntimeError, ValueError):
        return _IMG_RE.sub(lambda m: _placeholder(m.group(1)), md)
    budget = [MAX_INLINE_IMAGE_BYTES]

    def repl(m: re.Match) -> str:
        alt, src = m.group(1), m.group(2).strip()
        if _URL_LIKE.match(src) or src.startswith("/") or src.startswith("#"):
            return m.group(0)
        for cand in (src, src.split()[0] if " " in src else src):
            target = resolve(ws, os.path.normpath(os.path.join(*here, cand)))
            if target is not None:
                break
        else:
            return _placeholder(alt)
        if target.suffix.lower() not in _IMAGE_TYPES:
            return _placeholder(alt)
        try:
            data = read_bytes(target, cap=MAX_IMAGE_BYTES)
        except FileError:
            return _placeholder(alt)
        if len(data) > budget[0]:
            return _placeholder(alt)
        budget[0] -= len(data)
        b64 = base64.b64encode(data).decode()
        return f"![{alt}](data:image/{_IMAGE_TYPES[target.suffix.lower()]};base64,{b64})"

    return _IMG_RE.sub(repl, md)
