"""衍生品与固收定价：期权（BS / 二项树 / Heston / 蒙特卡洛）、隐含波动率与曲面、SABR、债券、收益率曲线。

两套引擎，口径一致、互相校验：

- ``engine=python``（缺省）：纯公式与数值解——Black-Scholes-Merton、CRR 二项树（欧式 / 美式）、几何布朗运动
  蒙特卡洛（对偶变量）、二分法隐含波动率、Hagan SABR、现金流贴现的债券定价与 ACT/365 应计息、
  Nelson-Siegel / Svensson / 逐段 bootstrap 曲线。不依赖 QuantLib，装了 numpy 就能算。
- ``engine=quantlib``：QuantLib 的解析 / 美式近似（Barone-Adesi-Whaley）/ CRR / Heston 解析引擎与
  日历日程债券。没装 QuantLib 就如实报不可用（``auto`` 会退回 python 并在结果里写明用了哪个引擎）。

约定：``T`` 是年化期限；给日期对（``valuation`` / ``expiry``）时按 ACT/365 折算。``r`` 无风险利率、``q``
分红率、``sigma`` 波动率都用小数（0.05 = 5%）。输出的希腊字母同时给原始导数与常用口径
（theta 按日、vega / rho 按 1%）。
"""
from __future__ import annotations

import datetime as dt
import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError
from .paths import in_cwd, read_input

SQRT2 = math.sqrt(2.0)


# ------------------------------------------------------------------ 基础分布
def _ncdf(x):
    return 0.5 * math.erfc(-x / SQRT2)


def _npdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _check(S, K, T, r, q, sigma) -> None:
    for name, v in (("S", S), ("K", K), ("T", T), ("sigma", sigma)):
        if v is None or not math.isfinite(float(v)):
            raise LabError(f"{name} 缺失或不是有限数：{v!r}")
    if S <= 0 or K <= 0:
        raise LabError(f"S 与 K 必须为正：S={S}, K={K}")
    if T < 0:
        raise LabError(f"T 不能为负：{T}")
    if sigma < 0:
        raise LabError(f"sigma 不能为负：{sigma}")
    for name, v in (("r", r), ("q", q)):
        if v is None or not math.isfinite(float(v)):
            raise LabError(f"{name} 缺失或不是有限数：{v!r}（无分红填 0，不要省略）")


def _years(params: dict) -> float:
    if params.get("T") is not None:
        return float(params["T"])
    v, e = params.get("valuation"), params.get("expiry")
    if not (v and e):
        raise LabError("期限要给 T（年化小数），或同时给 valuation 与 expiry 两个日期（按 ACT/365 折算）")
    d = (dt.date.fromisoformat(str(e)) - dt.date.fromisoformat(str(v))).days
    return d / 365.0


# ------------------------------------------------------------------ Black-Scholes-Merton
def _bs_price_raw(S, K, T, r, q, sigma, kind: str) -> float:
    """欧式期权（连续分红率 q）。T=0 或 sigma=0 时退化为按远期贴现的内在价值。"""
    call = kind == "call"
    if T <= 0 or sigma <= 0:
        fwd = S * math.exp((r - q) * T)
        df = math.exp(-r * T)
        return df * max(fwd - K, 0.0) if call else df * max(K - fwd, 0.0)
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    if call:
        return S * math.exp(-q * T) * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
    return K * math.exp(-r * T) * _ncdf(-d2) - S * math.exp(-q * T) * _ncdf(-d1)


def _finite(name: str, x) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError) as e:
        raise LabError(f"{name} 须是数（收到 {type(x).__name__}）") from e
    if not math.isfinite(v):
        raise LabError(f"{name} 须是有限数（收到 {v}）")
    return v


def bs_price(S, K, T, r, q, sigma, kind: str) -> float:
    """欧式期权（连续分红率 q）。T=0 或 sigma=0 时退化为按远期贴现的内在价值。

    参数不是数、非有限、标的 / 行权价非正、期限 / 波动率为负、或大到溢出——一律 LabError（说人话），
    不把 TypeError / OverflowError / nan 原样交给调用方（全面测试班 L8 / L11）。
    """
    S, K, T, r, q, sigma = (_finite(n, x) for n, x in zip(("S", "K", "T", "r", "q", "sigma"), (S, K, T, r, q, sigma), strict=True))
    if S <= 0:
        raise LabError(f"S（标的价）须为正（收到 {S}）")
    if K <= 0:
        raise LabError(f"K（行权价）须为正（收到 {K}）")
    if T < 0 or sigma < 0:
        raise LabError(f"T（期限）与 sigma（波动率）不能为负（收到 T={T}, sigma={sigma}）")
    try:
        return _bs_price_raw(S, K, T, r, q, sigma, kind)
    except (OverflowError, ValueError, ZeroDivisionError) as e:
        raise LabError(f"这组参数定价算不出来（{e}）") from e


def bs_greeks(S, K, T, r, q, sigma, kind: str) -> dict:
    call = kind == "call"
    eq, er = math.exp(-q * T), math.exp(-r * T)
    if T <= 0 or sigma <= 0:
        intrinsic = max(S - K, 0.0) if call else max(K - S, 0.0)
        return {"delta": (1.0 if call else -1.0) if intrinsic > 0 else 0.0, "gamma": 0.0, "vega": 0.0,
                "theta": 0.0, "rho": 0.0, "note": "T=0 或 sigma=0：希腊字母退化"}
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    pdf = _npdf(d1)
    gamma = eq * pdf / (S * sq)
    vega = S * eq * pdf * math.sqrt(T)
    if call:
        delta = eq * _ncdf(d1)
        theta = -S * eq * pdf * sigma / (2 * math.sqrt(T)) - r * K * er * _ncdf(d2) + q * S * eq * _ncdf(d1)
        rho = K * T * er * _ncdf(d2)
    else:
        delta = -eq * _ncdf(-d1)
        theta = -S * eq * pdf * sigma / (2 * math.sqrt(T)) + r * K * er * _ncdf(-d2) - q * S * eq * _ncdf(-d1)
        rho = -K * T * er * _ncdf(-d2)
    return {"delta": delta, "gamma": gamma, "vega": vega, "theta": theta, "rho": rho}


