"""因子诊断：IC、分层收益、换手与秩自相关、IC 衰减。口径显式写回，不给「默认合理化」留余地。

对齐口径（输出里原样回写，研报照抄即可）：

- 信号日 ``t``：因子在 ``t`` 日收盘后才完整可得。
- ``lag``（缺省 1）：建仓日相对信号日后移的交易日数。持有 ``h`` 期的前瞻收益 = P(t+lag+h) / P(t+lag) − 1。
  ``lag=0`` 是 alphalens 的缺省——它假设「按 t 日收盘价建仓」；用 t 日收盘价本身算出来的因子在 ``lag=0``
  下是前视。``lag=1`` 是「t 日收盘算因子、t+1 日收盘建仓」，只靠收盘价能做到的最保守口径。
- ``periods``：持有期 h（交易日）。多期收益是逐期复利的累计，相邻信号日的 h 期收益互相重叠——t 值没有做重叠修正。
  没有缺口时它等于 P(t+lag+h) / P(t+lag) − 1；**持有期里缺任何一个交易日的行情，该标的当日的前瞻收益记缺失**
  （不拿首尾价格比跳过缺口——那会把 5 期收益和 4 期收益混在一起）。IC 按当期可用的配对逐日算，不是全标的 listwise。
  （2026-12-15 首次真实实跑时，研究员用这两种口径手算对账，差在有缺口的那几天。）

输入三种给法（文件都在研究工作区里）：

1. ``prices`` + ``factor``：价格宽表（或 date / code / close 长表）与因子（date / code / factor 长表或宽表），
   前瞻收益由本配方按上面的口径算——**首选**，对齐不靠调用方。
2. ``file``：一份长表，含 date / code / factor / close——同上。
3. ``file``：一份长表，只含 date / code / factor / ret——必须用 ``ret_convention`` 说明 ret[t] 是哪一段收益：
   ``prev``（pandas 的 pct_change：t−1 → t）或 ``next``（t → t+1）。不写就报错：这一列对不齐，后面全错。

与 alphalens-reloaded（0.5.1）对拍的约定（见 docs/libraries.md）：``lag=0`` 对应 alphalens 缺省；
``lag=L`` 对应 alphalens 传入 ``prices.shift(-L)``。IC 是逐日截面 Spearman 相关；分组缺省按值
``pd.qcut(值, q)``（并列值落同一组），``binning=rank`` 改按秩。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError
from .paths import in_cwd, read_input

TRADING_DAYS = 252


# ------------------------------------------------------------------ 数据装载
def _read(path: str, cwd: Path) -> pd.DataFrame:
    p = read_input(path, cwd)
    return pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p)


_KEYS = {"date", "time", "code", "asset", "symbol", "close", "ret", "factor", "open", "high", "low", "volume"}


def _lower(df: pd.DataFrame) -> pd.DataFrame:
    """只把已知的列名关键字归一成小写（日期、代码、因子、价格）；代码列的**取值**与宽表的代码列名原样不动。"""
    ren = {}
    for c in df.columns:
        low = str(c).lower()
        if low in _KEYS and str(c) != low:
            ren[c] = low
    df = df.rename(columns=ren)
    if "time" in df.columns and "date" not in df.columns:  # 面板用 time 表示日期
        df = df.rename(columns={"time": "date"})
    return df


def _to_days(index) -> pd.DatetimeIndex:
    """日期键归一到交易日：去时区（留墙钟时间）、去时刻。

    真实行情导出的日期常带收盘时刻（16:00:00）或时区：与另一张表的 YYYY-MM-DD 对不上时，因子与前瞻收益按日期并集错开，
    逐日 IC 全空、与 alphalens 的逐日对拍日期全对不上（2026-12-22 净室复查 D12-06）。日线配方按交易日对齐。
    """
    idx = pd.DatetimeIndex(pd.to_datetime(index))
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx.normalize()


def _wide(df: pd.DataFrame, value: str) -> pd.DataFrame:
    """宽表：长表（date / code / value）透视；否则第一列是日期则设为索引，只留数值列。"""
    df = _lower(df)
    if {"date", "code"} <= set(df.columns):
        if value not in df.columns:
            raise LabError(f"长表缺列 {value!r}（现有列：{list(df.columns)}）")
        w = df.pivot_table(index="date", columns="code", values=value, aggfunc="last")
        w.index = _to_days(w.index)
    else:
        if "date" in df.columns:
            df = df.set_index("date")
        elif len(df.columns) and str(df.columns[0]).lower().startswith("unnamed"):
            df = df.set_index(df.columns[0])  # to_csv 写出来的无名索引列（Unnamed: 0）就是日期
        # 没有日期列的宽表只剩整数行号：照旧把行号当时间戳（按行对齐）——归一会把所有行并成同一天
        df.index = (pd.to_datetime(df.index) if pd.api.types.is_integer_dtype(df.index.dtype)
                    else _to_days(df.index))
        w = df.select_dtypes(include=[np.number])
    if w.columns.duplicated().any():
        raise LabError("透视后有重复的代码列")
    w.columns = [str(c) for c in w.columns]
    return w.sort_index()


def _next_returns(prices: pd.DataFrame) -> pd.DataFrame:
    """「下一期收益」宽表：RN[t] = P(t+1) / P(t) − 1（按价格表的行序取下一行）。"""
    return prices.shift(-1) / prices - 1.0


def load(params: dict, cwd: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """返回 (因子宽表 F, 下一期收益宽表 RN, 口径)。日期取并集——前瞻收益要用到因子最后一天之后的行情。"""
    lag = int(params.get("lag", 1))
    if lag < 0:
        raise LabError("lag 不能为负：建仓不会早于信号日")
    fcol = str(params.get("factor_col") or "factor")
    if params.get("prices"):
        prices = _wide(_read(str(params["prices"]), cwd), "close")
        F = _wide(_read(str(params["factor"]), cwd), fcol)
        RN = _next_returns(prices)
        how = "prices+factor"
    elif params.get("file"):
        df = _lower(_read(str(params["file"]), cwd))
        cols = set(df.columns)
        if not {"date", "code"} <= cols:
            raise LabError("file 须是长表（date / code / factor / close 或 date / code / factor / ret）")
        if fcol not in cols and fcol.lower() in cols:
            fcol = fcol.lower()
        if fcol not in cols:
            raise LabError(f"file 缺因子列 {fcol!r}（可用 factor_col 指定）")
        if "close" in cols:
            RN = _next_returns(_wide(df, "close"))
            how = "file: close"
        elif "ret" in cols:
            conv = params.get("ret_convention")
            if conv not in ("prev", "next"):
                raise LabError("只给 ret 时必须用 ret_convention 说明它是哪一段收益："
                               "prev（pandas pct_change，t−1 → t）或 next（t → t+1）——对不齐后面全错")
            R = _wide(df, "ret")
            RN = R.shift(-1) if conv == "prev" else R
            how = f"file: ret（ret_convention={conv}）"
        else:
            raise LabError("file 缺 close 或 ret 列：没有价格就算不出前瞻收益")
        F = _wide(df, fcol)
    else:
        raise LabError("数据要给 prices + factor（首选），或 file（长表含 close / ret）")
    cols = F.columns.intersection(RN.columns)
    if len(cols) == 0:
        raise LabError("因子与价格的代码对不上（检查代码格式是否一致）")
    dates = F.index.union(RN.index)
    F = F.reindex(index=dates, columns=cols).astype(float)
    RN = RN.reindex(index=dates, columns=cols).astype(float)
    valid = F.dropna(how="all")
    if len(valid) < 3:
        raise LabError("有效因子数据不足 3 个交易日")
    meta = {"input": how, "lag": lag, "n_codes": int(len(cols)), "n_dates": int(len(valid)),
            "range": [str(valid.index[0].date()), str(valid.index[-1].date())],
            "label": f"∏(1 + 逐期收益) − 1，从 t+lag 起 h 期（无缺口时等于 P(t+lag+h) / P(t+lag) − 1），lag={lag}",
            "gaps": "持有期里缺任何一个交易日的行情，该标的当日的前瞻收益记缺失（不拿首尾价格比跳过缺口）；"
                    "IC 按当期可用的配对逐日计算（min_obs），不是全标的 listwise"}
    return F, RN, meta


def periods_of(params: dict) -> list[int]:
    ps = [int(x) for x in (params.get("periods") or [1, 5, 10, 20])]
    if not ps or any(p < 1 for p in ps):
        raise LabError("periods 须是正整数（持有期，交易日）")
    return sorted(set(ps))


def _write(df: pd.DataFrame, path: str, cwd: Path) -> str:
    df.index.name = "date"
    dest = in_cwd(path, cwd)
    df.to_csv(dest)
    return str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)


# ------------------------------------------------------------------ 前瞻收益与 IC
def forward(RN: pd.DataFrame, lag: int, h: int) -> pd.DataFrame:
    """持有 h 期、建仓日后移 lag 的前瞻收益：∏(1+RN[t+lag … t+lag+h−1]) − 1；窗口里有缺失就是缺失。"""
    base = RN.shift(-lag)
    if h == 1:
        return base
    lp = np.log1p(base.where(base > -1.0))  # 收益 ≤ −100% 是坏数据：不参与复利
    return np.expm1(lp.rolling(h, min_periods=h).sum().shift(-(h - 1)))


def gap_cells(prices: pd.DataFrame, lag: int, h: int) -> int:
    """alphalens 口径下有值、而 QuantMan 记缺失的 (日期, 标的) 格子数——都来自持有期里的缺口。

    alphalens 0.5.1 的 ``compute_forward_returns`` 先对价格做 ``ffill`` 再取「首尾价格比」（源码注释：Keep legacy
    pct_change behavior）：缺口日按上一价、当日收益记 0，多期收益跨过缺口照算。QuantMan 逐期复利、缺一天即记缺失。
    有缺口时两边的 IC / 分组均值必然对不上，差的量级由这个数解释（2026-12-15 首次真实实跑：20 只 ETF、2018–2026，
    h=1 有 156 个交易日的逐日 IC 不同、单日最大差 0.19，IC 均值只差 2e-4）。
    """
    pf = prices.ffill()
    ratio = pf.shift(-(lag + h)) / pf.shift(-lag) - 1.0
    comp = forward(prices.shift(-1) / prices - 1.0, lag, h)
    return int((ratio.notna() & comp.isna()).to_numpy().sum())


def ic_series(F: pd.DataFrame, FW: pd.DataFrame, min_obs: int = 5, method: str = "spearman") -> pd.Series:
    """逐日截面相关系数（缺省 Spearman）；当天成对观测不足 min_obs 个记缺失。"""
    if method not in ("spearman", "pearson"):
        raise LabError("method 须是 spearman 或 pearson")
    s = F.corrwith(FW, axis=1, method=method, min_periods=min_obs)
    n = (F.notna() & FW.notna()).sum(axis=1)
    return s.where(n >= min_obs).rename("ic")


def ic_stats(s: pd.Series) -> dict:
    x = s.dropna()
    n = int(len(x))
    if n < 2:
        return {"n_dates": n, "note": "有效日期不足 2 天，不出统计量"}
    mean, std = float(x.mean()), float(x.std(ddof=1))
    return {"ic_mean": mean, "ic_std": std, "icir": (mean / std if std > 0 else None),
            "t_stat": (mean / std * math.sqrt(n) if std > 0 else None),
            "pct_positive": float((x > 0).mean()), "n_dates": n}


def ic(F: pd.DataFrame, RN: pd.DataFrame, params: dict, meta: dict, cwd: Path) -> dict:
    method = str(params.get("method") or "spearman")
    min_obs = int(params.get("min_obs") or 5)
    table, series = [], {}
    for h in periods_of(params):
        s = ic_series(F, forward(RN, meta["lag"], h), min_obs, method)
        series[h] = s
        table.append({"period": h, **ic_stats(s)})
    out = {"method": method, "min_obs": min_obs, "alignment": meta, "ic": table}
    if params.get("out"):
        out["written"] = _write(pd.DataFrame(series), str(params["out"]), cwd)
        out["columns"] = [f"ic_{h}d" for h in series]
    return out


# ------------------------------------------------------------------ 分层
def assign_quantiles(F: pd.DataFrame, q: int, binning: str = "value") -> pd.DataFrame:
    """逐日分 q 组：缺省按值 qcut（并列值落同一组，与 alphalens 一致）；binning=rank 按秩（先到先得）。

    当天有效标的不足 q 个（含全空的日子——因子最后一天之后只有行情没有因子）分不出 q 组，整日记缺失；
    值够但并列太多导致分位边界重合时报错，让调用方显式改用 binning=rank。
    """
    if q < 2:
        raise LabError("quantiles 至少 2 组")
    if binning not in ("value", "rank"):
        raise LabError("binning 须是 value 或 rank")
    base = F.rank(axis=1, method="first") if binning == "rank" else F

    def one(row: pd.Series):
        if row.notna().sum() < q:
            return pd.Series(np.nan, index=row.index)
        try:
            return pd.qcut(row, q, labels=False) + 1
        except ValueError as e:
            raise LabError(f"{row.name.date()} 按值分 {q} 组失败（并列值太多，分位边界重合）：{e}；"
                           "改 binning=rank 按秩分组") from e

    return base.apply(one, axis=1).astype(float)


def _spread_stats(s: pd.Series, h: int) -> dict:
    x = s.dropna()
    n = int(len(x))
    if n < 2:
        return {"n_dates": n, "note": "有效日期不足 2 天"}
    mean, std = float(x.mean()), float(x.std(ddof=1))
    return {"mean_per_period": mean, "std": std, "t_stat": (mean / std * math.sqrt(n) if std > 0 else None),
            "annual_return": mean * TRADING_DAYS / h, "pct_positive": float((x > 0).mean()), "n_dates": n,
            "note": "annual_return = 每期均值 × 252 / h（相邻信号日的 h 期收益重叠，t 值未做重叠修正）"}


def quantile(F: pd.DataFrame, RN: pd.DataFrame, params: dict, meta: dict, cwd: Path) -> dict:
    q = int(params.get("quantiles") or 5)
    binning = str(params.get("binning") or "value")
    Q = assign_quantiles(F, q, binning)
    h = periods_of(params)[0]
    FW = forward(RN, meta["lag"], h)
    tab = pd.DataFrame({k: FW.where(Q == k).mean(axis=1) for k in range(1, q + 1)})
    rows = [{"quantile": k, "mean_names_per_date": float((Q == k).sum(axis=1).replace(0, np.nan).mean()),
             **_spread_stats(tab[k], h)} for k in range(1, q + 1)]
    means = [r.get("mean_per_period") for r in rows]
    mono = None
    if all(m is not None for m in means) and len(set(means)) == len(means):
        mono = float(pd.Series(means).corr(pd.Series(range(1, q + 1)), method="spearman"))
    out = {"quantiles": q, "binning": binning, "period": h, "alignment": meta, "by_quantile": rows,
           "monotonicity_spearman": mono,
           "monotonicity_note": "分组序号（1=最小 … q=最大）与各组平均收益的 Spearman 相关；越接近 1 越单调",
           "long_short": _spread_stats(tab[q] - tab[1], h),
           "long_short_note": "多空 = 最大组的平均收益 − 最小组的平均收益（组内等权、逐日再平衡、不计成本）"}
    if params.get("out"):
        tab.columns = [f"q{k}" for k in tab.columns]
        out["written"] = _write(tab, str(params["out"]), cwd)
    return out


# ------------------------------------------------------------------ 换手与衰减
def rank_autocorr(F: pd.DataFrame, period: int = 1) -> pd.Series:
    """因子秩的逐日自相关：今天的因子秩与 period 个交易日前的因子秩做截面相关（alphalens 同口径）。"""
    R = F.rank(axis=1)
    return R.corrwith(R.shift(period), axis=1).rename("rank_autocorr")


def quantile_turnover(Q: pd.DataFrame, k: int, period: int = 1) -> pd.Series:
    """某一组的换手：当期不在上一期该组里的标的占比（alphalens quantile_turnover 同口径）。"""
    cur = Q == k
    shifted = Q.shift(period)
    has_prev = shifted.notna().any(axis=1)
    new = (cur & ~(shifted == k)).sum(axis=1)
    size = cur.sum(axis=1).replace(0, np.nan)
    return (new / size).where(has_prev).rename(f"turnover_q{k}")


def _series_summary(s: pd.Series) -> dict:
    x = s.dropna()
    if x.empty:
        return {"n_dates": 0, "note": "没有可用日期"}
    return {"mean": float(x.mean()), "median": float(x.median()), "min": float(x.min()), "max": float(x.max()),
            "n_dates": int(len(x))}


def turnover(F: pd.DataFrame, params: dict, meta: dict, cwd: Path) -> dict:
    q = int(params.get("quantiles") or 5)
    period = int(params.get("period") or 1)
    if period < 1:
        raise LabError("period 须 ≥ 1")
    Q = assign_quantiles(F, q, str(params.get("binning") or "value"))
    ra, top, bot = rank_autocorr(F, period), quantile_turnover(Q, q, period), quantile_turnover(Q, 1, period)
    out = {"period": period, "quantiles": q, "alignment": meta,
           "rank_autocorrelation": _series_summary(ra),
           "top_quantile_turnover": _series_summary(top),
           "bottom_quantile_turnover": _series_summary(bot),
           "note": "秩自相关越低、换手越高，跟踪这个因子的交易成本越大；换手是「当期新进该组的标的占比」"}
    if params.get("out"):
        out["written"] = _write(pd.DataFrame({"rank_autocorr": ra, "turnover_top": top,
                                              "turnover_bottom": bot}), str(params["out"]), cwd)
    return out


def decay(F: pd.DataFrame, RN: pd.DataFrame, params: dict, meta: dict) -> dict:
    """IC 衰减：把因子往前挪 k 期（信息更旧）再看它对同一段前瞻收益的预测力。"""
    max_shift = int(params.get("max_shift") or 10)
    if max_shift < 1:
        raise LabError("max_shift 须 ≥ 1")
    method = str(params.get("method") or "spearman")
    min_obs = int(params.get("min_obs") or 5)
    h = periods_of(params)[0]
    FW = forward(RN, meta["lag"], h)
    rows = []
    for k in range(0, max_shift + 1):
        rows.append({"shift": k, "info_age": k + meta["lag"],
                     **ic_stats(ic_series(F.shift(k), FW, min_obs, method))})
    base = abs(rows[0].get("ic_mean") or 0.0)
    half = next((r["shift"] for r in rows if base > 0 and abs(r.get("ic_mean") or 0.0) < base / 2), None)
    return {"period": h, "method": method, "alignment": meta, "ic_by_shift": rows, "half_life_shift": half,
            "note": "shift=k 表示用 k 个交易日前的因子值预测同一段前瞻收益；info_age = k + lag；"
                    "half_life_shift 是 |IC| 首次跌破一半时的 k（没有跌破记 null）"}


# ------------------------------------------------------------------ 配方
def summary(F: pd.DataFrame, RN: pd.DataFrame, params: dict, meta: dict, cwd: Path) -> dict:
    """一眼看完：IC（各持有期）、分层（最短持有期）、换手、衰减，外加 lag=0 与给定 lag 的对照。

    ``out`` 写 IC 序列、``out_quantile`` 写逐日分组收益、``out_turnover`` 写换手序列（都可选）。
    """
    method = str(params.get("method") or "spearman")
    min_obs = int(params.get("min_obs") or 5)
    h = periods_of(params)[0]
    ic0 = ic_stats(ic_series(F, forward(RN, 0, h), min_obs, method))
    icL = ic_stats(ic_series(F, forward(RN, meta["lag"], h), min_obs, method))
    m0, mL = abs(ic0.get("ic_mean") or 0.0), abs(icL.get("ic_mean") or 0.0)
    if meta["lag"] == 0:
        lag_note = "本次就是 lag=0：按信号日收盘建仓——确认因子没有用到当日收盘才有的信息"
    elif m0 > 2 * max(mL, 1e-9):
        lag_note = (f"lag=0 的 |IC| 是 lag={meta['lag']} 的两倍以上：因子很可能用到了信号日收盘才有的信息"
                    "（或只能按当日收盘成交）——核对因子的输入时点")
    else:
        lag_note = f"两个 lag 下 |IC| 没有量级差别（lag=0 {m0:.4f}，lag={meta['lag']} {mL:.4f}）"
    ic_params = {k: v for k, v in params.items() if k != "out"}
    q_params = {**params, "out": params.get("out_quantile")}
    out = {"alignment": meta, "lag_sensitivity": {"ic_lag0": ic0, "ic_lag_used": icL, "note": lag_note},
           "ic": ic(F, RN, ic_params, meta, cwd)["ic"], "quantile": quantile(F, RN, q_params, meta, cwd),
           "turnover": turnover(F, {**params, "out": params.get("out_turnover")}, meta, cwd),
           "decay": decay(F, RN, params, meta)}
    return out


def cross_check_action(params: dict, cwd: Path) -> dict:
    """独立裁判：alphalens-reloaded 对同一份数据算 IC / 分层 / 秩自相关 / 换手，与本配方逐项比。

    口径对应：本配方的 ``lag=L`` ⇔ alphalens 传入 ``prices.shift(-L)``；分组缺省按值 qcut（并列值同组）。
    **缺口处理两边不同**：alphalens 先对价格 ffill 再取首尾价格比，QuantMan 缺一天即记缺失——有缺口的数据上
    对不上是口径差，输出里用 ``gap_cells_by_period`` 与 ``likely_cause`` 说明；无缺口的数据上逐位一致。
    没装 alphalens 就如实报不可用——产品结论不依赖它，它只是第二双眼睛。
    """
    from ..adapters import alphalens

    if not (params.get("prices") and params.get("factor")):
        raise LabError("cross_check 需要 prices + factor 两个文件（alphalens 的入口要宽表价格与长表因子）")
    periods, q = periods_of(params), int(params.get("quantiles") or 5)
    F_, RN_, meta_ = load(params, cwd)
    ours_series = {h: ic_series(F_, forward(RN_, meta_["lag"], h), int(params.get("method") and 5 or 5),
                                str(params.get("method") or "spearman")) for h in periods}
    spec = {"prices": str(read_input(str(params["prices"]), cwd)), "factor": str(read_input(str(params["factor"]), cwd)),
            "lag": meta_["lag"], "periods": periods, "quantiles": q,
            "ours_ic": {h: {"dates": [d.strftime("%Y-%m-%d") for d in s.index], "values": [None if v != v else float(v) for v in s.to_numpy()]}
                        for h, s in ours_series.items()}}
    try:
        ref = alphalens.cross_check(spec)
    except (FileNotFoundError, RuntimeError) as e:
        raise LabError(f"alphalens 对拍不可用：{e}") from e
    ours_ic = {"ic": [{"period": h, **ic_stats(s)} for h, s in ours_series.items()]}
    ours_q = quantile(F_, RN_, {**params, "periods": periods[:1], "quantiles": q, "out": None}, meta_, cwd)
    ours_t = turnover(F_, {**params, "quantiles": q, "out": None}, meta_, cwd)
    diffs = {"ic": max(abs(r["ic_mean"] - ref["ic_mean"][f"{r['period']}D"]) for r in ours_ic["ic"]),
             "ic_dates": max(abs(r["n_dates"] - ref["ic_n"][f"{r['period']}D"]) for r in ours_ic["ic"]),
             "quantile_mean": max(abs(r["mean_per_period"] - ref["quantile_mean"][str(r["quantile"])]) for r in ours_q["by_quantile"]),
             "rank_autocorr": abs(ours_t["rank_autocorrelation"]["mean"] - ref["rank_autocorr_mean"]),
             "turnover_top": abs(ours_t["top_quantile_turnover"]["mean"] - ref["turnover_top_mean"]),
             "turnover_bottom": abs(ours_t["bottom_quantile_turnover"]["mean"] - ref["turnover_bottom_mean"])}
    bad = {k: v for k, v in diffs.items() if v > (0 if k == "ic_dates" else 1e-8)}
    prices = _wide(_read(str(params["prices"]), cwd), "close")
    gaps = {h: gap_cells(prices, meta_["lag"], h) for h in periods}
    daily = ref.get("ic_daily_max_abs_diff") or {}
    cause = None
    if bad and sum(gaps.values()) > 0 and max((v for k, v in bad.items() if k != "ic_dates"), default=0.0) < 1e-2:
        cause = (f"持有期缺口（{sum(gaps.values())} 个格子）：alphalens 先对价格 ffill 再取首尾价格比（缺口日按上一价、当日收益记 0），"
                 "QuantMan 逐期复利、缺一天即记缺失——汇总数的差都在 1e-2 以内，逐日 IC 的差看 ic_daily_max_abs_diff；"
                 "无缺口的数据上两边逐位一致（对拍用例 < 1e-10）")
    note = ""
    if cause is None and bad and sum(gaps.values()) == 0 and daily:
        # 汇总数对不上、共同日期上逐日一致、日期集合却不同：alphalens 清洗时整体 dropna，价格表末尾不够 lag + 最大持有期时
        # 末尾的因子日被整行删掉；QuantMan 按各期可用的日期照算——汇总数是在不同的日期集合上平均的。
        # （净室复查 D5-02：无缺口的数据报 differences、likely_cause 却是 null）
        only = sum(int(d.get("only_ours") or 0) + int(d.get("only_ref") or 0) for d in daily.values())
        common = [d["max_abs_diff"] for d in daily.values() if d.get("max_abs_diff") is not None]
        if only > 0 and len(common) == len(daily) and max(common) <= 1e-10:
            need = meta_["lag"] + max(periods)
            cause = (f"日期集合不同、共同日期上逐日一致（逐日 IC 最大差 ≤ 1e-10；只在一侧有值的日期 {only} 个）：alphalens 清洗时"
                     f"整体 dropna，价格表末尾不够 lag + 最大持有期（这里 {need} 个交易日）时末尾的因子日被整行删掉；QuantMan 按各期"
                     f"可用的日期照算，汇总数是在不同的日期集合上平均的——价格表要比因子表的最后一个交易日多出至少 {need} 个交易日")
    # 逐日 IC 只在一侧有值、两边没有任何共同日期：日期键对不上（净室复查 D12-06：真实行情的日期带 16:00 收盘时刻）。
    # 对拍脚本已把两边的日期归一到交易日；走到这里说明还有别的写法差异——明说，别只留一个 null
    misaligned = sorted(k for k, d in daily.items() if d.get("max_abs_diff") is None
                        and int(d.get("only_ours") or 0) + int(d.get("only_ref") or 0) > 0)
    if misaligned:
        note = (f"{'、'.join(misaligned)} 的逐日 IC 两边没有共同的日期（max_abs_diff 记 null，不是 0）——日期键对不上，"
                "把两张表的日期都写成 YYYY-MM-DD；")
    return {"status": "match" if not bad else "differences", "likely_cause": cause,
            "gap_cells_by_period": gaps, "ic_daily_max_abs_diff": daily,
            "referee": {"engine": "alphalens-reloaded", "version": ref["alphalens"],
                        "python": ref["python"], "seconds": ref["seconds"], "rows_used": ref["rows_used"]},
            "referee_numbers": {k: v for k, v in ref.items() if k not in ("python", "seconds", "alphalens", "ours_ic")},
            "ours": {"ic": ours_ic["ic"], "quantile": ours_q["by_quantile"],
                     "rank_autocorrelation": ours_t["rank_autocorrelation"]["mean"],
                     "top_quantile_turnover": ours_t["top_quantile_turnover"]["mean"],
                     "bottom_quantile_turnover": ours_t["bottom_quantile_turnover"]["mean"]},
            "max_abs_diff": diffs, "differences": bad, "alignment": meta_,
            "note": note + "max_abs_diff 是汇总数（IC 均值、分组均值、秩自相关、换手）的最大绝对差，超过 1e-8（有效日期数超过 0）"
                    "记 differences；ic_daily_max_abs_diff 是逐日 IC 的最大绝对差（有缺口时它大而汇总数小）"}


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "cross_check":
        return cross_check_action(params, cwd)
    F, RN, meta = load(params, cwd)
    if action == "summary":
        return summary(F, RN, params, meta, cwd)
    if action == "ic":
        return ic(F, RN, params, meta, cwd)
    if action == "quantile":
        return quantile(F, RN, params, meta, cwd)
    if action == "turnover":
        return turnover(F, params, meta, cwd)
    if action == "decay":
        return decay(F, RN, params, meta)
    raise LabError("action 须是 summary / ic / quantile / turnover / decay / cross_check")
