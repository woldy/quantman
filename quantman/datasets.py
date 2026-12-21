"""数据集目录（主包这一侧）：命令行与接口调它，它把扫描交给数值解释器（quantman.lab.datasets），自己只做定位、删除与恢复。

为什么要分两层：读 parquet / 数行要 pandas 与 pyarrow，主包不依赖数值栈——所以没有数值解释器的机器上目录照样能回答
「有哪些下载任务、回收站里有什么」，只是数据集那一段如实说「看不了」并给出原因。

删除不经过数值栈：按数据集 id 的白名单规则拼出数据根下的位置，逐段核对后移进回收站（quantman.trash），能恢复。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from . import datajobs, trash
from .paths import data_root
from .trash import TrashError, _under

MARKET_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
STEM_RE = re.compile(r"^opt_[A-Za-z0-9._-]{0,100}$")
FILE_SUFFIXES = (".parquet", ".csv", ".tsv")
RESERVED_FIRST = {"open", "options", "jobs"}


class DatasetError(ValueError):
    """数据集定位不了或动不了：说清原因，不动文件。"""


def _home(home: Path | str | None) -> Path:
    return Path(home or data_root()).expanduser()


def _work(home: Path) -> Path:
    cwd = home / "var" / "data-jobs"             # 数值栈要在可写目录里落临时文件（与下载任务共用）
    cwd.mkdir(parents=True, exist_ok=True)
    return cwd


def _lab(home: Path, params: dict[str, Any]) -> dict[str, Any]:
    from .lab import LabUnavailable, runtime

    try:
        res = runtime.run("datasets", params, cwd=_work(home), home=home, timeout=600)
    except LabUnavailable as e:
        raise DatasetError(f"这台机器上没有数值解释器，看不了数据集的内容：{e}") from e
    if not res.ok:
        raise DatasetError(str((res.data or {}).get("error") or res.output_tail[-300:] or "数值栈返回了非零"))
    return res.data or {}


def catalog(home: Path | str | None = None) -> dict[str, Any]:
    """数据集、下载任务、回收站三段合在一起；没有数值解释器时后两段照常，第一段说明原因。"""
    home = _home(home)
    jobs = datajobs.list_jobs(home)
    try:
        data = _lab(home, {"action": "catalog"})
    except DatasetError as e:
        data = {"datasets": [], "counts": {}, "errors": [], "available": False, "reason": str(e)}
    return {"available": True, **data, "jobs": jobs, "trash": trash.list_items(home, "data"),
            "jobs_dir": "data/jobs/"}


def detail(home: Path | str | None, dataset_id: str, rows: int = 20) -> dict[str, Any]:
    return _lab(_home(home), {"action": "detail", "id": dataset_id, "rows": max(1, min(int(rows), 200))})


def audit(home: Path | str | None, dataset_id: str) -> dict[str, Any]:
    return _lab(_home(home), {"action": "audit", "id": dataset_id})


def locate(home: Path | str | None, dataset_id: str) -> Path:
    """数据集 id → 数据根下的位置。只按白名单规则拼，不认字符串里的任何路径技巧。"""
    home = _home(home)
    kind, _, key = str(dataset_id).partition(":")
    if kind == "open" and MARKET_RE.match(key):
        rel = Path("data") / "open" / key
    elif kind == "options" and STEM_RE.match(key):
        rel = Path("data") / "options" / f"{key}.parquet"
    elif kind == "file" and key:
        parts = key.split("/")
        if any(p in ("", ".", "..") or p.startswith(".") or "\\" in p or "\x00" in p for p in parts):
            raise DatasetError(f"数据集 id 里有不该出现的路径段：{dataset_id!r}")
        if parts[0] in RESERVED_FIRST:
            raise DatasetError(f"{dataset_id!r} 不是用户文件（open / options / jobs 另有入口）")
        if Path(key).suffix.lower() not in FILE_SUFFIXES:
            raise DatasetError(f"数据集 id 的扩展名不对：{dataset_id!r}")
        rel = Path("data").joinpath(*parts)
    else:
        raise DatasetError(f"数据集 id 不认识或不在 QuantMan 数据根里：{dataset_id!r}（hub:… 只读，不能动）")
    # 位置核对全在碰文件系统之前：按白名单拼出的相对路径落到 data/ 下，取它的真实位置，与「data/ 的真实位置 + 同样的
    # 相对路径」逐字对账——自己或途中的目录是符号链接、被指到别处的，都对不上账；对上了才再确认它确实在 data/ 之下。
    data_abs = os.path.abspath(os.path.join(os.path.expanduser(str(home)), "data"))
    base = os.path.realpath(data_abs)
    real = os.path.realpath(os.path.join(data_abs, *rel.parts[1:]))
    if real != os.path.join(base, *rel.parts[1:]) or not os.path.exists(real):
        raise DatasetError(f"数据集 {dataset_id} 找不到：它不在数据根的 data/ 下，或隔着符号链接（{rel.as_posix()}）")
    if not real.startswith(_under(base)):
        raise DatasetError(f"数据集 {dataset_id} 不在数据根的 data/ 下：不动它")
    return home / rel


def remove(home: Path | str | None, dataset_id: str) -> dict[str, Any]:
    """数据集移进回收站（能恢复）。正被下载任务写着的数据集不删。"""
    home = _home(home)
    p = locate(home, dataset_id)
    for job in datajobs.list_jobs(home):
        if not job.get("running"):
            continue
        if job.get("source") == "open" and dataset_id == f"open:{job.get('market')}":
            raise DatasetError(f"下载任务 {job['id']} 正在写这个数据集：等它跑完再删")
    try:
        return trash.put(home, "data", p, rel=p.relative_to(home).as_posix())
    except TrashError as e:
        raise DatasetError(str(e)) from e


def restore(home: Path | str | None, item_id: str) -> Path:
    try:
        return trash.restore(_home(home), item_id)
    except TrashError as e:
        raise DatasetError(str(e)) from e


def trash_items(home: Path | str | None) -> list[dict[str, Any]]:
    return trash.list_items(_home(home), "data")
