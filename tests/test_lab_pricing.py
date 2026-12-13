"""定价：纯 Python 引擎与 QuantLib 互验、隐含波动率、二项树、蒙特卡洛、债券、曲线、SABR、到期损益。"""
from __future__ import annotations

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
    r = P.run({"action": "implied_vol", "kind": "call", "S": 100, "K": 80, "T": 1, "r": 0.0, "price": 5.0}, CWD)
    assert math.isnan(r["implied_vol"]) and "下界" in r["note"]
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
