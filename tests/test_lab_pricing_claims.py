"""文档里两句定价声明的核对（2026-12-22 净室复查 D2b-08 / D2b-09）：二项树两套引擎差在哪个量上；隐波「贴边界」的容差是多少。

独立实现：CRR 二项树的期末价格服从二项分布，直接按概率加权求和（被测代码是逐层回推）；文档此前写「两套引擎的欧式结果
一致到 1e-9」「时间价值小于半个最小价位记为贴边界」，实测都只对一部分成立。
"""
from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.special import gammaln

pytest.importorskip("numpy")
pytest.importorskip("scipy")

from quantman.lab import pricing as P  # noqa: E402


def _crr_binomial_sum(S, K, T, r, q, sigma, kind, n) -> float:
    """独立实现：E[贴现的期末payoff]，权重 C(n,j)·p^j·(1−p)^(n−j) 在对数空间里算（n 大时 comb 会溢出）。"""
    dt = T / n
    u, d = math.exp(sigma * math.sqrt(dt)), 0.0
    d = 1.0 / u
    p = (math.exp((r - q) * dt) - d) / (u - d)
    j = np.arange(n + 1)
    st = S * u ** j * d ** (n - j)
    pay = np.maximum(st - K, 0.0) if kind == "call" else np.maximum(K - st, 0.0)
    logw = gammaln(n + 1) - gammaln(j + 1) - gammaln(n - j + 1) + j * math.log(p) + (n - j) * math.log(1 - p)
    return math.exp(-r * T) * float(np.exp(logw) @ pay)


@pytest.mark.parametrize("S,K,T,kind", [(100.0, 100.0, 1.0, "call"), (2.6, 2.65, 0.5, "put"), (3000.0, 2900.0, 0.5, "call")])
def test_binomial_tree_matches_an_independent_binomial_sum(S, K, T, kind):
    for n in (500, 2000):
        ours = P.binomial_crr(S, K, T, 0.02, 0.0, 0.2, kind, "european", n)
        assert ours == pytest.approx(_crr_binomial_sum(S, K, T, 0.02, 0.0, 0.2, kind, n), rel=1e-10, abs=1e-9)


def test_two_engines_differ_by_their_own_discretisation_and_by_whole_day_T():
    """两套树各带一份 O(1/步数) 的离散误差（不是 1e-9 的一致）；QuantLib 把期限取整到整天数，T 不是整天数时差的主要是期限。"""
    ql = pytest.importorskip("QuantLib")
    S, K, T, r, q, sig = 100.0, 100.0, 1.0, 0.02, 0.0, 0.2  # T 是整天数：两引擎期限相同
    closed = P.bs_price(S, K, T, r, q, sig, "call")
    gaps = {}
    for steps in (500, 2000):
        ours = P.binomial_crr(S, K, T, r, q, sig, "call", "european", steps)
        ref = P.ql_price({"model": "binomial", "steps": steps}, "call", "european", S, K, T, r, q, sig)
        assert ref["engine"] == "quantlib" and ref["T_used"] == pytest.approx(T, abs=1e-12)
        assert abs(ref["price"] - closed) < 5e-3 / (steps / 500) and abs(ours - closed) < 5e-3 / (steps / 500)
        gaps[steps] = abs(ref["price"] - ours)
    assert 1e-6 < gaps[500] < 1e-3 and gaps[2000] < gaps[500] / 2, gaps
    # T=0.08：QuantLib 按 29/365 算。拿 T_used 喂回去，两套树只差离散误差；照原样比，差的是期限
    S2, K2, T2 = 2.6, 2.65, 0.08
    ref = P.ql_price({"model": "binomial", "steps": 500}, "put", "european", S2, K2, T2, r, q, sig)
    assert ref["T_used"] == pytest.approx(29 / 365, abs=1e-12)
    same_T = abs(ref["price"] - P.binomial_crr(S2, K2, ref["T_used"], r, q, sig, "put", "european", 500))
    as_given = abs(ref["price"] - P.binomial_crr(S2, K2, T2, r, q, sig, "put", "european", 500))
    assert same_T < 5e-6 < as_given, (same_T, as_given)
    assert ql  # noqa: F841 — 没装 QuantLib 时整条跳过


def test_implied_vol_edge_tolerance_is_numeric_and_written_into_the_note():
    S = K = 100.0
    T, r = 1.0, 0.05
    lower = S - K * math.exp(-r * T)
    v, note = P.implied_vol(lower + 1e-7, S, K, T, r, 0.0, "call")
    assert v == pytest.approx(1e-6), "时间价值 1e-7（不到半个最小价位 5e-5 的 1/100）仍记取数值下限"
    assert "容差 1e-06" in note and "1e-8×max(S,K)" in note and "数值下限 1e-06" in note
    v, note = P.implied_vol(lower + 2e-6, S, K, T, r, 0.0, "call")
    assert note == "ok" and v == pytest.approx(0.0116, abs=1e-3)
    # surface / chain 的容差：一个期权价位（0.0001）+ 2e-5×标的价格——50ETF 约 1.6 个价位，不是「半个最小价位」
    S3, r3, T3 = 3.0, 0.02, 0.5
    low3 = S3 - S3 * math.exp(-r3 * T3)
    for ticks, status in ((1, 5), (2, 0)):
        iv, st = P.iv_vector(np.array([low3 + ticks * 1e-4]), np.array([S3]), np.array([S3]), np.array([T3]), r3, 0.0,
                             np.array([True]))
        assert int(st[0]) == status, (ticks, st, iv)
