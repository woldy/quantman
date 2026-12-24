"""组合构建与风险：均值方差 / 最小方差 / 最大夏普 / 风险平价 / 最大分散 / HRP / Black-Litterman，绩效指标，
以及按调仓频率走样本外的组合回测（含换手成本）。

尾部风险与约束（2026-12-15 起还有）：最小 CVaR / CDaR 组合、最大回撤启发式、均值不确定下的鲁棒均值方差、
持仓只数约束、嵌套走样本外验证（``action=nested_cv``）——见「情景类目标」一节。

约定：收益是逐期简单收益的小数；年化用 ``periods_per_year``（日线 252、周线 52、月线 12）；无风险利率
``rf`` 是年化小数。优化问题都是「权重和为 1、可上下限」的约束问题——有 cvxpy 就用 cvxpy 精确求解
（凸问题），否则用 SLSQP（最大夏普与最大分散本来就不是凸问题，两边都用 SLSQP，从多个起点取最优）。
CVaR / CDaR 是线性规划：有 cvxpy 走 CLARABEL，否则走 scipy 的 HiGHS——两边都是精确解。

独立裁判：skfolio（BSD-3，可选依赖 ``[lab-portfolio]``）对同一问题给出的 CVaR / CDaR / 最大回撤解在
tests/test_lab_portfolio_plus.py 里逐项对拍。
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


def _sd(x) -> float:
    """样本标准差，近零记 0。

    常数序列的样本标准差在浮点里不是严格的 0：pandas 装了 bottleneck 时给的是 1e-17 量级
    （2026-12-15 装 empyrical-reloaded 带进 bottleneck 后实测）——直接拿去做分母，一条不交易的净值能算出
    夏普 4e15。按序列量级的 1e-12 判零。
    """
    x = pd.Series(x, dtype=float).dropna()
    if len(x) < 2:
        return 0.0
    sd = float(x.std(ddof=1))
    scale = max(float(np.max(np.abs(x.to_numpy()))), 1e-300)
    return 0.0 if sd <= 1e-12 * scale else sd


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
    sd = _sd(r)
    vol = float(sd * math.sqrt(ppy))
    ex = r - rf / ppy
    sharpe = float(ex.mean() / sd * math.sqrt(ppy)) if sd > 0 else None
    downside = r[ex < 0]
    sd_down = _sd(downside)
    sortino = float(ex.mean() * ppy / (sd_down * math.sqrt(ppy))) if sd_down > 0 else None
    # 回撤的历史峰值含起点净值 1.0（empyrical / quantstats 同口径）：cummax 不含起点时，序列开头的亏损不算回撤——
    # 样本外首期 −30% 的回测此前报 −1%（2026-12-22 净室复查 D12-01；performance stats 先修了，这里下沉到 metrics，
    # backtest / nested_cv / optimize 的 in_sample 与卡玛一起跟着对）
    dd = nav / nav.cummax().clip(lower=1.0) - 1.0
    mdd = float(dd.min())
    # 回撤的起点（谷底之前净值最高的那一天；一开始就没回到 1 的记第一天）与谷底——此前 max_dd_start 写的是谷底日期
    trough = dd.idxmin()
    before = nav.loc[:trough]
    peak = before.idxmax() if float(before.max()) >= 1.0 else before.index[0]
    _date = lambda x: str(x.date()) if hasattr(x, "date") else None  # noqa: E731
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
            "max_dd_start": _date(peak), "max_dd_trough": _date(trough),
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
            raise LabError(
                "black_litterman 只给 method 不够：还要另给观点 bl: {P, Q}——P 是观点矩阵（k 行 n 列，每行一个观点对各资产的暴露；"
                "只有一个观点时可以直接写成 n 个数的一维），"
                "Q 是每个观点的预期收益（k 个数，逐期小数；按年化给就加 \"q_annual\": true）。tau / omega / w_mkt / delta 可省"
                "（缺省 0.05 / diag(P·τΣ·Pᵀ) / 等权 / 2.5）。"
                "例：\"bl\": {\"P\": [[1, -1]], \"Q\": [0.002], \"q_annual\": true}")
        bl = dict(bl)
        gone = [k for k in ("P", "Q") if bl.get(k) is None]
        if gone:
            raise LabError(f"black_litterman 的观点缺 {gone}：P 是 k×{n} 的观点矩阵（{n} 只资产），Q 是 k 个观点的预期收益")
        P_ = np.asarray(bl["P"], dtype=float)
        Q_ = np.asarray(bl["Q"], dtype=float).ravel()
        if P_.ndim == 1 and len(P_) == n and len(Q_) == 1:
            # 只有一个观点时 P 写成一维（n 个数）是顺手的写法：当成 1×n。长度不对或 Q 不止一个数仍按形状不对报错
            P_ = P_[None, :]
            bl["P"] = P_.tolist()
        if P_.ndim != 2 or P_.shape[1] != n or len(Q_) != P_.shape[0]:
            hint = "；P 写成一维时只当一个观点用（n 个数、Q 一个数）" if np.ndim(bl["P"]) == 1 else ""
            raise LabError(f"black_litterman 的观点形状不对：P 须是 k×{n}（k 个观点、{n} 只资产），Q 须是 k 个数；"
                           f"现有 P {list(P_.shape)}、Q {list(np.shape(bl['Q']))}{hint}")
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
    # Q 写成一个数、一行或一列都拉平成 k 个数（此前标量 Q 在这里 IndexError：`Q_[:, 0]` 对 0 维数组取不了）
    P_, Q_ = np.asarray(P, dtype=float), np.asarray(Q, dtype=float).ravel()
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


# ------------------------------------------------------------------ 情景类目标：CVaR / CDaR / 最大回撤
def _tail_lp(C: np.ndarray, beta: float, lb: float, ub: float) -> tuple[np.ndarray, str]:
    """min ζ + 1/((1−β)T) Σ_t max(0, L_t − ζ)，其中损失 L_t = −C_t·w（C 是逐期收益）。

    这是 Rockafellar–Uryasev 的 CVaR 线性规划。CDaR 不是「把 C 换成累计收益」——它的回撤要从历史峰值算，见 :func:`cdar_weights`。
    """
    T, n = C.shape
    try:
        import cvxpy as cp
    except ImportError:
        cp = None
    if cp is not None:
        w, zeta, u = cp.Variable(n), cp.Variable(), cp.Variable(T)
        prob = cp.Problem(cp.Minimize(zeta + cp.sum(u) / ((1.0 - beta) * T)),
                          [u >= -C @ w - zeta, u >= 0, cp.sum(w) == 1, w >= lb, w <= ub])
        try:
            prob.solve(solver=cp.CLARABEL)
        except cp.error.SolverError:
            prob.solve(solver=cp.SCS)
        if w.value is not None:
            return np.clip(w.value, lb, ub), "cvxpy 精确解"
    from scipy.optimize import linprog

    # 变量 x = [w(n), ζ, u(T)]；u_t ≥ −C_t·w − ζ ⇔ −C_t·w − ζ − u_t ≤ 0
    A_ub = np.hstack([-C, -np.ones((T, 1)), -np.eye(T)])
    A_eq = np.hstack([np.ones((1, n)), np.zeros((1, T + 1))])
    c = np.concatenate([np.zeros(n), [1.0], np.full(T, 1.0 / ((1.0 - beta) * T))])
    bounds = [(lb, ub)] * n + [(None, None)] + [(0, None)] * T
    res = linprog(c, A_ub=A_ub, b_ub=np.zeros(T), A_eq=A_eq, b_eq=[1.0], bounds=bounds, method="highs")
    if not res.success:
        raise LabError(f"尾部风险线性规划求解失败：{res.message}")
    return np.clip(res.x[:n], lb, ub), "HiGHS 精确解（未装 cvxpy）"


def _tail_mean(values: np.ndarray, beta: float) -> float:
    """最差 (1−β) 比例的平均（分位数处按权重拆分）——CVaR 与 CDaR 共用的读数。"""
    v = np.sort(np.asarray(values, dtype=float))[::-1]
    if len(v) == 0:
        return float("nan")
    k = (1.0 - beta) * len(v)
    full = int(math.floor(k))
    val = v[:full].sum() + (v[full] * (k - full) if full < len(v) and k > full else 0.0)
    return float(val / k) if k > 0 else float(v[0])


def _cvar_of(R: np.ndarray, w: np.ndarray, beta: float) -> float:
    """组合的 CVaR_β（损失口径，正数=亏损）：最差 (1−β) 比例期的平均损失。"""
    return _tail_mean(-(np.asarray(R, dtype=float) @ w), beta)


def _drawdowns_additive(R: np.ndarray, w: np.ndarray) -> np.ndarray:
    """加法口径的逐期回撤：累计收益（逐期相加）从历史峰值（含起点 0）回落了多少。

    CDaR 文献（Chekhlov–Uryasev–Zabarankin 2005）用的是这个口径——它对权重是凸的分段线性，才能进线性规划；
    复利净值的回撤不是凸的。两者在收益不大时接近，**不是同一个数**。
    """
    v = np.cumsum(np.asarray(R, dtype=float) @ w)
    peak = np.maximum.accumulate(np.maximum(v, 0.0))
    return peak - v


def _cdar_of(R: np.ndarray, w: np.ndarray, beta: float) -> float:
    """组合的 CDaR_β：最差 (1−β) 比例期的平均回撤（加法口径）。"""
    return _tail_mean(_drawdowns_additive(R, w), beta)


def _max_drawdown_of(R: np.ndarray, w: np.ndarray) -> float:
    """复利净值的最大回撤，历史峰值含起点净值 1.0（与 ``metrics`` 同口径）。"""
    nav = np.cumprod(1.0 + R @ w)
    return float((nav / np.maximum.accumulate(np.maximum(nav, 1.0)) - 1.0).min())


def cvar_weights(R: np.ndarray, lb: float = 0.0, ub: float = 1.0, beta: float = 0.95) -> tuple[np.ndarray, str]:
    """最小 CVaR 组合：最小化最差 (1−β) 比例期的平均损失。"""
    R = np.asarray(R, dtype=float)
    if not 0.0 < beta < 1.0:
        raise LabError("beta 须在 (0, 1) 之间")
    if (1.0 - beta) * len(R) < 1.0:
        raise LabError(f"观测太少：{len(R)} 期里最差 {1 - beta:.0%} 不足 1 期，CVaR 无从定义（放宽 beta 或加长样本）")
    w, how = _tail_lp(R, beta, lb, ub)
    return w, f"最小 CVaR（β={beta}，Rockafellar–Uryasev 线性规划），{how}"


def cdar_weights(R: np.ndarray, lb: float = 0.0, ub: float = 1.0, beta: float = 0.95) -> tuple[np.ndarray, str]:
    """最小 CDaR 组合：最差 (1−β) 比例期的平均回撤（加法口径，从历史峰值算）。

    线性规划（Chekhlov–Uryasev–Zabarankin 2005）：记累计损失 L_k = −Σ_{t≤k} r_t·w，谷值 m_k = min(0, min_{j≤k} L_j)
    （= −峰值），回撤 D_k = L_k − m_k；
    min ζ + 1/((1−β)T) Σ_k u_k，s.t. u_k ≥ L_k − m_k − ζ，u_k ≥ 0，m_k ≤ L_k，m_k ≤ 0，m_k ≤ m_{k−1}，
    Σw = 1，上下限。谷值用递推 m_k ≤ m_{k−1} 表达，约束只有 3T 条。

    实跑教训（两版都错在符号上）：先把 CDaR 写成「累计收益的 CVaR」——那是相对起点的损失，正漂移时是负数；
    改成「峰值的损失 − 当期损失」后又在上涨序列上给出正的「回撤」（把上涨当成了回撤）。
    回撤永远是「峰值收益 − 当前收益」≥ 0。两次都是手算的小样本与 skfolio 的对拍查出来的。
    """
    R = np.asarray(R, dtype=float)
    if not 0.0 < beta < 1.0:
        raise LabError("beta 须在 (0, 1) 之间")
    T = len(R)
    if (1.0 - beta) * T < 1.0:
        raise LabError(f"观测太少：{T} 期里最差 {1 - beta:.0%} 不足 1 期，CDaR 无从定义")
    C = np.cumsum(R, axis=0)
    n = R.shape[1]
    try:
        import cvxpy as cp
    except ImportError:
        cp = None
    if cp is not None:
        w, zeta, m, u = cp.Variable(n), cp.Variable(), cp.Variable(T), cp.Variable(T)
        loss = -C @ w
        prob = cp.Problem(cp.Minimize(zeta + cp.sum(u) / ((1.0 - beta) * T)),
                          [u >= loss - m - zeta, u >= 0, m <= loss, m <= 0, m[1:] <= m[:-1],
                           cp.sum(w) == 1, w >= lb, w <= ub])
        try:
            prob.solve(solver=cp.CLARABEL)
        except cp.error.SolverError:
            prob.solve(solver=cp.SCS)
        if w.value is not None:
            how = "cvxpy 精确解"
            return np.clip(w.value, lb, ub), f"最小 CDaR（β={beta}，Chekhlov–Uryasev–Zabarankin 线性规划，加法口径回撤），{how}"
    from scipy.optimize import linprog

    # 变量 x = [w(n), ζ, m(T), u(T)]：(a) −C_k·w − ζ − m_k − u_k ≤ 0（即 u_k ≥ L_k − m_k − ζ）；
    # (b) C_k·w + m_k ≤ 0（即 m_k ≤ L_k）；(c) m_k − m_{k−1} ≤ 0
    I_T = np.eye(T)
    a = np.hstack([-C, -np.ones((T, 1)), -I_T, -I_T])
    b = np.hstack([C, np.zeros((T, 1)), I_T, np.zeros((T, T))])
    prev, cur = np.zeros((T - 1, T)), np.zeros((T - 1, T))
    idx = np.arange(T - 1)
    prev[idx, idx] = 1.0
    cur[idx, idx + 1] = 1.0
    c_rows = np.hstack([np.zeros((T - 1, n + 1)), cur - prev, np.zeros((T - 1, T))])
    A_ub = np.vstack([a, b, c_rows])
    A_eq = np.concatenate([np.ones((1, n)), np.zeros((1, 1 + 2 * T))], axis=1)
    obj = np.concatenate([np.zeros(n), [1.0], np.zeros(T), np.full(T, 1.0 / ((1.0 - beta) * T))])
    bounds = [(lb, ub)] * n + [(None, None)] + [(None, 0.0)] * T + [(0, None)] * T
    res = linprog(obj, A_ub=A_ub, b_ub=np.zeros(len(A_ub)), A_eq=A_eq, b_eq=[1.0], bounds=bounds, method="highs")
    if not res.success:
        raise LabError(f"CDaR 线性规划求解失败：{res.message}")
    return np.clip(res.x[:n], lb, ub), f"最小 CDaR（β={beta}，Chekhlov–Uryasev–Zabarankin 线性规划，加法口径回撤），HiGHS 精确解（未装 cvxpy）"


def mdd_weights(R: np.ndarray, lb: float = 0.0, ub: float = 1.0) -> tuple[np.ndarray, dict]:
    """低最大回撤组合——**启发式**：对一组 β 的 CDaR 解与最小方差解，按复利净值的真实最大回撤择优。

    为什么不是「最优」：最大回撤目标是非凸的，精确解要混合整数规划；CDaR 在 β→1 时逼近最大回撤
    （Chekhlov–Uryasev–Zabarankin 2005），所以拿几个高 β 的 CDaR 解当候选。输出里写明这是候选里最好的，
    不是全局最优。
    """
    R = np.asarray(R, dtype=float)
    cands = []
    for b in (0.90, 0.95, 0.99, 0.999):
        if (1.0 - b) * len(R) >= 1.0:
            cands.append((f"cdar β={b}", cdar_weights(R, lb, ub, b)[0]))
    cands.append(("min_variance", optimize(np.cov(R.T), None, "min_variance", lb=lb, ub=ub)[0]))
    scored = [(name, w, _max_drawdown_of(R, w)) for name, w in cands]
    # 回撤是负数或 0：「回撤最小」= 取值最大。2026-12-15 真实实跑（portfolio-cvar-vs-variance）查出这里原来按有符号数
    # 取 min——选中的是回撤最深的那个候选（−3.72%），而候选表里明明有 −2.15% 的。
    name, w, mdd = max(scored, key=lambda x: x[2])
    return w, {"picked": name, "max_drawdown": mdd,
               "candidates": [{"method": n, "max_drawdown": round(m, 6)} for n, _, m in scored],
               "note": "启发式：候选（一组 β 的 CDaR 解与最小方差解）里真实最大回撤最小者，不是全局最优"}


def robust_weights(cov: np.ndarray, mu: np.ndarray, *, kappa: float = 1.0, risk_aversion: float = 5.0,
                   lb: float = 0.0, ub: float = 1.0, n_obs: int | None = None) -> tuple[np.ndarray, str]:
    """均值不确定下的鲁棒均值方差（Lobo & Boyd 2000 的椭球不确定性集）：

    max_w  μᵀw − κ·sqrt(wᵀ Σ_μ w) − (δ/2)·wᵀΣw，其中均值的估计误差协方差 Σ_μ 缺省取 Σ/T（样本均值的抽样误差）。
    κ 是「均值错到几个标准差」；κ=0 退化成均值方差。Σ_μ 可用 ``mu_cov`` 显式给。
    """
    cov = np.asarray(cov, dtype=float)
    mu = np.asarray(mu, dtype=float)
    n = len(mu)
    if n_obs is None or n_obs <= 0:
        raise LabError("robust 需要 n_obs（估计均值与协方差用的期数）：Σ_μ = Σ / n_obs")
    mu_cov = cov / float(n_obs)
    evals, evecs = np.linalg.eigh(mu_cov)
    root = evecs @ np.diag(np.sqrt(np.clip(evals, 0.0, None)))
    try:
        import cvxpy as cp
    except ImportError:
        cp = None
    if cp is not None:
        w = cp.Variable(n)
        obj = cp.Maximize(mu @ w - kappa * cp.norm(root @ w) - 0.5 * risk_aversion * cp.quad_form(w, cp.psd_wrap(cov)))
        prob = cp.Problem(obj, [cp.sum(w) == 1, w >= lb, w <= ub])
        try:
            prob.solve(solver=cp.CLARABEL)
        except cp.error.SolverError:
            prob.solve(solver=cp.SCS)
        if w.value is not None:
            return np.clip(w.value, lb, ub), "鲁棒均值方差（椭球不确定性集，Σ_μ = Σ/T），cvxpy 精确解"

    def neg(x):
        return -(float(mu @ x) - kappa * math.sqrt(max(float(x @ mu_cov @ x), 0.0))
                 - 0.5 * risk_aversion * float(x @ cov @ x))

    return _slsqp(neg, n, lb, ub, starts=6)[0], "鲁棒均值方差，SLSQP 近似解（未装 cvxpy）"


_CARD_METHODS = ("min_variance", "mean_variance", "max_sharpe", "max_diversification", "cvar")
SCENARIO_METHODS = ("cvar", "cdar", "mdd", "robust")


def weights(method: str, R: np.ndarray | None, cov: np.ndarray, mu: np.ndarray | None, *, lb: float = 0.0,
            ub: float = 1.0, rf: float = 0.0, ppy: int = 252, risk_aversion: float = 5.0, bl: dict | None = None,
            beta: float = 0.95, kappa: float = 1.0) -> tuple[np.ndarray, str, dict]:
    """统一入口：方差系走 :func:`optimize`，情景类（CVaR / CDaR / 最大回撤 / 鲁棒）走各自的求解器。

    返回 (权重, 求解说明, 附加信息)。情景类目标需要**每期收益历史** ``R``——只有协方差算不出来。
    """
    if method in ("cvar", "cdar", "mdd"):
        if R is None:
            raise LabError(f"{method} 需要每期收益历史（给 file）：只有协方差算不出尾部风险")
        if method == "cvar":
            w, note = cvar_weights(R, lb, ub, beta)
            return w, note, {}
        if method == "cdar":
            w, note = cdar_weights(R, lb, ub, beta)
            return w, note, {}
        w, info = mdd_weights(R, lb, ub)
        return w, "低最大回撤组合（启发式）", {"mdd": info}
    if method == "robust":
        if R is None or mu is None:
            raise LabError("robust 需要每期收益历史（估计均值用了多少期）与期望收益 mu")
        w, note = robust_weights(cov, mu, kappa=kappa, risk_aversion=risk_aversion, lb=lb, ub=ub, n_obs=len(R))
        return w, note, {"kappa": kappa}
    w, note = optimize(cov, mu, method, lb=lb, ub=ub, risk_aversion=risk_aversion, rf=rf, periods_per_year=ppy, bl=bl)
    return w, note, {}


def _objective(method: str, w: np.ndarray, cov: np.ndarray, mu: np.ndarray | None, R: np.ndarray | None,
               rf: float, ppy: int, risk_aversion: float, beta: float) -> float:
    """持仓只数约束下的子集排序目标（越小越好）。"""
    var = float(w @ cov @ w)
    if method == "min_variance":
        return var
    if method == "mean_variance":
        return 0.5 * risk_aversion * var - float(mu @ w)
    if method == "max_sharpe":
        return -float((mu - rf / ppy) @ w) / math.sqrt(max(var, 1e-18))
    if method == "max_diversification":
        return -float(np.sqrt(np.diag(cov)) @ w) / math.sqrt(max(var, 1e-18))
    return _cvar_of(R, w, beta)  # cvar


def cardinality_weights(k: int, method: str, *, cov: np.ndarray, mu: np.ndarray | None, R: np.ndarray | None = None,
                        rf: float = 0.0, ppy: int = 252, risk_aversion: float = 5.0, beta: float = 0.95,
                        lb: float = 0.0, ub: float = 1.0, max_subsets: int = 3000) -> tuple[np.ndarray, dict]:
    """最多持有 k 只（非零权重 ≤ k）：子集数 ≤ max_subsets 时**穷举**每个子集（子集内凸求解），否则按无约束解的权重裁剪后重解。

    没有混合整数求解器，所以不做分支定界：穷举得到的子集是最优的（在「子集内用同一个优化器」的意义上）；
    子集太多时是启发式，输出里 ``selection`` 写明是哪一种。
    """
    n = len(cov)
    if method not in _CARD_METHODS:
        raise LabError(f"持仓只数约束支持 {list(_CARD_METHODS)}，不支持 {method!r}")
    if k <= 0 or k >= n:
        raise LabError(f"max_assets 须在 1 与资产数−1 之间（现有 {n} 只）：k ≥ 资产数时约束不起作用")
    if method in ("mean_variance", "max_sharpe") and mu is None:
        raise LabError(f"{method} 需要期望收益 mu")
    if method == "cvar" and R is None:
        raise LabError("cvar 需要收益历史")
    base, _ = optimize(cov, mu, method if method != "cvar" else "min_variance", lb=lb, ub=ub, rf=rf,
                       periods_per_year=ppy, risk_aversion=risk_aversion)

    def solve(idx: list[int]) -> np.ndarray:
        sub_cov = cov[np.ix_(idx, idx)]
        sub_mu = None if mu is None else mu[idx]
        if method == "cvar":
            assert R is not None            # 上面已判过空；嵌套函数里 mypy 不继承 narrowing（没装数值栈的环境会多报一条）
            w, _ = cvar_weights(R[:, idx], lb, ub, beta)
        else:
            w, _ = optimize(sub_cov, sub_mu, method, lb=lb, ub=ub, rf=rf, periods_per_year=ppy,
                            risk_aversion=risk_aversion)
        full = np.zeros(n)
        full[idx] = w
        return full

    from itertools import combinations

    total = math.comb(n, k)
    if total <= max_subsets:
        order = list(combinations(range(n), k))
        how = f"穷举 {total} 个子集（每个子集内凸求解）——最优"
    else:
        top = np.argsort(-np.abs(base))[:k]
        order = [tuple(sorted(top))]
        how = f"子集太多（{total} > {max_subsets}）：按无约束解的权重取前 {k} 只重解——启发式"
    best = None
    for idx in order:
        w = solve(list(idx))
        val = _objective(method, w, cov, mu, R, rf, ppy, risk_aversion, beta)
        if best is None or val < best[1]:
            best = (w, val, list(idx))
    w, val, idx = best
    return w, {"max_assets": k, "selection": how, "subsets_evaluated": len(order), "picked": [str(i) for i in idx],
               "n_nonzero": int((w > 1e-9).sum()), "objective": val}


def nested_cv(wide: pd.DataFrame, method: str, grid: list[dict], *, train: int, test: int, inner: int,
              rf: float = 0.0, ppy: int = 252, lb: float = 0.0, ub: float = 1.0, beta: float = 0.95) -> dict:
    """嵌套走样本外：外层每折用「训练窗」选参数，参数怎么选由训练窗**内部**的走样本外决定，然后在外层测试窗上评估。

    为什么要嵌套：在同一份数据上挑参数再报同一份数据上的分数，分数必然偏高（赢家诅咒）。这里外层测试窗
    从头到尾不参与任何选择；``naive_in_sample_selection`` 是不嵌套的那种做法——在训练窗上按样本内分数直接挑参数，
    再放到同一折测试窗上，用来对照。各折持仓在测试窗内逐期再平衡到目标权重。
    """

    errors: dict[str, str] = {}

    def fit(block: pd.DataFrame, p: dict, where: str) -> np.ndarray | None:
        """在一个窗口上解权重；候选在这个窗口上算不出来（如 β=0.99 而训练期不足 100 期）返回 None 并记下原因。"""
        R = block.to_numpy(dtype=float)
        cov, mu = np.cov(R.T), R.mean(axis=0)
        try:
            wts, _, _ = weights(method, R, cov, mu, lb=lb, ub=ub, rf=rf, ppy=ppy,
                                risk_aversion=float(p.get("risk_aversion", 5.0)), beta=float(p.get("beta", beta)),
                                kappa=float(p.get("kappa", 1.0)))
        except LabError as e:
            errors.setdefault(json_key(p), f"{where}：{e}")
            return None
        return wts

    def score(block: pd.DataFrame, wts: np.ndarray) -> tuple[float, np.ndarray]:
        r = np.nan_to_num(block.to_numpy(dtype=float)) @ wts
        m = metrics(r, ppy, rf)
        return (m["sharpe"] if m["sharpe"] is not None else -9.0), r

    def json_key(p: dict) -> str:
        import json

        return json.dumps(p, sort_keys=True, ensure_ascii=False)

    if not grid:
        raise LabError("grid 不能为空：每个候选是一组参数，如 [{\"risk_aversion\": 1}, {\"risk_aversion\": 50}]")
    T = len(wide)
    if train + test > T:
        raise LabError(f"样本不够：{T} 期放不下 train={train} + test={test}")
    if inner <= 0 or train <= inner:
        raise LabError("inner（内层每折测试段长度）须 > 0 且小于 train")
    n_inner = max(int((train - 60) // inner), 1)  # 内层至少留 60 期做训练
    folds, oos, oos_eq, oos_naive, inner_scores_of_picked = [], [], [], [], []
    start = train
    while start + test <= T:
        tr = wide.iloc[start - train:start]
        te = wide.iloc[start:start + test]
        # —— 内层：只在训练窗里走样本外，给每个候选打分 ——
        inner_scores = []
        for p in grid:
            vals = []
            for j in range(n_inner):
                a = start - (n_inner - j) * inner  # 内层测试段 [a, a+inner)
                wts = fit(wide.iloc[a - (train - n_inner * inner):a], p, f"内层第 {j + 1} 折")
                if wts is None:
                    continue
                vals.append(score(wide.iloc[a:a + inner], wts)[0])
            inner_scores.append(float(np.mean(vals)) if vals else float("-inf"))  # 每一折都算不出来的候选不参与选择
        if all(v == float("-inf") for v in inner_scores):
            raise LabError("所有候选在内层都算不出来：" + "；".join(f"{k} → {v}" for k, v in errors.items()))
        picked = grid[int(np.argmax(inner_scores))]
        wts = fit(tr, picked, "外层训练窗")
        if wts is None:
            raise LabError(f"被选中的候选 {json_key(picked)} 在外层训练窗上算不出来：{errors.get(json_key(picked))}")
        s_te, r_te = score(te, wts)
        w_eq = np.full(wide.shape[1], 1.0 / wide.shape[1])
        r_eq = np.nan_to_num(te.to_numpy(dtype=float)) @ w_eq
        # —— 不嵌套的那种做法：在训练窗上按「样本内分数」直接挑参数（不走出样本外），同一折测试窗上评估 ——
        naive_scores = []
        naive_fits = []
        for p in grid:
            w_p = fit(tr, p, "外层训练窗")
            naive_fits.append(w_p)
            naive_scores.append(score(tr, w_p)[0] if w_p is not None else float("-inf"))
        naive_p = grid[int(np.argmax(naive_scores))]
        r_naive = np.nan_to_num(te.to_numpy(dtype=float)) @ naive_fits[int(np.argmax(naive_scores))]
        folds.append({"train": [str(tr.index[0].date()), str(tr.index[-1].date())],
                      "test": [str(te.index[0].date()), str(te.index[-1].date())], "picked": picked,
                      "naive_picked": naive_p, "inner_scores": inner_scores, "test_sharpe": s_te,
                      "weights": {str(c): round(float(x), 6) for c, x in zip(wide.columns, wts, strict=True)}})
        oos.append(r_te)
        oos_eq.append(r_eq)
        oos_naive.append(r_naive)
        inner_scores_of_picked.append(inner_scores[int(np.argmax(inner_scores))])
        start += test
    idx = wide.index[train:train + sum(len(x) for x in oos)]
    ser = pd.Series(np.concatenate(oos), index=idx)
    ser_eq = pd.Series(np.concatenate(oos_eq), index=idx)
    ser_naive = pd.Series(np.concatenate(oos_naive), index=idx)
    out = {"method": method, "grid": grid, "train": train, "test": test, "inner": inner, "n_inner_folds": n_inner,
           "folds": folds, "n_folds": len(folds),
           "nested_oos": metrics(ser, ppy, rf), "equal_weight": metrics(ser_eq, ppy, rf),
           "naive_in_sample_selection": metrics(ser_naive, ppy, rf),
           "inner_score_of_picked_mean": float(np.mean(inner_scores_of_picked)),
           "grid_errors": errors,
           "range": [str(ser.index[0].date()), str(ser.index[-1].date())]}
    out["optimism_gap"] = out["inner_score_of_picked_mean"] - (out["nested_oos"]["sharpe"] or 0.0)
    if errors:
        out["note_grid_errors"] = ("grid_errors：某个候选在某个窗口上算不出来的原因（如 β=0.99 而训练期不足 100 期）——"
                                   "该折不计入这个候选的内层分数；每一折都算不出来的候选不参与选择")
    out["note"] = ("nested_oos：外层测试窗从头到尾不参与选参数时得到的数；inner_score_of_picked_mean：被选中参数在"
                   "内层样本外的分数（偏高），optimism_gap = 两者之差；naive_in_sample_selection：不嵌套的那种做法——"
                   "在训练窗上按样本内分数直接挑参数，再放到同一折测试窗上。持仓在测试窗内逐期再平衡，不计成本。")
    return out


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


def _stats_of_weights(wts: np.ndarray, cov: np.ndarray, mu: np.ndarray | None, names: list[str], ppy: int, rf: float) -> dict:
    """按**给定的一组权重**算期望收益 / 夏普 / 波动 / 风险贡献 / 分散比。

    为什么单独拆出来：`optimize` 带 `max_assets` 时权重会在选完子集后重解，这组数必须跟着最终权重走——
    2026-12-22 按文档逐项验证时查出这里写的是无约束解的数（单资产组合的风险贡献却是两只资产分摊、分散比 1.27）。
    """
    var = wts @ cov @ wts
    out = {"port_vol_annual": float(math.sqrt(max(var, 0.0) * ppy)),
           "risk_contributions": {n: round(float(x), 4) for n, x in
                                  zip(names, wts * (cov @ wts) / max(var, 1e-18), strict=True)},
           "diversification_ratio": float(np.sqrt(np.diag(cov)) @ wts / math.sqrt(max(var, 1e-18)))}
    if mu is not None:
        out["expected_return_annual"] = float(mu @ wts * ppy)
        out["expected_sharpe"] = float((mu @ wts - rf / ppy) / math.sqrt(max(var, 1e-18)) * math.sqrt(ppy))
    return out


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
    wts, note, info = weights(method, hist.to_numpy(dtype=float) if hist is not None else None, cov, mu,
                             lb=float(params.get("lb") or 0.0), ub=float(params.get("ub") or 1.0), rf=rf, ppy=ppy,
                             risk_aversion=float(params.get("risk_aversion") or 5.0), bl=params.get("bl"),
                             beta=float(params.get("beta") or 0.95), kappa=float(params.get("kappa") or 1.0))
    if params.get("max_assets"):  # 先定最终权重，再按它算指标：两组数必须是同一个组合
        wts, card = cardinality_weights(int(params["max_assets"]), method, cov=cov, mu=mu,
                                        R=hist.to_numpy(dtype=float) if hist is not None else None, rf=rf, ppy=ppy,
                                        risk_aversion=float(params.get("risk_aversion") or 5.0),
                                        beta=float(params.get("beta") or 0.95),
                                        lb=float(params.get("lb") or 0.0), ub=float(params.get("ub") or 1.0))
        note += f"；持仓只数约束：{card['selection']}"
        info = {**info, "cardinality": {**card, "metrics_basis": "expected_* / port_vol_annual / risk_contributions / "
                                                                 "diversification_ratio 按约束后的最终权重计算"}}
    out = {"method": method, "solver": note, "weights": {n: round(float(x), 6) for n, x in zip(names, wts, strict=True)},
           "sum": float(wts.sum()), "constraints": {"lb": params.get("lb") or 0.0, "ub": params.get("ub") or 1.0},
           **_stats_of_weights(wts, cov, mu, names, ppy, rf)}
    out.update(info)
    if hist is not None:
        R = hist.to_numpy(dtype=float)
        beta = float(params.get("beta") or 0.95)
        out["tail_risk"] = {"beta": beta, "cvar": round(_cvar_of(R, wts, beta), 6),
                            "cdar": round(_cdar_of(R, wts, beta), 6),
                            "max_drawdown": round(_max_drawdown_of(R, wts), 6),
                            "note": "损失口径（正数 = 亏损）；CVaR 是最差 (1−β) 比例期的平均单期损失；CDaR 是最差 "
                                    "(1−β) 比例期的平均回撤（加法口径）；max_drawdown 是复利净值的最大回撤"}
        out["in_sample"] = metrics(R @ wts, ppy, rf)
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
            w_new, _, _ = weights(method, hist.to_numpy(dtype=float), cov, mu, rf=rf, ppy=ppy,
                                  lb=kw.get("lb", 0.0), ub=kw.get("ub", 1.0), risk_aversion=kw.get("risk_aversion", 5.0),
                                  bl=params.get("bl"), beta=float(params.get("beta") or 0.95),
                                  kappa=float(params.get("kappa") or 1.0))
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
    if action == "nested_cv":
        w, ppy, rf = _returns_matrix(params, cwd)
        w = w.select_dtypes(include=[np.number]).dropna(axis=1, how="all").fillna(0.0)
        grid = params.get("grid") or []
        if not isinstance(grid, list) or not all(isinstance(g, dict) for g in grid):
            raise LabError("grid 须是参数字典的列表，如 [{\"risk_aversion\": 1}, {\"risk_aversion\": 50}]")
        return nested_cv(w, str(params.get("method") or "mean_variance"), grid,
                         train=int(params.get("train") or 500), test=int(params.get("test") or 60),
                         inner=int(params.get("inner") or 60), rf=rf, ppy=ppy,
                         lb=float(params.get("lb") or 0.0), ub=float(params.get("ub") or 1.0),
                         beta=float(params.get("beta") or 0.95))
    raise LabError("action 须是 metrics / optimize / backtest / nested_cv")