def binomial_crr(S, K, T, r, q, sigma, kind: str, style: str = "european", steps: int = 500) -> float:
    """CRR 二项树：欧式与美式（美式按每个节点提前行权的最大值）。"""
    steps = int(steps)
    if steps < 1 or steps > 10000:
        raise LabError(f"steps 须在 1–10000：{steps}")
    if T <= 0 or sigma <= 0:
        return bs_price(S, K, T, r, q, sigma, kind)
    dt_ = T / steps
    u = math.exp(sigma * math.sqrt(dt_))
    d = 1.0 / u
    df = math.exp(-r * dt_)
    p = (math.exp((r - q) * dt_) - d) / (u - d)
    if not 0.0 < p < 1.0:
        raise LabError("二项树概率越界（r、q、sigma 的组合在步长下不稳定）：增大 steps 或检查参数")
    # 用向前归纳的节点价格向量化：状态 j 上行次数，价格 S u^j d^(i-j)
    j = np.arange(steps + 1)
    st = S * u ** j * d ** (steps - j)
    opt = np.maximum(st - K, 0.0) if kind == "call" else np.maximum(K - st, 0.0)
    for i in range(steps, 0, -1):
        opt = df * (p * opt[1:i + 1] + (1 - p) * opt[0:i])
        if style == "american":
            st = st[0:i] * u  # 上一层：上行次数相同的节点少走一步下行，价格多乘一个 u
            intrinsic = np.maximum(st - K, 0.0) if kind == "call" else np.maximum(K - st, 0.0)
            opt = np.maximum(opt, intrinsic)
    return float(opt[0])


def mc_gbm(S, K, T, r, q, sigma, kind: str, paths: int = 200_000, steps: int = 100, seed: int = 42) -> dict:
    """几何布朗运动蒙特卡洛（欧式，对偶变量）：给价格与标准误。"""
    paths, steps = int(paths), int(steps)
    if paths < 1000 or paths > 5_000_000:
        raise LabError(f"paths 须在 1000–5000000：{paths}")
    rng = np.random.default_rng(seed)
    half = paths // 2
    dt_ = T / steps if T > 0 else 0.0
    drift = (r - q - 0.5 * sigma * sigma) * dt_
    vol = sigma * math.sqrt(dt_)
    z = rng.standard_normal((half, steps))
    z = np.concatenate([z, -z])
    logS = math.log(S) + np.cumsum(drift + vol * z, axis=1)
    ST = np.exp(logS[:, -1])
    payoff = np.maximum(ST - K, 0.0) if kind == "call" else np.maximum(K - ST, 0.0)
    disc_payoff = math.exp(-r * T) * payoff
    se = disc_payoff.std(ddof=1) / math.sqrt(len(disc_payoff))
    return {"price": float(disc_payoff.mean()), "std_error": float(se), "paths": int(len(disc_payoff)), "steps": steps}


def implied_vol(price, S, K, T, r, q, kind: str, *, lo: float = 1e-6, hi: float = 5.0,
                tol: float = 1e-10) -> tuple[float, str]:
    """单个期权的隐含波动率（二分法）。价格落在无套利区间之外返回 (nan, 原因)。"""
    if T <= 0:
        return float("nan"), "T≤0：已到期或过期，隐含波动率无定义"
    eq, er = math.exp(-q * T), math.exp(-r * T)
    fwd = S * eq
    lower = max(fwd - K * er, 0.0) if kind == "call" else max(K * er - fwd, 0.0)
    upper = fwd if kind == "call" else K * er
    tol_p = 1e-8 * max(S, K)
    if price < lower - tol_p:
        return float("nan"), f"价格 {price} 低于无套利下界 {lower:.6g}（买卖价差、流动性或停牌）"
    if price > upper + tol_p:
        return float("nan"), f"价格 {price} 高于无套利上界 {upper:.6g}（检查标的价格、合约单位与分红假设）"
    f = lambda s: bs_price(S, K, T, r, q, s, kind) - price  # noqa: E731
    if price <= lower + tol_p or price >= upper - tol_p:
        # 贴边的价格：只在端点有解，按数值稳定性给出区间端点并说明
        return (lo, "价格贴近无套利边界，隐含波动率取数值下限") if price <= lower + tol_p else (
            hi, "价格贴近无套利上界，隐含波动率取数值上限")
    a, b = lo, hi
    if f(a) > 0 or f(b) < 0:
        return float("nan"), f"波动率区间 [{lo}, {hi}] 内无解"
    for _ in range(200):
        m = 0.5 * (a + b)
        if f(m) > 0:
            b = m
        else:
            a = m
        if b - a < tol:
            break
    return 0.5 * (a + b), "ok"


_IV_STATUS = {0: "ok", 1: "低于无套利下界", 2: "高于无套利上界", 3: "已到期", 4: "无解", 5: "贴无套利边界（取端点值）"}


def IV_STATUS_SERIES(status: np.ndarray) -> pd.Series:
    return pd.Series(status).map(_IV_STATUS)


def _ndtr(x):
    """标准正态分布函数（向量化）：有 scipy 用 scipy，没有就用 erfc 逐元素算。"""
    try:
        from scipy.special import ndtr

        return ndtr(x)
    except ImportError:  # pragma: no cover — scipy 是 [lab] 的一部分
        return np.vectorize(_ncdf, otypes=[float])(x)


