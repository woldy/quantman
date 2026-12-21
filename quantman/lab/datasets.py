"""数据集目录：把数据根里的三类数据扫成一张表——开源日线、期权行情、用户自己放进 data/ 的文件；finhack 数据中枢只读汇总。

为什么要有它：此前数据各看各的（`open-status` 看开源日线、`options-status` 看期权、`audit` 要另给文件），用户自己放进
数据根 `data/` 的 CSV / parquet 没人管——有哪些数据、到哪一天、多大、多久没更新、哪个代码掉队了，没有一个地方能一眼看清。

数据集的 id（命令行与接口用它定位；目录里不出现任何一台机器的绝对路径）：

  ``open:<市场>``                data/open/<市场>/1d/*.parquet
  ``options:<文件名去扩展名>``    data/options/opt_*.parquet
  ``file:<data 下的相对路径>``    用户文件；缓存（adj_factor-*、panel.parquet）也列出来，kind 标成 cache
  ``hub:market``                 finhack 数据中枢的行情目录（只读，不提供删除）

一个文件坏了不拖垮整张表：它在 ``errors`` 里，别的照常列出。
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq

from . import LabError
from .marketdata import audit_frame
from .paths import home, market_root

TIME_COLS = ("time", "date", "trade_date", "datetime", "日期", "交易日期", "交易日")
CODE_COLS = ("code", "ts_code", "symbol", "证券代码", "代码", "标的")
FILE_SUFFIXES = (".parquet", ".csv", ".tsv")
SKIP_DIRS = {"open", "options", "jobs"}          # data/ 下另有专门入口或不是数据的目录
CACHE_NAMES = {"panel.parquet"}
CACHE_PREFIXES = ("adj_factor-",)
MAX_CSV_SCAN_BYTES = 200 * 1024 * 1024            # 再大的 CSV 只列表头与大小，不数行
STALE_DAYS = 7
MARKET_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
STEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts)) + time.strftime("%z")


def _pick(columns: list[str], names: tuple[str, ...]) -> str | None:
    lower = {c.lower(): c for c in columns}
    for n in names:
        if n in columns:
            return n
        if n.lower() in lower:
            return lower[n.lower()]
    return None


def _stats(df: pd.DataFrame, time_col: str | None, code_col: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {"rows": int(len(df))}
    if time_col is not None and time_col in df.columns:
        t = pd.to_datetime(df[time_col], errors="coerce").dropna()
        out["range"] = [str(t.min().date()), str(t.max().date())] if len(t) else None
    if code_col is not None and code_col in df.columns:
        out["codes"] = int(df[code_col].nunique())
    return out


def _per_code(df: pd.DataFrame, time_col: str, code_col: str, cap: int = 300) -> list[dict[str, Any]]:
    d = df[[time_col, code_col]].copy()
    d["t"] = pd.to_datetime(d[time_col], errors="coerce")
    d = d.dropna(subset=["t"])
    rows: list[dict[str, Any]] = []
    for code, g in d.groupby(code_col, sort=True):
        rows.append({"code": str(code), "first": str(g["t"].min().date()), "last": str(g["t"].max().date()), "rows": int(len(g))})
    rows.sort(key=lambda r: str(r["last"]))             # 掉队的排在前面
    return rows[:cap]


def _open_entry(mdir: Path) -> dict[str, Any] | None:
    files = sorted((mdir / "1d").glob("*.parquet")) if (mdir / "1d").is_dir() else []
    if not files:
        return None
    types: dict[str, str] = {}
    rows, size, updated = 0, 0, 0.0
    frames = []
    for p in files:
        pf = pq.ParquetFile(p)
        types = types or {f.name: str(f.type) for f in pf.schema_arrow}
        rows += int(pf.metadata.num_rows)
        size += p.stat().st_size
        updated = max(updated, p.stat().st_mtime)
        frames.append(pd.read_parquet(p, columns=["time", "code"]))
    df = pd.concat(frames, ignore_index=True)
    per = _per_code(df, "time", "code", cap=10**9)
    newest = max((r["last"] for r in per), default=None)
    stale = [r["code"] for r in per if newest and r["last"] < str((pd.Timestamp(newest) - pd.Timedelta(days=STALE_DAYS)).date())]
    return {"id": f"open:{mdir.name}", "kind": "open", "name": mdir.name, "market": mdir.name, "path": f"data/open/{mdir.name}",
            "format": "parquet", "years": [files[0].stem, files[-1].stem], "rows": rows, "columns": list(types), "types": types,
            "codes": len(per), "range": [min((r["first"] for r in per), default=None), newest],
            "size": size, "updated": _iso(updated), "deletable": True, "note": "开源日线（akshare / yfinance 抓取时落盘，不是实时）",
            "stale_codes": len(stale), "stale_examples": stale[:5],
            "stale_rule": f"最后一天早于全表最后一天 {STALE_DAYS} 天以上的代码"}


def _options_entry(p: Path) -> dict[str, Any]:
    pf = pq.ParquetFile(p)
    types = {f.name: str(f.type) for f in pf.schema_arrow}
    df = pd.read_parquet(p)
    time_col, code_col = _pick(list(df.columns), TIME_COLS), _pick(list(df.columns), CODE_COLS)
    entry = {"id": f"options:{p.stem}", "kind": "options", "name": p.stem, "path": f"data/options/{p.name}", "format": "parquet",
             "rows": int(pf.metadata.num_rows), "columns": list(types), "types": types, "size": p.stat().st_size,
             "updated": _iso(p.stat().st_mtime), "deletable": True, "note": "tushare 口径的期权行情（quantman data fetch-options 采集）"}
    entry.update(_stats(df, time_col, code_col))
    if "exchange" in df.columns:
        entry["by_exchange"] = {str(k): int(v) for k, v in df["exchange"].value_counts().items()}
    return entry


def _file_entry(rel: str, p: Path) -> dict[str, Any]:
    kind = "cache" if p.name in CACHE_NAMES or p.name.startswith(CACHE_PREFIXES) else "file"
    entry: dict[str, Any] = {"id": f"file:{rel}", "kind": kind, "name": rel, "path": f"data/{rel}", "format": p.suffix.lstrip("."),
                             "size": p.stat().st_size, "updated": _iso(p.stat().st_mtime), "deletable": True}
    if kind == "cache":
        entry["note"] = "缓存（看行情时自动生成，删了会重建）"
    if p.suffix == ".parquet":
        pf = pq.ParquetFile(p)
        types = {f.name: str(f.type) for f in pf.schema_arrow}
        entry.update(rows=int(pf.metadata.num_rows), columns=list(types), types=types)
        cols = [c for c in (_pick(list(types), TIME_COLS), _pick(list(types), CODE_COLS)) if c]
        entry.update(_stats(pd.read_parquet(p, columns=cols), cols[0] if cols else None, cols[1] if len(cols) > 1 else None))
    elif p.suffix in (".csv", ".tsv"):
        sep = "\t" if p.suffix == ".tsv" else ","
        head = pd.read_csv(p, nrows=500, sep=sep)
        entry["columns"] = [str(c) for c in head.columns]
        entry["types"] = {str(c): str(t) for c, t in head.dtypes.items()}
        time_col, code_col = _pick(entry["columns"], TIME_COLS), _pick(entry["columns"], CODE_COLS)
        if p.stat().st_size <= MAX_CSV_SCAN_BYTES:
            with open(p, "rb") as fh:
                lines = sum(1 for _ in fh)
            entry["rows"] = max(0, lines - 1)
            use = [c for c in (time_col, code_col) if c]
            if use:
                entry.update(_stats(pd.read_csv(p, usecols=use, sep=sep), use[0], use[1] if len(use) > 1 else None))
        else:
            entry["rows"] = None
            entry["note"] = (entry.get("note", "") + "；超过 200 MB，没有数行").strip("；")
    return entry


def _file_entries(root: Path, errors: list[dict[str, str]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS and d != ".lab")
        for fn in sorted(filenames):
            if fn.startswith(".") or Path(fn).suffix.lower() not in FILE_SUFFIXES:
                continue
            p = Path(dirpath) / fn
            if p.is_symlink():
                continue
            rel = p.relative_to(root).as_posix()
            try:
                out.append(_file_entry(rel, p))
            except Exception as e:  # noqa: BLE001 — 一个文件坏了不拖垮整张表
                errors.append({"path": f"data/{rel}", "error": f"{type(e).__name__}: {str(e)[:160]}"})
    return out


def _hub_entry() -> dict[str, Any] | None:
    root = market_root()
    if root is None:
        return None
    base = root / "kline" / "codebased"
    markets = sorted(p.name for p in base.iterdir() if p.is_dir() and (p / "1d").is_dir()) if base.is_dir() else []
    return {"id": "hub:market", "kind": "hub", "name": "finhack 数据中枢", "path": "（数据中枢的行情目录，不在 QuantMan 数据根里）",
            "markets": markets, "deletable": False, "note": "只读汇总；明细用 quantman lab market-data 的 catalog 看"}


def catalog(_: dict, __: Path) -> dict[str, Any]:
    """扫数据根 data/ 下的三类数据（ jobs/ 是下载任务，不是数据，不列）。"""
    root = home() / "data"
    errors: list[dict[str, str]] = []
    datasets: list[dict[str, Any]] = []
    open_root = root / "open"
    for mdir in sorted(p for p in open_root.iterdir() if p.is_dir()) if open_root.is_dir() else []:
        if not MARKET_RE.match(mdir.name):
            continue
        try:
            entry = _open_entry(mdir)
        except Exception as e:  # noqa: BLE001
            errors.append({"path": f"data/open/{mdir.name}", "error": f"{type(e).__name__}: {str(e)[:160]}"})
            continue
        if entry:
            datasets.append(entry)
    opt_root = root / "options"
    for p in sorted(opt_root.glob("opt_*.parquet")) if opt_root.is_dir() else []:
        try:
            datasets.append(_options_entry(p))
        except Exception as e:  # noqa: BLE001
            errors.append({"path": f"data/options/{p.name}", "error": f"{type(e).__name__}: {str(e)[:160]}"})
    datasets += _file_entries(root, errors)
    hub = _hub_entry()
    if hub:
        datasets.append(hub)
    kinds: dict[str, int] = {}
    for d in datasets:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    return {"generated_at": _iso(time.time()), "data_root": "data/（QuantMan 数据根）", "datasets": datasets,
            "counts": kinds, "errors": errors, "jobs_dir": "data/jobs/（下载任务，不在这里列）"}


def _find(dataset_id: str) -> tuple[dict[str, Any], Path]:
    """id → 目录里的那一条与它在数据根下的位置。只认目录里列出来的 id（白名单），不按字符串拼路径。"""
    for entry in catalog({}, Path())["datasets"]:
        if entry["id"] == dataset_id:
            if not entry.get("deletable"):
                raise LabError(f"数据集 {dataset_id} 不在 QuantMan 数据根里（{entry.get('note', '')}）：不能对它做这个操作")
            return entry, home() / entry["path"]
    raise LabError(f"没有数据集 {dataset_id}（quantman data catalog 看有哪些）")


def _load(entry: dict[str, Any]) -> pd.DataFrame:
    path = home() / entry["path"]
    if entry["kind"] == "open":
        files = sorted((path / "1d").glob("*.parquet"))
        return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    if entry["format"] == "parquet":
        return pd.read_parquet(path)
    return pd.read_csv(path, sep="\t" if entry["format"] == "tsv" else ",")


def _records(df: pd.DataFrame, n: int) -> list[dict[str, Any]]:
    out = []
    for row in df.head(n).to_dict("records"):
        out.append({str(k): (None if v is None or (not isinstance(v, (list, dict)) and pd.isna(v)) else str(v)) for k, v in row.items()})
    return out


def detail(params: dict, __: Path) -> dict[str, Any]:
    entry, _ = _find(str(params.get("id") or ""))
    df = _load(entry)
    time_col, code_col = _pick(list(df.columns), TIME_COLS), _pick(list(df.columns), CODE_COLS)
    out: dict[str, Any] = {"dataset": entry, "head": _records(df, int(params.get("rows") or 20)),
                           "types": {str(c): str(t) for c, t in df.dtypes.items()},
                           "nulls": {str(c): round(float(v), 4) for c, v in df.isna().mean().items() if v}}
    out["rows"] = int(len(df))
    if time_col and code_col:
        out["per_code"] = _per_code(df, time_col, code_col)
    return out


def audit(params: dict, __: Path) -> dict[str, Any]:
    entry, _ = _find(str(params.get("id") or ""))
    df = _load(entry)
    if "time" not in df.columns or "code" not in df.columns:
        t, c = _pick(list(df.columns), TIME_COLS), _pick(list(df.columns), CODE_COLS)
        if not (t and c):
            raise LabError(f"数据集 {entry['id']} 没有时间列与代码列（现有：{list(df.columns)[:12]}）：体检要这两列")
        df = df.rename(columns={t: "time", c: "code"})
    out = audit_frame(df)
    out["dataset"] = entry["id"]
    return out


def run(params: dict, cwd: Path) -> dict[str, Any]:
    action = str(params.get("action") or "")
    if action == "catalog":
        return catalog(params, cwd)
    if action == "detail":
        return detail(params, cwd)
    if action == "audit":
        return audit(params, cwd)
    raise LabError("action 须是 catalog / detail / audit")
