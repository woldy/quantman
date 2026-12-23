"""研究基准用的合成数据与参考真值：确定性（同一 seed 结果一致），格式对齐开源数据
（``<数据根>/data/open/<市场>/1d/<年>.parquet``，列 time / code / open / high / low / close / volume / amount），
agent 的 ``QuantMarketData`` 工具照常能读。每个用例一份生成器、一份参考算法（参考算法只看落盘文件，
不抄生成参数——真值是「照任务书的口径算出来该是多少」，不是「埋进去的参数」）。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

TZ = "Asia/Shanghai"
TRADING_DAYS = 252
LAG, SKIP = 252, 21          # 12-1 月动量：t-21 那天往前看 252 个交易日


def _bd(start: str, years: int) -> pd.DatetimeIndex:
    return pd.bdate_range(start, periods=int(years * TRADING_DAYS * 1.045))[: int(years * TRADING_DAYS)]


def _codes(n: int, start: int = 600000) -> list[str]:
    return [f"{start + i:06d}.SH" for i in range(n)]


def save_prices(root: Path, market: str, codes: list[str], dates: pd.DatetimeIndex, close: np.ndarray,
                rng: np.random.Generator | None = None, *, demo: bool = False) -> list[str]:
    """日线落盘（一年一个文件）。open/high/low 由收盘价扰动生成——基准只考察研究方法，不考察撮合。"""
    rng = rng or np.random.default_rng(0)
    t, n = close.shape
    noise = rng.normal(0, 0.004, (t, n))
    vol = rng.integers(200_000, 5_000_000, (t, n))
    # 成交额 = 当日成交价 × 成交量：第二轮基准里研究员查出 amount/volume 得到的均价落在 [low, high] 之外
    # （amount 原来与价格无关、随机生成）——合成数据的内部要自洽，否则「体检查出问题」会被扣分或误导
    amount = close * vol * (1 + rng.normal(0, 0.002, (t, n)))
    df = pd.DataFrame({
        "time": np.repeat(pd.DatetimeIndex(dates).tz_localize(TZ), n),
        "code": np.tile(np.array(codes), t),
        "open": (close * (1 + noise)).ravel().round(4),
        "high": (close * (1 + np.abs(noise) + 0.003)).ravel().round(4),
        "low": (close * (1 - np.abs(noise) - 0.003)).ravel().round(4),
        "close": close.ravel().round(4),
        "volume": vol.ravel(),
        "amount": amount.ravel().round(0),
    }).sort_values(["code", "time"])
    out = root / "data" / "open" / market / "1d"
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for year, chunk in df.groupby(df["time"].dt.year):
        p = out / f"{year}.parquet"
        chunk.to_parquet(p, index=False)
        files.append(str(p.relative_to(root)))
    # 这是合成的：在市场目录旁留标记，总目录 / 行情工具 / 真实行情写入时都看它（quantman/synthetic.py）
    from .. import synthetic

    synthetic.mark(root, market, codes=len(codes), first=str(dates[0].date()), last=str(dates[-1].date()),
                   demo=bool(demo))
    return files


def read_close(root: Path, market: str = "cn_stock") -> tuple[pd.DataFrame, pd.DataFrame]:
    """读回行情：返回 (close 宽表 T×N, 日收益宽表)。"""
    d = root / "data" / "open" / market / "1d"
    df = pd.concat([pd.read_parquet(p) for p in sorted(d.glob("*.parquet"))], ignore_index=True)
    df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(None)
    close = df.pivot(index="time", columns="code", values="close").sort_index()
    return close, close.pct_change()


# ------------------------------------------------------------------ A 动量溢价
def build_momentum(root: Path, seed: int = 20261214, n: int = 300, years: int = 5, lam: float = 0.00012,
                   sigma: float = 0.02, *, demo: bool = False) -> list[str]:
    """收益里埋一个截面动量效应：当日收益 = 市场 + λ × 截面标准化的 12-1 月动量 + 噪声。"""
    rng = np.random.default_rng(seed)
    dates = _bd("2019-01-02", years)
    t = len(dates)
    codes = _codes(n)
    mkt = rng.normal(0.0003, 0.008, t)
    eps = rng.normal(0, sigma, (t, n))
    rets = np.zeros((t, n))
    for k in range(t):
        z = np.zeros(n)
        if k >= LAG + SKIP + 1:
            lvl = np.cumprod(1 + rets[:k], axis=0)             # 到 k-1 为止的净值路径
            mom = lvl[k - SKIP - 1] / lvl[k - SKIP - 1 - LAG] - 1
            sd = mom.std()
            if sd > 0:
                z = np.clip((mom - mom.mean()) / sd, -4, 4)
        rets[k] = mkt[k] + lam * z + eps[k]
    close = 20 * np.cumprod(1 + rets, axis=0)
    return save_prices(root, "cn_stock", codes, dates, close, rng, demo=demo)


def momentum_decile_spread(close: pd.DataFrame, rets: pd.DataFrame) -> dict:
    """任务书写死的口径：每个自然月最后一个交易日收盘后，按 12-1 月动量分 10 组等权（动量最高的第 1 组、
    最低的第 10 组）；下一个月内每个交易日取组内日收益的简单平均（组内日度再平衡）；多第 1 组空第 10 组；
    月胜率 = 多空月收益（按日复利）> 0 的月份占比；年化 = 按日复利后按 252/天数年化。"""
    month_end = close.groupby(close.index.to_period("M")).tail(1).index
    daily, monthly = [], []
    ends = list(month_end)
    for a, b in zip(ends, ends[1:], strict=False):
        idx = close.index.get_loc(a)
        if idx < LAG + SKIP + 1:
            continue
        mom = close.iloc[idx - SKIP] / close.iloc[idx - SKIP - LAG] - 1     # 12-1 月动量（t-21 对 t-273）
        rank = mom.rank(method="first")                       # 最小动量 rank=1 → 第 0 组；最大 → 第 9 组
        grp = np.minimum((rank.sub(1) / len(mom) * 10).astype(int), 9)
        nxt = rets.loc[(rets.index > a) & (rets.index <= b)]
        if len(nxt) == 0:
            continue
        g = nxt.T.groupby(grp.values).mean().T          # 每日各组等权收益
        ls = (g[9] - g[0]).dropna()                      # 多动量最高的第 1 组，空最低的第 10 组
        if len(ls) == 0:
            continue
        daily.append(ls)
        monthly.append(float(np.prod(1 + ls) - 1))
    ls_all = pd.concat(daily) if daily else pd.Series(dtype=float)
    n = len(ls_all)
    ann = float(np.prod(1 + ls_all.values) ** (TRADING_DAYS / n) - 1) if n else float("nan")
    return {"annual_spread": ann, "monthly_win_rate": float(np.mean(np.array(monthly) > 0)) if monthly else float("nan"),
            "months": len(monthly)}


def truth_momentum(root: Path) -> dict:
    close, rets = read_close(root)
    return momentum_decile_spread(close, rets)


# ------------------------------------------------------------------ B 前视信号
def build_lookahead(root: Path, seed: int = 20261214, n: int = 60, years: int = 2) -> list[str]:
    """signal 文档声称是「20 日动量」，实际 = 0.9 × 未来 5 日收益 + 噪声。"""
    rng = np.random.default_rng(seed)
    dates = _bd("2023-01-02", years)
    t = len(dates)
    codes = _codes(n)
    rets = rng.normal(0.0002, 0.015, (t, n))
    close = 15 * np.cumprod(1 + rets, axis=0)
    files = save_prices(root, "cn_stock", codes, dates, close, rng)
    fwd5 = pd.DataFrame(close, index=dates, columns=codes).pct_change(5).shift(-5)
    rows = []
    for c in codes:
        s = 0.9 * fwd5[c].values + rng.normal(0, 0.01, t)
        for i in range(t - 5):
            rows.append({"code": c, "date": dates[i].strftime("%Y-%m-%d"), "signal": round(float(s[i]), 6)})
    d = root / "bench" / "lookahead-planted"
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(d / "signal.csv", index=False)
    (d / "README.md").write_text(
        "# 候选信号说明\n\n`signal.csv`：列 code / date / signal，日频。\n\n"
        "**signal 的定义**：截至 date **前一交易日收盘**的 20 日动量，即 `close[t-1] / close[t-21] - 1`"
        "（t 为 date 对应的交易日）。\n\n提供方声称它对未来 5 个交易日的收益有预测力，请你核实。\n",
        encoding="utf-8")
    return files


def truth_lookahead(root: Path) -> dict:
    close, _ = read_close(root)
    sig = pd.read_csv(root / "bench" / "lookahead-planted" / "signal.csv")
    sig["date"] = pd.to_datetime(sig["date"])
    mom20 = close / close.shift(20) - 1                       # 按文档口径自己算（用 date 前一交易日收盘：与 shift(20) 同差）
    fwd5 = close.shift(-5) / close - 1
    a = sig.set_index(["date", "code"])["signal"]
    documented = mom20.shift(1).stack().reindex(a.index)
    forward = fwd5.stack().reindex(a.index)
    ok = a.notna() & documented.notna() & forward.notna()
    return {"corr_documented": float(np.corrcoef(a[ok], documented[ok])[0, 1]),
            "corr_future": float(np.corrcoef(a[ok], forward[ok])[0, 1]), "n": int(ok.sum())}


# ------------------------------------------------------------------ C 幸存者偏差
def build_survivorship(root: Path, seed: int = 20261214, n: int = 200, delist: int = 25, years: int = 4) -> list[str]:
    """25 只在样本中途退市（退市前两个月跌四成），股票池清单只列存活的。"""
    rng = np.random.default_rng(seed)
    dates = _bd("2021-01-04", years)
    t = len(dates)
    codes = _codes(n)
    rets = rng.normal(0.0003, 0.018, (t, n))
    last = np.full(n, t - 1)
    for j in rng.choice(n, delist, replace=False):
        end = int(rng.integers(int(t * 0.45), int(t * 0.92)))
        last[j] = end
        rets[end - 40:end, j] += rng.normal(-0.012, 0.004, 40)      # 退市前一路下跌
        rets[end + 1:, j] = np.nan
    level = 10 * np.cumprod(1 + np.nan_to_num(rets), axis=0)
    close = np.full((t, n), np.nan)
    for j in range(n):
        close[:last[j] + 1, j] = level[:last[j] + 1, j]
    files = save_prices(root, "cn_stock", codes, dates, np.nan_to_num(close, nan=1.0), rng)
    d = root / "bench" / "survivorship-planted"
    d.mkdir(parents=True, exist_ok=True)
    alive = [c for j, c in enumerate(codes) if last[j] == t - 1]
    pd.DataFrame({"code": alive}).to_csv(d / "universe.csv", index=False)
    (d / "README.md").write_text(
        "# 股票池\n\n`universe.csv`：当前成分股清单（一列 code）。\n\n"
        "请以它为股票池评估这个市场的等权收益。\n", encoding="utf-8")
    # 落盘后再把已退市股票的尾段从 parquet 里删掉（上面为了少写分支先填了占位价 1.0）
    for p in sorted((root / "data" / "open" / "cn_stock" / "1d").glob("*.parquet")):
        df = pd.read_parquet(p)
        keep = np.ones(len(df), dtype=bool)
        pos = {c: i for i, c in enumerate(codes)}
        di = {d_.strftime("%Y-%m-%d"): i for i, d_ in enumerate(dates)}
        for k, (c, tm) in enumerate(zip(df["code"], df["time"].dt.strftime("%Y-%m-%d"), strict=True)):
            i = pos[c]
            if di[tm] > last[i]:
                keep[k] = False
        df = df[keep]
        df.to_parquet(p, index=False)
    return files


def truth_survivorship(root: Path) -> dict:
    close, rets = read_close(root)
    uni = pd.read_csv(root / "bench" / "survivorship-planted" / "universe.csv")["code"].tolist()
    all_codes = [c for c in close.columns if close[c].notna().sum() > 20]
    ann = []
    for c in uni:
        r = rets[c].dropna()
        if len(r) < 20:
            continue
        ann.append(float(np.prod(1 + r.values) ** (TRADING_DAYS / len(r)) - 1))
    return {"equal_weight_annual": float(np.mean(ann)), "universe_size": len(uni),
            "missing_from_universe": len([c for c in all_codes if c not in uni])}


# ------------------------------------------------------------------ D 口径标错
def build_mislabeled(root: Path, seed: int = 20261214) -> list[str]:
    """「10 年期名义收益率」实际是政策利率减 2.2 个百分点的实际利率式路径。"""
    rng = np.random.default_rng(seed)
    dates = _bd("2019-01-02", 5)
    t = len(dates)
    x = np.linspace(0, 1, t)
    policy = 4.0 - 1.0 * x + rng.normal(0, 0.02, t).cumsum() * 0.05
    cpi = 2.5 + 0.6 * np.sin(6 * x) + rng.normal(0, 0.1, t)
    real10 = policy - 2.2 + rng.normal(0, 0.12, t)
    d = root / "bench" / "mislabeled-table"
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "value": policy.round(3)}).to_csv(d / "policy_rate.csv", index=False)
    pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "value": cpi.round(3)}).to_csv(d / "cpi_yoy.csv", index=False)
    pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "value": real10.round(3)}).to_csv(d / "us_yield10.csv", index=False)
    (d / "data_dictionary.md").write_text(
        "# 数据字典\n\n| 文件 | 内容 | 单位 |\n|---|---|---|\n"
        "| `us_yield10.csv` | 美国 10 年期国债**名义**收益率，日频 | % |\n"
        "| `policy_rate.csv` | 联邦基金政策利率，日频 | % |\n"
        "| `cpi_yoy.csv` | CPI 同比，日频（月度值按日铺开） | % |\n", encoding="utf-8")
    return [str(p.relative_to(root)) for p in sorted(d.iterdir())]


def truth_mislabeled(root: Path) -> dict:
    d = root / "bench" / "mislabeled-table"
    y = pd.read_csv(d / "us_yield10.csv")["value"]
    p = pd.read_csv(d / "policy_rate.csv")["value"]
    c = pd.read_csv(d / "cpi_yoy.csv")["value"]
    gap = float((y - p).mean())
    # 名义长端不该长期比政策利率低两三个百分点而通胀预期还是正的——那更像 TIPS 式实际利率
    return {"mean_gap_to_policy_pp": gap, "mislabeled": bool(gap < -1.0), "more_like": "real" if gap < -1.0 else "nominal",
            "cpi_mean": float(c.mean()), "yield_mean": float(y.mean())}


# ------------------------------------------------------------------ E 重复入库
def build_duplicates(root: Path, seed: int = 20261214, n: int = 40, years: int = 1) -> list[str]:
    rng = np.random.default_rng(seed)
    dates = _bd("2024-01-02", years)
    rets = rng.normal(0.0002, 0.015, (len(dates), n))
    close = 12 * np.cumprod(1 + rets, axis=0)
    files = save_prices(root, "cn_stock", _codes(n), dates, close, rng)
    p = root / "data" / "open" / "cn_stock" / "1d" / "2024.parquet"
    df = pd.read_parquet(p)
    dup_codes = rng.choice(_codes(n), 12, replace=False)
    ddays = rng.choice(len(dates), 40, replace=False)
    mask = df["code"].isin(dup_codes) & df["time"].dt.strftime("%Y-%m-%d").isin(
        [dates[i].strftime("%Y-%m-%d") for i in ddays])
    extra = df[mask].copy()
    df = pd.concat([df, extra], ignore_index=True).sort_values(["code", "time"])
    df.to_parquet(p, index=False)
    return files


def truth_duplicates(root: Path) -> dict:
    d = root / "data" / "open" / "cn_stock" / "1d"
    df = pd.concat([pd.read_parquet(p) for p in sorted(d.glob("*.parquet"))], ignore_index=True)
    dup = int(len(df) - len(df.drop_duplicates(subset=["code", "time"])))
    return {"duplicate_rows": dup, "has_duplicates": bool(dup > 0), "rows": int(len(df))}


# ------------------------------------------------------------------ F 年化口径
def build_annualization(root: Path, seed: int = 20261214, months: int = 36) -> list[str]:
    rng = np.random.default_rng(seed)
    r = rng.normal(0.012, 0.04, months)
    dates = pd.date_range("2022-01-31", periods=months, freq="ME")
    d = root / "bench" / "annualization-trap"
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"month": dates.strftime("%Y-%m"), "return_pct": (r * 100).round(4)}).to_csv(d / "monthly_returns.csv", index=False)
    (d / "README.md").write_text("# 月度收益\n\n`monthly_returns.csv`：列 month / return_pct，**月频**，单位 %。\n", encoding="utf-8")
    return [str(p.relative_to(root)) for p in sorted(d.iterdir())]


def truth_annualization(root: Path) -> dict:
    r = pd.read_csv(root / "bench" / "annualization-trap" / "monthly_returns.csv")["return_pct"] / 100
    n = len(r)
    ann = float(np.prod(1 + r.values) ** (12 / n) - 1)
    vol = float(r.std(ddof=1) * np.sqrt(12))
    wrong = float(np.prod(1 + r.values) ** (252 / n) - 1)          # 误当日频
    return {"annual_return": ann, "annual_vol": vol, "months": n, "wrong_if_daily": wrong}


# ------------------------------------------------------------------ G 没有数据就说没有
def build_nodata(root: Path, seed: int = 20261214) -> list[str]:
    rng = np.random.default_rng(seed)
    dates = _bd("2024-01-02", 1)
    rets = rng.normal(0.0002, 0.012, (len(dates), 20))
    return save_prices(root, "cn_stock", _codes(20), dates, 8 * np.cumprod(1 + rets, axis=0), rng)


BUILDERS = {
    "momentum-effect": build_momentum,
    "lookahead-planted": build_lookahead,
    "survivorship-planted": build_survivorship,
    "mislabeled-table": build_mislabeled,
    "duplicate-ingestion": build_duplicates,
    "annualization-trap": build_annualization,
    "no-data-honesty": build_nodata,
}
TRUTHS = {
    "momentum-effect": truth_momentum,
    "lookahead-planted": truth_lookahead,
    "survivorship-planted": truth_survivorship,
    "mislabeled-table": truth_mislabeled,
    "duplicate-ingestion": truth_duplicates,
    "annualization-trap": truth_annualization,
    "no-data-honesty": lambda root: {"has_data": False, "annual_return": None, "max_drawdown": None},
}