def iv_vector(price, S, K, T, r, q, is_call, *, lo: float = 1e-6, hi: float = 5.0, iters: int = 80):
    """按行二分（向量化）：返回 (iv, 状态码)——0 正常、1 低于下界、2 高于上界、3 已到期、4 无解、5 贴边界（取端点值）。"""
    price, S, K, T = (np.asarray(x, dtype=float) for x in (price, S, K, T))
    is_call = np.asarray(is_call, dtype=bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        eq = np.exp(-q * T)
        er = np.exp(-r * T)
        fwd = S * eq
        lower = np.where(is_call, np.maximum(fwd - K * er, 0.0), np.maximum(K * er - fwd, 0.0))
        upper = np.where(is_call, fwd, K * er)
        # 价格按最小变动价位报价（ETF 期权 0.0001）：容差取「一个期权价位 + 标的报价的舍入」，别把四舍五入当成套利
        tol_p = np.maximum(1e-8 * np.maximum(S, K), 1e-4 + 2e-5 * S)
        status = np.zeros(price.shape, dtype=int)
        status[T <= 0] = 3
        status[(status == 0) & (price < lower - tol_p)] = 1
        status[(status == 0) & (price > upper + tol_p)] = 2
        # 贴着无套利边界的（深度实值 / 虚值挂在对价上）：隐含波动率只在端点有解，记状态 5 并给端点值
        edge = (status == 0) & ((price <= lower + tol_p) | (price >= upper - tol_p))
        status[edge] = 5
        a = np.full(price.shape, lo)
        b = np.full(price.shape, hi)
        # 用平价：put = call - (S e^{-qT} - K e^{-rT})，故对两者都按 call 求解，再修正价格
        c_price = np.where(is_call, price, price + (fwd - K * er))

        def call_p(s):
            sq = s * np.sqrt(np.maximum(T, 1e-12))
            d1 = (np.log(S / K) + (r - q + 0.5 * s * s) * T) / sq
            d2 = d1 - sq
            return fwd * _ndtr(d1) - K * er * _ndtr(d2)

        ok = status == 0
        for _ in range(iters):
            m = 0.5 * (a + b)
            too_high = call_p(m) > c_price
            b = np.where(too_high, m, b)
            a = np.where(too_high, a, m)
        iv = 0.5 * (a + b)
        iv[status == 5] = np.where(price[status == 5] <= lower[status == 5] + tol_p[status == 5], lo, hi)
        # 无解判定：区间端点处的价格都没跨过目标价
        f_lo = call_p(lo) - c_price
        f_hi = call_p(hi) - c_price
        status[ok & ~((f_lo <= 0) & (f_hi >= 0))] = 4
        return iv, status


# ------------------------------------------------------------------ SABR（Hagan 2002）
def sabr_iv(F, K, T, alpha, beta, rho, nu) -> float:
    """Hagan 等人 (2002) 的 SABR 隐含波动率近似（无位移）。"""
    if F <= 0 or K <= 0 or T <= 0:
        raise LabError("SABR 要求 F、K、T 为正")
    if not (-1 < rho < 1) or nu <= 0 or alpha <= 0 or not (0 <= beta <= 1):
        raise LabError("SABR 参数非法：alpha>0、0≤beta≤1、-1<rho<1、nu>0")
    fk = F * K
    x = math.log(F / K)
    z = nu / alpha * (fk ** ((1 - beta) / 2)) * x
    zx = math.sqrt(1 - 2 * rho * z + z * z)
    chi = math.log((zx + z - rho) / (1 - rho))
    fk_b = fk ** ((1 - beta) / 2)
    second = 1 + T * ((1 - beta) ** 2 / 24 * alpha * alpha / fk_b
                      + 0.25 * rho * beta * nu * alpha / fk_b + (2 - 3 * rho * rho) / 24 * nu * nu)
    if abs(x) < 1e-9:  # 平值处 z/chi 是 0/0，取极限
        return alpha / (F ** (1 - beta)) * second
    denom = 1 + (1 - beta) ** 2 / 24 * x * x + (1 - beta) ** 4 / 1920 * x ** 4
    first = alpha / (fk_b * denom) * (z / chi)
    return first * second


def sabr_fit(F, K, T, iv, beta: float | None, fix_beta: bool) -> dict:
    """标定 SABR：最小二乘（纯 Nelder-Mead，不依赖 scipy）。``fix_beta=true`` 时 beta 固定不参与优化。"""
    K, iv = (np.asarray(x, dtype=float) for x in (K, iv))
    T = np.full(len(K), float(T)) if np.ndim(T) == 0 else np.asarray(T, dtype=float)
    if len(K) != len(iv) or len(K) != len(T):
        raise LabError("SABR 标定的 K、T、iv 长度不一致")
    m = np.isfinite(iv) & (iv > 0)
    if m.sum() < (3 if fix_beta else 4):
        raise LabError(f"有效的隐含波动率点太少（{int(m.sum())} 个）：SABR 至少需要 3–4 个")
    K, iv, T = K[m], iv[m], T[m]
    beta0 = 1.0 if beta is None else float(beta)

    def loss(p):
        a, rho, nu = p[:3]
        b = beta0 if fix_beta else min(max(p[3], 0.0), 1.0)
        if a <= 0 or nu <= 0 or not -0.999 < rho < 0.999:
            return 1e6
        s = 0.0
        for k, v, t in zip(K, iv, T, strict=True):
            s += (sabr_iv(F, k, t, a, b, rho, nu) - v) ** 2
        return float(s) / len(K)

    x0 = np.array([float(np.nanmean(iv)), 0.0, 0.5] + ([] if fix_beta else [beta0]))
    best = _nelder_mead(loss, x0)
    p = best[0]
    b = beta0 if fix_beta else float(min(max(p[3], 0.0), 1.0))
    fit = np.array([sabr_iv(F, k, t, p[0], b, p[1], p[2]) for k, t in zip(K, T, strict=True)])
    return {"alpha": float(p[0]), "beta": b, "rho": float(p[1]), "nu": float(p[2]), "rmse": float(np.sqrt(best[1])),
            "points": int(len(K)), "fixed_beta": bool(fix_beta), "model": "Hagan2002",
            "market_iv": iv.round(6).tolist()[:60], "fit_iv": fit.round(6).tolist()[:60]}


def _nelder_mead(f, x0, iters: int = 4000) -> tuple[np.ndarray, float]:
    """朴素 Nelder-Mead（够标定用； scipy 不在时也能跑）。"""
    n = len(x0)
    sim = [np.array(x0, dtype=float)]
    for i in range(n):
        x = np.array(x0, dtype=float)
        x[i] += 0.25 if x[i] == 0 else 0.25 * abs(x[i])
        sim.append(x)
    vals = [f(x) for x in sim]
    for _ in range(iters):
        order = sorted(range(n + 1), key=lambda i: vals[i])
        sim = [sim[i] for i in order]
        vals = [vals[i] for i in order]
        if abs(vals[-1] - vals[0]) < 1e-14:
            break
        c = np.mean(sim[:-1], axis=0)
        xr = c + (c - sim[-1])
        fr = f(xr)
        if fr < vals[0]:
            xe = c + 2 * (c - sim[-1])
            fe = f(xe)
            sim[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            sim[-1], vals[-1] = xr, fr
        else:
            xc = c + 0.5 * (sim[-1] - c)
            fc = f(xc)
            if fc < vals[-1]:
                sim[-1], vals[-1] = xc, fc
            else:
                for i in range(1, n + 1):
                    sim[i] = sim[0] + 0.5 * (sim[i] - sim[0])
                    vals[i] = f(sim[i])
    i = int(np.argmin(vals))
    return sim[i], float(vals[i])


# ------------------------------------------------------------------ 债券与曲线（python 引擎）
def bond_python(params: dict) -> dict:
    """固定利率附息债：给定到期收益率算价格 / 给定价格算到期收益率；久期与凸性（ACT/365 应计息）。"""
    settle = dt.date.fromisoformat(str(params.get("settlement")))
    maturity = dt.date.fromisoformat(str(params.get("maturity")))
    coupon = float(params.get("coupon"))
    freq = int(params.get("frequency") or 1)
    face = float(params.get("face") or 100.0)
    if freq not in (1, 2, 4, 12):
        raise LabError("frequency 须是 1 / 2 / 4 / 12")
    if maturity <= settle:
        raise LabError("maturity 必须晚于 settlement")
    # 从到期日倒推付息日
    dates = []
    d = maturity
    step = {1: 12, 2: 6, 4: 3, 12: 1}[freq]
    while d > settle:
        dates.append(d)
        d = _add_months(d, -step)
    dates = sorted(dates)
    prev = _add_months(dates[0], -step)
    accrued = face * coupon / freq * max((settle - prev).days, 0) / max((dates[0] - prev).days, 1)
    pay = [face * coupon / freq] * len(dates)
    pay[-1] += face

    def dirty(y):
        # 到期收益率按「每年 freq 次、到期日付息」的口径复利；贴现用 ACT/365 的年化期限
        return sum(cf * (1 + y / freq) ** (-freq * (d - settle).days / 365.0) for cf, d in zip(pay, dates, strict=True))

    ytm_in = params.get("ytm")
    price_in = params.get("price")
    if (ytm_in is None) == (price_in is None):
        raise LabError("ytm 与 price 二选一（一个给、一个不给）")
    if ytm_in is not None:
        y = float(ytm_in)
    else:
        target = float(price_in) + accrued
        lo, hi = -0.9, 5.0
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if dirty(mid) > target:
                lo = mid
            else:
                hi = mid
        y = 0.5 * (lo + hi)
    d_dirty = dirty(y)
    h = 1e-6
    d_mod = -(dirty(y + h) - dirty(y - h)) / (2 * h) / d_dirty
    conv = (dirty(y + h) - 2 * d_dirty + dirty(y - h)) / (h * h) / d_dirty
    dmac = d_mod * (1 + y / freq)
    return {"dirty_price": d_dirty, "clean_price": d_dirty - accrued, "accrued": accrued, "ytm": y,
            "compounding": f"{freq} 次/年", "day_count": "ACT/365", "macaulay_duration": dmac,
            "modified_duration": d_mod, "convexity": conv,
            "note": "修正久期与凸性对「到期收益率」求数值导数；麦考利久期 = 修正久期 × (1 + y/每年付息次数)", "coupon": coupon, "frequency": freq, "face": face,
            "settlement": str(settle), "maturity": str(maturity), "cashflows": len(dates),
            "engine": "python"}


def _add_months(d: dt.date, months: int) -> dt.date:
    y, m = d.year + (d.month - 1 + months) // 12, (d.month - 1 + months) % 12 + 1
    return dt.date(y, m, min(d.day, 28))


def curve_fit(points: list, model: str, tenors: list[float], compounding: str) -> dict:
    """收益率曲线：逐段线性 / bootstrap（输入 par 利率）/ Nelson-Siegel / Svensson（输入 zero 利率）。"""
    pts = sorted((float(a), float(b)) for a, b in points)
    if len(pts) < (2 if model in ("linear", "bootstrap") else 3):
        raise LabError(f"曲线点太少（{len(pts)}）：线性 / bootstrap 至少 2 个，参数模型至少 3 个")
    xs = np.array([p[0] for p in pts])
    ys = np.array([p[1] for p in pts])
    if np.any(xs <= 0):
        raise LabError("期限须为正（年）")
    if model == "bootstrap":
        ts: list[float] = []
        zs: list[float] = []

        def df_at(t: float) -> float:
            return math.exp(-float(np.interp(t, ts, zs)) * t)

        for t, par in zip(xs, ys, strict=True):
            if t <= 1.0:  # 短端：单利存款
                df = 1.0 / (1.0 + par * t)
            else:         # 长端：每年付息的平价工具，中间各期的贴现因子按已解出的零息率插值
                k = 1
                total = 0.0
                while t - k > 1e-9:
                    total += df_at(t - k)
                    k += 1
                df = (1.0 - par * total) / (1.0 + par)
            ts.append(float(t))
            zs.append(-math.log(df) / t)
        zs_arr = np.array(zs)
        zero_fn = lambda t: float(np.interp(t, xs, zs_arr))  # noqa: E731
        info = {"model": "bootstrap", "note": "短端（≤1 年）按单利存款、长端按年付息平价工具解出零息率，分段线性插值"}
    elif model == "linear":
        zero_fn = lambda t: float(np.interp(t, xs, ys))  # noqa: E731
        info = {"model": "linear", "note": "输入视为零息率，分段线性插值"}
    else:
        def ns(p, t):
            lvl, slp, curv, k = p
            if k * t < 1e-12:
                return lvl + slp + curv * 0.0
            e = math.exp(-k * t)
            return lvl + slp * (1 - e) / (k * t) + curv * ((1 - e) / (k * t) - e)

        def sv(p, t):
            lvl, slp, c1, c2, k = p
            e = math.exp(-k * t)
            return lvl + slp * (1 - e) / (k * t) + c1 * ((1 - e) / (k * t) - e) + c2 * ((1 - e) / (k * t) - e - e)

        f = ns if model == "nelson_siegel" else sv
        x0 = ([float(ys.mean()), float(ys[0] - ys[-1]), 0.0, 1.0] if model == "nelson_siegel"
              else [float(ys.mean()), float(ys[0] - ys[-1]), 0.0, 0.0, 1.0])

        def loss(p):
            k = p[-1]
            if not 0.01 < k < 20:
                return 1e6
            return float(np.mean([(f(p, t) - v) ** 2 for t, v in pts]))

        best = _nelder_mead(loss, np.array(x0))
        zero_fn = lambda t: f(best[0], t)  # noqa: E731
        info = {"model": model, "params": [float(x) for x in best[0]],
                "param_names": ["level", "slope", "curvature"] if model == "nelson_siegel"
                else ["level", "slope", "hump1", "hump2", "decay"],
                "rmse": float(math.sqrt(best[1]))}
    rows = []
    for t in tenors:
        z = zero_fn(t)
        df = math.exp(-z * t)
        fwd = (zero_fn(t + 0.5) - zero_fn(max(t - 0.5, 1e-6))) * 0.0  # 占位，下面用贴现因子精确算
        t2 = t / 2.0
        fwd = math.log(math.exp(-zero_fn(t2) * t2) / df) / (t - t2)
        rate = z if compounding == "continuous" else (math.exp(z) - 1 if compounding == "annual"
                                                        else 2 * (math.exp(z / 2) - 1))
        rows.append({"years": t, "zero": rate, "discount": df, "forward_6m": fwd})
    fit = [float(zero_fn(t) - v) for t, v in pts]
    info.update({"max_fit_error": float(np.max(np.abs(fit))), "compounding": compounding,
                 "forward": "后半段年化远期（连续复利）"})
    return {"curve": rows, **info}


# ------------------------------------------------------------------ QuantLib 引擎
def _ql():
    try:
        import QuantLib as ql
    except ImportError as e:  # pragma: no cover — 取决于环境
        raise LabError("本机未装 QuantLib：pip install QuantLib（[lab-quantlib]），或改用 engine=python") from e
    return ql


def ql_price(params: dict, kind: str, style: str, S, K, T, r, q, sigma) -> dict:
    ql = _ql()
    model = str(params.get("model") or "bs")
    today = ql.Date.todaysDate()
    ql.Settings.instance().evaluationDate = today
    maturity = today + ql.Period(int(round(T * 365)), ql.Days) if T > 0 else today
    t_used = ql.Actual365Fixed().yearFraction(today, maturity)  # QuantLib 按日历算期限：回写它，别让口径悄悄变
    exercise = (ql.AmericanExercise(today, maturity) if style == "american" else ql.EuropeanExercise(maturity))
    payoff = ql.PlainVanillaPayoff(ql.Option.Call if kind == "call" else ql.Option.Put, float(K))
    option = ql.VanillaOption(payoff, exercise)
    dc = ql.Actual365Fixed()
    rate_ts = ql.YieldTermStructureHandle(ql.FlatForward(today, float(r), dc))
    div_ts = ql.YieldTermStructureHandle(ql.FlatForward(today, float(q), dc))
    spot = ql.QuoteHandle(ql.SimpleQuote(float(S)))
    used = model
    if model == "heston":
        v0, kappa, theta, rho, nuv = (float(params.get(k, d)) for k, d in
                                      (("v0", sigma ** 2), ("kappa", 2.0), ("theta", sigma ** 2), ("rho", -0.5),
                                       ("nu", 0.3)))
        if not (v0 > 0 and theta > 0 and nuv > 0 and kappa > 0 and -1 < rho < 1):
            raise LabError("Heston 参数非法：v0、theta、nu、kappa 为正，-1<rho<1")
        if 2 * kappa * theta <= nuv ** 2:
            raise LabError("Heston 不满足 Feller 条件（2κθ ≤ ν²）：方差过程可能触零，请调整参数")
        # HestonProcess 的参数序：v0, kappa, theta, 波动率的波动率 nu, rho（rho 在最后）
        proc = ql.HestonProcess(rate_ts, div_ts, spot, v0, kappa, theta, nuv, rho)
        engine = ql.AnalyticHestonEngine(ql.HestonModel(proc))
    elif model in ("bs", "binomial"):
        proc = ql.BlackScholesMertonProcess(spot, div_ts, rate_ts,
                                            ql.BlackVolTermStructureHandle(
                                                ql.BlackConstantVol(today, ql.NullCalendar(), float(sigma), dc)))
        if model == "bs":
            if style == "american":
                engine = ql.BaroneAdesiWhaleyApproximationEngine(ql.GeneralizedBlackScholesProcess(
                    spot, div_ts, rate_ts, ql.BlackVolTermStructureHandle(
                        ql.BlackConstantVol(today, ql.NullCalendar(), float(sigma), dc))))
                used = "barone_adesi_whaley"
            else:
                engine = ql.AnalyticEuropeanEngine(proc)
        else:
            # 1.4x 起改名 BinomialCRRVanillaEngine；更老的版本叫 BinomialCRREngine
            crr = getattr(ql, "BinomialCRRVanillaEngine", None) or getattr(ql, "BinomialCRREngine", None)
            engine = crr(proc, int(params.get("steps") or 500))
            used = "crr"
    else:
        raise LabError(f"quantlib 引擎不认识模型 {model!r}：bs / binomial / heston")
    option.setPricingEngine(engine)
    greeks = {}
    for name, fn in (("delta", option.delta), ("gamma", option.gamma), ("vega", option.vega),
                     ("theta", option.thetaPerDay), ("rho", option.rho)):
        try:
            greeks[name] = fn() if name != "theta" else fn() * 365.0
        except RuntimeError as e:  # 近似引擎（如 Barone-Adesi-Whaley）不提供希腊字母
            greeks[name] = None
            greeks.setdefault("note", f"引擎未提供的希腊字母记为 null：{e}")
    out = {"price": option.NPV(), "engine": "quantlib", "model": used, "greeks": greeks, "T_used": t_used,
           "valuation_date": str(today.ISO())}
    return out


def ql_bond(params: dict, coupon: float, freq: int, face: float) -> dict:
    ql = _ql()
    settle = ql.DateParser.parseISO(str(params["settlement"]))
    maturity = ql.DateParser.parseISO(str(params["maturity"]))
    ql.Settings.instance().evaluationDate = settle
    cal, dc = ql.China(ql.China.IB), ql.Actual365Fixed()
    sch = ql.Schedule(settle, maturity, ql.Period(12 // freq, ql.Months), cal, ql.Following, ql.Following,
                      ql.DateGeneration.Backward, False)  # freq=2 是半年付息（6 个月），不是「2 年」
    bond = ql.FixedRateBond(0, face, sch, [coupon], dc)
    comp, freq_q = ql.Compounded, {1: ql.Annual, 2: ql.Semiannual, 4: ql.Quarterly, 12: ql.Monthly}[freq]
    ytm_in, price_in = params.get("ytm"), params.get("price")
    if (ytm_in is None) == (price_in is None):
        raise LabError("ytm 与 price 二选一（一个给、一个不给）")
    if ytm_in is not None:
        y = float(ytm_in)
    else:  # 这个 QuantLib-SWIG 版本的 bondYield 重载对不上参数——用净价反解（二分法），口径与正解一致
        target = float(price_in)
        lo, hi = -0.9, 5.0
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if bond.cleanPrice(mid, dc, comp, freq_q, settle) > target:
                lo = mid
            else:
                hi = mid
        y = 0.5 * (lo + hi)
    f = ql.BondFunctions
    return {"clean_price": bond.cleanPrice(y, dc, comp, freq_q, settle),
            "dirty_price": bond.dirtyPrice(y, dc, comp, freq_q, settle),
            "accrued": bond.accruedAmount(settle), "ytm": y,
            "compounding": f"{freq} 次/年", "day_count": "ACT/365（QuantLib 日程，中国日历，首个计息期从结算日起）",
            "macaulay_duration": f.duration(bond, ql.InterestRate(y, dc, comp, freq_q), ql.Duration.Macaulay, settle),
            "modified_duration": f.duration(bond, ql.InterestRate(y, dc, comp, freq_q), ql.Duration.Modified, settle),
            "convexity": f.convexity(bond, ql.InterestRate(y, dc, comp, freq_q), settle), "coupon": coupon,
            "frequency": freq, "face": face, "settlement": str(params["settlement"]),
            "maturity": str(params["maturity"]),
            "cashflows": len(sch) - 1, "engine": "quantlib"}


# ------------------------------------------------------------------ 配方
def _option_inputs(params: dict) -> tuple[str, str, float, float, float, float, float, float]:
    kind = str(params.get("kind") or params.get("cp") or "").lower()
    kind = {"c": "call", "call": "call", "p": "put", "put": "put"}.get(kind, kind)
    if kind not in ("call", "put"):
        raise LabError("kind 须是 call / put（或 c / p）")
    style = str(params.get("style") or "european").lower()
    if style not in ("european", "american"):
        raise LabError("style 须是 european / american")
    vals = []
    for k in ("S", "K"):
        v = params.get(k)
        if v is None:
            raise LabError(f"缺少 {k}")
        vals.append(float(v))
    T = _years(params)
    r, q, sigma = params.get("r"), params.get("q", 0.0), params.get("sigma")
    _check(vals[0], vals[1], T, r, q, sigma if sigma is not None else 0.2)
    return kind, style, vals[0], vals[1], T, float(r), float(q or 0.0), float(sigma if sigma is not None else 0.2)


def price(params: dict, _: Path) -> dict:
    kind, style, S, K, T, r, q, sigma = _option_inputs(params)
    model = str(params.get("model") or ("bs" if style == "european" else "binomial"))
    if params.get("sigma") is None and model in ("bs", "binomial"):
        raise LabError("缺少 sigma（波动率，小数）——bs / binomial 模型必须给")
    engine = str(params.get("engine") or "auto")
    if model == "mc":
        res = mc_gbm(S, K, T, r, q, sigma, kind, int(params.get("paths") or 200_000),
                     int(params.get("steps") or 100), int(params.get("seed") or 42))
        return {"model": "mc_gbm", "engine": "python", "style": style, **res,
                "inputs": {"kind": kind, "S": S, "K": K, "T": T, "r": r, "q": q, "sigma": sigma}}
    if engine == "auto":
        try:
            _ql()
            engine = "quantlib" if (model == "heston" or style == "american") else "python"
        except LabError:
            engine = "python"
    base = {"inputs": {"kind": kind, "style": style, "S": S, "K": K, "T": T, "r": r, "q": q, "sigma": sigma, "model": model},
            "conventions": {"theta": "每年的 theta；theta_per_day = theta/365", "vega": "对 sigma 的导数；vega_per_1pct = vega/100",
                            "rho": "对 r 的导数；rho_per_1pct = rho/100", "T": "ACT/365"}}
    if engine == "quantlib":
        res = ql_price(params, kind, style, S, K, T, r, q, sigma)
        g = res.pop("greeks")
        res["greeks"] = {**g,
                         "theta_per_day": g["theta"] / 365.0 if g.get("theta") is not None else None,
                         "vega_per_1pct": g["vega"] / 100.0 if g.get("vega") is not None else None,
                         "rho_per_1pct": g["rho"] / 100.0 if g.get("rho") is not None else None}
        return {**base, **res}
    if model == "heston":
        raise LabError("Heston 需要 QuantLib（engine=quantlib）——python 引擎不实现它，不做近似顶替")
    if model == "bs" and style == "american":
        raise LabError("美式期权没有 BS 闭式解：用 model=binomial（python）或 engine=quantlib（Barone-Adesi-Whaley）")
    if model == "binomial":
        p = binomial_crr(S, K, T, r, q, sigma, kind, style, int(params.get("steps") or 500))
        used = "binomial_crr"
    else:
        p = bs_price(S, K, T, r, q, sigma, kind)
        used = "black_scholes_merton"
    g = bs_greeks(S, K, T, r, q, sigma, kind)
    if used == "binomial_crr":  # 二项树的希腊字母用重算差分
        h = max(S * 1e-4, 1e-8)
        up = binomial_crr(S + h, K, T, r, q, sigma, kind, style, int(params.get("steps") or 500))
        dn = binomial_crr(S - h, K, T, r, q, sigma, kind, style, int(params.get("steps") or 500))
        g = {"delta": (up - dn) / (2 * h), "gamma": (up - 2 * p + dn) / (h * h),
             "vega": (binomial_crr(S, K, T, r, q, sigma + 0.01, kind, style, int(params.get("steps") or 500)) - p) / 0.01,
             "theta": (binomial_crr(S, K, max(T - 1 / 365, 1e-9), r, q, sigma, kind, style,
                                    int(params.get("steps") or 500)) - p) * 365.0,
             "rho": (binomial_crr(S, K, T, r + 0.01, q, sigma, kind, style, int(params.get("steps") or 500)) - p) / 0.01,
             "note": "二项树差分（步长：S 的 0.01%、sigma/r 0.01、T 一天）"}
    return {**base, "price": p, "model": used, "engine": "python",
            "greeks": {**g, "theta_per_day": g["theta"] / 365.0, "vega_per_1pct": g["vega"] / 100.0,
                       "rho_per_1pct": g["rho"] / 100.0}}


def iv(params: dict, _: Path) -> dict:
    kind, style, S, K, T, r, q, sigma = _option_inputs({**params, "sigma": params.get("sigma") or 0.2})
    if style != "european":
        raise LabError("隐含波动率按欧式公式反解；美式期权的「有效」隐含波动率要用美式定价器逐点试错")
    p = params.get("price")
    if p is None:
        raise LabError("缺少 price（期权市场价）")
    v, note = implied_vol(float(p), S, K, T, r, q, kind, lo=float(params.get("min_vol") or 1e-6),
                          hi=float(params.get("max_vol") or 5.0))
    return {"implied_vol": v, "note": note, "inputs": {"kind": kind, "S": S, "K": K, "T": T, "r": r, "q": q, "price": float(p)}}


def surface(params: dict, cwd: Path) -> dict:
    path = read_input(str(params.get("file") or ""), cwd)
    df = pd.read_parquet(path) if str(path).endswith(".parquet") else pd.read_csv(path)
    cp_col = str(params.get("cp_col") or "cp")
    k_col, p_col = str(params.get("strike_col") or "strike"), str(params.get("price_col") or "close")
    d_col, e_col = str(params.get("date_col") or "date"), str(params.get("expiry_col") or "expiry")
    r, q = float(params.get("r")), float(params.get("q") or 0.0)
    S = params.get("S")
    for c in (cp_col, k_col, p_col, d_col, e_col):
        if c not in df.columns:
            raise LabError(f"文件里没有列 {c!r}；现有列：{list(df.columns)[:20]}")
    if S is not None:
        S_arr = np.full(len(df), float(S))
    else:
        s_col = str(params.get("underlying_col") or ("underlying" if "underlying" in df.columns else "underlying_close"))
        if s_col not in df.columns:
            raise LabError("标的价格要给 S（单值）或文件里的 underlying_close 列")
        S_arr = df[s_col].to_numpy(dtype=float)
    cp_raw = df[cp_col].astype(str).str.lower()
    is_call = (cp_raw.str.startswith("c") | cp_raw.str.contains("call|认购")).to_numpy()
    is_put = (cp_raw.str.startswith("p") | cp_raw.str.contains("put|认沽")).to_numpy()
    if int((is_call & is_put).sum() + (~(is_call | is_put)).sum()):
        raise LabError(f"{cp_col} 列里有认不出的方向：{sorted(set(cp_raw[~(is_call ^ is_put)]))[:8]}"
                       "（认购 / C / call 为看涨，认沽 / P / put 为看跌）")
    expiry = pd.to_datetime(df[e_col]).dt.date
    dates = pd.to_datetime(df[d_col]).dt.date
    T = np.array([(e - d).days for e, d in zip(expiry, dates, strict=True)], dtype=float) / 365.0
    lo, hi = float(params.get("min_vol") or 1e-6), float(params.get("max_vol") or 5.0)
    iv_arr, status = iv_vector(df[p_col].to_numpy(dtype=float), S_arr, df[k_col].to_numpy(dtype=float), T, r, q,
                                  is_call, lo=lo, hi=hi)
    if params.get("clamp"):
        iv_arr = np.where(status == 1, lo * 10, np.where(status == 2, hi, iv_arr))
    df = df.copy()
    df["T"] = T
    df["iv"] = iv_arr
    df["iv_status"] = IV_STATUS_SERIES(status)
    ok = df[df["iv_status"] == "ok"]
    atm = (ok.assign(moneyness=lambda x: (x[k_col] / S_arr[ok.index] - 1.0).abs())
           .sort_values("moneyness").groupby([d_col, e_col]).first()[[k_col, "iv", "T"]].reset_index())
    rec: dict = {"rows": int(len(df)), "solved": int(len(ok)),
                 "unsolved": df["iv_status"].value_counts().to_dict(),
                 "inputs": {"r": r, "q": q, "T": "ACT/365 自然日", "price_col": p_col},
                 "atm_by_date_expiry": atm.head(int(params.get("preview") or 30)).astype(str).to_dict("records")}
    if len(ok):
        rec["iv_summary"] = {"min": float(ok["iv"].min()), "median": float(ok["iv"].median()), "max": float(ok["iv"].max())}
        rec["by_expiry_median"] = {str(k)[:10]: float(v) for k, v in ok.groupby(e_col)["iv"].median().round(4).items()}
    out = params.get("out")
    if out:
        dest = in_cwd(str(out), cwd)
        df.to_parquet(dest, index=False) if str(dest).endswith(".parquet") else df.to_csv(dest, index=False)
        rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
        rec["columns"] = list(map(str, df.columns))
    else:
        rec["head"] = json_records(df.head(int(params.get("preview") or 15)))
    return rec


def json_records(df) -> list[dict]:
    import json

    if df.empty:
        return []
    df = df.copy()
    for c in df.columns:
        if df[c].dtype == object:
            df[c] = df[c].astype(str)
    return json.loads(df.to_json(orient="records", date_format="iso", force_ascii=False))


def payoff(params: dict, _: Path) -> dict:
    legs = params.get("legs") or []
    if not legs:
        raise LabError("legs 不能为空：[{kind, K, qty, premium}]，qty 正=买入、负=卖出")
    lo, hi = float(params.get("spot_min") or 0.0), float(params.get("spot_max") or 0.0)
    if hi <= lo:
        raise LabError("spot_min / spot_max 要给一个区间")
    n = int(params.get("points") or 41)
    spot = np.linspace(lo, hi, n)
    total = np.zeros(n)
    detail = []
    for leg in legs:
        kind = str(leg.get("kind") or "").lower()
        k, qty, prem = float(leg["K"]), float(leg.get("qty", 1)), float(leg.get("premium", 0.0))
        if kind in ("call", "c"):
            intrinsic = np.maximum(spot - k, 0.0)
        elif kind in ("put", "p"):
            intrinsic = np.maximum(k - spot, 0.0)
        elif kind in ("stock", "underlying", "标的"):
            intrinsic = spot
        else:
            raise LabError(f"不认识的腿 {leg!r}：kind 须是 call / put / stock")
        pnl = qty * (intrinsic - prem)
        total += pnl
        detail.append({"leg": leg, "pnl_min": float(pnl.min()), "pnl_max": float(pnl.max())})
    prem = sum(float(lg.get("premium", 0.0)) * float(lg.get("qty", 1)) for lg in legs)
    sgn = np.sign(total)
    cross = np.where(sgn[:-1] * sgn[1:] < 0)[0]
    be = [float(spot[i] - total[i] * (spot[i + 1] - spot[i]) / (total[i + 1] - total[i])) for i in cross]
    return {"payoff_at_expiry": {"min": float(total.min()), "max": float(total.max())},
            "net_premium": prem, "breakevens": [round(x, 4) for x in be], "legs": detail,
            "table": [{"spot": float(s), "pnl": float(p)} for s, p in zip(spot, total, strict=True)]}


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "price":
        return price(params, cwd)
    if action == "implied_vol":
        return iv(params, cwd)
    if action == "surface":
        return surface(params, cwd)
    if action == "sabr":
        K, T, ivs = params.get("K"), params.get("T"), params.get("iv")
        if not (K and ivs):
            raise LabError("SABR 标定需要 F、K（列表）、iv（列表）、T（标量或列表）")
        Ts = T if isinstance(T, list) else [T] * len(K)
        beta = params.get("beta")
        return sabr_fit(float(params["F"]), K, Ts, ivs, None if beta is None else float(beta),
                        bool(params.get("fix_beta", True)))
    if action == "bond":
        missing = [k for k in ("settlement", "maturity", "coupon") if params.get(k) is None]
        if missing:
            raise LabError(f"债券定价缺参数 {missing}；另需 ytm 与 price 二选一")
        coupon, freq, face = float(params["coupon"]), int(params.get("frequency") or 1), float(params.get("face") or 100.0)
        if str(params.get("engine") or "python") == "quantlib":
            return ql_bond(params, coupon, freq, face)
        return bond_python(params)
    if action == "curve":
        pts = params.get("points") or []
        if pts and isinstance(pts[0], dict):  # 允许 [{"years": .., "rate": ..}]
            pts = [[p["years"], p["rate"]] for p in pts]
        model = str(params.get("model") or "nelson_siegel")
        if model not in ("linear", "bootstrap", "nelson_siegel", "svensson"):
            raise LabError("model 须是 linear / bootstrap / nelson_siegel / svensson")
        tenors = [float(x) for x in (params.get("tenors") or [0.25, 0.5, 1, 2, 3, 5, 7, 10, 20, 30])]
        return curve_fit(pts, model, tenors, str(params.get("compounding") or "continuous"))
    if action == "payoff":
        return payoff(params, cwd)
    raise LabError("action 须是 price / implied_vol / surface / sabr / bond / curve / payoff")
