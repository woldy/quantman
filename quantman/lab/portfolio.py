"""组合构建与风险：均值方差 / 最小方差 / 最大夏普 /风险平价 / 最大分散 / HRP / Black-Litterman，绩效指标，
以及按调仓频率走样本外的组合回测（含换手成本）。

约定：收益是逐期简单收益的小数；年化用 ``periods_per_year``（日线 252、周线 52、月线 12）；无风险利率
``rf`` 是年化小数。优化问题都是「权重和为 1、可上下限」的约束问题——有 cvxpy 就用 cvxpy 精确求解
（凸问题），否则用 SLSQP（最大夏普与最大分散本来就不是凸问题，两边都用 SLSQP，从多个起点取最优）。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError
from .assetpricing import _read_table
from .paths import in_cwd


# ------------------------------------------------------------------ 指标
def infer_periods_per_year(index) -> int | None:
    """从时间索引推断年化因子（日 252 / 周 52 / 月 12 / 季 4 / 年 1）。

    为什么要推断：`metrics()` 缺省年化 252——月度收益按 252 年化会把年化收益放大二十多倍，
    而且**不会报错**，数字看着还挺像样。这里按相邻两期的中位间隔猜频率，猜不出（非时间索引 /
    点太少）返回 None，由调用方决定兜底值。
    """
    if not isinstance(index, pd.DatetimeIndex) or len(index) < 3:
        return None
    d = pd.Series(index).sort_values().diff().dropna()
    if d.empty:
        return None
    days = float(d.dt.days.median())
    if days <= 3:
        return 252
    if days <= 10:
        return 52
    if days <= 45:
        return 12
    if days <= 120:
        return 4
    return 1


def metrics(rets, periods_per_year: int | None = None, rf: float = 0.0) -> dict:
    """绩效指标。``periods_per_year`` 不给就按索引频率推断（推断不出回落 252）。"""
    r = pd.Series(rets, dtype=float).dropna()
    inferred = infer_periods_per_year(r.index)
    ppy = int(periods_per_year) if periods_per_year else (inferred or 252)
    n = int(len(r))
    if n < 2:
        raise LabError("收益序列太短（至少 2 期）")
    nav = (1 + r).cumprod()
    total = float(nav.iloc[-1] - 1.0)
    ann = float(nav.iloc[-1] ** (ppy / n) - 1.0) if nav.iloc[-1] > 0 else -1.0
    vol = float(r.std(ddof=1) * math.sqrt(ppy))
    ex = r - rf / ppy
    sharpe = float(ex.mean() / r.std(ddof=1) * math.sqrt(ppy)) if r.std(ddof=1) > 0 else None
    downside = r[ex < 0]
    sortino = float(ex.mean() * ppy / (downside.std(ddof=1) * math.sqrt(ppy))) \
        if len(downside) > 1 and downside.std(ddof=1) > 0 else None
    dd = nav / nav.cummax() - 1.0
    mdd = float(dd.min())
    var95 = float(-np.percentile(r, 5))
    # CVaR：95% 分位以外的平均损失。全为正收益时 5% 分位是正的、VaR 为负（= 该置信度下没有损失），
    # 此时不该再报一个负的 CVaR（那是「平均收益」的负数，读起来像亏损）——记 0 并注明。
    if var95 <= 0:
        cvar95 = 0.0
    else:
        tail = r[r <= -var95]
        cvar95 = float(-tail.mean()) if len(tail) else 0.0
    return {"total_return": total, "annual_return": ann, "annual_volatility": vol, "sharpe": sharpe, "sortino": sortino,
            "max_drawdown": mdd, "calmar": float(ann / abs(mdd)) if mdd < 0 else None,
            "max_dd_start": str(dd.idxmin().date()) if hasattr(dd.idxmin(), "date") else None,
            "var_95_per_period": var95, "cvar_95_per_period": cvar95,
            "cvar_95_note": "全为正收益：该置信度下无损失" if var95 <= 0 else "",
            "skew": float(r.skew()), "kurtosis": float(r.kurt()), "best_period": float(r.max()),
            "worst_period": float(r.min()), "pct_positive": float((r > 0).mean()), "n_periods": n,
            "periods_per_year": ppy, "rf": rf, "periods_per_year_inferred": inferred is not None}


# ------------------------------------------------------------------ 优化
def _solve_qp(cov: np.ndarray, mu: np.ndarray | None, lam: float, lb: float, ub: float) -> np.ndarray | None:
    """min ½λ w'Σw − μ'w s.t. Σw=1, lb≤w≤ub：有 cvxpy 就精确解；没有返回 None。"""
    try:
        import cvxpy as cp
    except ImportError:  # pragma: no cover
        return None
    n = len(cov)
    w = cp.Variable(n)
    obj = cp.Minimize(0.5 * lam * cp.quad_form(w, cp.psd_wrap(cov)) - (mu @ w if mu is not None else 0))
    prob = cp.Problem(obj, [cp.sum(w) == 1, w >= lb, w <= ub])
    try:
        prob.solve(solver=cp.CLARABEL)
    except cp.error.SolverError:
        prob.solve(solver=cp.SCS)
    if w.value is None:
        return None
    return np.clip(w.value, lb, ub)


def _slsqp(obj, n: int, lb: float, ub: float, sum_one: bool = True, starts: int = 4, seed: int = 0):
    from scipy.optimize import minimize

    bounds = [(lb, ub if np.isfinite(ub) else None)] * n
    cons = [{"type": "eq", "fun": lambda x: x.sum() - 1.0}] if sum_one else []
    best = None
    x0s = [np.full(n, 1.0 / n)]
    rng = np.random.default_rng(seed)
    for _ in range(starts - 1):
        x = rng.uniform(0.05, 1.0, n)
        x0s.append(x / x.sum())
    for k, x0 in enumerate(x0s):  # 未归一的问题（风险平价）从多个量级起步
        x0 = np.clip(x0, lb, ub)
        x0 = x0 / x0.sum() if sum_one else x0 * (10.0 ** (k - 1))
        res = minimize(obj, x0, bounds=bounds, constraints=cons, method="SLSQP", options={"maxiter": 1000, "ftol": 1e-14})
        if res.success and (best is None or res.fun < best.fun):
            best = res
    return best.x if best is not None else None


def optimize(cov: np.ndarray, mu: np.ndarray | None, method: str, *, lb: float = 0.0, ub: float = 1.0,
             risk_aversion: float = 5.0, rf: float = 0.0, periods_per_year: int = 252, hrp_corr=None,
             bl: dict | None = None) -> tuple[np.ndarray, str]:
    n = len(cov)
    cov = np.asarray(cov, dtype=float)
    if cov.shape != (n, n) or not np.all(np.isfinite(cov)):
        raise LabError("协方差矩阵形状或数值不对")
    if method == "equal":
        return np.full(n, 1.0 / n), "等权"
    if method == "hrp":
        return hrp_weights(hrp_corr if hrp_corr is not None else _corr(cov), np.sqrt(np.diag(cov))), "层次风险平价（Lopez de Prado）"
    if method == "risk_parity":
        # 等风险贡献：min ½ w'Σw − c Σ ln w（Spinu），解出后归一；它天然正权重，上下限只做事后裁剪
        c = max(float(np.mean(np.diag(cov))) * n, 1e-12)
        # 这里的 x 是未归一的风险预算解（量纲随协方差变），上界不能卡在 1：解出来再归一
        obj = lambda x: 0.5 * x @ cov @ x - c * np.sum(np.log(np.clip(x, 1e-12, None)))  # noqa: E731
        x = _slsqp(obj, n, 1e-12, 1e9, sum_one=False, starts=3)
        w = x / x.sum()
        note = "风险平价（等风险贡献，Spinu 2013 的凸形式）"
        if ub < 1.0 or lb > 0:
            w = np.clip(w, lb, ub)
            w = w / w.sum()
            note += "；按上下限裁剪后重新归一（不再是严格的等风险贡献）"
        return w, note
    if method in ("min_variance", "mean_variance"):
        lam, m = (risk_aversion, mu) if method == "mean_variance" else (1.0, None)
        if method == "mean_variance" and mu is None:
            raise LabError("mean_variance 需要期望收益 mu（或给 lookback 用历史均值估计）")
        w = _solve_qp(cov, m, lam, lb, ub)
        if w is not None:
            return w, (f"均值方差（风险厌恶系数 {lam:.2g}）" if method == "mean_variance" else "最小方差") + "，cvxpy 精确解"
        obj = lambda x: 0.5 * lam * x @ cov @ x - (m @ x if m is not None else 0.0)  # noqa: E731
        return _slsqp(obj, n, lb, ub)[0], "SLSQP 近似解（未装 cvxpy）"
    if method in ("max_sharpe", "max_diversification"):
        if method == "max_sharpe" and mu is None:
            raise LabError("max_sharpe 需要期望收益 mu（或给 lookback 用历史均值估计）")
        sig = np.sqrt(np.diag(cov))

        def neg(x):
            v = math.sqrt(max(float(x @ cov @ x), 1e-18))
            num = float((mu - rf / periods_per_year) @ x) if method == "max_sharpe" else float(sig @ x)
            return -num / v

        w = _slsqp(neg, n, lb, ub, starts=8)
        return w, "最大夏普" if method == "max_sharpe" else "最大分散化"
    if method == "black_litterman":
        if not bl:
            raise LabError("black_litterman 需要 bl: {P, Q, tau, omega, w_mkt, delta}")
        bl = dict(bl)
        if bl.pop("q_annual", False):  # 观点按年化小数给：换成逐期
            bl["Q"] = (np.asarray(bl["Q"], dtype=float) / periods_per_year).tolist()
        mu_post = black_litterman(cov, periods_per_year, **bl)
        w = _solve_qp(cov, mu_post, float(bl.get("delta", 2.5)), lb, ub)
        if w is None:
            obj = lambda x: 0.5 * float(bl.get("delta", 2.5)) * x @ cov @ x - mu_post @ x  # noqa: E731
            w = _slsqp(obj, n, lb, ub)[0]
        return w, "Black-Litterman 后验均值 + 均值方差"
    raise LabError("method 须是 equal / min_variance / mean_variance / max_sharpe / risk_parity / "
                   "max_diversification / hrp / black_litterman")


def _corr(cov: np.ndarray) -> np.ndarray:
    sig = np.sqrt(np.diag(cov))
    return cov / np.outer(sig, sig)


def hrp_weights(corr: np.ndarray, vol: np.ndarray) -> np.ndarray:
    """层次风险平价：相关距离 → 单连接聚类 → 准对角化 → 递归二分按逆方差分配。"""
    from scipy.cluster.hierarchy import leaves_list, linkage
    from scipy.spatial.distance import squareform

    n = len(vol)
    if n < 2:
        return np.ones(n)
    dist = np.sqrt(np.clip(0.5 * (1.0 - corr), 0.0, 1.0))
    link = linkage(squareform(dist, checks=False), method="single")
    order = list(leaves_list(link))

    def cluster_var(idx: list[int]) -> float:
        c = np.clip(corr[np.ix_(idx, idx)], -1, 1)
        ivp = 1.0 / np.clip(vol[idx], 1e-18, None)
        ivp = ivp / ivp.sum()
        return float(ivp @ c @ ivp)

    def bisect(items: list[int]) -> np.ndarray:
        if len(items) == 1:
            return np.array([1.0])
        split = len(items) // 2
        left, right = items[:split], items[split:]
        wl, wr = bisect(left), bisect(right)
        vl, vr = cluster_var(left), cluster_var(right)
        alpha = 1.0 - vl / (vl + vr)
        out = np.zeros(len(items))
        out[:split] = alpha * wl
        out[split:] = (1.0 - alpha) * wr
        return out

    res = np.zeros(n)
    for idx, val in zip(order, bisect(order), strict=True):
        res[idx] = val
    return res


def black_litterman(cov: np.ndarray, periods_per_year: int, *, P: list, Q: list, tau: float = 0.05,
                    omega: list | None = None, w_mkt: list | None = None, delta: float = 2.5) -> np.ndarray:
    """BL 后验期望收益（逐期）。先验：δΣw_mkt；观点：P μ = Q + ε，Ω 缺省取 diag(P τΣ P')。"""
    P_, Q_ = np.asarray(P, dtype=float), np.asarray(Q, dtype=float)
    if Q_.ndim == 1:
        Q_ = Q_[:, None]
    Q_ = Q_[:, 0]
    if w_mkt is None:
        w_mkt = np.full(len(cov), 1.0 / len(cov))
    w_ = np.asarray(w_mkt, dtype=float)
    prior = delta * cov @ w_
    tS = tau * cov
    om = np.diag(np.diag(P_ @ tS @ P_.T)) if omega is None else np.diag(np.asarray(omega, dtype=float))
    om_inv = np.linalg.inv(om)
    A = np.linalg.inv(np.linalg.inv(tS) + P_.T @ om_inv @ P_)
    B = np.linalg.inv(tS) @ prior + P_.T @ om_inv @ Q_
    return A @ B


# ------------------------------------------------------------------ 配方
def _returns_matrix(params: dict, cwd: Path) -> tuple[pd.DataFrame, int, float]:
    df = _read_table(params, cwd)
    if "code" in df.columns:
        w = df.pivot_table(index="date", columns="code", values="ret")
        w.index = pd.to_datetime(w.index)
    else:
        w = df
    ppy = int(params.get("periods_per_year") or 252)
    rf = float(params.get("rf") or 0.0)
    return w, ppy, rf


def optimize_action(params: dict, cwd: Path) -> dict:
    method = str(params.get("method") or "equal")
    if params.get("cov") is not None:  # 直接给协方差与均值（不读文件）
        cov = np.asarray(params["cov"], dtype=float)
        mu = np.asarray(params["mu"], dtype=float) if params.get("mu") is not None else None
        names = [str(x) for x in (params.get("names") or [f"x{i}" for i in range(len(cov))])]
        ppy, rf, hist = int(params.get("periods_per_year") or 252), float(params.get("rf") or 0.0), None
    else:
        w, ppy, rf = _returns_matrix(params, cwd)
        w = w.select_dtypes(include=[np.number]).dropna(axis=1, how="all").dropna()
        lb_win = int(params.get("lookback") or 0)
        if lb_win > 0:
            w = w.iloc[-lb_win:]
        if len(w) < 20:
            raise LabError(f"收益观测太少（{len(w)}）：至少 20 期")
        names = list(map(str, w.columns))
        hist = w
        cov = w.cov().to_numpy(dtype=float)
        mu = w.mean().to_numpy(dtype=float) if params.get("mu") is None else np.asarray(params["mu"], dtype=float)
    wts, note = optimize(cov, mu, method, lb=float(params.get("lb") or 0.0), ub=float(params.get("ub") or 1.0),
                         risk_aversion=float(params.get("risk_aversion") or 5.0), rf=rf, periods_per_year=ppy,
                         bl=params.get("bl"))
    out = {"method": method, "solver": note, "weights": {n: round(float(x), 6) for n, x in zip(names, wts, strict=True)},
           "sum": float(wts.sum()), "constraints": {"lb": params.get("lb") or 0.0, "ub": params.get("ub") or 1.0},
           "port_vol_annual": float(math.sqrt(max(wts @ cov @ wts, 0.0) * ppy)),
           "risk_contributions": {n: round(float(x), 4) for n, x in
                                  zip(names, wts * (cov @ wts) / max(wts @ cov @ wts, 1e-18), strict=True)},
           "diversification_ratio": float(np.sqrt(np.diag(cov)) @ wts / math.sqrt(max(wts @ cov @ wts, 1e-18)))}
    if mu is not None:
        out["expected_return_annual"] = float(mu @ wts * ppy)
        out["expected_sharpe"] = float((mu @ wts - rf / ppy) / math.sqrt(max(wts @ cov @ wts, 1e-18)) * math.sqrt(ppy))
    if hist is not None:
        out["in_sample"] = metrics(hist.to_numpy() @ wts, ppy, rf)
        out["note"] = "in_sample 是用同一段历史算出来的样本内绩效，不是预测；要看样本外用 action=backtest"
    return out


def backtest(params: dict, cwd: Path) -> dict:
    w, ppy, rf = _returns_matrix(params, cwd)
    w = w.select_dtypes(include=[np.number]).dropna(axis=1, how="all").fillna(0.0)
    if len(w) < 60:
        raise LabError(f"收益观测太少（{len(w)}）：走样本外至少 60 期")
    method = str(params.get("method") or "equal")
    lookback = int(params.get("lookback") or min(252, len(w) // 2))
    reb = str(params.get("rebalance") or "M")
    cost_bps = float(params.get("cost_bps") or 0.0)  # 每单位换手（单边）的成本，基点
    if reb in ("M", "Q", "Y"):
        per = w.index.to_period({"M": "M", "Q": "Q", "Y": "Y"}[reb])
        first_of = ~per.duplicated()
    else:
        step = max(int(reb), 1)
        first_of = np.zeros(len(w), dtype=bool)
        first_of[::step] = True
    kw = {k: params[k] for k in ("lb", "ub", "risk_aversion") if k in params}
    nav, turns = 1.0, []
    w_cur = None
    navs, dates = [], []
    port_ret = []
    for t in range(len(w)):
        date = w.index[t]
        if t >= lookback and (w_cur is None or first_of[t]):
            hist = w.iloc[t - lookback:t]
            cov = hist.cov().to_numpy(dtype=float)
            mu = hist.mean().to_numpy(dtype=float)
            w_new, _ = optimize(cov, mu, method, rf=rf, periods_per_year=ppy, bl=params.get("bl"), **kw)
            if w_cur is None:
                w_cur = w_new
                turn = 0.0
            else:
                turn = float(np.abs(w_new - w_cur).sum())
                w_cur = w_new
            turns.append({"date": date, "turnover": turn, "weights": dict(zip(map(str, w.columns), w_new.round(6), strict=True))})
        if w_cur is None:
            continue
        r_vec = w.iloc[t].to_numpy(dtype=float)
        r = float(np.nan_to_num(r_vec) @ w_cur)
        if turns and turns[-1]["date"] == date and turns[-1]["turnover"] > 0:
            r -= turns[-1]["turnover"] * cost_bps / 1e4
        nav *= 1.0 + r
        navs.append(nav)
        dates.append(date)
        port_ret.append(r)
        w_cur = w_cur * (1.0 + np.nan_to_num(r_vec))
        w_cur = w_cur / w_cur.sum() if w_cur.sum() > 0 else w_cur
    ser = pd.Series(port_ret, index=dates)
    eq = w.loc[ser.index].mean(axis=1)
    out = {"method": method, "lookback": lookback, "rebalance": reb, "cost_bps": cost_bps,
           "assets": list(map(str, w.columns)), "rebalances": len(turns),
           "avg_turnover": float(np.mean([x["turnover"] for x in turns])) if turns else 0.0,
           "strategy": metrics(ser, ppy, rf), "equal_weight": metrics(eq, ppy, rf),
           "range": [str(ser.index[0].date()), str(ser.index[-1].date())]}
    out["best_single_asset"] = max(
        ({**{"asset": c}, **{k: v for k, v in metrics(w.loc[ser.index, c], ppy, rf).items()
                             if k in ("annual_return", "annual_volatility", "sharpe", "max_drawdown")}}
         for c in w.columns), key=lambda d: d["sharpe"] if d["sharpe"] is not None else -9)
    navdf = pd.DataFrame({"nav": navs, "nav_equal_weight": (1 + eq).cumprod().to_numpy()}, index=dates)
    if params.get("out"):
        dest = in_cwd(str(params["out"]), cwd)
        navdf.to_csv(dest)
        out["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
        out["columns"] = ["nav", "nav_equal_weight"]
    else:
        out["head"] = navdf.head(8).astype(str).reset_index().astype(str).to_dict("records")
    if turns:
        out["last_weights"] = turns[-1]["weights"]
        if params.get("out_weights"):
            dest = in_cwd(str(params["out_weights"]), cwd)
            flat = pd.DataFrame([{**{"date": x["date"].date()}, **x["weights"], "turnover": x["turnover"]} for x in turns])
            flat.to_csv(dest, index=False)
            out["written_weights"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    return out


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "metrics":
        w, ppy, rf = _returns_matrix(params, cwd)
        cols = params.get("assets") or list(w.columns)
        return {"assets": {str(c): metrics(w[c], ppy, rf) for c in cols}, "periods_per_year": ppy, "rf": rf}
    if action == "optimize":
        return optimize_action(params, cwd)
    if action == "backtest":
        return backtest(params, cwd)
    raise LabError("action 须是 metrics / optimize / backtest")
