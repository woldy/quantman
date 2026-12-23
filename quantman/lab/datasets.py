"""数据集目录：把数据根里的三类数据扫成一张表——开源日线、期权行情、用户自己放进 data/ 的文件；finhack 数据中枢
经配置项只读直达（逐市场一行，能看、能体检，不提供删除）。

为什么要有它：此前数据各看各的（`open-status` 看开源日线、`options-status` 看期权、`audit` 要另给文件），用户自己放进
数据根 `data/` 的 CSV / parquet 没人管——有哪些数据、到哪一天、多大、多久没更新、哪个代码掉队了，没有一个地方能一眼看清。

数据集的 id（命令行与接口用它定位；目录里不出现任何一台机器的绝对路径）：

  ``open:<市场>``                data/open/<市场>/1d/*.parquet
  ``options:<文件名去扩展名>``    data/options/opt_*.parquet
  ``file:<data 下的相对路径>``    用户文件；缓存（adj_factor-*、panel.parquet）也列出来，kind 标成 cache
  ``hub:<市场>``                 finhack 数据中枢里这个市场的行情（只读：查看、体检；不提供删除）
  ``hub:tables``                数据中枢 sqlite 的基础表（只读；行数在查看时现数）

数据中枢不是一类要「同步」的数据源：finhack 在 QuantMan 里就是一个配置项（``quantman.finhack_bin``，行情目录由
``quantman init --finhack-market`` 挂接并写进配置），新数据由数据中枢自己生产，这里只读。行情目录怎么找到见
:func:`quantman.lab.paths.market_root`（环境变量 > 挂接点 > ``config.yaml`` 的 ``finhack_market_readonly``）。

一个文件坏了不拖垮整张表：它在 ``errors`` 里，别的照常列出。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq

from . import LabError
from .marketdata import MARKETS, TABLE_HINTS, _connect, _local_time, _tables, audit_frame
from .paths import db_path, home, market_root

TIME_COLS = ("time", "date", "trade_date", "datetime", "日期", "交易日期", "交易日")
CODE_COLS = ("code", "ts_code", "symbol", "证券代码", "代码", "标的")
FILE_SUFFIXES = (".parquet", ".csv", ".tsv")
SKIP_DIRS = {"open", "options", "jobs"}          # data/ 下另有专门入口或不是数据的目录
CACHE_NAMES = {"panel.parquet"}
CACHE_PREFIXES = ("adj_factor-",)
MAX_CSV_SCAN_BYTES = 200 * 1024 * 1024            # 再大的 CSV 只列表头与大小，不数行
# 数代码、算时间范围要把整表读进来，而目录每次都被界面轮询：再大的文件（以及缓存文件）只给 parquet 元数据里的行数与列。
# 线上实测：数据区里 34 MB 的复权因子缓存（1900 万行）每次让总目录多花 4 秒。
FILE_STATS_MAX_BYTES = 16 * 1024 * 1024
STALE_DAYS = 7
MARKET_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
MIDNIGHT_RE = re.compile(r"^\d{4}-\d{2}-\d{2} 00:00:00(?:[+-]\d{2}:\d{2})?$")   # 零点的时间戳（日线，可能带时区）：样例里只留日期
STEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# 数据中枢：目录每次都被界面轮询，逐市场读「最新一年日线分片」的 time / code 要花钱——带墙钟预算，结果按分片签名缓存
HUB_SAMPLE_BUDGET_S = 8.0
HUB_AUDIT_MAX_ROWS = 3_000_000            # 体检要把最新一年整表读进内存；再大的市场如实说体检不了
HUB_TABLE_BUDGET_S = 20.0                 # 基础表现数：总预算与单表预算（超时的表行数留空，不写 0）
HUB_TABLE_EACH_S = 5.0
HUB_CACHE_VERSION = 1
HUB_LABEL = "（数据中枢）"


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


_YMD_DIGITS = r"\d{8}"


def _to_datetime(s: pd.Series) -> pd.Series:
    """时间列 → 日期时间。tushare 口径的 ``trade_date`` 是 ``YYYYMMDD`` 的整数 / 字符串：整列都是这种形状就先按日期格式认。

    不先认会怎样：``pd.to_datetime`` 把 20240102 当成 1970 年起算的纳秒数，总目录里的日期范围显示 1970-01-01
    （2026-12-22 净室实测）。其余形状（``2024-01-02``、带时区的 …）照旧交给 pandas 解析。
    """
    non_null = s.dropna()
    if len(non_null):
        try:
            if pd.api.types.is_numeric_dtype(s):
                ymd = bool(non_null.between(19000101, 21001231).all())
            else:
                ymd = bool(non_null.astype(str).str.fullmatch(_YMD_DIGITS).all())
            if ymd:
                return pd.to_datetime(s, format="%Y%m%d", errors="coerce")
        except (TypeError, ValueError):      # 认不出就按原样交给 pandas
            pass
    return pd.to_datetime(s, errors="coerce")


def _stats(df: pd.DataFrame, time_col: str | None, code_col: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {"rows": int(len(df))}
    if time_col is not None and time_col in df.columns:
        t = _to_datetime(df[time_col]).dropna()
        out["range"] = [str(t.min().date()), str(t.max().date())] if len(t) else None
    if code_col is not None and code_col in df.columns:
        out["codes"] = int(df[code_col].nunique())
    return out


def _per_code(df: pd.DataFrame, time_col: str, code_col: str, cap: int = 300) -> list[dict[str, Any]]:
    d = df[[time_col, code_col]].copy()
    d["t"] = _to_datetime(d[time_col])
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
    oldest = min((r["first"] for r in per), default=None)
    stale = [r["code"] for r in per if newest and r["last"] < str((pd.Timestamp(newest) - pd.Timedelta(days=STALE_DAYS)).date())]
    entry = {"id": f"open:{mdir.name}", "kind": "open", "name": mdir.name, "market": mdir.name, "path": f"data/open/{mdir.name}",
             "format": "parquet", "years": [files[0].stem, files[-1].stem], "rows": rows, "columns": list(types), "types": types,
             "codes": len(per), "range": [oldest, newest],
             "size": size, "updated": _iso(updated), "deletable": True, "auditable": True,
             "note": "开源日线（akshare / yfinance 抌取时落盘，不是实时）",
             "stale_codes": len(stale), "stale_examples": stale[:5],
             "stale_rule": f"最后一天早于全表最后一天 {STALE_DAYS} 天以上的代码"}
    # 示例 / 基准用的合成行情不是真实行情：目录里必须说清（有标记看标记；v0.1.4 的示例行情没有标记，按形状认）
    from .. import synthetic

    # 数据根就是 home()（mdir 是 <数据根>/data/open/<市场>）：2026-12-22 净室复验抓到过按parent 数层数多数一层，
    # 标记永远读不到、带标记的合成库在目录里仍被标成「开源日线」——默认示例数据只是碰巧被「按形状认」兜住。
    info = synthetic.read(home(), mdir.name)
    if info or synthetic.is_legacy_demo(oldest, newest, len(per), [f.stem for f in files]):
        entry.update(synthetic.describe(info, legacy=not info))
    return entry


def _options_entry(p: Path) -> dict[str, Any]:
    pf = pq.ParquetFile(p)
    types = {f.name: str(f.type) for f in pf.schema_arrow}
    df = pd.read_parquet(p)
    time_col, code_col = _pick(list(df.columns), TIME_COLS), _pick(list(df.columns), CODE_COLS)
    entry = {"id": f"options:{p.stem}", "kind": "options", "name": p.stem, "path": f"data/options/{p.name}", "format": "parquet",
             "rows": int(pf.metadata.num_rows), "columns": list(types), "types": types, "size": p.stat().st_size,
             "updated": _iso(p.stat().st_mtime), "deletable": True, "auditable": True,
             "note": "tushare 口径的期权行情（quantman data fetch-options 采集）"}
    entry.update(_stats(df, time_col, code_col))
    if "exchange" in df.columns:
        entry["by_exchange"] = {str(k): int(v) for k, v in df["exchange"].value_counts().items()}
    return entry


def _file_entry(rel: str, p: Path) -> dict[str, Any]:
    kind = "cache" if p.name in CACHE_NAMES or p.name.startswith(CACHE_PREFIXES) else "file"
    size = p.stat().st_size
    deep = kind != "cache" and size <= FILE_STATS_MAX_BYTES
    entry: dict[str, Any] = {"id": f"file:{rel}", "kind": kind, "name": rel, "path": f"data/{rel}", "format": p.suffix.lstrip("."),
                             "size": size, "updated": _iso(p.stat().st_mtime), "deletable": True,
                             "auditable": kind == "file"}
    if kind == "cache":
        entry["note"] = "缓存（看行情时自动生成，删了会重建）；只给行数与列，不做全表统计"
    elif not deep:
        entry["note"] = f"超过 {FILE_STATS_MAX_BYTES // 1024 // 1024} MB，只给行数与列，不数代码、不算时间范围"
    if p.suffix == ".parquet":
        pf = pq.ParquetFile(p)
        types = {f.name: str(f.type) for f in pf.schema_arrow}
        entry.update(rows=int(pf.metadata.num_rows), columns=list(types), types=types)
        if deep:
            cols = [c for c in (_pick(list(types), TIME_COLS), _pick(list(types), CODE_COLS)) if c]
            entry.update(_stats(pd.read_parquet(p, columns=cols), cols[0] if cols else None, cols[1] if len(cols) > 1 else None))
    elif p.suffix in (".csv", ".tsv"):
        sep = "\t" if p.suffix == ".tsv" else ","
        head = pd.read_csv(p, nrows=500, sep=sep)
        entry["columns"] = [str(c) for c in head.columns]
        entry["types"] = {str(c): str(t) for c, t in head.dtypes.items()}
        time_col, code_col = _pick(entry["columns"], TIME_COLS), _pick(entry["columns"], CODE_COLS)
        if size <= MAX_CSV_SCAN_BYTES:
            with open(p, "rb") as fh:
                lines = sum(1 for _ in fh)
            entry["rows"] = max(0, lines - 1)
            use = [c for c in (time_col, code_col) if c]
            if deep and use:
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
                errors.append({"path": f"data/{rel}", "error": _scrub(f"{type(e).__name__}: {e}", home(), "（数据根）")})
    return out


# ------------------------------------------------------------------ finhack 数据中枢（只读，配置项穿透）
def _scrub(text: str, root: Path, label: str = HUB_LABEL) -> str:
    """报错原文里的某个根路径换成标签：目录不往外带任何一台机器的绝对路径。"""
    for needle in (str(root.resolve()), str(root)):
        if needle:
            text = text.replace(needle, label)
    return text[:160]


def _freq_meta(d: Path) -> dict[str, Any] | None:
    """一个市场一种频率的分片概况——只读 parquet 元数据（年份、行数、大小、写入时间），不加载数据。"""
    years = sorted(p.stem for p in d.glob("*.parquet") if p.stem.isdigit())
    csv_years = sorted(p.name for p in d.iterdir() if p.is_dir() and p.name.isdigit())
    if not years and not csv_years:
        return None
    info: dict[str, Any] = {"years": [years[0], years[-1]] if years else None, "files": len(years)}
    rows, size, updated, broken = 0, 0, 0.0, []
    for y in years:
        p = d / f"{y}.parquet"
        try:
            rows += int(pq.ParquetFile(p).metadata.num_rows)
        except Exception:  # noqa: BLE001 — 单个分片坏了点名它，不让整张目录失败
            broken.append(p.name)
        st = p.stat()
        size += st.st_size
        updated = max(updated, st.st_mtime)
    info.update(rows=rows, size=size, updated=_iso(updated) if updated else None)
    if broken:
        info["broken"] = broken
    if csv_years:
        info.update(per_code_csv_years=[csv_years[0], csv_years[-1]], per_code_csv=len(csv_years))
    return info


def _hub_layout(root: Path, errors: list[dict[str, str]]) -> list[tuple[str, dict[str, dict[str, Any]]]]:
    """数据中枢行情目录里有哪些市场、各自有哪些频率的分片（只读元数据）。"""
    base = root / "kline" / "codebased"
    try:
        names = sorted(p.name for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))
    except FileNotFoundError:
        # 配置里的行情目录在、但不是数据中枢的布局（没有 kline/codebased）——最常见的是 init --finhack-market 指了一个
        # 目录而 finhack 还没装、挂接点没建。这是「没有数据」不是「读不了」：不进报错行（此前总目录多一行内部路径的
        # FileNotFoundError），权限不够这类真读不了的错误照旧点名。
        return []
    except OSError as e:
        errors.append({"path": f"{HUB_LABEL}kline/codebased", "error": f"{type(e).__name__}: {_scrub(str(e), root)}"})
        return []
    out: list[tuple[str, dict[str, dict[str, Any]]]] = []
    for name in names:
        freqs: dict[str, dict[str, Any]] = {}
        for freq in ("1d", "1m"):
            d = base / name / freq
            if not d.is_dir():
                continue
            try:
                meta = _freq_meta(d)
            except OSError as e:
                errors.append({"path": f"{HUB_LABEL}kline/codebased/{name}/{freq}",
                               "error": f"{type(e).__name__}: {_scrub(str(e), root)}"})
                continue
            if meta:
                freqs[freq] = meta
        if freqs:
            out.append((name, freqs))
    return out


def _sample_market(d: Path, years: list[str], market: str) -> dict[str, Any]:
    """读这个市场日线**最新一年**分片的 time / code 两列（外加第一年的 time）：行情到哪一天、多少个代码、谁掉队了。

    分钟线一年上亿行，不在这里读——目录里它只给元数据。逐代码覆盖（掉队的在前）一并返回，「查看」直接用。
    时间按行情工具同一口径归一成交易所本地时间。
    """
    latest = d / f"{years[-1]}.parquet"
    schema = pq.ParquetFile(latest).schema_arrow.names
    if "time" not in schema or "code" not in schema:
        raise LabError(f"分片里没有 time / code 列（现有：{list(schema)[:12]}）")
    df = pd.read_parquet(latest, columns=["time", "code"])
    if not len(df):
        raise LabError("最新一年分片是空的")
    per = _per_code(pd.DataFrame({"time": _local_time(df["time"], market), "code": df["code"].to_numpy()}),
                    "time", "code", cap=10**9)
    start = None
    for year in years[:-1]:                       # 起点取第一片能读的往年分片；坏片跳过（它另有点名），别让整个市场读不了
        try:
            first = pd.read_parquet(d / f"{year}.parquet", columns=["time"])
        except Exception:  # noqa: BLE001
            continue
        if len(first):
            start = _local_time(first["time"], market).dropna().min()
            break
    newest = max(str(r["last"]) for r in per)
    cutoff = str((pd.Timestamp(newest) - pd.Timedelta(days=STALE_DAYS)).date())
    stale = sorted(str(r["code"]) for r in per if str(r["last"]) < cutoff)
    return {"range": [str(start.date()) if start is not None and not pd.isna(start) else min(str(r["first"]) for r in per), newest],
            "codes": len(per), "stale_codes": len(stale), "stale_examples": stale[:5],
            "columns": [str(c) for c in schema], "latest_year": years[-1], "latest_rows": int(len(df)), "per_code": per[:300]}


def _hub_cache_path() -> Path:
    return home() / "var" / "cache" / "datasets-hub.json"


def _load_sampled(tag: str, signature: dict[str, Any]) -> dict[str, Any]:
    """上一次读过的逐市场结果：数据中枢是同一个、分片（年份 / 行数 / 大小 / 写入时间）没变才复用。"""
    try:
        data = json.loads(_hub_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (isinstance(data, dict) and data.get("version") == HUB_CACHE_VERSION and data.get("hub") == tag
            and data.get("signature") == signature and isinstance(data.get("sampled"), dict)):
        return dict(data["sampled"])
    return {}


def _save_sampled(tag: str, signature: dict[str, Any], sampled: dict[str, Any]) -> None:
    path = _hub_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"version": HUB_CACHE_VERSION, "hub": tag, "signature": signature, "sampled": sampled,
                                   "at": _iso(time.time())}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass                                    # 缓存写不进去只是每次多读一遍，不影响目录


def _hub_market_entry(name: str, freqs: dict[str, dict[str, Any]], sampled: dict[str, Any], root: Path,
                      errors: list[dict[str, str]], deadline: float) -> dict[str, Any]:
    """一个市场一行。日线读最新一年分片给「到哪一天 / 多少个代码 / 谁掉队」；只有分钟线或按代码的目录时只给元数据。"""
    desc = MARKETS.get(name, "")
    daily = freqs.get("1d") or {}
    entry: dict[str, Any] = {
        "id": f"hub:{name}", "kind": "hub", "market": name, "name": desc.split("（")[0] if desc else name, "desc": desc,
        "freqs": freqs, "rows": daily.get("years") and daily.get("rows") or None, "years": daily.get("years"),
        "size": sum(int(f.get("size") or 0) for f in freqs.values()),
        "updated": max((str(f["updated"]) for f in freqs.values() if f.get("updated")), default=None),
        "deletable": False, "readonly": True, "sampled": False, "auditable": False,
        "note": "只读：finhack 数据中枢的行情，新数据由数据中枢生产，QuantMan 不采集、不删除；「更新」是最后一次写分片的时间",
        "stale_rule": f"最新一年里最后一天早于全表最后一天 {STALE_DAYS} 天以上，分不清是停牌、退市、合约到期还是采集掉队"}
    if not desc:
        entry["note"] += "；这个市场不在 QuantMan 的市场说明里，按原名列出"
    years = daily.get("years")
    if not years:
        if freqs:
            entry["note"] += "；这个市场在数据中枢里没有按年分片的日线，只列分片概况"
        return entry
    sample = sampled.get(name)
    if sample is not None and sample.get("failed"):
        errors.append({"path": sample["path"], "error": sample["error"]})
        entry["sample_note"] = "最新一年分片读不了（见本页「读不了」一栏）"
        return entry
    if sample is None:
        if time.monotonic() > deadline:
            entry["sample_note"] = "这次没来得及读它的最新一年分片（目录要在几秒内回来）：稍后刷新会补上"
            return entry
        try:
            got = _sample_market(root / "kline" / "codebased" / name / "1d", [str(y) for y in years], name)
        except Exception as e:  # noqa: BLE001 — 分片坏了 / 读不了：点名，不拖垮目录
            # 同一份分片（签名没变）不再重试：界面每次轮询都撞同一个坏文件没有意义；数据中枢重写了它，签名就变
            sampled[name] = {"failed": True, "path": f"{HUB_LABEL}kline/codebased/{name}/1d/{years[-1]}.parquet",
                             "error": _scrub(f"{type(e).__name__}: {e}", root)}
            return _hub_market_entry(name, freqs, sampled, root, errors, deadline)
        sample = {k: v for k, v in got.items() if k != "per_code"}
        sampled[name] = sample
    entry.update(sampled=True, range=sample.get("range"), codes=sample.get("codes"), stale_codes=sample.get("stale_codes"),
                 stale_examples=sample.get("stale_examples"), columns=sample.get("columns"))
    if daily.get("broken"):
        entry["audit_note"] = f"有坏分片（{'、'.join(daily['broken'])}）：等数据中枢重写后再体检"
    elif int(sample.get("latest_rows") or 0) > HUB_AUDIT_MAX_ROWS:
        entry["audit_note"] = (f"最新一年分片 {int(sample['latest_rows']):,} 行，超过体检上限 {HUB_AUDIT_MAX_ROWS:,} 行"
                               "：体检用 quantman lab market-data 的 audit 指定区间")
    else:
        entry["auditable"] = True
    return entry


def _count_rows(con: sqlite3.Connection, table: str, budget_s: float) -> int | None:
    """单表行数，带预算：超时就被打断、留空——一张大表不能把「查看」拖住，更不能写成 0 行。"""
    deadline = time.monotonic() + budget_s
    con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 50_000)
    try:
        return int(con.execute(f"select count(*) from {table}").fetchone()[0])
    except sqlite3.Error:
        return None
    finally:
        con.set_progress_handler(None, 0)


def _table_counts(names: list[str], *, budget_s: float = HUB_TABLE_BUDGET_S, each_s: float = HUB_TABLE_EACH_S,
                  workers: int = 8) -> dict[str, int]:
    """各基础表的行数：多连接并行，总预算与单表预算都有；没数出来的不写。"""
    from concurrent.futures import ThreadPoolExecutor, wait

    def one(t: str) -> tuple[str, int | None] | None:
        try:
            con = _connect()
        except sqlite3.Error:
            return None
        try:
            return t, _count_rows(con, t, each_s)
        finally:
            con.close()

    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futs = [pool.submit(one, t) for t in names]
        wait(futs, timeout=budget_s)
        out: dict[str, int] = {}
        for f in futs:
            if f.done() and not f.cancelled():
                r = f.result()
                if r and r[1] is not None:
                    out[r[0]] = r[1]
        return out
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _hub_tables_entry() -> dict[str, Any] | None:
    """数据中枢 sqlite 的基础表：目录里只给张数与大小，行数点「查看」时现数。没有 sqlite 就没有这一行。"""
    db = db_path()
    if db is None or not db.is_file():
        return None
    entry: dict[str, Any] = {"id": "hub:tables", "kind": "hub", "name": "数据中枢 · 基础表", "tables": None,
                             "size": db.stat().st_size, "deletable": False, "readonly": True,
                             "note": "只读：数据中枢 sqlite 里的基础表（合约条款、净值、财务、宏观……）；行数在「查看」时现数"}
    try:
        con = _connect()
        try:
            entry["tables"] = len(_tables(con))
        finally:
            con.close()
    except sqlite3.Error as e:
        entry["note"] += f"；这次读不了表清单（{type(e).__name__}）"
    return entry


def _hub_entries(errors: list[dict[str, str]]) -> list[dict[str, Any]]:
    """finhack 数据中枢在目录里的样子：行情逐市场一行、基础表一行。**只读**——不提供删除，也没有「同步任务」。

    行情目录怎么找到见 :func:`quantman.lab.paths.market_root`：finhack 在 QuantMan 里是一个配置项，这里把它穿透到目录。
    逐市场读最新一年分片有墙钟预算，读过的结果按分片签名缓存在数据根 ``var/cache/``（界面每十几秒轮询一次目录）。
    """
    root = market_root()
    if root is None:
        return []
    layout = _hub_layout(root, errors)
    tag = hashlib.sha1(str(root.resolve()).encode("utf-8")).hexdigest()[:12]
    signature = {name: {f: [m.get("years"), m["files"], m.get("rows"), m.get("size"), m.get("updated")]
                        for f, m in freqs.items()} for name, freqs in layout}
    sampled = _load_sampled(tag, signature)
    known = len(sampled)
    deadline = time.monotonic() + HUB_SAMPLE_BUDGET_S
    entries = [_hub_market_entry(name, freqs, sampled, root, errors, deadline) for name, freqs in layout]
    tables = _hub_tables_entry()
    if tables is not None:
        entries.append(tables)
    if len(sampled) != known:            # 这次真新读了（或新记住了一个坏分片）才写缓存；命中时不碰文件
        _save_sampled(tag, signature, sampled)
    return entries


def _hub_latest_daily(entry: dict[str, Any]) -> tuple[Path, list[str]]:
    """数据中枢某个市场的日线分片目录与年份——没有按年分片的日线就说清楚怎么看。"""
    daily = (entry.get("freqs") or {}).get("1d") or {}
    years = [str(y) for y in (daily.get("years") or [])]
    root = market_root()
    if not years or root is None:
        raise LabError(f"数据中枢里的 {entry.get('market')} 没有按年分片的日线（只有分钟线或按代码的目录）："
                       "用 quantman lab market-data 的 kline 按合约读")
    return root / "kline" / "codebased" / str(entry.get("market")) / "1d", years


def _hub_market_detail(entry: dict[str, Any], rows: int) -> dict[str, Any]:
    d, years = _hub_latest_daily(entry)
    got = _sample_market(d, years, str(entry.get("market")))
    latest = pq.ParquetFile(d / f"{years[-1]}.parquet")
    batch = next(latest.iter_batches(batch_size=max(rows, 200)), None)      # 样例只读第一批，不整表加载
    if batch is None:
        raise LabError("最新一年分片是空的")
    head = batch.slice(0, rows).to_pandas()
    nulls = batch.to_pandas()
    return {"dataset": entry, "head": _records(head, rows),
            "types": {str(c): str(t) for c, t in head.dtypes.items()},
            "nulls": {str(c): round(float(v), 4) for c, v in nulls.isna().mean().items() if v},
            "per_code": got["per_code"], "rows": got["latest_rows"], "sampled": True,
            "note": (f"只读：样例与空值比例取自 {years[-1]} 年分片的开头，逐代码覆盖取自 {years[-1]} 年全年"
                     f"（掉队的在前，最多列 300 个）；全历史共 {int((entry.get('freqs') or {}).get('1d', {}).get('rows') or 0):,} 行")}


def _hub_tables_detail(entry: dict[str, Any]) -> dict[str, Any]:
    con = _connect()
    try:
        names = _tables(con)
        cols = {t: len(con.execute(f"pragma table_info({t})").fetchall()) for t in names}
    finally:
        con.close()
    counts = _table_counts(names)
    return {"dataset": entry, "head": [], "rows": None, "sampled": True, "nulls": {},
            "tables": [{"name": t, "rows": counts.get(t), "cols": cols[t], "desc": TABLE_HINTS.get(t, "")} for t in names],
            "note": "只读：行数是现数的（并行、每张表与整体都有时间预算）——留空的是没数出来，不是 0 行"}


def catalog(_: dict, __: Path) -> dict[str, Any]:
    """扫数据根 data/ 下的三类数据（ jobs/ 是下载任务，不是数据，不列），外加数据中枢（只读）。"""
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
            errors.append({"path": f"data/open/{mdir.name}", "error": _scrub(f"{type(e).__name__}: {e}", home(), "（数据根）")})
            continue
        if entry:
            datasets.append(entry)
    opt_root = root / "options"
    for p in sorted(opt_root.glob("opt_*.parquet")) if opt_root.is_dir() else []:
        try:
            datasets.append(_options_entry(p))
        except Exception as e:  # noqa: BLE001
            errors.append({"path": f"data/options/{p.name}", "error": _scrub(f"{type(e).__name__}: {e}", home(), "（数据根）")})
    datasets += _file_entries(root, errors)
    datasets += _hub_entries(errors)
    kinds: dict[str, int] = {}
    for d in datasets:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    return {"generated_at": _iso(time.time()), "data_root": "data/（QuantMan 数据根）", "datasets": datasets,
            "counts": kinds, "errors": errors, "jobs_dir": "data/jobs/（下载任务，不在这里列）"}


def _find(dataset_id: str) -> tuple[dict[str, Any], Path | None]:
    """id → 目录里的那一条与它在数据根下的位置。只认目录里列出来的 id（白名单），不按字符串拼路径。

    数据中枢的条目（只读）也找得到，但位置是 None：它们不在 QuantMan 数据根里，能看、不能动。
    """
    for entry in catalog({}, Path())["datasets"]:
        if entry["id"] == dataset_id:
            if not entry.get("deletable") and entry.get("kind") != "hub":
                raise LabError(f"数据集 {dataset_id} 不在 QuantMan 数据根里（{entry.get('note', '')}）：不能对它做这个操作")
            return entry, (home() / entry["path"]) if entry.get("deletable") else None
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
    """前几行（给命令行与界面看的样例；值都是字符串或空）。零点的时间戳只留日期：日线显示 ``2019-01-02``。

    2026-12-22 净室实测：``str(Timestamp)`` 给出 ``2015-01-05 00:00:00``，命令行的列宽把它截成 ``2015-01-05 00:00:0``，
    像是数据有问题；带时分秒的（分钟线）原样显示。列的类型另在 ``types`` 里，这里不丢信息。
    """
    out = []
    for row in df.head(n).to_dict("records"):
        out.append({str(k): _cell(v) for k, v in row.items()})
    return out


def _cell(v: Any) -> str | None:
    if v is None or (not isinstance(v, (list, dict)) and pd.isna(v)):
        return None
    s = str(v)
    return s[:10] if MIDNIGHT_RE.match(s) else s


def detail(params: dict, __: Path) -> dict[str, Any]:
    entry, _ = _find(str(params.get("id") or ""))
    rows = max(1, min(int(params.get("rows") or 20), 200))
    if entry["kind"] == "hub":
        if entry.get("market") is None:
            return _hub_tables_detail(entry)
        return _hub_market_detail(entry, rows)
    df = _load(entry)
    time_col, code_col = _pick(list(df.columns), TIME_COLS), _pick(list(df.columns), CODE_COLS)
    empty = not len(df)          # 0 行（只有表头）：isna().mean() 给的是 nan 不是 0，此前显示成「空值比例 nan%」
    out: dict[str, Any] = {"dataset": entry, "head": _records(df, rows),
                           "types": {str(c): str(t) for c, t in df.dtypes.items()},
                           "nulls": {} if empty else
                           {str(c): round(float(v), 4) for c, v in df.isna().mean().items() if v}}
    out["rows"] = int(len(df))
    if empty:
        out["note"] = "这个数据集是 0 行（只有表头，或还没有数据）：没有空值比例可算"
    if time_col and code_col:
        out["per_code"] = _per_code(df, time_col, code_col)
    return out


def audit(params: dict, __: Path) -> dict[str, Any]:
    entry, _ = _find(str(params.get("id") or ""))
    if entry["kind"] == "hub":
        if entry.get("market") is None:
            raise LabError("基础表没有时间列与代码列：体检是给行情长表的")
        d, years = _hub_latest_daily(entry)        # 没有按年分片的日线：这里就把怎么看说清楚
        if not entry.get("auditable"):
            raise LabError(f"{entry['id']} 体检不了：{entry.get('audit_note') or '最新一年分片读不了'}")
        df = pd.read_parquet(d / f"{years[-1]}.parquet")
        if len(df) > HUB_AUDIT_MAX_ROWS:
            raise LabError(f"最新一年分片 {len(df):,} 行，超过体检上限 {HUB_AUDIT_MAX_ROWS:,} 行")
        df = df.assign(time=_local_time(df["time"], str(entry["market"])))
        out = audit_frame(df)
        out["dataset"] = entry["id"]
        out["note"] = f"只读：只体检了数据中枢里 {years[-1]} 年这一片日线（{len(df):,} 行），不是全历史"
        return out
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
