"""定价：纯 Python 引擎与 QuantLib 互验、隐含波动率、二项树、蒙特卡洛、债券、曲线、SABR、到期损益。"""
from __future__ import annotations

import calendar
import datetime as dt
import math
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

from quantman.lab import LabError  # noqa: E402
from quantman.lab import pricing as P  # noqa: E402

CWD = Path(".")


def _ql():
    pytest.importorskip("QuantLib")


def test_black_scholes_matches_textbook_value_and_put_call_parity():
    r = P.run({"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.05, "q": 0, "sigma": 0.2,
               "engine": "python"}, CWD)
    assert r["price"] == pytest.approx(10.450584, abs=1e-6)
    assert r["greeks"]["delta"] == pytest.approx(0.636831, abs=1e-6)
    assert r["greeks"]["gamma"] == pytest.approx(0.018762, abs=1e-6)
    assert r["greeks"]["vega_per_1pct"] == pytest.approx(0.375240, abs=1e-6)
    assert r["model"] == "black_scholes_merton" and r["engine"] == "python"
    put = P.run({"action": "price", "kind": "put", "S": 100, "K": 100, "T": 1, "r": 0.05, "q": 0, "sigma": 0.2,
                 "engine": "python"}, CWD)["price"]
    assert put - r["price"] == pytest.approx(100 * math.exp(-0.05) - 100, abs=1e-9)


def test_python_engine_agrees_with_quantlib():
    _ql()
    args = {"action": "price", "kind": "put", "S": 2.6, "K": 2.75, "T": 0.37, "r": 0.021, "q": 0.004, "sigma": 0.23}
    b = P.run({**args, "engine": "quantlib"}, CWD)
    assert b["engine"] == "quantlib" and b["model"] == "bs"
    a = P.run({**args, "T": b["T_used"], "engine": "python"}, CWD)  # QuantLib 按日历取整期限：同一期限下两引擎一致
    assert a["price"] == pytest.approx(b["price"], abs=1e-9)
    for g in ("delta", "gamma", "vega", "theta", "rho"):
        assert a["greeks"][g] == pytest.approx(b["greeks"][g], abs=1e-8), g


def test_binomial_converges_and_american_put_exceeds_european():
    eu = P.bs_price(100, 100, 1, 0.05, 0.0, 0.2, "put")
    assert P.binomial_crr(100, 100, 1, 0.05, 0.0, 0.2, "put", "european", 1000) == pytest.approx(eu, abs=5e-3)
    am = P.run({"action": "price", "kind": "put", "style": "american", "S": 100, "K": 100, "T": 1, "r": 0.05, "sigma": 0.2,
                "engine": "python", "steps": 800}, CWD)
    assert am["model"] == "binomial_crr" and 6.08 <= am["price"] <= 6.10 and am["price"] > eu + 0.04
    with pytest.raises(LabError, match="没有 BS 闭式解"):
        P.run({"action": "price", "kind": "call", "style": "american", "S": 100, "K": 100, "T": 1, "r": 0.05, "sigma": 0.2,
               "model": "bs", "engine": "python"}, CWD)


def test_quantlib_american_and_heston():
    _ql()
    am = P.run({"action": "price", "kind": "put", "style": "american", "S": 100, "K": 100, "T": 1, "r": 0.05, "sigma": 0.2,
                "engine": "quantlib", "model": "binomial", "steps": 600}, CWD)
    assert am["price"] == pytest.approx(6.09, abs=2e-3) and am["greeks"]["delta"] < 0
    baw = P.run({"action": "price", "kind": "put", "style": "american", "S": 100, "K": 100, "T": 1, "r": 0.05, "sigma": 0.2,
                 "engine": "quantlib"}, CWD)
    assert baw["model"] == "barone_adesi_whaley" and 6.05 < baw["price"] < 6.15
    h = P.run({"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.02, "q": 0, "model": "heston",
               "v0": 0.04, "kappa": 1.5, "theta": 0.04, "rho": -0.7, "nu": 0.3, "engine": "quantlib"}, CWD)
    assert 7.5 < h["price"] < 9.5 and h["model"] == "heston"
    with pytest.raises(LabError, match="需要 QuantLib"):
        P.run({"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.02, "q": 0, "model": "heston",
               "v0": 0.04, "kappa": 1.5, "theta": 0.04, "rho": -0.7, "nu": 0.3, "engine": "python"}, CWD)
    with pytest.raises(LabError, match="Feller"):
        P.run({"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.02, "q": 0, "model": "heston",
               "v0": 0.04, "kappa": 0.5, "theta": 0.04, "rho": -0.7, "nu": 0.5, "engine": "quantlib"}, CWD)


