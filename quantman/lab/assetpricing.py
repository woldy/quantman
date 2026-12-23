"""资产定价：多因子构建（市场规模 / 价值 / 动量 / 盈利 / 投资）、时序回归（Newey-West）、Fama-MacBeth、
滚动 beta、事件研究、收益复制、协整配对。

约定：收益率都是**简单收益的小数**（0.01 = 1%），按交易日；年化用 252（可改）。因子按 Fama-French 的 2×3
分组：规模按市值 30/70 分位，特征按 30/70 分位，组内按市值加权（缺市值的按等权），持有到下一调仓日
（组内买入持有，权重随收益漂移）。财务特征必须由调用方按**公告日之后才可用**对齐好（``bm`` / ``op`` / ``inv``
列）——本模块不替你做前视检查，但会在输出里写明这一点，门禁据此追问。

统计口径：t 值一律 Newey-West（Bartlett 核，缺省滞后 floor(4·(T/100)^(2/9))）。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError
from .paths import in_cwd, read_input

TRADING_DAYS = 252
_CONST_TOL = 1e-12  # 「是常数」的数值容差：极差 ≤ 1e-12×max(1, |均值|)。浮点舍入噪声在 1e-16 量级，真实数据远在其上


# ------------------------------------------------------------------ 数据装载
def _read_table(params: dict, cwd: Path) -> pd.DataFrame:
    """收益表：宽表（index=日期，列=资产/因子）或长表（date, code, ret…）；或从面板现取。"""
    if params.get("file"):
        p = read_input(str(params["file"]), cwd)
        df = pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p)
        cols = {str(c).lower(): c for c in df.columns}
        if {"date", "code", "ret"} <= set(cols):
            df = df.rename(columns={v: k for k, v in cols.items()})
            return df[["date", "code", "ret", *[c for c in ("mv", "bm", "op", "inv", "mom") if c in df.columns]]]
        if isinstance(df.index, pd.MultiIndex):
            df = df.reset_index()
            if {"time", "code"} <= set(df.columns):
                df = df.rename(columns={"time": "date"})
                return df
        if "date" in cols and "code" in cols and "close" in cols:
            df = df.rename(columns={v: k for k, v in cols.items()})
            df["ret"] = df.groupby("code")["close"].pct_change()
            return df.drop(columns=["close"])
        # 宽表：第一列若是日期则设为索引
        first = df.columns[0]
        if pd.api.types.is_datetime64_any_dtype(df[first]) or "date" in str(first).lower():
            df = df.set_index(first)
        df.index = pd.to_datetime(df.index)
        return df.sort_index()
    if params.get("panel"):
        return _from_panel(params, cwd)
    raise LabError("收益数据要给 file（宽表或长表）或 panel: {start, end, …}（从面板现取）")


def _from_panel(params: dict, cwd: Path) -> pd.DataFrame:
    """从面板（含退市股）取长表：收盘价算收益，市值取 totalMv_0，账面市值比取 1/pb_0，动量按 12-1 自算。"""
    import pyarrow.parquet as pq

    from .paths import panel_path

    spec = params["panel"] or {}
    start, end = str(spec.get("start") or ""), str(spec.get("end") or "")
    if not (start and end):
        raise LabError("panel 需要 start 与 end（YYYY-MM-DD）")
    pp = panel_path()
    if pp is None:
        raise LabError("找不到面板 parquet（设 QUANTMAN_PANEL）")
    lookback = int(spec.get("lookback_days") or 420)  # 动量要回看 12 个月
    first_ts = pd.Timestamp(start) - pd.Timedelta(days=lookback)
    first = str(first_ts)[:10]
    mom = bool(spec.get("mom", True))
    cols = ["time", "code", "close", "totalMv_0", "pb_0"]
    # 过滤值用 datetime 而不是字符串：分片里的 time 是带时区的 timestamp，字符串比较没有对应内核
    t = pq.read_table(pp, columns=cols, filters=[("time", ">=", first_ts.to_pydatetime()),
                                                 ("time", "<=", pd.Timestamp(end).to_pydatetime())])
    df = t.to_pandas().reset_index()
    df = df.rename(columns={"time": "date"})
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df["mv"] = df["totalMv_0"]
    df["bm"] = 1.0 / df["pb_0"].where(df["pb_0"] > 0)
    df = df.drop(columns=["totalMv_0", "pb_0"])
    # 收益必须用复权价：面板的 close 是未复权价，送转 / 除权会被当成亏损（小盘、低 PB 股送转更多，因子被系统性高估）
    adjusted = bool(spec.get("adjusted", True))
    if adjusted:
        from .marketdata import adj_factors

        adj = adj_factors(df["code"].unique().tolist(), first, end)
        if adj is None:
            adjusted = False
        else:
            from .marketdata import adjust_factors

            n_before = len(df)
            df = df.merge(adj, on=["code", "date"], how="left")
            if len(df) != n_before:
                df = df.drop_duplicates(subset=["code", "date"], keep="first")
            df["adj_factor"] = df.groupby("code")["adj_factor"].ffill().bfill()
            fixed, glitches = adjust_factors(df["code"].to_numpy(), df["close"].to_numpy(dtype=float),
                                             df["adj_factor"].to_numpy(dtype=float))
            df["adj_factor"], df["adj_close"] = fixed, df["close"].to_numpy(dtype=float) * fixed
            df.attrs["factor_glitches"] = glitches
    if not adjusted:
        df["adj_close"] = df["close"]
    df = df.sort_values(["code", "date"]).reset_index(drop=True)
    df["ret"] = df.groupby("code")["adj_close"].pct_change()
    df.attrs["adjusted"] = adjusted
    df.attrs["factor_glitches"] = int(df.attrs.get("factor_glitches", 0))
    if mom:
        lag = int(spec.get("mom_skip") or 21)
        look = int(spec.get("mom_lookback") or 252)
        # 12-1 动量：t-lag 收盘 / t-lag-look 收盘 - 1（只用过去的复权价）
        p_lag = df.groupby("code")["adj_close"].shift(lag)
        p_old = df.groupby("code")["adj_close"].shift(lag + look)
        df["mom"] = p_lag / p_old - 1.0
    keep = ["date", "code", "ret", "mv", "bm"] + (["mom"] if mom else [])
    df = df[keep]
    df.attrs["adjusted"] = adjusted
    return df[(df["date"] >= start) & (df["date"] <= end)].reset_index(drop=True)  # 回看段只用于算动量，不进输出


# ------------------------------------------------------------------ 统计工具
def nw_lags(n: int, lags) -> int:
    if lags is None or lags == "auto":
        return int(math.floor(4 * (n / 100.0) ** (2.0 / 9.0)))
    return int(lags)


def ols_nw(y: np.ndarray, X: np.ndarray, lags=None, add_const: bool = True) -> dict:
    """OLS + Newey-West 标准误。返回系数、t 值、R²、样本数。"""
    y = np.asarray(y, dtype=float)
    X = np.asarray(X, dtype=float)
    if X.ndim == 1:
        X = X[:, None]
    m = np.isfinite(y) & np.all(np.isfinite(X), axis=1)
    y, X = y[m], X[m]
    n = len(y)
    if n < X.shape[1] + 5:
        raise LabError(f"有效样本太少（{n}）")
    if add_const:
        X = np.column_stack([np.ones(n), X])
    XtX_inv = np.linalg.pinv(X.T @ X)
    b = XtX_inv @ X.T @ y
    e = y - X @ b
    L = nw_lags(n, lags)
    S = (X * e[:, None]).T @ (X * e[:, None])
    Xe = X * e[:, None]
    for lag in range(1, min(L, n - 1) + 1):
        w = 1.0 - lag / (L + 1.0)
        G = Xe[lag:].T @ Xe[:-lag]
        S += w * (G + G.T)
    V = XtX_inv @ S @ XtX_inv
    se = np.sqrt(np.clip(np.diag(V), 0, None))
    tstat = np.divide(b, se, out=np.full_like(b, np.nan), where=se > 0)
    ss_res = float(e @ e)
    ss_tot = float(((y - y.mean()) ** 2).sum())
    return {"beta": b, "se": se, "t": tstat, "r2": 1 - ss_res / ss_tot if ss_tot > 0 else float("nan"),
            "n": n, "lags": L}


def _wide(df: pd.DataFrame, names: list[str] | None) -> pd.DataFrame:
    """宽表：只留数值列、去掉全空列；按列名取子集。"""
    num = df.select_dtypes(include=[np.number])
    num = num.dropna(axis=1, how="all")
    if names:
        missing = [n for n in names if n not in num.columns]
        if missing:
            raise LabError(f"收益表里没有列 {missing}；现有：{list(num.columns)[:20]}")
        num = num[names]
    return num


# ------------------------------------------------------------------ 配方
def regress(params: dict, cwd: Path) -> dict:
    df = _read_table(params, cwd)
    if {"date", "code"} <= set(df.columns):
        w = df.pivot_table(index="date", columns="code", values="ret").sort_index()
        w.index = pd.to_datetime(w.index)
    else:
        w = df
    factors = [str(x) for x in (params.get("factors") or [])]
    assets = params.get("assets") or params.get("asset")
    if assets is None:
        assets = [c for c in w.columns if c not in factors]
    assets = [assets] if isinstance(assets, str) else [str(a) for a in assets]
    if not factors:
        raise LabError("factors 不能为空（至少给市场因子）")
    sub = _wide(w, factors + assets)
    X = sub[factors].to_numpy(dtype=float)
    out = {"assets": {}, "factors": factors, "n": int(len(sub)), "lags": None, "se": "Newey-West（Bartlett）",
           "annualization": TRADING_DAYS}
    for a in assets:
        r = ols_nw(sub[a].to_numpy(dtype=float), X, params.get("lags"))
        out["lags"] = r["lags"]
        rec = {"alpha": float(r["beta"][0]), "alpha_t": float(r["t"][0]),
               "alpha_annual": float(r["beta"][0] * TRADING_DAYS), "r2": float(r["r2"]), "n": r["n"], "betas": {}}
        for f, b, t in zip(factors, r["beta"][1:], r["t"][1:], strict=True):
            rec["betas"][f] = {"beta": float(b), "t": float(t)}
        out["assets"][a] = rec
    return out


def _formation_dates(dates: np.ndarray, rebalance: str) -> list[pd.Timestamp]:
    s = pd.Series(pd.to_datetime(dates))
    if rebalance == "J":  # 每年 6 月末
        key = s.dt.year.where(s.dt.month == 6)
        g = s.groupby(key).max()
        return [d for d in g.dropna().tolist()]
    per = s.dt.to_period("M")
    return s.groupby(per).max().tolist()


def _leg_returns(period: pd.DataFrame, codes: np.ndarray, init_w: np.ndarray) -> pd.Series | None:
    """一组股票在持有期内的组合日收益：期初权重 = init_w，组内买入持有（权重随收益漂移），缺失收益按 0。"""
    if len(codes) == 0:
        return None
    pr = period[period["code"].isin(codes)].pivot_table(index="date", columns="code", values="ret")
    pr = pr.reindex(columns=codes)
    if pr.empty:
        return None
    gross = 1.0 + pr.fillna(0.0).to_numpy(dtype=float)
    w = init_w / init_w.sum()
    vals = []
    for g in gross:
        vals.append(float((w * g).sum() - 1.0))
        w = w * g
        w = w / w.sum()
    return pd.Series(vals, index=pr.index.to_numpy())


def factors_build(params: dict, cwd: Path) -> dict:
    df = _read_table(params, cwd)
    # factors 选要建哪些因子（specs 是同一个参数的旧名）。以前只认 specs：文档写的 factors 给了没反应——op / inv 列齐全、
    # factors 里有 RMW / CMA，产出的还是 MKT / SMB / HML / MOM，不报错（2026-12-22 净室复查 D12-02）
    raw = params.get("factors") if params.get("factors") is not None else params.get("specs")
    if raw is not None and (not isinstance(raw, list | tuple) or not raw or not all(isinstance(s, str) for s in raw)):
        raise LabError(f"factors 要是因子名的列表（SMB / HML / MOM / RMW / CMA；MKT 总是建），收到：{raw!r}")
    specs = [str(s).upper() for s in (list(raw) if raw is not None else ["SMB", "HML", "MOM"])]
    char_of = {"HML": "bm", "MOM": "mom", "RMW": "op", "CMA": "inv"}
    factor_of = {v: k for k, v in char_of.items()}  # 特征列 → 因子名
    # 必填列与各因子的特征列一次报全：以前缺什么一次只报一个，补一列跑一次才知道下一列；只报 factors 里要的因子
    base = [c for c in ("date", "code", "ret", "mv") if c not in df.columns]
    lacks: list[str] = []
    for sp in specs:
        if sp != "SMB" and sp not in char_of:
            raise LabError(f"不认识的因子 {sp}：SMB / HML / MOM / RMW / CMA（用 factors 指定，缺省 SMB / HML / MOM；MKT 总是建）")
        if sp in char_of and char_of[sp] not in df.columns:
            lacks.append(f"因子 {sp} 需要列 {char_of[sp]}（按公告日对齐后）")
    if base or lacks:
        raise LabError("因子构建需要长表（每行一个 date × code）：" + "；".join(([f"缺必填列 {base}"] if base else []) + lacks)
                       + f"；现有 {list(df.columns)[:12]}"
                       + ("" if "code" in df.columns else "——宽表先转成长表（date, code, ret, mv + 特征列）"))
    lo, hi = (float(x) for x in (params.get("pct") or [30, 70]))
    weight = str(params.get("weight") or "vw")
    rebalance = str(params.get("rebalance") or "M")
    if rebalance not in ("M", "J"):
        raise LabError("rebalance 须是 M（月末）或 J（每年 6 月末，FF 的做法）")
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df[df["code"].notna()].sort_values(["date", "code"])
    all_dates = df["date"].unique()
    forms = [d for d in _formation_dates(all_dates, rebalance) if d < all_dates.max()]
    chars = [char_of[sp] for sp in specs if sp in char_of]
    rows, leg_counts = [], []
    built: dict[str, int] = {}

    def weights_of(sub: pd.DataFrame) -> np.ndarray:
        w = sub["mv"].to_numpy(dtype=float) if weight == "vw" else np.ones(len(sub))
        w = np.where(np.isfinite(w) & (w > 0), w, 0.0)
        return w if w.sum() > 0 else np.ones(len(sub))

    for i, f in enumerate(forms):
        nxt = forms[i + 1] if i + 1 < len(forms) else None
        period = df[(df["date"] > f) & ((df["date"] <= nxt) if nxt is not None else True)]
        cs = df[(df["date"] == f) & (df["mv"] > 0)].dropna(subset=["mv"])
        if period.empty or len(cs) < 30:
            continue
        s_lo, s_hi = np.percentile(cs["mv"], [lo, hi])
        is_small, is_big = cs["mv"] <= s_lo, cs["mv"] >= s_hi
        mkt = _leg_returns(period, cs["code"].to_numpy(), weights_of(cs))
        port: dict[str, pd.Series] = {}
        size_spreads = []
        for c in chars:
            sub = cs.dropna(subset=[c])
            if len(sub) < 30:
                continue
            c_lo, c_hi = np.percentile(sub[c], [lo, hi])
            v = sub[c].to_numpy(dtype=float)
            three = c == "bm" and "SMB" in specs  # FF 的 SMB 用账面市值比的三分组
            groups = {"L": v <= c_lo, "H": v >= c_hi}
            if three:
                groups["M"] = (v > c_lo) & (v < c_hi)
            w = weights_of(sub)
            legs = {}
            for sid, smask in (("S", sub["mv"] <= s_lo), ("B", sub["mv"] >= s_hi)):
                for cid, cmask in groups.items():
                    sel = (smask.to_numpy() & cmask)
                    legs[(sid, cid)] = _leg_returns(period, sub["code"].to_numpy()[sel], w[sel])
            hl = [legs.get(("S", "H")), legs.get(("B", "H"))]
            ll = [legs.get(("S", "L")), legs.get(("B", "L"))]
            if all(x is not None for x in hl + ll):
                # FF 五因子：RMW = 盈利高组 − 盈利低组；CMA = 投资低组 − 投资高组（保守减激进）。以前 inv 也按「高减低」建，
                # 符号正好反了——从没人用 specs 建出来过，所以没被发现
                hl_ll = (hl[0] + hl[1]) / 2 - (ll[0] + ll[1]) / 2
                port[factor_of[c]] = -hl_ll if c == "inv" else hl_ll
            s_legs = [x for (sid, _), x in legs.items() if sid == "S" and x is not None]
            b_legs = [x for (sid, _), x in legs.items() if sid == "B" and x is not None]
            if s_legs and b_legs:
                size_spreads.append(sum(s_legs) / len(s_legs) - sum(b_legs) / len(b_legs))
        if "SMB" in specs:
            if size_spreads:
                port["SMB"] = sum(size_spreads) / len(size_spreads)
            else:
                a, b = _leg_returns(period, cs["code"].to_numpy()[is_small.to_numpy()], weights_of(cs)[is_small.to_numpy()]), \
                    _leg_returns(period, cs["code"].to_numpy()[is_big.to_numpy()], weights_of(cs)[is_big.to_numpy()])
                if a is not None and b is not None:
                    port["SMB"] = a - b
        if mkt is None:
            continue
        frame = pd.DataFrame({"MKT": mkt, **port})
        rows.append(frame)
        leg_counts.append({"formation": str(f.date()), "stocks": int(len(cs))})
        for k in port:
            built[k] = built.get(k, 0) + 1
    if not rows:
        raise LabError("没有形成任何调仓期：每个调仓日的股票数至少 30（2×3 分组），且市值列要有值；检查日期范围")
    # 要建的因子一个调仓期都没建出来：明说，别让它在输出里悄悄缺席（个别调仓期建不出来是常态，那一期记 NaN）
    absent = [sp for sp in specs if sp not in built]
    if absent:
        raise LabError("要建的因子 " + "、".join(absent) + " 在任何调仓期都没建出来：" + "；".join(
            f"{sp} 的特征列 {char_of[sp]} 在各个形成日上有值的股票都不足 30 只（2×3 分组的六组都要有人）"
            "——补齐特征，或把它从 factors 里去掉" if sp in char_of else
            f"{sp}：按各个特征分组算出的规模价差一个都没有（特征列在每个形成日上有值的股票不足 30 只）" for sp in absent))
    fac = pd.concat(rows).sort_index()
    # 缺特征的因子（如动量在面板开头没有回看历史）记 NaN 而不是 0：0 会被回归当成「真实的零收益」
    fac = fac[~fac.index.duplicated(keep="last")]
    fac = fac.dropna(subset=["MKT"])
    fac = fac[["MKT", *[c for c in ("SMB", "HML", "MOM", "RMW", "CMA") if c in fac.columns]]]  # 列序固定，便于复现
    fac.index.name = "date"
    rec: dict = {"rows": int(len(fac)), "periods": len(rows),
                 "range": [str(fac.index.min().date()), str(fac.index.max().date())],
                 "columns": list(fac.columns), "factors": specs, "weight": weight, "rebalance": rebalance, "pct": [lo, hi],
                 "avg_stocks_per_formation": round(sum(x["stocks"] for x in leg_counts) / max(len(leg_counts), 1), 1),
                 "non_null": {c: int(fac[c].notna().sum()) for c in fac.columns},
                 "returns_adjusted": bool(df.attrs.get("adjusted", "file")),
                 "returns_note": ("收益用复权价（close × adj_factor）" if df.attrs.get("adjusted", True) is True
                                  else "收益未复权——个股送转 / 除权会被当成亏损，因子可能被系统性高估"),
                 "factor_glitches_neutralized": int(df.attrs.get("factor_glitches", 0)),
                 "notes": ["因子在该期没有足够股票形成分组的记 NaN（不是 0）——回归时会自动去掉这些期",
                           "特征必须按公告日之后才可用对齐；本模块不做前视检查",
                           "缺失收益按 0 处理（停牌 / 退市当日的收益未知，属幸存者 / 退市偏差来源）",
                           "组内买入持有、权重随收益漂移；市值为负或缺失的剔除"],
                 "summary": {}}
    for c in fac.columns:
        x = fac[c].dropna().to_numpy(dtype=float)
        if len(x) < 10:
            continue
        r = ols_nw(x, np.zeros((len(x), 0)))
        sd = float(x.std(ddof=1))
        rec["summary"][c] = {"mean_annual": float(x.mean() * TRADING_DAYS), "vol_annual": float(sd * math.sqrt(TRADING_DAYS)),
                             "t": float(r["t"][0]), "sharpe": float(x.mean() / sd * math.sqrt(TRADING_DAYS)) if sd > 0 else None}
    out = params.get("out")
    if out:
        dest = in_cwd(str(out), cwd)
        if str(dest).endswith(".parquet"):
            fac.reset_index().to_parquet(dest, index=False)
        else:
            fac.reset_index().to_csv(dest, index=False)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    else:
        rec["head"] = fac.head(8).astype(str).reset_index().astype(str).to_dict("records")
    return rec


def rolling_beta(params: dict, cwd: Path) -> dict:
    df = _read_table(params, cwd)
    w = df.pivot_table(index="date", columns="code", values="ret") if "code" in df.columns else df
    w.index = pd.to_datetime(w.index)
    factors = [str(x) for x in (params.get("factors") or [])]
    asset = str(params.get("asset") or "")
    window, step = int(params.get("window") or 252), int(params.get("step") or 21)
    if not factors or not asset or asset not in w.columns:
        raise LabError("rolling_beta 需要 asset 与 factors（且都在收益表里）")
    sub = _wide(w, factors + [asset]).dropna()
    recs = []
    for end in range(window, len(sub) + 1, step):
        chunk = sub.iloc[end - window:end]
        r = ols_nw(chunk[asset].to_numpy(dtype=float), chunk[factors].to_numpy(dtype=float), add_const=True)
        recs.append({"date": sub.index[end - 1], **{f: float(b) for f, b in zip(factors, r["beta"][1:], strict=True)},
                     "alpha_annual": float(r["beta"][0] * TRADING_DAYS), "r2": float(r["r2"])})
    ser = pd.DataFrame(recs).set_index("date")
    rec: dict = {"asset": asset, "factors": factors, "window": window, "step": step, "points": int(len(ser))}
    if len(ser):
        rec["last"] = {k: float(v) for k, v in ser.iloc[-1].items()}
        rec["stats"] = {f: {"mean": float(ser[f].mean()), "min": float(ser[f].min()), "max": float(ser[f].max()),
                            "std": float(ser[f].std())} for f in factors + ["alpha_annual", "r2"]}
    out = params.get("out")
    if out:
        dest = in_cwd(str(out), cwd)
        ser.reset_index().to_parquet(dest, index=False) if str(dest).endswith(".parquet") else ser.reset_index().to_csv(dest, index=False)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    else:
        rec["head"] = ser.head(20).astype(str).reset_index().astype(str).to_dict("records")
    return rec


def fama_macbeth(params: dict, cwd: Path) -> dict:
    df = _read_table(params, cwd)
    w = df.pivot_table(index="date", columns="code", values="ret") if "code" in df.columns else df
    w.index = pd.to_datetime(w.index)
    factors = [str(x) for x in (params.get("factors") or [])]
    assets = params.get("assets")
    assets = [str(a) for a in assets] if assets else [c for c in w.columns if c not in factors]
    window, step = int(params.get("window") or 252), int(params.get("step") or 21)
    if not factors or not assets:
        raise LabError("fama_macbeth 需要 factors（宽表里的因子列名）与 assets（缺省 = 除因子外的全部列）")
    if "code" in df.columns:
        raise LabError("fama_macbeth 要宽表（日期索引，列 = 资产收益 + 因子）：长表（date, code, ret）里没有因子列——"
                       "先连同因子一起透视成宽表，再用 factors 指明哪些列是因子")
    sub = _wide(w, factors + assets)
    lambdas, n_dates, n_thin = [], 0, 0
    for end in range(window, len(sub) + 1, step):
        chunk = sub.iloc[end - window:end]
        future = sub.index[end] if end < len(sub) else None
        if future is None:
            break
        n_dates += 1
        r_next = sub.loc[future]
        # 横截面的每一行是「一只资产的 beta」配「这只资产下一期的收益」——两边必须来自同一份资产名单。
        # 以前 y 是按「有下一期收益的资产」另取一遍再截断：某只资产收益齐全但估计窗不够（被跳过）时，
        # 后面资产的收益会配到前面资产的 beta 上，回归照样出数、数是错的（2026-12-22 复查时查出）。
        rows, ys = [], []
        for a in assets:
            pair = chunk[[a] + factors].dropna()
            if len(pair) < window * 0.8 or not np.isfinite(r_next[a]):
                continue
            b = np.linalg.lstsq(np.column_stack([np.ones(len(pair)), pair[factors].to_numpy(dtype=float)]),
                                pair[a].to_numpy(dtype=float), rcond=None)[0]
            rows.append([1.0, *b[1:]])
            ys.append(float(r_next[a]))
        if len(rows) < 15:
            n_thin += 1
            continue
        try:
            lam = np.linalg.lstsq(np.array(rows), np.array(ys), rcond=None)[0]
            lambdas.append({"date": future, **{("const" if i == 0 else factors[i - 1]): float(v) for i, v in enumerate(lam)}})
        except np.linalg.LinAlgError:
            continue
    if not lambdas:
        why = (f"看了 {n_dates} 个调仓日，其中 {n_thin} 个可用于回归的资产不足 15 只"
               f"（每个资产要在 window={window} 期的估计窗内有 ≥80% 的收益，且调仓日有下一期收益）" if n_dates else
               f"样本只有 {len(sub)} 期，放不下 window={window}（至少要 window + 1 期）")
        raise LabError(f"Fama-MacBeth 没有得到任何一期的横截面回归结果：{why}；核对 assets / window / step")
    ser = pd.DataFrame(lambdas).set_index("date")
    rec: dict = {"points": int(len(ser)), "window": window, "step": step, "factors": factors, "assets": len(assets),
                 "risk_premium": {}}
    for c in ser.columns:
        r = ols_nw(ser[c].to_numpy(dtype=float), np.zeros((len(ser), 0)))
        rec["risk_premium"][c] = {"mean_per_period": float(ser[c].mean()), "t": float(r["t"][0]),
                                  "mean_annual": float(ser[c].mean() * (TRADING_DAYS / step))}
    out = params.get("out")
    if out:
        dest = in_cwd(str(out), cwd)
        ser.reset_index().to_parquet(dest, index=False) if str(dest).endswith(".parquet") else ser.reset_index().to_csv(dest, index=False)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    return rec


def event_study(params: dict, cwd: Path) -> dict:
    df = _read_table(params, cwd)
    w = df.pivot_table(index="date", columns="code", values="ret") if "code" in df.columns else df
    w.index = pd.to_datetime(w.index)
    market = str(params.get("market") or "")
    events = params.get("events")
    if events is not None and (not isinstance(events, list) or any(not isinstance(ev, dict) for ev in events)):
        # 先校验形态再取值：以前 events=["2024-02-05"] 一路走到 ev.get 才炸一段 AttributeError（2026-12-22 净室复查 D2b-12）
        only_dates = isinstance(events, list) and bool(events) and all(isinstance(ev, str) for ev in events)
        raise LabError("event_study 的 events 要是对象列表 [{code, date}, …]（每个事件一只代码、一个日期），"
                       '如 [{"code": "600519.SH", "date": "2024-02-05"}]——收到的是'
                       + ("日期字符串的列表：每一条都要带上是哪只股票的 code" if only_dates else f"{type(events).__name__}"))
    events = events or []
    if not market or market not in w.columns or not events:
        raise LabError("event_study 需要 market（列名）与 events: [{code, date}]")
    win, est = int(params.get("window") or 5), int(params.get("est_window") or 250)
    idx = w.index
    rows = []
    for ev in events:
        code, date = str(ev.get("code", "")), pd.Timestamp(str(ev.get("date", "")))
        if code not in w.columns:
            continue
        pos = idx.searchsorted(date)
        if pos >= len(idx) or pos - est - 1 < 0 or pos + win >= len(idx):
            continue
        chunk = w.iloc[pos - est - 1:pos - 1][[code, market]].dropna()
        if len(chunk) < est * 0.6:
            continue
        b = np.linalg.lstsq(np.column_stack([np.ones(len(chunk)), chunk[market].to_numpy(dtype=float)]),
                            chunk[code].to_numpy(dtype=float), rcond=None)[0]
        win_df = w.iloc[pos - win:pos + win + 1][[code, market]]
        ar = win_df[code] - (b[0] + b[1] * win_df[market])
        rows.append({"code": code, "date": str(date.date()), "beta": float(b[1]), "ar_window": [float(x) for x in ar],
                     "car": float(ar.sum()), "car_0": float(ar.iloc[win])})
    if not rows:
        raise LabError("事件都被跳过：代码不在收益表里，或事件日前后数据不足")
    cars = np.array([r["car"] for r in rows])
    car0 = np.array([r["car_0"] for r in rows])
    rec = {"events": len(rows), "window": win, "est_window": est, "market": market,
           "car_mean": float(cars.mean()), "car_t": float(cars.mean() / (cars.std(ddof=1) / math.sqrt(len(cars))))
           if len(cars) > 2 and cars.std() > 0 else None,
           "ar0_mean": float(car0.mean()), "events_detail": rows[: int(params.get("preview") or 30)]}
    out = params.get("out")
    if out:
        dest = in_cwd(str(out), cwd)
        flat = pd.DataFrame([{k: v for k, v in r.items() if k != "ar_window"} for r in rows])
        flat.to_csv(dest, index=False)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    return rec


def replicate(params: dict, cwd: Path) -> dict:
    from scipy.optimize import minimize

    df = _read_table(params, cwd)
    if "code" in df.columns:
        w = df.pivot_table(index="date", columns="code", values="ret")
        w.index = pd.to_datetime(w.index)
    else:
        w = df
    target = str(params.get("target") or "")
    assets = params.get("assets")
    assets = [str(a) for a in assets] if assets else [c for c in w.columns if c != target]
    if not target or target not in w.columns:
        raise LabError("replicate 需要 target（收益表的列）")
    sub = _wide(w, [target] + assets).dropna()
    R, y = sub[assets].to_numpy(dtype=float), sub[target].to_numpy(dtype=float)
    long_only = bool(params.get("long_only", True))
    n = len(assets)
    x0 = np.full(n, 1.0 / n)
    cons = [{"type": "eq", "fun": lambda x: x.sum() - 1.0}] if params.get("sum_to_one", True) else []
    bounds = [(0.0, None)] * n if long_only else [(None, None)] * n  # 载荷可以大于 1：不设上下限
    # 逐期收益的平方损失量级只有 1e-5：放大后 SLSQP 才收敛得稳（实测不放大会停在次优解）
    scale = 1.0 / max(float(np.mean(y ** 2)), 1e-12)
    res = minimize(lambda x: float(np.mean((y - R @ x) ** 2)) * scale, x0, bounds=bounds, constraints=cons,
                   method="SLSQP", options={"maxiter": 2000, "ftol": 1e-12})
    if not res.success:
        raise LabError(f"复制优化未收敛：{res.message}")
    wts = res.x
    track = y - R @ wts
    r = ols_nw(y, R @ wts)
    rec = {"target": target, "assets": {a: round(float(v), 6) for a, v in zip(assets, wts, strict=True) if abs(v) > 1e-6},
           "r2": float(r["r2"]), "tracking_error_annual": float(track.std(ddof=1) * math.sqrt(TRADING_DAYS)),
           "alpha_annual": float(r["beta"][0] * TRADING_DAYS), "alpha_t": float(r["t"][0]), "n": int(len(sub)),
           "long_only": long_only, "sum_to_one": bool(params.get("sum_to_one", True)),
           "note": "用收益率做约束最小二乘（收益归因 / 风格分析），权重是历史平均暴露，不是持仓"}
    return rec


def pairs(params: dict, cwd: Path) -> dict:
    """协整配对：对数价格比价差的 Engle-Granger 协整检验、对冲比率、半衰期、z 分数，与阈值进出的事件回测。

    输入：宽表里两列**价格**（`y` 与 `x`，列名；表是收益时给 `prices: false` 并先复利成净值），或 `basket`（列名列表）——
    在形成窗（`formation`，缺省 252）上两两做检验，取 p 值最小的一对。交易：z < −entry 买 y 卖 x、z > entry 反向，
    回到 |z| < exit 平仓；按对冲比率分配名义（每单位 x 配 β 单位 y，β 由形成窗 OLS 给定，缺省不滚动）。
    成本 `cost_bps` 按每次换仓的单边名义计。
    """
    df = _read_table(params, cwd)
    if "code" in df.columns:
        raise LabError("pairs 需要宽表（日期索引 + 两列价格）；长表先透视成宽表")
    formation = int(params.get("formation") or 252)
    entry, exit_ = float(params.get("entry") or 2.0), float(params.get("exit") or 0.5)
    cost_bps = float(params.get("cost_bps") or 0.0)
    ppy = int(params.get("periods_per_year") or 252)
    prices = params.get("prices", True)
    cols = list(df.select_dtypes(include=[np.number]).columns)
    if not prices:
        df = (1 + df[cols]).cumprod()
    logp = np.log(df[cols].astype(float).where(df[cols] > 0))
    y_name, x_name = params.get("y"), params.get("x")
    if y_name and x_name:
        pair = (str(y_name), str(x_name))
    elif params.get("basket"):
        cands = [str(c) for c in params["basket"] if str(c) in logp.columns]
        if len(cands) < 2:
            raise LabError("basket 里至少要有两列在表里")
        # 每个候选对各取两列都有值的行，再截形成窗（与 y / x 模式一致）。以前先对整张表 dropna 再截窗：篮子外的某一列
        # 开头是缺值（晚上市的品种），形成窗就整段被丢，误报「没有一对能完成协整检验」（2026-12-22 净室复查 D12-04）
        best, why = None, []
        for i in range(len(cands)):
            for j in range(i + 1, len(cands)):
                a, b = cands[i], cands[j]
                both = logp[[a, b]].dropna()
                if len(both) <= formation + 60:
                    why.append(f"{a}/{b}：两列都有值的价格只有 {len(both)} 行（形成窗 {formation} 之外至少还要 60 期）")
                    continue
                flat = [c for c in (a, b) if float(np.ptp(both[c].to_numpy(dtype=float))) <= 0.0]
                if flat:
                    why.append(f"{a}/{b}：{'、'.join(flat)} 的对数价格是常数，对冲比率估不出")
                    continue
                r = _coint_test(both[a].to_numpy(dtype=float)[:formation], both[b].to_numpy(dtype=float)[:formation])
                if r["p_value"] is None:
                    why.append(f"{a}/{b}：{r.get('note') or '协整检验没有给出 p 值'}")
                    continue
                if best is None or r["p_value"] < best[0]:
                    best = (r["p_value"], a, b)
        if best is None:
            raise LabError("形成窗上没有一对能做协整检验：" + "；".join(why))
        pair = (best[1], best[2])
    else:
        raise LabError("pairs 需要 y 与 x（两列名）或 basket（列名列表，在形成窗上选 p 值最小的一对）")
    y, x = pair
    sub = logp[[y, x]].dropna()
    if len(sub) <= formation + 60:
        raise LabError(f"{y}/{x} 的共同样本太短（{len(sub)}）：形成窗 {formation} 之外至少还要 60 期")
    f = sub.iloc[:formation]
    flat = [c for c in (y, x) if float(np.ptp(sub[c].to_numpy(dtype=float))) <= 0.0]
    if flat:
        # 以前一路算到 adfuller 才由 statsmodels 抛一句「Invalid input, x is constant」
        raise LabError(f"{'、'.join(flat)} 的对数价格在 {len(sub)} 期的共同样本上是常数：对冲比率估不出——检查这一列的数据，或换一列")
    if np.array_equal(sub[y].to_numpy(dtype=float), sub[x].to_numpy(dtype=float)):
        raise LabError(f"y 与 x 是同一列（{y}）：拿一个价格配对自己没有意义")
    test = _coint_test(f[y].to_numpy(dtype=float), f[x].to_numpy(dtype=float))
    beta = float(test["hedge_beta"])
    if not np.isfinite(beta):
        # 形成窗太短（不足 60 期）时回归没有唯一解：此前 beta 是 nan、价差全是 nan，被当成「价差是常数」
        # 照样出一份各数 null、rc=0 的结果（2026-12-24 终验复验 F1-N1）。与 basket 模式同一句：做不出检验就说清为什么
        raise LabError(f"{y}/{x} 在形成窗（前 {formation} 期）上做不出协整检验：{test.get('note') or '回归没有唯一解'}"
                       "——形成窗至少 60 期，或换一对")
    spread = sub[y] - beta * sub[x]
    if not np.isfinite(spread.to_numpy(dtype=float)).all():
        raise LabError(f"{y}/{x} 的对数价差里有 inf / nan（价格溢出或含缺失）：对冲比率 {beta:.4g}——检查这两列的价格")
    mu, sd = float(spread.iloc[:formation].mean()), float(spread.iloc[:formation].std(ddof=1))
    # 价差是常数（极差不超过数值容差）时 z 分数没有定义：不交易。以前只看 sd > 0，1e-16 量级的舍入噪声照样算出满屏信号
    spread_const = not float(np.ptp(spread.to_numpy(dtype=float))) > _CONST_TOL * max(1.0, abs(mu))
    z = (spread - mu) / sd if (sd > 0 and not spread_const) else spread * np.nan
    zt = z.iloc[formation:]
    pos = np.zeros(len(zt))  # +1：多 y 空 x；−1：空 y 多 x
    state = 0
    for i, v in enumerate(zt.to_numpy(dtype=float)):
        if not np.isfinite(v):
            pos[i] = state
            continue
        if state == 0:
            state = 1 if v < -entry else (-1 if v > entry else 0)
        elif (state == 1 and v > -exit_) or (state == -1 and v < exit_):
            state = 0
        pos[i] = state
    # 下一期才成交：信号在 t 收盘产生、t+1 起持有
    held = pd.Series(pos, index=zt.index).shift(1).fillna(0.0)
    ret_y = sub[y].diff().iloc[formation:]
    ret_x = sub[x].diff().iloc[formation:]
    gross = held * (ret_y - beta * ret_x)  # 对数价差上的对数收益近似
    turnover = held.diff().abs().fillna(0.0)
    net = gross - turnover * (1.0 + abs(beta)) * cost_bps / 1e4
    # 半衰期：全样本（形成窗 + 交易期）上 Δs_t = c + b·s_{t−1} 的 OLS 斜率 b，精确式见 _half_life_from_slope。
    # b ≥ 0 时价差在这个样本上不均值回复，半衰期没有定义——以前这里只是悄悄给 null，读者分不清是没算还是不收敛
    half, ar1, half_status = None, None, "undefined"
    tol_s = _CONST_TOL * max(1.0, abs(mu))
    # 价差是常数时这条回归没有唯一解（设计矩阵两列线性相关）。以前只看 ptp > 0：1e-16 量级的舍入噪声让它照算，
    # 斜率 −4e-32、半衰期 1.9e+31 还标 ok（2026-12-22 净室复查 D12-03）
    if spread_const:
        half_note = (f"价差是常数（极差 {float(np.ptp(spread.to_numpy(dtype=float))):.3g} ≤ 容差 {tol_s:.3g}）："
                     "Δs 对 s_(t−1) 的回归没有唯一解，半衰期估不出，记 null")
    else:
        ds = spread.diff().dropna()
        lag = spread.shift(1).dropna()
        xs = lag.loc[ds.index].to_numpy(dtype=float)
        if beta == beta and len(xs) == len(ds) and len(ds) >= 3 and np.ptp(xs) > 0:
            ar1 = float(np.polyfit(xs, ds.to_numpy(dtype=float), 1)[0])
        half, half_status = _half_life_from_slope(ar1)
        if half_status == "ok" and ar1 is not None:
            half_note = (f"全样本上 Δs_t = c + b·s_(t−1) 的 OLS 斜率 b = {ar1:.4g}；冲击每期乘以 1+b，"
                         f"半衰期 = −ln 2 / ln|1+b|（近似式 −ln 2 / b 会给 {-math.log(2) / ar1:.4g}）")
        elif half_status == "not_mean_reverting":
            half_note = f"同一条回归的斜率 b = {ar1:.4g} ≥ 0：价差在这段样本上不均值回复，半衰期无定义，记 null"
        elif half_status == "non_stationary":
            half_note = (f"同一条回归的斜率 b = {ar1:.4g} ≤ −2：|1+b| ≥ 1，冲击不收敛，价差在这段样本上不平稳，"
                         "半衰期无定义，记 null")
        elif ar1 is not None:
            half_note = (f"同一条回归的斜率 b = {ar1:.3g}，绝对值不超过数值容差 {_CONST_TOL:g}："
                         "冲击几乎不衰减，与不均值回复分不开，半衰期估不出，记 null")
        else:
            half_note = "样本不足 3 期：这条回归没有唯一解，半衰期估不出，记 null"
    trades = int((turnover > 0).sum() // 2)
    out: dict = {"pair": {"y": y, "x": x, "hedge_beta": round(beta, 6), "formation": formation},
                 "cointegration": {k: v for k, v in test.items() if k != "hedge_beta"},
                 "spread": {"mean": mu, "sd": sd, "half_life_periods": half, "half_life_status": half_status,
                            "ar1_slope": ar1, "half_life_note": half_note},
                 "estimation": {"hedge_beta": f"形成窗（前 {formation} 期）上 log({y}) 对 log({x}) 带截距 OLS 的斜率",
                                "adf": "形成窗残差的 ADF 检验：statsmodels adfuller，带常数项、maxlag=1、按 AIC 选滞后"
                                       "（没装 statsmodels 时没有 p 值）",
                                "half_life": "全样本（形成窗 + 交易期）上 Δs_t = c + b·s_(t−1) 的 OLS；半衰期 = −ln 2 / ln|1+b|"
                                             "（冲击每期乘以 1+b；近似式 −ln 2 / b 只在 |b| 很小时准），b ≥ 0 或 b ≤ −2 时为 null。"
                                             "它是诊断量，不参与信号"},
                 "backtest": {"entry": entry, "exit": exit_, "cost_bps": cost_bps, "round_trips": trades,
                              "time_in_market": float((held != 0).mean()),
                              "total_return": float((1 + net).prod() - 1.0),
                              "annual_volatility": float(net.std(ddof=1) * math.sqrt(ppy)),
                              "sharpe": float(net.mean() / net.std(ddof=1) * math.sqrt(ppy)) if net.std(ddof=1) > 0 else None,
                              "max_drawdown": float(((1 + net).cumprod() / (1 + net).cumprod().cummax() - 1.0).min())},
                 "notes": ["配对是样本内挑的（p 值最小）：样本外会衰减，别拿这组数字当预期",
                           "对冲比率在形成窗上一次估定；z 分数的均值与标准差同样只用形成窗",
                           "收益是对数价差上的近似（每期 y 的对数收益 − β·x 的对数收益），未计借券费用"]}
    if params.get("out"):
        dest = in_cwd(str(params["out"]), cwd)
        pd.DataFrame({"spread": spread, "z": z, "position": held.reindex(spread.index)}).to_csv(dest)
        out["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    return out


def _half_life_from_slope(b: float | None) -> tuple[float | None, str]:
    """Δs_t = c + b·s_(t−1) 的 OLS 斜率 b → (半衰期期数, 状态)。

    价差对均值的偏离每期乘以 1+b，衰减到一半要 −ln 2 / ln|1+b| 期（b = −1 时下一期就归零，记 0）。常见的近似式 −ln 2 / b
    只在 |b| 很小时准（b = −0.1：6.58 对 6.93；b = −0.5：1.00 对 1.39），b ≤ −2 时它还给得出一个正数而过程根本不收敛——
    所以用精确式（与 QuantVol 的 GARCH 半衰期 ln 0.5 / ln(α+β) 同一个定义），并把不收敛单独标出来。
    （2026-12-23 之前这里用近似式。）b 拿不到（样本不足 / 价差是常数）→ `undefined`。
    """
    if b is None:
        return None, "undefined"
    if b >= _CONST_TOL:
        return None, "not_mean_reverting"
    if abs(b) <= _CONST_TOL:
        return None, "undefined"
    if b <= -2.0:
        return None, "non_stationary"
    return (0.0 if b == -1.0 else float(-math.log(2) / math.log(abs(1.0 + b)))), "ok"


def _coint_test(y: np.ndarray, x: np.ndarray) -> dict:
    """Engle-Granger：y 对 x 做 OLS 得对冲比率，残差做 ADF；p 值来自 statsmodels（缺则 None，不下结论）。"""
    m = np.isfinite(y) & np.isfinite(x)
    y, x = y[m], x[m]
    if len(y) < 60:
        return {"n": int(len(y)), "p_value": None, "adf_stat": None, "hedge_beta": float("nan"),
                "note": f"共同样本只有 {len(y)} 行（至少 60）"}
    if float(np.ptp(x)) <= 0.0:
        return {"n": int(len(y)), "p_value": None, "adf_stat": None, "hedge_beta": float("nan"),
                "note": "x 是常数，对冲比率没有定义"}
    A = np.column_stack([np.ones(len(x)), x])
    b = np.linalg.lstsq(A, y, rcond=None)[0]
    resid = y - A @ b
    if float(np.ptp(resid)) <= _CONST_TOL * max(1.0, abs(float(resid.mean()))):
        # 残差是常数（y 与 x 的对数价格只差一个常数）：statsmodels 的 adfuller 会抛「Invalid input, x is constant」，
        # 这个检验本身也没有定义
        return {"n": int(len(y)), "p_value": None, "adf_stat": None, "hedge_beta": float(b[1]),
                "note": "回归残差是常数（y 与 x 的对数价格只差一个常数）：协整检验没有定义"}
    try:
        from statsmodels.tsa.stattools import adfuller

        try:  # statsmodels 0.15 起 adfuller 的返回类型要显式声明（不声明会告警）；老版本不认这个参数
            res = adfuller(resid, maxlag=1, autolag="AIC", result_object=False)
        except TypeError:
            res = adfuller(resid, maxlag=1, autolag="AIC")
        stat, p = float(res[0]), float(res[1])
        return {"n": int(len(y)), "adf_stat": float(stat), "adf_p_value": float(p), "p_value": float(p), "hedge_beta": float(b[1])}
    except ImportError:  # pragma: no cover — statsmodels 是 [lab] 的一部分
        dw = float(np.sum(np.diff(resid) ** 2) / np.sum(resid ** 2)) if np.sum(resid ** 2) > 0 else float("nan")
        return {"n": int(len(y)), "adf_stat": None, "adf_p_value": None, "p_value": None, "hedge_beta": float(b[1]),
                "durbin_watson": dw, "note": "未装 statsmodels：没有 ADF 的 p 值，只给了 Durbin-Watson"}


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "regress":
        return regress(params, cwd)
    if action == "factors_build":
        return factors_build(params, cwd)
    if action == "rolling_beta":
        return rolling_beta(params, cwd)
    if action == "fama_macbeth":
        return fama_macbeth(params, cwd)
    if action == "event_study":
        return event_study(params, cwd)
    if action == "replicate":
        return replicate(params, cwd)
    if action == "pairs":
        return pairs(params, cwd)
    raise LabError("action 须是 regress / factors_build / rolling_beta / fama_macbeth / event_study / replicate / pairs")
