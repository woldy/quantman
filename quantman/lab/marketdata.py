"""多资产数据读取（只读）：行情目录的 K 线、数据中枢 sqlite 的基础表与合约信息、数据地图。

QuantMan 不只做股票投研——数据中枢里有国内期货、可转债、场内基金与净值、股指、外汇、加密现货与永续、
港美股；期权行情不在共享行情目录里（那里只有零星几条），由 ``quantman data fetch-options`` 采到
QuantMan 数据根 ``data/options/``。

配方（``action``）：

- ``catalog``：数据地图——各市场的年份范围与行数、sqlite 表与行数、期权数据概况；
- ``kline``：读某个市场的日线 / 分钟线（按年份分片的 parquet；或按合约的 CSV），去重（time, code）、
  时间戳归一成交易所本地时间，可落盘到研究工作区；
- ``table``：只读查 sqlite 基础表（合约条款、净值、财务、宏观……），条件只接受「列 运算符 字面量」；
- ``contracts``：期货 / 可转债 / 基金的合约与条款速查。

硬规则：行情目录与 sqlite 只读（sqlite 以 immutable 打开）；配方只往研究工作区写 ``out`` 文件。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import LabError
from .paths import db_path, in_cwd, market_root, options_dir

_MARKET_TZ = {
    "cn_stock": "Asia/Shanghai", "cn_index": "Asia/Shanghai", "cn_fund": "Asia/Shanghai",
    "cn_cb": "Asia/Shanghai", "cn_future": "Asia/Shanghai", "cn_option": "Asia/Shanghai",
    "hk_stock": "Asia/Hong_Kong", "us_stock": "America/New_York", "global_fx": "UTC",
    "global_cryptospot": "UTC", "global_cryptoswap": "UTC",
}
MARKETS = {
    "cn_stock": "A 股个股（日线 2000 起，含 1 分钟线）",
    "cn_index": "境内股指（000300.SH 这类宽基与行业指数，含指数成分见 sqlite）",
    "cn_fund": "场内基金 / ETF（日线行情；场外基金净值见 sqlite fund_nav）",
    "cn_cb": "可转债（条款见 sqlite cb_basic）",
    "cn_future": "国内期货（逐合约 + 数据源给的主力连续合约，代码形如 AU.SHF；乘数与交割日见 sqlite futures_basic）",
    "cn_option": "境内期权（共享行情目录里只有零星几条——完整行情用 quantman data fetch-options 采到 QuantMan 数据根）",
    "hk_stock": "港股",
    "us_stock": "美股（日线 2015 起）",
    "global_fx": "外汇与全球品种报价（FXCM 口径，含指数、商品、个股的差价报价，代码形如 USDCNH.FXCM）",
    "global_cryptospot": "加密现货（币安口径，日线 2022 起）",
    "global_cryptoswap": "加密永续合约（币安 U 本位，日线 2022 起）",
}
# sqlite 基础表里最常用的几类（说明给模型看；不在表里的也能查，只要表存在）
TABLE_HINTS = {
    "futures_basic": "期货合约：乘数、交易单位、上市 / 退市日、交割月份、最后交割日",
    "futures_daily": "期货日线：结算价、持仓量（oi）、成交与额",
    "futures_holding": "期货会员持仓排名（成交量 / 多头 / 空头持仓及其变化）",
    "futures_trade_cal": "期货交易日历",
    "cb_basic": "可转债条款：转股价、转换期、赎回与利率条款、正股代码",
    "cb_daily": "可转债日线", "cb_call": "可转债赎回公告", "cb_issue": "可转债发行", "cb_share": "可转债转股结果",
    "fund_basic": "基金基本信息：类型、基准、管理人与费率", "fund_nav": "基金净值（单位 / 累计 / 复权）",
    "fund_daily": "场内基金日线", "fund_portfolio": "基金持仓", "fund_share": "基金份额",
    "fx_daily": "外汇日线（买卖价）", "fx_basic": "外汇品种信息",
    "astock_index_basic": "境内指数基本信息", "astock_index_member": "指数成分（进出日期）",
    "astock_index_weight": "指数成分权重", "astock_index_daily": "指数日线", "astock_index_dailybasic": "指数估值",
    "astock_price_daily_basic": "A 股每日指标（市值、换手、估值、量比）",
    "astock_finance_indicator": "A 股财务指标（ROE、毛利率、周转……按公告日）",
    "astock_finance_balancesheet": "A 股资产负债表", "astock_finance_income": "A 股利润表",
    "astock_finance_cashflow": "A 股现金流量表", "astock_finance_dividend": "分红送股",
    "astock_finance_forecast": "业绩预告", "astock_finance_express": "业绩快报",
    "astock_market_margin_detail": "融资融券明细", "astock_market_top10_floatholders": "十大流通股东",
    "astock_trade_cal": "A 股交易日历", "astock_price_adj_factor": "复权因子",
    "econo_cn_cpi": "CPI", "econo_cn_ppi": "PPI", "econo_cn_m": "货币供应量（M0/M1/M2）", "econo_gdp": "GDP",
    "econo_shibor": "Shibor", "econo_shibor_lpr": "LPR", "econo_gz_index": "国债指数",
    "econo_us_tycr": "美债名义收益率曲线（m1 / m2 / m3 / m6 / y1 / y2 / y3 / y5 / y7 / y10 / y20 / y30，%）——拟合曲线用这张",
    "econo_us_trycr": "美债实际利率（TIPS）曲线（只有 y5–y30）——与名义相差约一个通胀预期，不能混进同一条曲线",
    "econo_us_tbr": "美国国库券 4 周–52 周：*_bd 贴现率、*_ce 等效收益率（与曲线口径一致，交叉核对用）",
    "econo_us_tltr": "长期国债利率月度均值（ltc / cmt）", "econo_us_trltr": "长期国债实际利率月度均值",
}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COND = [
    re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*(=|!=|<>|>=|<=|>|<|LIKE|like)\s*('[^']*'|[A-Za-z0-9_.+-]+)$"),
    re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s+(NOT\s+)?IN\s*\(\s*('[^']*'|[A-Za-z0-9_.+-]+)"
               r"(\s*,\s*('[^']*'|[A-Za-z0-9_.+-]+))*\s*\)$"),
    re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s+IS\s+(NOT\s+)?NULL$"),
    re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s+BETWEEN\s+('[^']*'|[A-Za-z0-9_.+-]+)\s+AND\s+('[^']*'|[A-Za-z0-9_.+-]+)$"),
]
_INTERNAL = re.compile(r"^(_vip_|sqlite_)")
DEFAULT_LIMIT = 500
MAX_LIMIT = 50_000


def _connect() -> sqlite3.Connection:
    p = db_path()
    if p is None or not p.is_file():
        raise LabError("找不到数据中枢的 sqlite（行情目录下 ../db/tushare.sqlite）；设 QUANTMAN_DB 指向它——"
                      "没有数据中枢的机器用开源数据（quantman data fetch-open）")
    return sqlite3.connect(f"file:{p}?mode=ro&immutable=1", uri=True)


def _tables(con: sqlite3.Connection) -> list[str]:
    rows = con.execute("select name from sqlite_master where type='table' order by name").fetchall()
    return [r[0] for r in rows if not _INTERNAL.match(r[0])]


def _records(df: pd.DataFrame) -> list[dict]:
    if df.empty:
        return []
    return json.loads(df.to_json(orient="records", date_format="iso", force_ascii=False))


def _local_time(s: pd.Series, market: str) -> pd.Series:
    """时间戳归一成交易所本地时间（去时区、保留墙上时间）；无时区的按该市场时区理解后同样去时区。

    逐文件做：同一市场不同年份的分片时区写法可能不同（港股 2010 年代是 +08:00、近年是 Asia/Hong_Kong），
    先拼表再转换会因 schema 不一致直接失败。
    """
    if isinstance(s.dtype, pd.DatetimeTZDtype):
        return s.dt.tz_localize(None)
    try:
        t = pd.to_datetime(s)
    except ValueError:  # object 列里混着带时区的 datetime（港股分片就是这种写法）
        t = pd.to_datetime(s, utc=True)
    if isinstance(t.dtype, pd.DatetimeTZDtype):
        return t.dt.tz_convert(_MARKET_TZ.get(market, "UTC")).dt.tz_localize(None)
    return t
    return s


def catalog(_: dict, __: Path) -> dict:
    root = market_root()
    out: dict = {"market_root": str(root) if root else None,
                 "db": str(db_path()) if db_path() else None, "markets": [], "tables": []}
    if root is not None:
        for name, desc in MARKETS.items():
            base = root / "kline" / "codebased" / name
            entry: dict = {"name": name, "desc": desc, "freqs": {}}
            for freq in ("1d", "1m"):
                d = base / freq
                if not d.is_dir():
                    continue
                years = sorted(p.stem for p in d.glob("*.parquet") if p.stem.isdigit())
                info: dict = {"yearly_parquet": [years[0], years[-1]] if years else None}
                if freq == "1d" and years:
                    rows = 0
                    for y in years:
                        try:
                            rows += pq.ParquetFile(d / f"{y}.parquet").metadata.num_rows
                        except Exception:  # noqa: BLE001 — 单个分片坏了不该让整张地图失败
                            pass
                    info["rows"] = rows
                csv_years = sorted(p.name for p in d.iterdir() if p.is_dir() and p.name.isdigit())
                if csv_years:
                    info["per_code_csv_years"] = [csv_years[0], csv_years[-1]]
                if not years and not csv_years:
                    continue
                entry["freqs"][freq] = info
            if entry["freqs"]:
                out["markets"].append(entry)
    open_info: dict = {}
    try:
        from .opendata import _catalog

        open_info = _catalog()
    except Exception:  # noqa: BLE001 — 开源数据目录读不了不该影响整张地图
        open_info = {}
    odb = options_dir()
    quotes = odb / "opt_daily.parquet"
    basic = odb / "opt_basic.parquet"
    out["open_data"] = open_info
    out["options"] = {"dir": "data/options/（QuantMan 数据根）", "daily_quotes": _parquet_rows(quotes), "basic": _parquet_rows(basic),
                      "note": "期权行情不在共享行情目录里；`quantman data fetch-options` 采集后落在这里"}
    if db_path() is not None and db_path().is_file():  # 没有数据中枢的机器：只有开源数据，表一段为空
        con = _connect()
        try:
            names = _tables(con)
            cols_by = {t: [r[1] for r in con.execute(f"pragma table_info({t})")] for t in names}
        finally:
            con.close()
        counts = _counts(names)
        out["tables"] = [{"name": t, "rows": counts.get(t), "cols": len(cols_by[t]), "desc": TABLE_HINTS.get(t, "")}
                         for t in names]
    return out


def _counts(names: list[str], budget_s: float = 20.0, workers: int = 8) -> dict[str, int]:
    """各表行数（多连接并行数，带墙钟预算）；超时没数出来的表不写 rows——地图不该被一张大表拖住。"""
    from concurrent.futures import ThreadPoolExecutor

    def one(t: str) -> tuple[str, int] | None:
        try:
            con = _connect()
            try:
                return t, int(con.execute(f"select count(*) from {t}").fetchone()[0])
            finally:
                con.close()
        except sqlite3.Error:
            return None

    t0 = time.monotonic()
    out: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, t) for t in names]
        for f in futs:
            if time.monotonic() - t0 > budget_s:
                break
            r = f.result()
            if r:
                out[r[0]] = r[1]
    return out


def _adj_cache() -> Path:
    """缓存文件名带上数据中枢 sqlite 路径的哈希：换一个库（比如测试里的合成库）绝不会读到别的库的因子。"""
    import hashlib

    from .paths import home

    tag = hashlib.sha1(str(db_path()).encode("utf-8")).hexdigest()[:8] if db_path() is not None else "none"
    return home() / "data" / f"adj_factor-{tag}.parquet"


def ensure_adj_cache() -> Path | None:
    """A 股复权因子落到 QuantMan 数据根的 parquet 缓存（按交易日排序，读取时按日期下推）。

    行情目录与面板里的 ``close`` 都是**未复权**价（2026-12-13 三因子实跑时被研究员量化：送转 / 除权被当成亏损，
    SMB 年化被虚增约 5 个百分点）。sqlite 的复权因子表 1,900 万行、只在日期上有索引，按代码查要全表扫——所以全量导出一次，
    之后按日期范围读 parquet。数据中枢有新交易日（缓存过期）就整体重建（约半分钟）。没有 sqlite 返回 None。
    """
    if db_path() is None:
        return None
    cache = _adj_cache()
    con = _connect()
    try:
        db_max = str(con.execute("select max(trade_date) from astock_price_adj_factor").fetchone()[0] or "")
    finally:
        con.close()
    if cache.is_file():
        try:
            cached_max = str(pq.read_table(cache, columns=["trade_date"]).column("trade_date").to_pandas().max())
        except Exception:  # noqa: BLE001 — 缓存坏了就重建
            cached_max = ""
        if cached_max and db_max and cached_max >= db_max:
            return cache
    import pyarrow as pa

    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tmp.parquet")
    writer: pq.ParquetWriter | None = None
    con = _connect()
    try:
        for chunk in pd.read_sql_query("select ts_code, trade_date, adj_factor from astock_price_adj_factor", con,
                                       chunksize=2_000_000):
            chunk = chunk.sort_values("trade_date")
            table = pa.Table.from_pandas(chunk, preserve_index=False)
            if writer is None:
                writer = pq.ParquetWriter(tmp, table.schema, compression="zstd")
            writer.write_table(table)
    finally:
        con.close()
        if writer is not None:
            writer.close()
    if not tmp.is_file():
        raise LabError("复权因子表读出来是空的")
    os.replace(tmp, cache)
    return cache


def adjust_factors(code: np.ndarray, close: np.ndarray, factor: np.ndarray, *, big: float = 0.35,
                   flat: float = 0.10, back: float = 0.25) -> tuple[np.ndarray, int]:
    """识别并抹平复权因子的「坏点」：因子单日跳变、复权收益超过 ``big``，而原始价几乎没动（|原始收益| < ``flat``）。

    真除权日原始价会按同一比例反向跳变（10 送 10：价格减半、因子翻倍，复权收益≈0），是「价格确认过」的可信锚点。
    数据中枢的因子表确有坏点（抽样 728 只 × 12 年、155 万行里 4 行：如 000001.SZ 2018-08-16 起 9 个交易日因子掉到
    0.63 倍、8-28 又跳回）——坏点与其后「因子没再变」的行一直持续到下一个可信锚点为止，全部按坏点之前的可信水平抹平；
    跳回到可信水平附近（±``back``）的那一行视为恢复正常，保留它的因子。返回 (修正后的因子, 抹平的行数)。
    """
    code = np.asarray(code)
    close = np.asarray(close, dtype=float)
    f = np.array(factor, dtype=float, copy=True)
    if len(f) < 2:
        return f, 0
    first = np.r_[True, code[1:] != code[:-1]]
    with np.errstate(divide="ignore", invalid="ignore"):
        fr = f / np.roll(f, 1) - 1.0          # 因子的变化
        pr = close / np.roll(close, 1) - 1.0  # 原始价的变化
    fr[first] = 0.0
    pr[first] = 0.0
    approx = (1.0 + fr) * (1.0 + pr) - 1.0    # 复权收益的近似（相邻两行）
    changed = np.abs(fr) > 0.05
    with np.errstate(invalid="ignore"):
        confirmed = changed & (np.abs(approx) <= big)                       # 价格同向确认：真除权，可信锚点
        suspect = changed & (np.abs(approx) > big) & (np.abs(pr) < flat)    # 因子跳了、价格没动：可疑
    level = np.where(confirmed, f, np.nan)
    level[first] = np.where(np.isnan(level[first]), f[first], level[first])  # 开头的水平当锚点
    reject = np.zeros(len(f), dtype=bool)
    accept = confirmed.copy()
    sane: dict = {}
    for i in np.flatnonzero(suspect):
        c = code[i]
        s = sane.get(c)
        if s is None:
            j = i - 1
            while j >= 0 and code[j] == c and np.isnan(level[j]):
                j -= 1
            s = level[j] if (j >= 0 and code[j] == c) else f[i]
        if np.isfinite(s) and s > 0 and abs(f[i] / s - 1.0) <= back:
            sane[c] = f[i]        # 回到可信水平附近：恢复正常，保留
            level[i] = f[i]
            accept[i] = True
        else:
            reject[i] = True      # 坏点开始：从这里到下一个可信锚点之前都按 s 抹平
    grp = pd.Series(code)
    filled = pd.Series(level).groupby(grp).ffill().groupby(grp).bfill().to_numpy()
    # 坏点区间：从坏点那一行起，到下一个「可信锚点」（价格确认的真除权日，或回到可信水平的恢复行）之前
    closing = accept | confirmed
    delta = np.where(reject, 1, 0) + np.where(closing, -1, 0)
    cum = pd.Series(delta).groupby(grp).cumsum().to_numpy()
    rej_count = pd.Series(reject.astype(int)).groupby(grp).cumsum().to_numpy()
    first_rej = reject & (rej_count == 1)
    # 第一个坏点之前的锚点不该把计数压成负数：按代码把起点校正到第一个坏点处为 1
    base = pd.Series(np.where(first_rej, cum - 1.0, np.nan)).groupby(grp).ffill().groupby(grp).bfill().to_numpy()
    depth = cum - np.nan_to_num(base, nan=0.0)
    inside = (depth > 0) & ~closing
    fixed = np.where(inside, filled, f)
    n_fixed = int((inside & (f != fixed)).sum())
    return np.array(fixed, dtype=float, copy=True), n_fixed


def adj_factors(codes, start: str, end: str) -> pd.DataFrame | None:
    """指定代码与日期区间内的复权因子：[code, date(YYYY-MM-DD), adj_factor]；没有数据中枢返回 None。"""
    cache = ensure_adj_cache()
    if cache is None:
        return None
    s, e = str(start).replace("-", ""), str(end).replace("-", "")
    t = pq.read_table(cache, columns=["ts_code", "trade_date", "adj_factor"],
                      filters=[("trade_date", ">=", s), ("trade_date", "<=", e)])
    df = t.to_pandas()
    df = df[df["ts_code"].isin(set(map(str, codes)))]
    if not len(df):
        return pd.DataFrame(columns=["code", "date", "adj_factor"])
    # 数据中枢有过整日重复入库（如 2026-10-28）：因子表同一天同一条目可能出现两次，合并前必须去重，否则行数会翻倍
    df = df.drop_duplicates(subset=["ts_code", "trade_date"], keep="last")
    dates = pd.to_datetime(df["trade_date"].astype(str)).dt.strftime("%Y-%m-%d")
    return pd.DataFrame({"code": df["ts_code"].to_numpy(), "date": dates.to_numpy(),
                         "adj_factor": df["adj_factor"].to_numpy(dtype=float)})


def _parquet_rows(p: Path) -> int | None:
    return pq.ParquetFile(p).metadata.num_rows if p.is_file() else None


def kline(params: dict, cwd: Path) -> dict:
    market = str(params.get("market") or "")
    if market not in MARKETS:
        raise LabError(f"market 须是 {sorted(MARKETS)} 之一：{market!r}")
    freq = str(params.get("freq") or "1d")
    if freq not in ("1d", "1m"):
        raise LabError("freq 只支持 1d / 1m")
    if params.get("adjusted") and (market != "cn_stock" or freq != "1d"):
        raise LabError("adjusted 只支持 cn_stock 的日线——数据中枢只有 A 股的复权因子表（指数 / ETF 不需要，港股美股没有）")
    source = str(params.get("source") or "auto")
    if source not in ("auto", "hub", "open"):
        raise LabError("source 须是 auto（有数据中枢用中枢，否则用开源数据）/ hub / open")
    from .paths import home as _home

    # 找不到行情目录 = 这台机器没有数据中枢（新部署就是这样）：auto / open 直接读开源数据。
    # 净室实测卡在这里：没有数据中枢的机器用 fetch-open 拉完数据，这一步仍然报「找不到行情目录」，
    # 「有开源行情就能跑」的任务第一步就断。只有明确要数据中枢（source=hub）时才把它当错误。
    root = market_root()
    if root is None and source == "hub":
        raise LabError("本机没有数据中枢的行情目录（没有挂接点，也没设 QUANTMAN_MARKET）；"
                       "开源数据请去掉 source=hub，或 quantman data fetch-open 拉日线")
    codes = [str(c) for c in (params.get("codes") or [])]
    start, end = str(params.get("start") or ""), str(params.get("end") or "")
    cols = [str(c) for c in (params.get("columns") or [])] or None
    preview = int(params.get("preview") or 12)
    base = (root / "kline" / "codebased" / market / freq) if root is not None else None
    open_base = _home() / "data" / "open" / market / freq
    # 两边都有（auto）：中枢在前、开源数据在后合并——开源数据是使用者自己拉的、更新，
    # 重复的 (time, code) 以开源数据为准（见下面的 drop_duplicates(keep="last")）
    if source == "open" or (source == "auto" and (base is None or not base.is_dir())):
        base = open_base  # 开源数据（akshare 拉到 QuantMan 数据根，同一种分片格式）
        if not base.is_dir():
            hint = (f"先拉开源数据：quantman data fetch-open --market {market} --codes …" if source == "open"
                    else f"本机既没有数据中枢的 {market}，也没拉过开源数据：quantman data fetch-open --market {market} --codes …")
            raise LabError(f"行情目录里没有这个市场 / 频率：{base}；{hint}")
    if not base.is_dir():
        raise LabError(f"行情目录里没有这个市场 / 频率：{base}")
    y0 = int(start[:4]) if len(start) >= 4 else 0
    y1 = int(end[:4]) if len(end) >= 4 else 9999
    frames: list[pd.DataFrame] = []
    sources: list[str] = []
    yearly = sorted(p for p in base.glob("*.parquet") if p.stem.isdigit() and not p.name.endswith(".tmp.parquet")
                    and y0 <= int(p.stem) <= y1)
    if source == "auto" and base != open_base and open_base.is_dir():
        yearly += sorted(p for p in open_base.glob("*.parquet") if p.stem.isdigit() and y0 <= int(p.stem) <= y1)
    used_source = "open" if base == open_base else ("hub+open" if any(str(p).startswith(str(open_base)) for p in yearly) else "hub")
    for p in yearly:
        try:
            filters = [("code", "in", codes)] if codes else None
            t = pq.read_table(p, columns=cols, filters=filters)
        except Exception as e:  # noqa: BLE001 — 分片 schema 不齐等，如实报
            raise LabError(f"读取 {p.name} 失败：{e!r}") from e
        df = t.to_pandas()
        if len(df):
            frames.append(df)
            sources.append(p.name)
    if not yearly and codes:  # 没有年度分片时退到逐合约 CSV
        for code in codes:
            for y in sorted(d for d in base.iterdir() if d.is_dir() and d.name.isdigit() and y0 <= int(d.name) <= y1):
                f = y / f"{code}.csv"
                if f.is_file():
                    frames.append(pd.read_csv(f))
                    sources.append(str(f.relative_to(base)))
    if not frames:
        return {"market": market, "freq": freq, "rows": 0, "sources": [],
                "note": "该区间没有数据（或没有这些代码）；合约是否存在可用 action=contracts 核对"}
    df = pd.concat(frames, ignore_index=True)
    if "time" not in df.columns or "code" not in df.columns:
        raise LabError(f"分片里没有 time / code 列：{list(df.columns)[:12]}")
    if cols is None or "time" in cols:
        df["time"] = _local_time(df["time"], market)
    dup = int(df.duplicated(subset=["time", "code"]).sum())
    if dup:
        df = df.drop_duplicates(subset=["time", "code"], keep="last")
    if start:
        df = df[df["time"] >= pd.Timestamp(start)]
    if end:
        df = df[df["time"] <= pd.Timestamp(end) + pd.Timedelta(hours=23, minutes=59)]
    df = df.sort_values(["code", "time"], kind="stable").reset_index(drop=True)
    if freq == "1d":
        df.insert(0, "date", df["time"].dt.strftime("%Y-%m-%d"))
    adjusted: dict = {}
    if params.get("adjusted"):
        if not len(df):
            raise LabError("区间里没有行情，无从复权")
        adj = adj_factors(df["code"].unique().tolist(), str(df["date"].min()), str(df["date"].max()))
        if adj is None:
            raise LabError("找不到复权因子（数据中枢 sqlite）；设 QUANTMAN_DB 指向它")
        n_before = len(df)
        df = df.merge(adj, on=["code", "date"], how="left")
        if len(df) != n_before:  # 合并复权因子不该改变行数（因子表有重复日期时会）——保命检查
            df = df.drop_duplicates(subset=["code", "time"], keep="first")
            if len(df) != n_before:
                raise LabError("合并复权因子后行数对不上：因子表与行情的 (代码, 日期) 不是一一对应")
        missing = int(df["adj_factor"].isna().sum())
        # 因子在两次除权之间恒定：缺失的按代码前后填充（停牌 / 因子表缺日）
        df["adj_factor"] = df.groupby("code")["adj_factor"].ffill().bfill()
        fixed_fac, glitches = adjust_factors(df["code"].to_numpy(), df["close"].to_numpy(dtype=float),
                                            df["adj_factor"].to_numpy(dtype=float))
        df["adj_factor"] = fixed_fac
        df["adj_close"] = df["close"].to_numpy(dtype=float) * df["adj_factor"].to_numpy(dtype=float)
        df["ret"] = df.groupby("code")["adj_close"].pct_change()
        adjusted = {"price": "close 是未复权价；adj_close = close × adj_factor；ret 是复权后的简单收益（同一代码相邻两行）",
                    "rows_missing_adj_factor": missing, "factor_glitches_neutralized": glitches,
                    "note": "停牌期间的收益会并到复牌日；首行 ret 为空。行情目录与面板的 close 都未复权——个股收益别直接用 close 算；"
                            "因子表的坏点（因子跳变而价格没动）已按前值抹平，行数见 factor_glitches_neutralized"}
    rec: dict = {"market": market, "freq": freq, "rows": int(len(df)), "duplicates_removed": dup,
                 "sources": [sources[0], sources[-1]] if sources else [], "n_files": len(sources),
                 "source": used_source,
                 "columns": list(map(str, df.columns))}
    if "open" in used_source:
        # 开源日线那一半可能是示例 / 合成行情：结果里带 synthetic 与一句说明，研究员不会把它当真实行情
        from .. import synthetic
        from .paths import home

        rec.update(synthetic.describe(synthetic.read(home(), market)))
    if used_source == "open":
        rec["source_note"] = rec.get("note") or "开源数据（akshare 拉到 QuantMan 数据根 data/open/，复权与换月口径由数据源决定）"
    elif used_source == "hub+open":
        rec["source_note"] = "数据中枢 + 开源数据合并（重复的 (日期, 代码) 以开源数据为准）"
    if len(df):
        per = df.groupby("code")["time"].agg(["min", "max", "count"])
        rec["codes"] = int(len(per))
        rec["time_range"] = [str(df["time"].min()), str(df["time"].max())]
        rec["by_code"] = [{**{"code": i}, **{k: str(v) for k, v in r.items()}} for i, r in per.head(30).iterrows()]
    out = params.get("out")
    if out:
        dest = in_cwd(str(out), cwd)
        df.to_parquet(dest, index=False) if str(dest).endswith(".parquet") else df.to_csv(dest, index=False)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    else:
        rec["head"] = _records(df.head(preview))
        if len(df) > preview:
            rec["head_truncated"] = f"只回前 {preview} 行；要完整数据请传 out 落盘"
    if adjusted:
        rec["adjusted"] = adjusted
    return rec


def _where(conds: list) -> tuple[str, list]:
    parts, args = [], []
    for c in conds:
        c = str(c).strip()
        if not any(r.match(c) for r in _COND):
            raise LabError(f"查询条件只接受「列 运算符 字面量」：{c!r}")
        parts.append(c)
    return (" where " + " and ".join(parts)) if parts else "", args


def table(params: dict, cwd: Path) -> dict:
    name = str(params.get("table") or "")
    if not _IDENT.match(name):
        raise LabError("table 须是表名（字母、数字、下划线）")
    con = _connect()
    try:
        names = _tables(con)
        if name not in names:
            raise LabError(f"sqlite 里没有表 {name!r}；相近的：{[n for n in names if name[:4] in n][:8]}")
        cols = [str(c) for c in (params.get("columns") or [])]
        if cols and not all(_IDENT.match(c) for c in cols):
            raise LabError("columns 只接受列名")
        all_cols = [r[1] for r in con.execute(f"pragma table_info({name})")]
        bad = [c for c in cols if c not in all_cols]
        if bad:
            raise LabError(f"表 {name} 没有列 {bad}；可用列：{all_cols[:40]}")
        where, _ = _where(list(params.get("where") or []))
        order = str(params.get("order_by") or "")
        if order and not _IDENT.match(order):
            raise LabError("order_by 只接受单个列名")
        limit = int(params.get("limit") or DEFAULT_LIMIT)
        limit = max(1, min(limit, MAX_LIMIT))
        sql = f"select {', '.join(cols) if cols else '*'} from {name}{where}"
        if order:
            sql += f" order by {order}"
        sql += f" limit {limit}"
        df = pd.read_sql_query(sql, con)
    finally:
        con.close()
    rec: dict = {"table": name, "rows": int(len(df)), "columns": list(map(str, df.columns)), "sql": sql}
    out = params.get("out")
    if out:
        dest = in_cwd(str(out), cwd)
        df.to_parquet(dest, index=False) if str(dest).endswith(".parquet") else df.to_csv(dest, index=False)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
        rec["head"] = _records(df.head(5))
    else:
        rec["records"] = _records(df.head(int(params.get("preview") or 40)))
        if len(df) > int(params.get("preview") or 40):
            rec["records_truncated"] = "只回前若干行；要完整数据请传 out 落盘"
    if len(df) >= limit:
        rec["limit_hit"] = f"结果达到上限 {limit}（可能被截断）——加条件、加 order_by，或传 out 落盘（上限 {MAX_LIMIT}）"
    return rec


def contracts(params: dict, __: Path) -> dict:
    kind = str(params.get("kind") or "")
    code = str(params.get("code") or "").strip()
    if not code:
        raise LabError("contracts 需要 code（如 AU.SHF、AU、113050.SH、510050.SH）")
    con = _connect()
    try:
        names = _tables(con)
        if kind in ("futures", "cb", "fund") or kind == "":
            tbl = {"futures": "futures_basic", "cb": "cb_basic", "fund": "fund_basic"}.get(kind)
            if tbl is None:  # 按代码形态猜
                if re.fullmatch(r"[A-Za-z]{1,3}(\d{3,4})?\.(SHF|DCE|ZCE|INE|GFE|CFFEX)", code) or (
                        code[:-4].isalpha() and code.endswith((".SHF", ".DCE", ".ZCE", ".INE", ".GFE"))):
                    tbl = "futures_basic"
                elif code.endswith((".SH", ".SZ")) and code[:2] in ("11", "12", "51", "15", "16", "18", "50", "58"):
                    tbl = "cb_basic" if code.startswith(("11", "12")) else "fund_basic"
                else:
                    tbl = "fund_basic"
            if tbl not in names:
                raise LabError(f"sqlite 里没有表 {tbl}")
            key = {"futures_basic": "ts_code", "cb_basic": "ts_code", "fund_basic": "ts_code"}[tbl]
            if tbl == "futures_basic" and not re.search(r"\d{3,4}\.", code):
                variety = code.split(".")[0].upper()
                df = pd.read_sql_query(
                    "select * from futures_basic where upper(fut_code)=? order by list_date", con, params=[variety])
            else:
                df = pd.read_sql_query(f"select * from {tbl} where {key}=?", con, params=[code])
                if df.empty and tbl == "fund_basic":
                    df = pd.read_sql_query(f"select * from fund_basic where {key}=?", con, params=[code])
        else:
            raise LabError("kind 只支持 futures / cb / fund")
    finally:
        con.close()
    rec: dict = {"kind": kind or "auto", "code": code, "rows": int(len(df))}
    if len(df) and kind == "futures" and len(df) > 1:
        rec["summary"] = {"first_list": str(df["list_date"].min()), "last_list": str(df["list_date"].max()),
                          "multipliers": sorted(set(map(str, df["multiplier"].dropna())))[:8]}
        rec["recent"] = _records(df.tail(int(params.get("preview") or 8)))
    else:
        rec["records"] = _records(df)
    return rec


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "catalog":
        return catalog(params, cwd)
    if action == "kline":
        return kline(params, cwd)
    if action == "table":
        return table(params, cwd)
    if action == "contracts":
        return contracts(params, cwd)
    if action == "audit":
        return _audit(params, cwd)
    raise LabError("action 须是 catalog / kline / table / contracts / audit")


# 每个 action 认的参数名（数值栈入口统一核对，见 quantman.lab.__main__）；新增参数时同步这里
KNOWN_PARAMS: dict[str, tuple[str, ...]] = {
    "catalog": (),
    "kline": ("market", "freq", "adjusted", "source", "codes", "start", "end", "columns", "preview", "out"),
    "table": ("table", "columns", "where", "order_by", "limit", "out", "preview"),
    "contracts": ("kind", "code", "preview"),
    "audit": ("file", "source", "start", "end", "jump"),
}


# ------------------------------------------------------------------ 数据体检
def audit_frame(df: pd.DataFrame, *, today: str | None = None, gap_days: int = 20, jump: float = 0.5) -> dict:
    """对一张长表做五项体检，返回**可读的发现**而不是一个分数。

    为什么要有它：数据问题（重复入库、整段缺口、复权因子坏点、单日暴涨暴跌、幸存者偏差）在回测里不会报错，
    只会让结果悄悄错掉。这里逐项点名，让研究员在开工前就看见。

    参数：``time`` / ``code`` 两列必需；``close`` 可选（有则查价格与因子是否对得上、单日涨跌幅）；
    ``adj_factor`` 可选（有则查跳变；查涨跌幅时先把价格复权——未复权价在除权日腰斩是真的，不是坏点）；
    ``jump`` 是单日涨跌幅阈值（小数，缺省 50%）。
    """
    if not (isinstance(jump, (int, float)) and jump > 0):
        raise LabError(f"jump 须是正数（单日涨跌幅阈值，小数，如 0.5）：{jump!r}")
    for col in ("time", "code"):
        if col not in df.columns:
            raise LabError(f"体检表缺列 {col!r}（现有：{list(df.columns)}）")
    d = df.copy()
    d["time"] = pd.to_datetime(d["time"], errors="coerce")
    d = d.dropna(subset=["time"])
    if d.empty:
        raise LabError("体检表没有可用行（time 解析不出来）")
    out: dict = {"rows": int(len(d)), "codes": int(d["code"].nunique()),
                 "range": [str(d["time"].min().date()), str(d["time"].max().date())],
                 "issues": [], "summary": {}}

    # ① 重复：同一 (time, code) 出现多次——数据中枢出过整日重复入库
    dup = d.duplicated(subset=["time", "code"], keep=False)
    n_dup = int(dup.sum())
    if n_dup:
        worst = (d[dup].groupby("time").size().sort_values(ascending=False).head(3)
                 .to_dict())
        out["issues"].append({
            "kind": "duplicate", "severity": "high", "rows": n_dup,
            "detail": f"{n_dup} 行是重复的 (time, code)", "worst_days": {str(k.date()): int(v) for k, v in worst.items()},
            "hint": "按 (time, code) 去重后再用；整日重复通常是入库重跑造成的"})
    out["summary"]["duplicate_rows"] = n_dup

    # ② 缺口：同一 code 相邻两根 bar 的间隔异常。A 股自然间隔最长是春节 + 周末（约 10 天），
    #    阈值取 20 天才不会把正常休市当成缺口——默认值拍小了会产生「全员有缺口」的假警报。
    gaps: list[dict] = []
    d_sorted = d.sort_values(["code", "time"])
    d_sorted["gap"] = d_sorted.groupby("code")["time"].diff().dt.days
    big = d_sorted[d_sorted["gap"] > int(gap_days)]
    for (code,), g in big.groupby(["code"]):
        row = g.iloc[0]
        gaps.append({"code": str(code), "gap_days": int(row["gap"]),
                     "from": str((row["time"] - pd.Timedelta(days=int(row["gap"]))).date()),
                     "to": str(row["time"].date())})
    if gaps:
        gaps.sort(key=lambda x: -x["gap_days"])
        out["issues"].append({"kind": "gap", "severity": "medium", "count": len(gaps),
                              "detail": f"{len(gaps)} / {d['code'].nunique()} 个标的存在 >{gap_days} 天的间隔"
                                        f"（最长 {gaps[0]['gap_days']} 天，{gaps[0]['code']}）",
                              "worst": gaps[:5],
                              "hint": f"长缺口（>{gap_days} 天）会让滚动统计与回测的持仓假设失真；先确认是停牌还是漏采"})
    out["summary"]["gap_codes"] = len(gaps)
    out["summary"]["gap_days_threshold"] = int(gap_days)

    # ③ 复权因子坏点：因子跳变而价格没动（真除权必然伴随价格跳变）
    if "adj_factor" in d.columns:
        d_sorted = d.sort_values(["code", "time"])
        f = pd.to_numeric(d_sorted["adj_factor"], errors="coerce")
        chg = f / f.groupby(d_sorted["code"]).shift(1) - 1.0
        px = pd.to_numeric(d_sorted["close"], errors="coerce") if "close" in d_sorted.columns else None
        px_chg = (px / px.groupby(d_sorted["code"]).shift(1) - 1.0) if px is not None else None
        bad = d_sorted[(chg.abs() > 0.02) & (px_chg.abs() < 0.005 if px_chg is not None else False)]
        if len(bad):
            sample = bad.head(5)[["time", "code"]].astype(str).to_dict("records")
            out["issues"].append({
                "kind": "adj_factor_jump", "severity": "medium", "rows": int(len(bad)),
                "detail": f"{len(bad)} 行复权因子跳变 >2% 而价格几乎没动（<0.5%）",
                "sample": sample,
                "hint": "坏点会把收益算成亏损；按可信锚点抹平（价格确认的真除权 / 回到可信水平的恢复行）"})

    # ④ 单日涨跌幅：同一代码相邻两根 bar 的收盘价变化超过 jump（缺省 50%）。一行坏点会把它当天和下一天的收益
    #    都算错（先暴涨再跌回），重复 / 缺口 / 因子三项都查不出它——2026-12-22 净室复查：开源行情 510500.SH 2015-04-15
    #    按前一日收盘算是 +248.6%，audit 判 clean。阈值写进输出；命中就降级结论。
    n_jump = 0
    if "close" in d.columns:
        ds = d.sort_values(["code", "time"]).drop_duplicates(subset=["code", "time"], keep="last")
        px = pd.to_numeric(ds["close"], errors="coerce")
        adjusted = False
        if "adj_factor" in ds.columns:
            af = pd.to_numeric(ds["adj_factor"], errors="coerce")
            if af.notna().all() and (af > 0).all():
                px, adjusted = px * af, True
        prev = px.groupby(ds["code"]).shift(1)
        with np.errstate(divide="ignore", invalid="ignore"):
            chg = px / prev - 1.0
        hit = chg.abs() > jump
        n_jump = int(hit.sum())
        if n_jump:
            j = pd.DataFrame({"code": ds["code"].to_numpy(), "time": ds["time"].to_numpy(), "ret": chg.to_numpy(),
                              "prev_close": prev.to_numpy(), "close": px.to_numpy()})[hit.to_numpy()]
            worst = j.reindex(j["ret"].abs().sort_values(ascending=False).index).head(5)
            out["issues"].append({
                "kind": "price_jump", "severity": "high", "rows": n_jump, "threshold": jump,
                "detail": f"{n_jump} 行单日涨跌幅超过 ±{jump:.0%}（同一代码相邻两根 bar 的收盘价{'，已按复权因子复权' if adjusted else ''}）",
                "worst": [{"code": str(x.code), "time": str(pd.Timestamp(x.time).date()), "ret": round(float(x.ret), 4),
                           "prev_close": round(float(x.prev_close), 4), "close": round(float(x.close), 4)} for x in worst.itertuples()],
                "hint": "对照数据源核对这些日期：是坏点就从样本里剔掉，修不掉也要在研报里点名。"
                        "未复权行情的除权日、新股首日、涨跌幅不受限的市场（港美股）也可能命中——看它跟公司行为对不对得上"})
    out["summary"]["jump_rows"] = n_jump
    out["summary"]["jump_threshold"] = jump

    # ⑤ 幸存者偏差的近似：每个 code 的最后日期 vs 全样本最后日期
    last_by_code = d.groupby("code")["time"].max()
    last_all = last_by_code.max()
    stale = last_by_code[last_by_code < last_all - pd.Timedelta(days=365)]
    out["summary"]["stale_codes"] = int(len(stale))
    out["summary"]["stale_ratio"] = round(len(stale) / max(1, len(last_by_code)), 4)
    if len(stale) and len(stale) / max(1, len(last_by_code)) > 0.02:
        out["issues"].append({
            "kind": "survivorship", "severity": "high",
            "detail": f"{len(stale)} / {len(last_by_code)} 个标的的最后日期早于全样本一年以上",
            "hint": "股票池若按「今天还在」筛，回测会系统性高估；用含退市股的面板，或按 PIT 时点取成分"})

    out["verdict"] = "clean" if not out["issues"] else (
        "high" if any(i["severity"] == "high" for i in out["issues"]) else "medium")
    return out


def _audit(params: dict, cwd: Path) -> dict:
    """数据体检：给 file（CSV/parquet，长表含 time/code）或 panel（面板现取）或行情参数。"""
    if params.get("file"):
        # 体检要的是行情长表本身（time、code，可选 close / adj_factor）——不走收益表的读取器：
        # 那个会把日期列设成索引、只留收益列。净室实测：对 fetch-open 落下的开源日线分片报「缺列 time」
        from .assetpricing import read_input

        p = read_input(str(params["file"]), cwd)
        df = pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p)
        df = df.rename(columns={c: str(c).lower() for c in df.columns})
        return audit_frame(df if "time" in df.columns else df.rename(columns={"date": "time"}), jump=_jump(params))
    if str(params.get("source") or "panel") == "panel":
        # 面板体检不走 _from_panel（它要 start/end 且会算一堆因子列）——直接读 parquet，
        # 只取体检要的四列，按年份分片扫，避免一次性把 1200 万行读进内存
        import pyarrow.parquet as pq

        from .paths import panel_path
        pp = panel_path()
        if pp is None:
            raise LabError("找不到面板 parquet（设 QUANTMAN_PANEL，或 quantman init --panel）——面板是私有数据；"
                           "开源数据用 file 指向数据根 data/open/<市场>/1d/<年>.parquet")
        start = str(params.get("start") or "")
        end = str(params.get("end") or "")
        cols = ["time", "code", "close"]
        try:
            schema_names = set(pq.ParquetFile(pp).schema.names)
        except OSError as e:
            raise LabError(f"面板读不了：{e}") from e
        if "adj_factor" in schema_names:
            cols.append("adj_factor")
        filters = []
        if start:
            filters.append(("time", ">=", pd.Timestamp(start).to_pydatetime()))
        if end:
            filters.append(("time", "<=", pd.Timestamp(end).to_pydatetime()))
        try:
            tbl = pq.read_table(pp, columns=cols, filters=filters or None)
        except Exception as e:  # noqa: BLE001 — 面板坏点/类型不符都要收敛成一句人话
            raise LabError(f"面板读取失败：{e}") from e
        df = tbl.to_pandas().reset_index()
        return audit_frame(df, jump=_jump(params))
    raise LabError("体检需要 file（长表 CSV/parquet，含 time/code）或 source=panel")


def _jump(params: dict) -> float:
    """单日涨跌幅阈值（小数）：``jump`` 不给按 50%——A 股涨跌停最宽 30%、ETF 20%，超过它只可能是坏点或未复权的公司行为。"""
    try:
        return float(params.get("jump") if params.get("jump") is not None else 0.5)
    except (TypeError, ValueError) as e:
        raise LabError(f"jump 须是正数（单日涨跌幅阈值，小数，如 0.5）：{params.get('jump')!r}") from e