def test_monte_carlo_is_within_error_bars_and_seeded():
    a = P.run({"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.05, "q": 0, "sigma": 0.2,
               "model": "mc", "paths": 100000, "seed": 7}, CWD)
    assert abs(a["price"] - 10.450584) < 4 * a["std_error"] and a["std_error"] < 0.05
    b = P.run({"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.05, "q": 0, "sigma": 0.2,
               "model": "mc", "paths": 100000, "seed": 7}, CWD)
    assert a["price"] == b["price"]  # 固定种子可复现


def test_implied_vol_roundtrip_and_no_arbitrage_bounds():
    px = P.bs_price(50, 55, 0.5, 0.03, 0.01, 0.35, "put")
    r = P.run({"action": "implied_vol", "kind": "put", "S": 50, "K": 55, "T": 0.5, "r": 0.03, "q": 0.01, "price": px}, CWD)
    assert r["implied_vol"] == pytest.approx(0.35, abs=1e-8)
    assert r["solved"] is True
    r = P.run({"action": "implied_vol", "kind": "call", "S": 100, "K": 80, "T": 1, "r": 0.0, "price": 5.0}, CWD)
    assert math.isnan(r["implied_vol"]) and "下界" in r["note"] and r["solved"] is False
    r = P.run({"action": "implied_vol", "kind": "call", "S": 100, "K": 80, "T": 0, "r": 0.0, "price": 20.0}, CWD)
    assert math.isnan(r["implied_vol"]) and "到期" in r["note"]
    iv, st = P.iv_vector([10.450584, 5.0], [100, 100], [100, 80], [1, 1], 0.05, 0.0, [True, True])
    assert iv[0] == pytest.approx(0.2, abs=1e-6) and st[0] == 0 and st[1] == 1


def test_surface_from_chain_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import pandas as pd

    K = np.array([90, 100, 110] * 2)
    cp = ["C"] * 3 + ["P"] * 3
    t_true = (pd.Timestamp("2025-06-30") - pd.Timestamp("2025-01-02")).days / 365.0  # 与配方的 ACT/365 一致
    px = [P.bs_price(100, k, t_true, 0.02, 0.0, 0.25, "call") for k in (90, 100, 110)] + \
         [P.bs_price(100, k, t_true, 0.02, 0.0, 0.25, "put") for k in (90, 100, 110)]
    df = pd.DataFrame({"date": ["2025-01-02"] * 6, "expiry": ["2025-06-30"] * 6, "cp": cp, "strike": K,
                       "close": px, "underlying": 100.0})
    df.to_csv("chain.csv", index=False)
    r = P.run({"action": "surface", "file": "chain.csv", "r": 0.02, "out": "work/iv.csv"}, tmp_path)
    assert r["rows"] == 6 and r["solved"] == 6 and r["iv_summary"]["median"] == pytest.approx(0.25, abs=1e-6)
    assert r["by_expiry_median"] == {"2025-06-30": pytest.approx(0.25, abs=1e-6)} and "iv" in pd.read_csv(tmp_path / "work/iv.csv")
    with pytest.raises(LabError, match="没有列"):
        P.run({"action": "surface", "file": "chain.csv", "r": 0.02, "cp_col": "nope"}, tmp_path)


def test_bond_price_yield_duration_and_engines_agree():
    par = P.run({"action": "bond", "settlement": "2025-01-01", "maturity": "2030-01-01", "coupon": 0.05, "frequency": 1,
                 "ytm": 0.05}, CWD)
    assert par["clean_price"] == pytest.approx(100, abs=0.05) and 4.3 < par["modified_duration"] < 4.4 and par["convexity"] > 20
    inv = P.run({"action": "bond", "settlement": "2025-01-01", "maturity": "2030-01-01", "coupon": 0.05, "frequency": 2,
                 "price": 98.5}, CWD)
    assert inv["ytm"] == pytest.approx(0.0534, abs=2e-4) and inv["clean_price"] == pytest.approx(98.5, abs=1e-6)
    other = P.run({"action": "bond", "settlement": "2025-01-01", "maturity": "2030-01-01", "coupon": 0.05, "frequency": 2,
                   "price": 98.5, "engine": "quantlib" if _ql_ok() else "python"}, CWD)
    assert other["ytm"] == pytest.approx(0.0534, abs=2e-4)  # 两个引擎口径一致
    with pytest.raises(LabError, match="二选一"):
        P.run({"action": "bond", "settlement": "2025-01-01", "maturity": "2030-01-01", "coupon": 0.05}, CWD)
    with pytest.raises(LabError, match="缺参数"):
        P.run({"action": "bond", "settlement": "2025-01-01"}, CWD)


