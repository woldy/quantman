"""波动率建模：已实现波动率的五种估计、EWMA（RiskMetrics）、HAR-RV、GARCH(1,1)、预测评价、波动率目标策略。

约定：输入是逐期简单收益的小数（0.01 = 1%）或 OHLC；输出里的波动率一律**年化、小数**（0.20 = 20%），
年化因子 ``periods_per_year``（日线 252）。收益列只认名为 ``ret`` 的列（或 ``column`` 指定的列），
缺了就报错，不拿别的数值列（价格、成交量）顶替。GARCH 优先用 ``arch`` 包（学生 t 可选），没装就用本模块自带的
正态极大似然估计——两者参数一致（omega / alpha / beta），结果在输出里写明用的是哪个。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError
from .assetpricing import _read_table, ols_nw
from .paths import in_cwd


def _ann(x: float, ppy: int) -> float:
    return float(x * math.sqrt(ppy))


def _load_returns(params: dict, cwd: Path) -> tuple[pd.Series, int, str]:
    """一条收益序列、年化因子、它取自哪一列：``returns`` 直接内联、长表（date / code / ret）单代码、或宽表里名为 ``ret`` 的列。

    只认 ``ret``（或 ``column`` / ``asset`` 指定的列）。此前没有 ret 时退到「第一个非日期数值列」：HAR 喂一份 OHLC
    行情（哪怕文件里另有 ret 列）不报错，输出「年化波动率 24065」（2026-12-22 净室复查）。返回的列名写回结果
    （``returns_column``），用的是哪一列一目了然。
    """
    ppy = int(params.get("periods_per_year") or 252)
    if params.get("returns"):  # 直接内联一串数（小样本演示用）
        return pd.Series([float(x) for x in params["returns"]], dtype=float), ppy, "returns（内联）"
    df = _read_table(params, cwd)
    col = str(params.get("column") or params.get("asset") or "")
    if col and col not in df.columns:
        raise LabError(f"收益表里没有列 {col!r}（现有列：{list(df.columns)[:12]}）")
    if not col and "ret" in df.columns:
        col = "ret"
    if not col:
        raise LabError("缺少 ret 列：这个配方要的是逐期收益（小数），文件里没有名为 ret 的列，也不拿别的数值列顶替——"
                       "收益列叫别的名字就传 column=<列名>；手里只有价格 / 净值的先转成收益"
                       "（market-data kline 的 adjusted 会给出 ret 列；绩效配方可直接读净值 nav: true）")
    if "code" in df.columns:
        codes = df["code"].unique()
        if len(codes) != 1:
            raise LabError(f"波动率模型一次只对一条序列：长表里有 {len(codes)} 个代码，先筛成一个")
        ordered = df.sort_values("date")
        return pd.Series(ordered[col].to_numpy(dtype=float), index=pd.to_datetime(ordered["date"])), ppy, str(col)
    return df[col].astype(float), ppy, str(col)


# ------------------------------------------------------------------ 已实现波动率
def realized(params: dict, cwd: Path) -> dict:
    ppy = int(params.get("periods_per_year") or 252)
    window = int(params.get("window") or 21)
    df = _read_table(params, cwd)
    cols = {str(c).lower(): c for c in df.columns}
    if "close" not in cols:
        raise LabError("realized 需要 close（有 open/high/low 时多算四种区间估计）")
    if "code" in cols and df[cols["code"]].nunique() > 1:
        raise LabError("realized 一次只处理一个代码的长表")
    if "date" in cols:
        df = df.sort_values(cols["date"])
    else:  # 宽表的日期在索引上
        df = df.sort_index()
    c = df[cols["close"]].astype(float)
    o, h, lo = (df[cols[k]].astype(float) if k in cols else None for k in ("open", "high", "low"))
    lr = np.log(c / c.shift(1))
    out = pd.DataFrame({"rv_cc": lr.rolling(window).var()}, index=df.index)
    desc = {"rv_cc": "收盘对收盘（收益率滚动方差）"}
    if h is not None and lo is not None:
        hl = np.log(h / lo)
        out["rv_parkinson"] = (hl ** 2).rolling(window).mean() / (4 * math.log(2))
        desc["rv_parkinson"] = "Parkinson（1980）：均值(ln(H/L)²) / (4 ln 2)"
        if o is not None:
            # 逐日对数收益的四个部件：ln(H/O)、ln(L/O)、开收盘 ln(C/O)、隔夜 ln(O_t / C_{t−1})。
            # 此前 RS / GK / YZ 用错了部件（RS 写成「开收盘 × 隔夜」、GK 把开收盘当成高低价），
            # 过半窗口为 NaN、RS 只有 Parkinson 的 1/4（2026-12-22 净室复查）——下面三个都是文献原式，逐行非负。
            u_, d_ = np.log(h / o), np.log(lo / o)
            oc, on = np.log(c / o), np.log(o / c.shift(1))
            k = 0.34 / (1.34 + (window + 1) / (window - 1))  # Yang-Zhang（2000）的权数
            rs = u_ * np.log(h / c) + d_ * np.log(lo / c)            # Rogers-Satchell（1991）
            gk = 0.5 * (hl ** 2) - (2 * math.log(2) - 1) * (oc ** 2)   # Garman-Klass（1980）
            out["rv_gk"] = gk.rolling(window).mean()
            out["rv_rs"] = rs.rolling(window).mean()
            out["rv_yz"] = on.rolling(window).var() + k * oc.rolling(window).var() + (1 - k) * out["rv_rs"]
            desc.update({"rv_gk": "Garman–Klass（1980）：均值(½·ln(H/L)² − (2 ln 2 − 1)·ln(C/O)²)",
                         "rv_rs": "Rogers–Satchell（1991）：均值(ln(H/O)·ln(H/C) + ln(L/O)·ln(L/C))",
                         "rv_yz": "Yang–Zhang（2000）：Var(隔夜 ln(O_t/C_{t−1})) + k·Var(开收盘 ln(C/O)) + (1−k)·RS，"
                                  "k = 0.34/(1.34 + (n+1)/(n−1))，n 为窗口"})
    ann = out.where(out > 0) ** 0.5 * math.sqrt(ppy)  # 年化；方差为负 / 缺失的记 NaN
    rec: dict = {"window": window, "periods_per_year": ppy, "rows": int(ann.notna().any(axis=1).sum()), "estimators": desc,
                 "unit": "年化波动率（小数）", "summary": {}}
    neg = {c_: int(n) for c_, n in (out < 0).sum().items() if n}
    if neg:  # 合法的 OHLC 下这五个估计逐行非负；出负数只可能是行情自相矛盾（最高价低于开盘 / 收盘、最低价高于开盘 / 收盘）
        rec["negative_rows"] = neg
        rec["negative_rows_note"] = ("这些行的区间估计为负、已记 NaN：行情自相矛盾（high < max(open, close) 或 low > min(open, close)），"
                                     "先做数据体检（quantman data audit --file）")
    for c_ in ann.columns:
        s = ann[c_].dropna()
        if len(s):
            rec["summary"][c_] = {"last": float(s.iloc[-1]), "mean": float(s.mean()), "min": float(s.min()), "max": float(s.max())}
    rec["corr_with_cc"] = {c_: round(float(ann[c_].corr(ann["rv_cc"])), 4) for c_ in ann.columns if c_ != "rv_cc"}
    out_p = params.get("out")
    if out_p:
        dest = in_cwd(str(out_p), cwd)
        ann.index = df["date"] if "date" in cols else df.index
        ann.to_csv(dest)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    else:
        rec["head"] = ann.tail(8).astype(str).reset_index().astype(str).to_dict("records")
    return rec


# ------------------------------------------------------------------ EWMA
def ewma_forecast(r: pd.Series, lam: float) -> pd.Series:
    """RiskMetrics 递推：σ²_t = λσ²_{t-1} + (1−λ) r²_{t-1}——σ²_t 是对第 t 期收益的预测（用 t-1 及以前）。"""
    var = np.full(len(r), np.nan)
    v = float(np.nanvar(r.to_numpy(dtype=float)))
    vals = r.to_numpy(dtype=float)
    for i, x in enumerate(vals):
        var[i] = v
        if x == x:
            v = lam * v + (1 - lam) * x * x
    return pd.Series(var, index=r.index)


QLIKE_FORMULA = ("QLIKE = 均值(r²/f − ln(r²/f) − 1)：f 是方差预测，r² 是已实现方差（这里用收益平方代替）；越小越好"
                 "（Patton 2011）。比较两个预测时 −ln(r²) − 1 对两者相同、在损失差里抵消")


def qlike(realized: np.ndarray, forecast: np.ndarray) -> tuple[float | None, str]:
    """标准 QLIKE（Patton 2011）：mean(r²/f − ln(r²/f) − 1)。已实现方差为 0 的观测上它是 +∞（ln 0）——不给数，写明原因。

    此前算的是 ``mean(ln f + r²/f)``：少了 ``−ln(r²) − 1``，不是标准 QLIKE（同一份数据工具给 −3.49，标准式 6.08）。
    两个预测的排序与 DM 检验不受影响（缺的两项相同），但报出来的水平不是 QLIKE。
    """
    if np.any(realized <= 0):
        return None, (f"{int((realized <= 0).sum())} 个观测的已实现方差为 0：QLIKE 无定义（ln 0 = −∞），不给数；"
                      "MSE / MZ 不受影响")
    return float(np.mean(realized / forecast - np.log(realized / forecast) - 1.0)), ""


def _loss_table(realized: np.ndarray, forecast: np.ndarray, ppy: int) -> dict:
    m = np.isfinite(realized) & np.isfinite(forecast) & (forecast > 0)
    rv, fc = realized[m], forecast[m]
    if len(rv) < 10:
        raise LabError(f"可比较的观测太少（{int(m.sum())}）")
    err = fc - rv
    mse = float(np.mean(err ** 2))
    ql, ql_note = qlike(rv, fc)
    mz = ols_nw(rv, fc, add_const=True)
    return {"n": int(len(rv)), "mse": mse, "rmse": math.sqrt(mse), "mae": float(np.mean(np.abs(err))),
            "qlike": ql, "qlike_formula": QLIKE_FORMULA, **({"qlike_note": ql_note} if ql_note else {}),
            "mz_intercept": float(mz["beta"][0]), "mz_slope": float(mz["beta"][1]),
            "mz_slope_t": float(mz["t"][1]), "r2": float(mz["r2"]),
            "unit": "对方差（收益平方）评价；mz_slope 理想值 1"}


def _evaluate(params: dict, cwd: Path) -> dict:
    df = _read_table(params, cwd)
    ppy = int(params.get("periods_per_year") or 252)
    real_col = str(params.get("realized") or "")
    fcols = [str(x) for x in (params.get("forecasts") or [])]
    if not real_col or not fcols:
        raise LabError("evaluate 需要 realized（列名）与 forecasts（列名列表）")
    for c in [real_col, *fcols]:
        if c not in df.columns:
            raise LabError(f"表里没有列 {c!r}")
    res = {"by_forecast": {}, "periods_per_year": ppy, "qlike_formula": QLIKE_FORMULA}
    for c in fcols:
        res["by_forecast"][c] = _loss_table(df[real_col].to_numpy(dtype=float), df[c].to_numpy(dtype=float), ppy)
    if len(fcols) >= 2:  # 两两 Diebold-Mariano：损失差（方差口径的 QLIKE）均值的 NW t 值
        res["dm_pairs"] = {}
        for i in range(len(fcols)):
            for j in range(i + 1, len(fcols)):
                a, b = fcols[i], fcols[j]
                rv = df[real_col].to_numpy(dtype=float)
                fa, fb = df[a].to_numpy(dtype=float), df[b].to_numpy(dtype=float)
                m = np.isfinite(rv) & np.isfinite(fa) & np.isfinite(fb) & (fa > 0) & (fb > 0)
                # 两边共有的 −ln(r²) − 1 相互抵消，损失差与标准 QLIKE 的相同
                d = (np.log(fa[m]) + rv[m] / fa[m]) - (np.log(fb[m]) + rv[m] / fb[m])
                t = ols_nw(d, np.zeros((len(d), 0)))
                res["dm_pairs"][f"{a} - {b}"] = {"mean_loss_diff": float(d.mean()), "t": float(t["t"][0]),
                                                   "note": "负值 = 前者更准（QLIKE 损失更小）"}
    return res


# ------------------------------------------------------------------ HAR
def har(params: dict, cwd: Path) -> dict:
    r, ppy, col = _load_returns(params, cwd)
    rv = (r ** 2).astype(float)
    d = pd.DataFrame({"rv": rv})
    d["rv_d"] = d["rv"]
    d["rv_w"] = d["rv"].rolling(5).mean()
    d["rv_m"] = d["rv"].rolling(22).mean()
    d["y"] = d["rv"].shift(-1)
    data = d.dropna()
    if len(data) < 60:
        raise LabError(f"HAR 样本太少（{len(data)}）：至少 60 期")
    X = data[["rv_d", "rv_w", "rv_m"]].to_numpy(dtype=float)
    fit = ols_nw(data["y"].to_numpy(dtype=float), X, lags=int(params.get("lags") or 5))
    names = ["const", "beta_d", "beta_w", "beta_m"]
    coefs = {n: {"beta": float(b), "t": float(t)} for n, b, t in zip(names, fit["beta"], fit["t"], strict=True)}
    last = data[["rv_d", "rv_w", "rv_m"]].iloc[-1].to_numpy(dtype=float)
    fc = float(fit["beta"][0] + fit["beta"][1:] @ last)
    # 样本外一步预测：用前 60% 估系数，后 40% 滚动重估（每年一次）
    split = int(len(data) * 0.6)
    fcs, real = [], []
    X_all, y_all = X, data["y"].to_numpy(dtype=float)
    for t in range(split, len(X_all)):
        if (t - split) % 252 == 0:
            f = np.linalg.lstsq(np.column_stack([np.ones(t), X_all[:t]]), y_all[:t], rcond=None)[0]
        fcs.append(float(f[0] + f[1:] @ X_all[t - 1]))
        real.append(float(y_all[t - 1]))
    oos = _loss_table(np.array(real), np.array(fcs), ppy)
    rec = {"model": "HAR-RV（日 / 周 / 月均值的 RV，以收益平方代替日内 RV）", "returns_column": col,
           "coefs": coefs, "r2": float(fit["r2"]),
           "n": int(fit["n"]), "next_period_var_forecast": fc, "next_period_vol_annual": _ann(math.sqrt(max(fc, 0.0)), ppy),
           "oos": oos, "oos_share": "后 40% 样本，系数每 252 期重估一次",
           "note": "没有日内高频数据时用收益平方当 RV，噪声大；能用区间估计（realized 的 rv_yz）替代时口径更好"}
    if params.get("out"):
        dest = in_cwd(str(params["out"]), cwd)
        pd.DataFrame({"date": data.index, "rv": data["y"].to_numpy(), "fitted": fit["beta"][0] + X @ fit["beta"][1:]}
                     ).to_csv(dest, index=False)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    return rec


# ------------------------------------------------------------------ GARCH(1,1)
def _garch_mle(r: np.ndarray) -> dict:
    """正态 GARCH(1,1) 的极大似然（scipy，参数用软约束）：返回逐期条件方差与参数。"""
    from scipy.optimize import minimize

    r = r[np.isfinite(r)]
    v0 = float(np.var(r))
    mu = float(np.mean(r))
    e = r - mu

    def nll(p):
        omega = math.exp(p[0]) * v0
        a = 1.0 / (1.0 + math.exp(-p[1]))
        b = (1.0 - a - 1e-6) / (1.0 + math.exp(-p[2]))
        if a + b >= 0.9999 or omega <= 0:
            return 1e10
        var, s = v0, 0.0
        for x in e:
            s += math.log(var) + x * x / var
            var = omega + a * x * x + b * var
        return 0.5 * s

    res = minimize(nll, np.array([math.log(0.08), 0.0, 2.0]), method="Nelder-Mead", options={"maxiter": 6000, "xatol": 1e-8})
    p = res.x
    omega = math.exp(p[0]) * v0
    a = 1.0 / (1.0 + math.exp(-p[1]))
    b = (1.0 - a - 1e-6) / (1.0 + math.exp(-p[2]))
    var = np.empty(len(e))
    v = v0
    for i, x in enumerate(e):
        var[i] = v
        v = omega + a * x * x + b * var[i]
    ll = -float(res.fun)
    k = 4
    return {"omega": omega, "alpha[1]": a, "beta[1]": b, "mu": mu, "persistence": a + b, "loglik": ll,
            "aic": 2 * k - 2 * ll, "bic": k * math.log(len(e)) - 2 * ll, "cond_var": var, "resid": e, "engine": "python-mle"}


def garch(params: dict, cwd: Path) -> dict:
    r, ppy, col = _load_returns(params, cwd)
    horizon = int(params.get("horizon") or 10)
    dist = str(params.get("dist") or "normal")
    r = r.dropna()
    if len(r) < 200:
        raise LabError(f"GARCH 估计至少要 200 期（现有 {len(r)}）")
    use_arch = str(params.get("engine") or "auto") != "python"
    fit = None
    if use_arch:
        try:
            from arch import arch_model
        except ImportError:
            fit = None
        else:
            am = arch_model(r.to_numpy(dtype=float) * 100, mean="Constant", vol="GARCH", p=1, q=1, dist=dist)
            res = am.fit(disp="off", show_warning=False)
            p = res.params
            names = list(p.index)
            cond = res.conditional_volatility / 100.0
            res.forecast(horizon=horizon, reindex=False)  # 预测在下面按递推自算（口径与 python 引擎一致）
            fit = {"omega": float(p[names[1]]) / 1e4 * 1.0, "alpha[1]": float(p[names[2]]), "beta[1]": float(p[names[3]]),
                   "mu": float(p[names[0]]) / 100.0, "persistence": float(p[names[2]] + p[names[3]]),
                   "loglik": float(res.loglikelihood), "aic": float(res.aic), "bic": float(res.bic),
                   "cond_var": np.asarray(cond) ** 2, "resid": np.asarray(res.resid) / 100.0, "engine": f"arch {dist}",
                   "nu": float(p["nu"]) if "nu" in names else None}
    if fit is None:
        if dist != "normal":
            raise LabError("学生 t 分布的 GARCH 需要 arch 包（engine=auto 且已安装）；python 引擎只做正态")
        fit = _garch_mle(r.to_numpy(dtype=float))
    om, pers = fit["omega"], fit["persistence"]
    uncond = om / (1 - pers) if pers < 1 else float("nan")
    last = float(fit["cond_var"][-1])
    fc = []
    v = last
    for _ in range(horizon):
        v = om + pers * v if pers < 1 else v
        fc.append(v)
    rec = {"engine": fit["engine"], "params": {k: float(fit[k]) for k in ("mu", "omega", "alpha[1]", "beta[1]", "persistence")},
           "unconditional_vol_annual": _ann(math.sqrt(uncond), ppy) if uncond == uncond and uncond > 0 else None,
           "last_vol_annual": _ann(math.sqrt(last), ppy),
           "half_life_periods": math.log(0.5) / math.log(pers) if 0 < pers < 1 else None,
           "forecasts": [{"h": h + 1, "var": float(x), "vol_annual": _ann(math.sqrt(x), ppy)} for h, x in enumerate(fc)],
           "loglik": float(fit["loglik"]), "aic": float(fit["aic"]), "bic": float(fit["bic"]), "n": int(len(r)),
           "returns_column": col,
           "unit": "参数按逐期收益的方差给（omega 是逐期方差单位）；vol_annual 为年化小数"}
    if fit.get("nu"):
        rec["nu"] = fit["nu"]
    z = fit["resid"] / np.sqrt(np.clip(fit["cond_var"], 1e-18, None))
    rec["std_resid"] = {"skew": float(pd.Series(z).skew()), "kurtosis": float(pd.Series(z).kurt())}
    ser = pd.DataFrame({"cond_vol_annual": np.sqrt(fit["cond_var"]) * math.sqrt(ppy)}, index=r.index[-len(fit["cond_var"]):])
    out_p = params.get("out")
    if out_p:
        dest = in_cwd(str(out_p), cwd)
        ser.to_csv(dest)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    else:
        rec["head"] = ser.tail(8).round(6).reset_index().astype(str).to_dict("records")
    return rec


# ------------------------------------------------------------------ 波动率目标
def target_vol(params: dict, cwd: Path) -> dict:
    from .portfolio import metrics

    r, ppy, col = _load_returns(params, cwd)
    target = float(params.get("target"))
    lam = float(params.get("lam") or 0.94)
    cap = float(params.get("cap") or 1.0)
    if not 0 < target < 5:
        raise LabError("target 是年化波动率目标（小数），如 0.10")
    var = ewma_forecast(r.dropna(), lam)
    rr = r.dropna()
    fc_vol = np.sqrt(var) * math.sqrt(ppy)
    exposure = (target / fc_vol).clip(upper=cap).shift(1)  # 第 t 期暴露用 t-1 收盘可知的预测
    strat = (exposure * rr).dropna()
    raw = rr.loc[strat.index]
    out = {"target": target, "lam": lam, "cap": cap, "returns_column": col,
           "forecast": "EWMA（RiskMetrics 递推），暴露按 t-1 预测定、不前视",
           "strategy": metrics(strat, ppy), "unmanaged": metrics(raw, ppy),
           "avg_exposure": float(exposure.dropna().mean()), "time_at_cap": float((exposure.dropna() >= cap - 1e-12).mean()),
           "realized_vol_strategy": float(strat.std() * math.sqrt(ppy)), "realized_vol_unmanaged": float(raw.std() * math.sqrt(ppy))}
    out_p = params.get("out")
    if out_p:
        dest = in_cwd(str(out_p), cwd)
        pd.DataFrame({"return": strat, "exposure": exposure.loc[strat.index], "nav": (1 + strat).cumprod(),
                      "nav_unmanaged": (1 + raw).cumprod()}).to_csv(dest)
        out["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    return out


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "realized":
        return realized(params, cwd)
    if action == "ewma":
        r, ppy, col = _load_returns(params, cwd)
        rr = r.dropna()
        var = ewma_forecast(rr, float(params.get("lam") or 0.94))
        nxt = rr ** 2
        rec = {"lam": float(params.get("lam") or 0.94), "returns_column": col,
               "last_vol_annual": _ann(math.sqrt(float(var.iloc[-1])), ppy),
               "persistence_benchmark": _loss_table(nxt.to_numpy(dtype=float)[1:], (rr ** 2).to_numpy(dtype=float)[:-1], ppy),
               "ewma_vs_next": _loss_table(nxt.to_numpy(dtype=float), var.to_numpy(dtype=float), ppy)}
        if params.get("out"):
            dest = in_cwd(str(params["out"]), cwd)
            pd.DataFrame({"vol_annual": np.sqrt(var) * math.sqrt(ppy)}, index=rr.index).to_csv(dest)
            rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
        return rec
    if action == "har":
        return har(params, cwd)
    if action == "garch":
        return garch(params, cwd)
    if action == "evaluate":
        return _evaluate(params, cwd)
    if action == "target_vol":
        return target_vol(params, cwd)
    raise LabError("action 须是 realized / ewma / har / garch / evaluate / target_vol")


# 每个 action 认的参数名（数值栈入口统一核对，见 quantman.lab.__main__）；新增参数时同步这里
KNOWN_PARAMS: dict[str, tuple[str, ...]] = {
    "realized": ("file", "panel", "window", "periods_per_year", "out"),
    "ewma": ("returns", "file", "panel", "column", "asset", "periods_per_year", "lam", "out"),
    "har": ("returns", "file", "panel", "column", "asset", "periods_per_year", "lags", "out"),
    "garch": ("returns", "file", "panel", "column", "asset", "periods_per_year", "horizon", "dist", "engine", "out"),
    "evaluate": ("file", "panel", "periods_per_year", "realized", "forecasts"),
    "target_vol": ("returns", "file", "panel", "column", "asset", "periods_per_year", "target", "lam", "cap", "out"),
}