def _ql_ok() -> bool:
    try:
        import QuantLib  # noqa: F401
    except ImportError:
        return False
    return True


def test_curve_bootstrap_and_parametric_fits():
    pts = [[0.5, 0.02], [1, 0.022], [2, 0.025], [3, 0.028], [5, 0.032], [10, 0.035]]
    b = P.run({"action": "curve", "model": "bootstrap", "points": pts, "tenors": [1, 2, 5, 10], "compounding": "continuous"}, CWD)
    z = {x["years"]: x["zero"] for x in b["curve"]}
    assert z[1] == pytest.approx(math.log(1.022), abs=1e-9)  # 1 年内按单利：零息（连续）= ln(1 + 平价)
    assert math.exp(z[2]) - 1 > 0.025 and z[10] > z[5] > z[2]  # 上倾曲线：零息率高于同口径的平价
    ns = P.run({"action": "curve", "model": "nelson_siegel", "points": pts + [[30, 0.036]], "tenors": [2, 10]}, CWD)
    assert len(ns["params"]) == 4 and ns["rmse"] < 2e-3
    sv = P.run({"action": "curve", "model": "svensson", "points": pts + [[30, 0.036]], "tenors": [2]}, CWD)
    assert len(sv["params"]) == 5 and sv["rmse"] <= ns["rmse"] + 1e-9
    lin = P.run({"action": "curve", "model": "linear", "points": pts[:2], "tenors": [0.5]}, CWD)
    assert lin["curve"][0]["discount"] == pytest.approx(math.exp(-0.02 * 0.5), abs=1e-12)
    with pytest.raises(LabError, match="曲线点太少"):
        P.run({"action": "curve", "model": "nelson_siegel", "points": pts[:2]}, CWD)


def test_sabr_atm_formula_and_calibration_recovers_skew():
    assert P.sabr_iv(2.6, 2.6, 0.25, 0.2, 1.0, 0.0, 0.3) == pytest.approx(0.200375, abs=1e-9)
    K = [2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9]
    true = [P.sabr_iv(2.6, k, 0.25, 0.25, 1.0, -0.3, 0.6) for k in K]
    fit = P.run({"action": "sabr", "F": 2.6, "K": K, "T": 0.25, "iv": true, "beta": 1.0}, CWD)
    assert fit["rmse"] < 1e-4 and fit["rho"] == pytest.approx(-0.3, abs=0.02) and fit["nu"] == pytest.approx(0.6, abs=0.03)
    assert all(a > b for a, b in zip(true[:4], true[1:5], strict=True))  # 负偏斜：行权价越高 IV 越低
    with pytest.raises(LabError, match="太少"):
        P.run({"action": "sabr", "F": 2.6, "K": [2.5, 2.6], "T": 0.25, "iv": [0.2, 0.2], "beta": 1.0}, CWD)


def test_payoff_table_and_breakevens():
    r = P.run({"action": "payoff", "legs": [{"kind": "stock", "K": 0, "qty": 1, "premium": 2.6},
                                            {"kind": "call", "K": 2.8, "qty": -1, "premium": 0.03}],
               "spot_min": 2.3, "spot_max": 3.1, "points": 5}, CWD)
    assert r["breakevens"] == pytest.approx([2.57])
    assert r["payoff_at_expiry"] == {"min": pytest.approx(-0.27), "max": pytest.approx(0.23)}  # 2.3 时亏 0.27，≥2.8 时赚 0.23
    assert len(r["table"]) == 5 and r["net_premium"] == pytest.approx(2.57)  # 净付出：2.6 买标的 − 0.03 权利金
    with pytest.raises(LabError, match="不认识的腿"):
        P.run({"action": "payoff", "legs": [{"kind": "swaption", "K": 1}], "spot_min": 0, "spot_max": 2}, CWD)


def test_bad_inputs_are_rejected_with_reasons():
    with pytest.raises(LabError, match="kind 须是"):
        P.run({"action": "price", "kind": "straddle", "S": 1, "K": 1, "T": 1, "r": 0, "sigma": 0.2}, CWD)
    with pytest.raises(LabError, match="S 与 K 必须为正"):
        P.run({"action": "price", "kind": "call", "S": -1, "K": 1, "T": 1, "r": 0, "sigma": 0.2}, CWD)
    with pytest.raises(LabError, match="期限要给"):
        P.run({"action": "price", "kind": "call", "S": 1, "K": 1, "r": 0, "sigma": 0.2}, CWD)
    assert P._years({"valuation": "2025-01-01", "expiry": "2026-01-01"}) == pytest.approx(365 / 365)


# ------------------------------------------------------------------ 2026-12-22 净室复查修回的三处
def _bs_greeks_reference(S, K, T, r, q, sigma, kind):
    """独立实现：按 Hull 教材的希腊字母公式直接写（分布函数用 erfc、密度用 exp），不经过 quantman.lab.pricing 的任何函数。"""
    n = lambda x: 0.5 * math.erfc(-x / math.sqrt(2.0))  # noqa: E731
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma ** 2) * T) / sq
    d2 = d1 - sq
    eq, pdf = math.exp(-q * T), math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    return {"gamma": eq * pdf / (S * sq), "vega": S * eq * pdf * math.sqrt(T),
            "delta": eq * n(d1) if kind == "call" else -eq * n(-d1),
            "rho": K * T * math.exp(-r * T) * n(d2) if kind == "call" else -K * T * math.exp(-r * T) * n(-d2)}


EU = {"action": "price", "kind": "call", "S": 100.0, "K": 100.0, "T": 1.0, "r": 0.05, "q": 0.0, "sigma": 0.2,
      "model": "binomial", "engine": "python"}


@pytest.mark.parametrize("kind", ["call", "put"])
def test_binomial_european_greeks_are_the_closed_form(kind):
    """二项树 python 引擎的 gamma：此前是 S 方向的二阶差分——100 / 500 / 2000 步给 7.49 / 3.35 / 1.68，真值 0.0188，
    不随步数收敛（树价格对 S 分段线性，差分出来的是折点噪声）。欧式期权的希腊字母有闭式解，直接取。"""
    ref = _bs_greeks_reference(100.0, 100.0, 1.0, 0.05, 0.0, 0.2, kind)
    for steps in (100, 500, 2000):
        g = P.run({**EU, "kind": kind, "steps": steps}, CWD)["greeks"]
        for name in ("gamma", "rho", "vega", "delta"):
            # 闭式解对闭式解：只差浮点舍入（同一组参数、同样的 erfc / exp）
            assert g[name] == pytest.approx(ref[name], rel=1e-12), (steps, name)


def test_binomial_american_greeks_are_honest_and_the_difference_in_r_converges():
    """美式没有闭式解：rho 用对 r 的中心差分（此前是前向差分：恒偏 +0.66、约 1.2%，不随步数收敛）；gamma 写 null。"""
    ref = _bs_greeks_reference(100.0, 100.0, 1.0, 0.05, 0.0, 0.2, "call")
    rho_err = []
    for steps in (100, 500, 2000):
        g = P.run({**EU, "style": "american", "steps": steps}, CWD)["greeks"]
        # 无分红的美式 call 永不提前行权（Merton 1973）：它与欧式是同一个期权，rho 就是上面那份 BS 的 rho。
        # 树价格对 r 以 O(1/步数) 收敛：实测偏差 100 步 0.0119、500 步 0.0024、2000 步 0.0006。容差 0.02 兜住最粗的 100 步，
        # 另要求 2000 步的误差缩到 100 步的 1/4 以下——前向差分的 +0.66 两条都过不了
        assert abs(g["rho"] - ref["rho"]) < 0.02, (steps, g["rho"])
        rho_err.append(abs(g["rho"] - ref["rho"]))
        assert g["gamma"] is None and "gamma" in g["note"], "树价格对 S 分段线性，二阶差分算不出 gamma：如实写 null"
    assert rho_err[2] < rho_err[0] / 4, rho_err
    am = P.run({**EU, "style": "american", "steps": 500}, CWD)
    assert am["price"] == pytest.approx(P.run({**EU, "steps": 500}, CWD)["price"], abs=1e-9), "与欧式同价"
    put = P.run({**EU, "kind": "put", "style": "american", "steps": 500}, CWD)
    assert put["greeks"]["gamma"] is None and put["greeks"]["delta"] < 0 < put["greeks"]["vega"]
    assert -60 < put["greeks"]["rho"] < 0, "美式 put 的 rho 为负；提前行权的权利让它对利率不如欧式敏感（欧式 −41.9）"


def _add_months(d, months):
    y, m = d.year + (d.month - 1 + months) // 12, (d.month - 1 + months) % 12 + 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _following(cal, ql, d: dt.date) -> dt.date:
    """QuantLib 的 Following 规则，独立写法：顺延到日历上的下一个交易日（不走 Calendar.advance / Schedule）。"""
    while not cal.isBusinessDay(ql.DateParser.parseISO(str(d))):
        d += dt.timedelta(days=1)
    return d


@pytest.mark.parametrize("settlement, maturity", [
    ("2025-05-20", "2030-01-01"),   # 期中结算：净室复现的例子（此前 QuantLib 引擎 accrued=0、全价=净价）
    ("2025-08-15", "2030-08-15"),   # 付息日结算：应计息为 0
    ("2025-05-20", "2030-03-31"),   # 月末到期：付息日逐个从到期日倒推（31 日 → 30 日，此前漂成 28 日）
])
def test_bond_accrued_interest_follows_the_coupon_schedule_in_both_engines(settlement, maturity):
    """两个引擎各按自己的约定计应计息，参考值不取自它们的输出：python 是「每期固定票息 × 计息期内经过天数比例」，
    QuantLib 是 ACT/365「面值 × 票息 × 距计息期起点的天数 / 365」；付息日程由到期日独立倒推。"""
    _ql()
    args = {"action": "bond", "settlement": settlement, "maturity": maturity, "coupon": 0.05, "frequency": 2, "price": 98.5}
    py, ql_ = P.run(args, CWD), P.run({**args, "engine": "quantlib"}, CWD)
    settle, mat = dt.date.fromisoformat(settlement), dt.date.fromisoformat(maturity)
    # 独立日程（半年付）：第 k 个付息日 = 到期日 − k 个半年（月末对齐）；结算日落在第 k 个与第 k−1 个之间，之后还有 k 期
    k = 0
    while _add_months(mat, -6 * k) > settle:
        k += 1
    prev, nxt = _add_months(mat, -6 * k), _add_months(mat, -6 * (k - 1))
    assert py["accrued"] == pytest.approx(2.5 * (settle - prev).days / (nxt - prev).days, abs=1e-9)
    assert py["accrual_start"] == str(prev) and py["cashflows"] == k
    assert py["coupon_dates"] == [str(_add_months(mat, -6 * j)) for j in range(k - 1, -1, -1)]
    # QuantLib：同一套自然日遇休市顺延（中国银行间日历，含调休上班的周末）；应计只看距起点的天数，与这一期多长无关
    ql = P._ql()
    adj = [_following(ql.China(ql.China.IB), ql, _add_months(mat, -6 * j)) for j in range(k, -1, -1)]  # 起点、付息日…、到期日
    assert ql_["accrual_start"] == str(adj[0]) and ql_["coupon_dates"] == [str(d) for d in adj[1:]] and ql_["cashflows"] == k
    assert ql_["accrued"] == pytest.approx(100 * 0.05 * (settle - adj[0]).days / 365.0, abs=1e-9)
    for res in (py, ql_):
        assert res["dirty_price"] == pytest.approx(res["clean_price"] + res["accrued"], abs=1e-9), "全价 = 净价 + 应计息"
        assert res["clean_price"] == pytest.approx(98.5, abs=1e-9)
    # 两引擎对拍：差只来自付息日的日历与天数口径——本组三例实测应计息最大差 0.029、收益率 6e-5、修正久期 0.003；
    # 容差取实测的约 2 倍（付息日结算那一例应计息两边都是 0）
    assert abs(py["accrued"] - ql_["accrued"]) < 0.05 and abs(py["ytm"] - ql_["ytm"]) < 1e-4
    assert abs(py["modified_duration"] - ql_["modified_duration"]) < 0.01
    if settlement == "2025-08-15":
        assert py["accrued"] == ql_["accrued"] == 0 and py["accrual_start"] == ql_["accrual_start"] == settlement
    if maturity.endswith("03-31"):
        assert py["coupon_dates"][:2] == ["2025-09-30", "2026-03-31"], "3 月 31 日半年付：上一期是 9 月 30 日、上上期是 3 月 31 日"


def test_curve_param_names_line_up_with_params_and_sabr_reports_what_it_did():
    """净室 D2b-25 / D2b-24：Nelson–Siegel 的 param_names 少一个 decay；SABR 没给 beta 也按「固定」标定、还报 fixed_beta=true；
    NaN 的 iv 行被静默丢掉；Heston（D2b-10）不回显实际用到的参数。"""
    pts = [[0.5, 0.02], [1, 0.022], [2, 0.025], [3, 0.028], [5, 0.032], [10, 0.035], [30, 0.036]]
    for model, n in (("nelson_siegel", 4), ("svensson", 5)):
        rec = P.run({"action": "curve", "model": model, "points": pts}, CWD)
        assert len(rec["params"]) == n == len(rec["param_names"]), (model, rec["param_names"])
        assert rec["param_names"][-1] == "decay" and "decay" in rec["param_names"]
    K = [90, 95, 100, 105, 110]
    true = [P.sabr_iv(100.0, k, 1.0, 0.2, 0.5, -0.3, 0.3) for k in K]
    fixed = P.run({"action": "sabr", "F": 100, "K": K, "T": 1, "iv": true, "beta": 0.5}, CWD)
    assert fixed["fixed_beta"] is True and fixed["beta_given"] is True and fixed["beta"] == 0.5
    assert fixed["dropped_points"] == 0 and "note" not in fixed and "beta_note" not in fixed
    assert fixed["rmse"] < 1e-6 and fixed["alpha"] == pytest.approx(0.2, abs=1e-4)
    # 不给 beta：此前也被钉在 1 标定，但输出只写 fixed_beta=true、看不出 beta 是没给——现在写明是缺省固定的、怎么让它参与
    dflt = P.run({"action": "sabr", "F": 100, "K": K, "T": 1, "iv": true}, CWD)
    assert dflt["fixed_beta"] is True and dflt["beta_given"] is False and dflt["beta"] == 1.0
    assert "没给 beta" in dflt["note"] and "fix_beta=false" in dflt["note"]
    # fix_beta=false：beta 参与——单一期限的微笑对 beta 识别力很弱（β=0.5 的数据，固定 β=0 与 β=1 的 RMSE 都是 3.2e-5，
    # 真值 β=0.5 才 1e-7），这次从 β=1 起步落回边界：如实提示，不装作标出来了
    r0, r1 = (P.sabr_fit(100.0, K, 1.0, true, b, True)["rmse"] for b in (0.0, 1.0))
    assert abs(r0 - r1) < 1e-6 and min(r0, r1) > 100 * fixed["rmse"]
    free = P.run({"action": "sabr", "F": 100, "K": K, "T": 1, "iv": true, "fix_beta": False}, CWD)
    assert free["fixed_beta"] is False and free["beta_given"] is False and free["beta"] >= 1.0 - 1e-6
    assert "识别力很弱" in free["beta_note"] and "落到了边界" in free["beta_note"]
    given = P.run({"action": "sabr", "F": 100, "K": K, "T": 1, "iv": true, "beta": 0.5, "fix_beta": False}, CWD)
    assert given["fixed_beta"] is False and given["beta_given"] is True and "note" not in given and 0.8 < given["beta"] <= 1.0
    # iv 里一个 NaN：不参与标定，但要数出来、说出来（此前 points 从 5 变 4，没有提示）
    iv_nan = [float("nan"), *true[1:]]
    drop = P.run({"action": "sabr", "F": 100, "K": K, "T": 1, "iv": iv_nan, "beta": 0.5}, CWD)
    assert drop["dropped_points"] == 1 and drop["points"] == 4 and "1 个点" in drop["dropped_note"] and drop["rmse"] < 1e-6
    _ql()
    h = P.run({"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.02, "q": 0, "sigma": 0.2, "model": "heston",
               "kappa": 1.5, "theta": 0.04, "rho": -0.7, "nu": 0.3, "engine": "quantlib"}, CWD)
    assert h["heston"] == {"v0": 0.2 ** 2, "kappa": 1.5, "theta": 0.04, "nu": 0.3, "rho": -0.7, "defaults": ["v0"],
                           "note": h["heston"]["note"]} and "nu（波动率的波动率）" in h["heston"]["note"]


def test_surface_says_what_is_missing_instead_of_a_traceback(tmp_path):
    with pytest.raises(LabError, match="surface 需要 file"):
        P.run({"action": "surface", "r": 0.02}, tmp_path)  # 此前报「输入文件不存在：<工作目录>」
    with pytest.raises(LabError, match="surface 需要 r"):
        P.run({"action": "surface", "file": "chain.csv"}, tmp_path)  # 此前 float(None) 一段 traceback
