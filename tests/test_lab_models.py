"""资产定价 / 组合 / 波动率三个数值模块：用已知真值的合成数据核对，不让「跑通」代替「算对」。"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
pytest.importorskip("pyarrow")

from quantman.lab import LabError  # noqa: E402
from quantman.lab import assetpricing as A  # noqa: E402
from quantman.lab import portfolio as P  # noqa: E402
from quantman.lab import volatility as V  # noqa: E402


@pytest.fixture(scope="module")
def wide() -> pd.DataFrame:
    """市场 + 规模两个因子与两个资产：A = 0.02%/天 + 1.2 市场 + 0.5 规模；B = −0.01%/天 + 0.8 市场 − 0.3 规模。"""
    rng = np.random.default_rng(7)
    n = 1500
    mkt = rng.normal(0.0004, 0.01, n)
    smb = rng.normal(0.0001, 0.008, n)
    df = pd.DataFrame({"MKT": mkt, "SMB": smb,
                       "A": 0.0002 + 1.2 * mkt + 0.5 * smb + rng.normal(0, 0.004, n),
                       "B": -0.0001 + 0.8 * mkt - 0.3 * smb + rng.normal(0, 0.006, n)},
                      index=pd.bdate_range("2020-01-01", periods=n))
    df.index.name = "date"
    return df


def _write(df: pd.DataFrame, tmp: Path, name: str = "rets.csv") -> str:
    df.to_csv(tmp / name)
    return name


# ------------------------------------------------------------------ 资产定价
def test_regress_recovers_true_betas_with_newey_west(wide, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    f = _write(wide, tmp_path)
    r = A.run({"action": "regress", "file": f, "factors": ["MKT", "SMB"], "lags": 5}, tmp_path)
    a, b = r["assets"]["A"], r["assets"]["B"]
    assert a["betas"]["MKT"]["beta"] == pytest.approx(1.2, abs=0.03) and a["betas"]["SMB"]["beta"] == pytest.approx(0.5, abs=0.03)
    assert b["betas"]["SMB"]["beta"] == pytest.approx(-0.3, abs=0.05)
    assert a["alpha"] == pytest.approx(0.0002, abs=3e-4) and a["alpha_annual"] == pytest.approx(a["alpha"] * 252)
    assert a["r2"] > 0.85 and a["n"] == 1500 and r["lags"] == 5
    with pytest.raises(LabError, match="没有列"):
        A.run({"action": "regress", "file": f, "factors": ["NOPE"]}, tmp_path)
    with pytest.raises(LabError, match="factors 不能为空"):
        A.run({"action": "regress", "file": f}, tmp_path)


def test_factors_build_two_by_three_sorts_on_long_table(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rng = np.random.default_rng(3)
    codes = [f"{i:06d}.SZ" for i in range(300)]
    dates = pd.bdate_range("2019-01-01", periods=760)
    mv0 = rng.lognormal(10, 1.0, 300)
    rows = []
    for d in dates:
        for j, c in enumerate(codes):
            rows.append((d, c, rng.normal(0.0005, 0.02), mv0[j] * math.exp(rng.normal(0, 0.005)), float(rng.lognormal(0, 0.5))))
    long = pd.DataFrame(rows, columns=["date", "code", "ret", "mv", "bm"])
    long.to_parquet("long.parquet", index=False)
    r = A.run({"action": "factors_build", "file": "long.parquet", "specs": ["SMB", "HML"], "rebalance": "M",
               "weight": "ew", "out": "work/factors.csv"}, tmp_path)
    assert r["columns"] == ["MKT", "SMB", "HML"] and r["periods"] >= 24 and r["rows"] == 760 - 23  # 首个月（23 个交易日）之后才开始持有
    # 面板开头没有动量的回看历史：MOM 记 NaN（不是 0），有历史之后才有值
    long["mom"] = np.nan
    has = long["date"] >= "2019-06-01"
    long.loc[has, "mom"] = rng.lognormal(0, 0.5, int(has.sum()))
    long.to_parquet("long_mom.parquet", index=False)
    rm = A.run({"action": "factors_build", "file": "long_mom.parquet", "specs": ["MOM"], "rebalance": "M", "out": "work/fm.csv"}, tmp_path)
    fm = pd.read_csv(tmp_path / "work/fm.csv")
    assert rm["non_null"]["MOM"] < rm["rows"] and fm.loc[fm["date"] < "2019-07-01", "MOM"].isna().all()
    assert fm.loc[fm["date"] >= "2019-08-01", "MOM"].notna().all() and rm["summary"]["MOM"]["mean_annual"] == rm["summary"]["MOM"]["mean_annual"]
    assert r["avg_stocks_per_formation"] == pytest.approx(300) and "HML" in r["summary"]
    df = pd.read_csv(tmp_path / "work/factors.csv")
    assert len(df) == r["rows"] and df["date"].is_monotonic_increasing
    with pytest.raises(LabError, match="需要列 op"):
        A.run({"action": "factors_build", "file": "long.parquet", "specs": ["RMW"]}, tmp_path)
    with pytest.raises(LabError, match="不认识的因子"):
        A.run({"action": "factors_build", "file": "long.parquet", "specs": ["MAGIC"]}, tmp_path)


def test_panel_source_derives_mv_bm_and_momentum_with_adjusted_returns(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import sqlite3

    import pyarrow as pa
    import pyarrow.parquet as pq

    dates = pd.bdate_range("2021-01-01", periods=1000)  # 动量要回看 12 个月，数据得早于 start 一年以上
    split = 700  # 000001.SZ 在这一天 10 送 10：面板里的 close 是未复权价，会直接腰斩
    rows = []
    for i, d in enumerate(dates):
        for c in ("000001.SZ", "000002.SZ"):
            close = 10 * 1.001 ** i
            if c == "000001.SZ" and i >= split:
                close /= 2
            rows.append({"time": d, "code": c, "close": close, "totalMv_0": 1e6 + i, "pb_0": 1.5})
    pq.write_table(pa.Table.from_pylist(rows), "panel.parquet")
    db = tmp_path / "tushare.sqlite"
    con = sqlite3.connect(db)
    con.execute("create table astock_price_adj_factor (ts_code text, trade_date text, adj_factor real)")
    con.executemany("insert into astock_price_adj_factor values (?,?,?)",
                    [("000001.SZ", d.strftime("%Y%m%d"), 1.0 if i < split else 2.0) for i, d in enumerate(dates)]
                    + [("000002.SZ", d.strftime("%Y%m%d"), 1.0) for d in dates])
    con.commit()
    con.close()
    monkeypatch.setenv("QUANTMAN_PANEL", str(tmp_path / "panel.parquet"))
    monkeypatch.setenv("QUANTMAN_DB", str(db))
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path / "home"))  # 因子缓存落在测试自己的数据根
    monkeypatch.setenv("QUANTMAN_MARKET", str(tmp_path / "no_market"))  # 不许回落到本机真实的数据中枢
    df = A._read_table({"panel": {"start": "2023-06-01", "end": "2023-12-31"}}, tmp_path)
    assert set(df.columns) == {"date", "code", "ret", "mv", "bm", "mom"} and df["date"].min() == "2023-06-01"
    assert df["bm"].round(6).eq(round(1 / 1.5, 6)).all() and df["mom"].notna().mean() > 0.99
    assert df.attrs["adjusted"] is True and df["ret"].abs().max() < 0.01, "复权后 10 送 10 那天的收益不是 −50%"
    raw = A._read_table({"panel": {"start": "2023-06-01", "end": "2023-12-31", "adjusted": False}}, tmp_path)
    assert raw.attrs["adjusted"] is False
    with pytest.raises(LabError, match="至少 30"):  # 只有两只股票：分位数分组没有意义，如实拒绝
        A.run({"action": "factors_build", "panel": {"start": "2023-06-01", "end": "2023-12-31"}, "specs": ["SMB"],
               "rebalance": "M"}, tmp_path)
    monkeypatch.delenv("QUANTMAN_DB")  # 没有因子表：退回未复权，并在结果里写明
    df = A._read_table({"panel": {"start": "2023-06-01", "end": "2023-12-31"}}, tmp_path)
    assert df.attrs["adjusted"] is False and df["ret"].min() < -0.4


def test_rolling_beta_fama_macbeth_event_study_and_replicate(wide, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    f = _write(wide, tmp_path)
    r = A.run({"action": "rolling_beta", "file": f, "asset": "A", "factors": ["MKT", "SMB"], "window": 500, "step": 250,
               "out": "work/rb.csv"}, tmp_path)
    assert r["points"] == 5 and r["stats"]["MKT"]["mean"] == pytest.approx(1.2, abs=0.02) and (tmp_path / "work/rb.csv").is_file()
    r = A.run({"action": "event_study", "file": f, "market": "MKT", "events": [{"code": "A", "date": "2022-06-01"}],
               "window": 2, "est_window": 200}, tmp_path)
    assert r["events"] == 1 and len(r["events_detail"][0]["ar_window"]) == 5 and r["car_t"] is None
    # A 的市场载荷 1.2 > 1：权重和必须为 1 的凸组合装不下，得放开 sum_to_one 才还原得出真载荷
    r = A.run({"action": "replicate", "file": f, "target": "A", "assets": ["B", "SMB", "MKT"], "sum_to_one": False}, tmp_path)
    w = r["assets"]
    assert r["r2"] > 0.8 and abs(w["SMB"] - 0.3 * w.get("B", 0.0) - 0.5) < 0.05  # 隐含载荷：SMB 0.5
    assert abs(w["MKT"] - 1.2) < 0.05 and abs(w.get("B", 0.0)) < 0.05  # 载荷可以大于 1：真解是 B=0、MKT=1.2
    with pytest.raises(LabError, match="target"):
        A.run({"action": "replicate", "file": f, "assets": ["B"]}, tmp_path)
    # Fama-MacBeth：横截面至少 15 个资产——造 40 个 beta 递增、alpha = 0.01%/天的资产
    rng = np.random.default_rng(11)
    mkt = wide["MKT"].to_numpy()
    cols = {"MKT": mkt}
    for i in range(40):
        b = 0.5 + i / 40
        cols[f"A{i}"] = 0.0001 + b * mkt + rng.normal(0, 0.005, len(mkt))
    pd.DataFrame(cols, index=wide.index).rename_axis("date").to_csv("many.csv")
    r = A.run({"action": "fama_macbeth", "file": "many.csv", "factors": ["MKT"], "window": 500, "step": 5}, tmp_path)
    assert r["points"] >= 150 and r["assets"] == 40  # 风险溢价是逐期横截面回归的均值：期数少了只是市场当期收益的噪声
    assert abs(r["risk_premium"]["MKT"]["mean_per_period"]) < 0.005 and "t" in r["risk_premium"]["const"]
    with pytest.raises(LabError, match="fama_macbeth 需要"):
        A.run({"action": "fama_macbeth", "file": "many.csv"}, tmp_path)


def test_pairs_recovers_cointegration_and_half_life(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pytest.importorskip("statsmodels")
    rng = np.random.default_rng(2)
    n = 4000  # 形成窗 2500：对冲比率的 OLS 估计在短窗里偏得厉害（随机游走对平稳价差的相关在单个实现上很大）
    x = np.log(np.cumprod(1 + rng.normal(0.0003, 0.01, n)))
    sp = np.zeros(n)  # 平稳的价差：AR(1) φ=0.97 → 半衰期 ln2 / 0.0305 ≈ 23 期
    for t in range(1, n):
        sp[t] = 0.97 * sp[t - 1] + rng.normal(0, 0.02)
    y = 0.8 * x + 0.3 + sp
    df = pd.DataFrame({"X": np.exp(x), "Y": np.exp(y), "Z": np.exp(x + rng.normal(0, 0.3, n).cumsum() * 0.05)},
                      index=pd.bdate_range("2019-01-01", periods=n))
    df.index.name = "date"
    df.to_csv("pairs.csv")
    r = A.run({"action": "pairs", "file": "pairs.csv", "y": "Y", "x": "X", "formation": 2500, "out": "work/pairs.csv"}, tmp_path)
    assert r["cointegration"]["p_value"] < 0.01 and r["pair"]["hedge_beta"] == pytest.approx(0.8, abs=0.25)
    assert r["spread"]["half_life_periods"] == pytest.approx(23, abs=10) and (tmp_path / "work/pairs.csv").is_file()
    assert r["backtest"]["round_trips"] >= 1 and r["backtest"]["max_drawdown"] <= 0
    r = A.run({"action": "pairs", "file": "pairs.csv", "basket": ["X", "Y", "Z"], "formation": 2500}, tmp_path)
    assert r["pair"]["y"] != r["pair"]["x"] and r["cointegration"]["p_value"] < 0.01  # 样本内挑出来的最优对（未必是真对）
    with pytest.raises(LabError, match="y 与 x"):
        A.run({"action": "pairs", "file": "pairs.csv"}, tmp_path)
    with pytest.raises(LabError, match="共同样本太短"):
        A.run({"action": "pairs", "file": "pairs.csv", "y": "Y", "x": "X", "formation": 3950}, tmp_path)


# ------------------------------------------------------------------ 组合
@pytest.fixture(scope="module")
def pf() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    sig, mu = np.array([0.10, 0.15, 0.20, 0.25, 0.30]), np.array([0.03, 0.05, 0.07, 0.09, 0.11])
    corr = np.array([[1, .6, .3, .2, .1], [.6, 1, .5, .3, .2], [.3, .5, 1, .4, .3], [.2, .3, .4, 1, .5], [.1, .2, .3, .5, 1]])
    rets = (rng.standard_normal((1500, 5)) @ np.linalg.cholesky(corr).T) * sig / math.sqrt(252) + mu / 252
    df = pd.DataFrame(rets, columns=[f"A{i}" for i in range(5)], index=pd.bdate_range("2019-01-01", periods=1500))
    df.index.name = "date"
    return df


def test_optimizers_respect_constraints_and_beat_equal_weight(pf, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    f = _write(pf, tmp_path, "pf.csv")
    res = {m: P.run({"action": "optimize", "file": f, "method": m, "rf": 0.02}, tmp_path)
           for m in ("equal", "min_variance", "mean_variance", "max_sharpe", "risk_parity", "max_diversification", "hrp")}
    for m, r in res.items():
        w = np.array(list(r["weights"].values()))
        assert abs(w.sum() - 1) < 2e-6 and (w >= -1e-9).all(), m
    assert res["min_variance"]["port_vol_annual"] < res["equal"]["port_vol_annual"]
    assert res["max_sharpe"]["in_sample"]["sharpe"] >= res["mean_variance"]["in_sample"]["sharpe"] - 1e-6
    rc = np.array(list(res["risk_parity"]["risk_contributions"].values()))
    assert np.allclose(rc, rc.mean(), rtol=0.02)  # 等风险贡献
    assert res["max_diversification"]["diversification_ratio"] > res["equal"]["diversification_ratio"]
    assert res["min_variance"]["solver"].endswith("cvxpy 精确解") or "SLSQP" in res["min_variance"]["solver"]
    cap = P.run({"action": "optimize", "file": f, "method": "min_variance", "ub": 0.3}, tmp_path)
    assert max(cap["weights"].values()) <= 0.3 + 1e-6


def test_black_litterman_tilts_toward_the_view_and_walk_forward_backtest(pf, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    f = _write(pf, tmp_path, "pf.csv")
    bl = P.run({"action": "optimize", "file": f, "method": "black_litterman", "lb": 0.0,
                "bl": {"P": [[0, 0, 1, -1, 0]], "Q": [0.03], "q_annual": True, "tau": 0.05, "delta": 2.5}}, tmp_path)
    assert bl["weights"]["A2"] > bl["weights"]["A3"]
    bt = P.run({"action": "backtest", "file": f, "method": "risk_parity", "rebalance": "Q", "lookback": 252, "cost_bps": 5,
                "out": "work/nav.csv", "out_weights": "work/w.csv"}, tmp_path)
    assert bt["rebalances"] == 20 and (tmp_path / "work/nav.csv").is_file() and (tmp_path / "work/w.csv").is_file()  # 5 年按季
    assert set(bt["last_weights"]) == set(bt["assets"]) and bt["strategy"]["n_periods"] == 1500 - 252
    assert bt["avg_turnover"] > 0 and bt["best_single_asset"]["asset"] in bt["assets"]
    m = P.run({"action": "metrics", "file": f, "assets": ["A0", "A4"]}, tmp_path)
    assert m["assets"]["A4"]["annual_volatility"] == pytest.approx(0.30, abs=0.03)
    with pytest.raises(LabError, match="需要期望收益"):  # 只给协方差、不给 mu：最大夏普无从谈起
        P.run({"action": "optimize", "cov": [[0.04, 0], [0, 0.09]], "method": "max_sharpe"}, tmp_path)
    with pytest.raises(LabError, match="method 须是"):
        P.run({"action": "optimize", "file": f, "method": "max_sharpe_x"}, tmp_path)


def test_metrics_infers_frequency_so_monthly_is_not_over_annualized():
    """缺省年化 252 会把月度收益放大二十多倍且不报错——必须按索引频率推断。"""
    idx = pd.date_range("2020-01-31", periods=24, freq="ME")
    r = pd.Series([0.01] * 24, index=idx)
    m = P.metrics(r)
    assert m["periods_per_year"] == 12 and m["periods_per_year_inferred"] is True
    assert m["annual_return"] == pytest.approx(1.01 ** 12 - 1, rel=1e-9)
    # 显式给 252 仍然尊重调用方（老行为不变）
    assert P.metrics(r, 252)["annual_return"] == pytest.approx(1.01 ** 252 - 1, rel=1e-6)
    # 非时间索引：推不出就回落 252 并如实标注
    m2 = P.metrics(pd.Series([0.01] * 24))
    assert m2["periods_per_year"] == 252 and m2["periods_per_year_inferred"] is False
    assert P.infer_periods_per_year(pd.bdate_range("2020-01-01", periods=10)) == 252
    assert P.infer_periods_per_year(pd.date_range("2020-01-01", periods=10, freq="W")) == 52
    assert P.infer_periods_per_year(pd.RangeIndex(10)) is None


def test_metrics_known_series():
    m = P.metrics(pd.Series([0.01] * 252), 252, 0.0)
    assert m["total_return"] == pytest.approx(1.01 ** 252 - 1) and m["annual_return"] == pytest.approx(1.01 ** 252 - 1)
    assert m["max_drawdown"] == 0 and m["annual_volatility"] == pytest.approx(0.0, abs=1e-9) and m["sharpe"] is None
    m = P.metrics(pd.Series([0.10, -0.20, 0.0]), 252, 0.0)  # 净值 1.1 → 0.88：回撤 0.88 / 1.1 − 1 = −20%
    assert m["max_drawdown"] == pytest.approx(-0.2, abs=1e-12) and m["pct_positive"] == pytest.approx(1 / 3)


# ------------------------------------------------------------------ 波动率
@pytest.fixture(scope="module")
def garch_csv(tmp_path_factory) -> Path:
    rng = np.random.default_rng(1)
    n = 3000
    r, v = np.zeros(n), np.zeros(n)
    v[0] = 0.5
    for t in range(1, n):
        r[t] = math.sqrt(v[t - 1]) * rng.standard_normal()
        v[t] = 0.05 + 0.08 * r[t - 1] ** 2 + 0.90 * v[t - 1]   # 无条件方差 2.5（百分数收益）→ 年化 25%
    s = pd.Series(r / 100)
    idx = pd.bdate_range("2014-01-01", periods=n)
    df = pd.DataFrame({"date": idx[::-1], "ret": s.to_numpy()[::-1], "close": (100 * np.exp(s.cumsum())).to_numpy()[::-1]},
                      index=idx[::-1])  # 故意倒序：配方的排序必须自己保证
    p = tmp_path_factory.mktemp("vol") / "vol.csv"
    df.to_csv(p, index=False)
    return p


def test_realized_estimators_annualize_and_sort(garch_csv):
    r = V.run({"action": "realized", "file": str(garch_csv), "window": 21}, Path("."))
    assert 0.20 < r["summary"]["rv_cc"]["mean"] < 0.27 and r["summary"]["rv_cc"]["min"] > 0
    head = [h["date"] for h in r["head"]]
    assert head == sorted(head)  # 倒序输入也要按日期升序输出（2026-12-13 实测过排序 bug）
    assert set(r["estimators"]) == {"rv_cc"} and r["unit"].startswith("年化")


def test_ewma_recursion_and_evaluation(garch_csv):
    r = pd.Series(np.array([0.01, -0.02, 0.03]), dtype=float)
    var = V.ewma_forecast(r, 0.9)
    assert var.iloc[0] == pytest.approx(np.var([0.01, -0.02, 0.03])) and var.iloc[1] == pytest.approx(0.9 * var.iloc[0] + 0.1 * 1e-4)
    rec = V.run({"action": "ewma", "file": str(garch_csv), "out": "work/ewma.csv"}, Path(str(garch_csv.parent)))
    assert 0.15 < rec["last_vol_annual"] < 0.45 and rec["ewma_vs_next"]["n"] == 3000 and (garch_csv.parent / "work/ewma.csv").is_file()
    perfect = pd.DataFrame({"realized": np.linspace(1e-5, 4e-5, 300), "forecast": np.linspace(1e-5, 4e-5, 300) * 1.0})
    perfect.to_csv(garch_csv.parent / "ev.csv", index=False)
    ev = V.run({"action": "evaluate", "file": "ev.csv", "realized": "realized", "forecasts": ["forecast"]}, garch_csv.parent)
    assert ev["by_forecast"]["forecast"]["mz_slope"] == pytest.approx(1.0, abs=1e-6)
    assert ev["by_forecast"]["forecast"]["qlike"] == pytest.approx(0.0, abs=1e-12), "完美预测的 QLIKE 取到最小值 0"


def test_har_and_garch_estimate_persistence(garch_csv):
    cwd = garch_csv.parent
    h = V.run({"action": "har", "file": str(garch_csv), "out": "work/har.csv"}, cwd)
    assert h["n"] > 2500 and h["coefs"]["beta_m"]["beta"] > 0 and 0.15 < h["next_period_vol_annual"] < 0.45 and h["oos"]["n"] > 900
    g = V.run({"action": "garch", "file": str(garch_csv), "horizon": 3}, cwd)
    assert g["params"]["beta[1]"] == pytest.approx(0.90, abs=0.03) and g["params"]["alpha[1]"] == pytest.approx(0.08, abs=0.02)
    assert 0.23 < g["unconditional_vol_annual"] < 0.27 and len(g["forecasts"]) == 3
    py = V.run({"action": "garch", "file": str(garch_csv), "engine": "python"}, cwd)
    assert py["engine"] == "python-mle" and py["params"]["persistence"] == pytest.approx(g["params"]["persistence"], abs=0.01)
    pytest.importorskip("arch")
    t = V.run({"action": "garch", "file": str(garch_csv), "dist": "t"}, cwd)
    assert t["engine"] == "arch t" and t["nu"] > 2


def test_volatility_targeting_cuts_realized_vol(garch_csv):
    cwd = garch_csv.parent
    r = V.run({"action": "target_vol", "file": str(garch_csv), "target": 0.10, "cap": 1.5, "out": "work/tv.csv"}, cwd)
    assert r["realized_vol_strategy"] < r["realized_vol_unmanaged"] * 0.75 and 0 < r["avg_exposure"] <= 1.5
    assert 0.07 < r["realized_vol_strategy"] < 0.13 and (cwd / "work/tv.csv").is_file()
    with pytest.raises(LabError, match="target 是年化"):
        V.run({"action": "target_vol", "file": str(garch_csv), "target": 11}, cwd)
    with pytest.raises(LabError, match="收益序列太短"):
        P.metrics([0.01], 252)


# ------------------------------------------------------------------ 2026-12-22 净室复查：区间估计、收益列、QLIKE
def _range_vol_reference(o, h, lo, c, w):
    """独立实现：按文献原式逐日算、再用显式循环滚动（不经过 quantman.lab.volatility）——Parkinson (1980)、
    Garman–Klass (1980)、Rogers–Satchell (1991)、Yang–Zhang (2000)；返回逐日方差（年化前）。"""
    n = len(c)
    k = 0.34 / (1.34 + (w + 1) / (w - 1))
    on, oc = np.r_[np.nan, np.log(o[1:] / c[:-1])], np.log(c / o)
    day = {"rv_parkinson": np.log(h / lo) ** 2 / (4 * math.log(2)),
           "rv_gk": 0.5 * np.log(h / lo) ** 2 - (2 * math.log(2) - 1) * oc ** 2,
           "rv_rs": np.log(h / o) * np.log(h / c) + np.log(lo / o) * np.log(lo / c)}
    out = {name: np.full(n, np.nan) for name in ("rv_cc", *day, "rv_yz")}
    for t in range(n):
        if t >= w:
            out["rv_cc"][t] = np.var(np.diff(np.log(c[t - w:t + 1])), ddof=1)
            out["rv_yz"][t] = (np.var(on[t - w + 1:t + 1], ddof=1) + k * np.var(oc[t - w + 1:t + 1], ddof=1)
                               + (1 - k) * np.mean(day["rv_rs"][t - w + 1:t + 1]))
        if t >= w - 1:
            for name in day:
                out[name][t] = np.mean(day[name][t - w + 1:t + 1])
    return out


def test_realized_range_estimators_match_the_papers_row_by_row(tmp_path, monkeypatch):
    """RS / GK / YZ 此前不是文献公式（RS 写成「开收盘 × 隔夜」：过半窗口 NaN、只有 Parkinson 的 1/4）。"""
    monkeypatch.chdir(tmp_path)
    rng = np.random.default_rng(5)
    n, w, steps = 400, 21, 24
    # 合成日线：日内是 24 步的几何布朗运动（每步 1% / √24），从开盘价走出当天的开高低收；隔夜跳空 0.4%
    path = np.exp(np.cumsum(rng.normal(0.0, 0.01 / math.sqrt(steps), (n, steps)), axis=1))  # 当日路径 / 开盘价
    gap = rng.normal(0, 0.004, n)
    o = np.empty(n)
    o[0] = 100.0
    for t in range(1, n):
        o[t] = o[t - 1] * path[t - 1, -1] * math.exp(gap[t])
    c = o * path[:, -1]
    h = o * np.maximum(1.0, path.max(axis=1))   # 最高价不低于开盘价
    lo = o * np.minimum(1.0, path.min(axis=1))  # 最低价不高于开盘价
    pd.DataFrame({"date": pd.bdate_range("2020-01-01", periods=n), "open": o, "high": h, "low": lo, "close": c}
                 ).to_csv("ohlc.csv", index=False)
    rec = V.run({"action": "realized", "file": "ohlc.csv", "window": w, "out": "rv.csv"}, tmp_path)
    ref = _range_vol_reference(o, h, lo, c, w)
    got = pd.read_csv("rv.csv")
    for name, series in ref.items():
        expect = np.sqrt(series) * math.sqrt(252)
        ok = ~np.isnan(expect)
        assert ok.sum() >= n - w, name
        # 同一个公式的两份实现：只差浮点舍入（1e-9 相对）；独立实现逐日非负，所以工具的输出也不该有 NaN 窗口
        assert np.allclose(got[name].to_numpy()[ok], expect[ok], rtol=1e-9, atol=0), name
        assert np.isnan(got[name].to_numpy()[~ok]).all(), name
    assert "negative_rows" not in rec and rec["rows"] == n - w + 1
    assert "ln(H/O)·ln(H/C) + ln(L/O)·ln(L/C)" in rec["estimators"]["rv_rs"], "公式写回输出"
    # 量级：高低价三种估计只看日内路径（真值 1% → 年化 15.9%），收盘对收盘与 Yang–Zhang 含隔夜跳空（17.1%）。
    # 400 天的抽样误差约一成，取 ±25%——旧实现的 RS 均值只有 Parkinson 的 1/4，差一个量级
    for name, s in rec["summary"].items():
        true = math.sqrt(0.004 ** 2 + 0.01 ** 2) if name in ("rv_cc", "rv_yz") else 0.01
        assert 0.75 * true * math.sqrt(252) < s["mean"] < 1.25 * true * math.sqrt(252), (name, s["mean"])


def test_har_only_reads_the_ret_column_and_says_which_one(garch_csv):
    """HAR 此前把第一个非日期数值列当收益：喂价格列输出「年化波动率 24065」也不报错。"""
    cwd = garch_csv.parent
    px = pd.read_csv(garch_csv).sort_values("date")
    px["open"], px["high"], px["low"], px["volume"] = px["close"] * 0.99, px["close"] * 1.01, px["close"] * 0.98, 1000
    px[["date", "open", "high", "low", "close", "volume", "ret"]].to_csv(cwd / "ohlc.csv", index=False)  # ret 在最后
    h = V.run({"action": "har", "file": "ohlc.csv"}, cwd)
    assert h["returns_column"] == "ret" and 0.15 < h["next_period_vol_annual"] < 0.45
    px[["date", "open", "high", "low", "close", "volume"]].to_csv(cwd / "prices.csv", index=False)
    for action in ("har", "ewma", "garch", "target_vol"):
        with pytest.raises(LabError, match="缺少 ret 列"):
            V.run({"action": action, "file": "prices.csv", "target": 0.1}, cwd)
    px[["date", "close", "ret"]].rename(columns={"ret": "r1"}).to_csv(cwd / "renamed.csv", index=False)
    with pytest.raises(LabError, match="缺少 ret 列"):
        V.run({"action": "har", "file": "renamed.csv"}, cwd)
    h2 = V.run({"action": "har", "file": "renamed.csv", "column": "r1"}, cwd)
    assert h2["returns_column"] == "r1" and h2["next_period_vol_annual"] == pytest.approx(h["next_period_vol_annual"])
    with pytest.raises(LabError, match="没有列 'nope'"):
        V.run({"action": "har", "file": "renamed.csv", "column": "nope"}, cwd)


def test_qlike_is_the_standard_definition(garch_csv):
    """QLIKE = 均值(r²/f − ln(r²/f) − 1)；此前少了 −ln(r²) − 1，报出来的水平不是 QLIKE。"""
    cwd = garch_csv.parent
    rng = np.random.default_rng(3)
    r2 = np.sqrt(rng.chisquare(1, 600)) * 0.01 ** 2
    f = np.r_[r2[0], 0.94 * r2[:-1] + 0.06 * r2[1:]]   # 两个预测：一个贴近实现值、一个只有它的一半
    pd.DataFrame({"r2": r2, "f": f, "f_half": f / 2}).to_csv(cwd / "ev2.csv", index=False)
    ev = V.run({"action": "evaluate", "file": "ev2.csv", "realized": "r2", "forecasts": ["f", "f_half"]}, cwd)
    q_f = np.mean(r2 / f - np.log(r2 / f) - 1.0)
    q_h = np.mean(r2 / (f / 2) - np.log(r2 / (f / 2)) - 1.0)
    got = ev["by_forecast"]
    assert got["f"]["qlike"] == pytest.approx(q_f, rel=1e-12) and got["f_half"]["qlike"] == pytest.approx(q_h, rel=1e-12)
    assert q_f < q_h and "r²/f − ln(r²/f) − 1" in got["f"]["qlike_formula"] and "r²/f − ln(r²/f) − 1" in ev["qlike_formula"]
    # 两两 DM 用的是损失差：两边共有的 −ln(r²) − 1 抵消，数值与改动前相同
    dm = ev["dm_pairs"]["f - f_half"]
    d_ref = np.mean((np.log(f) + r2 / f) - (np.log(f / 2) + r2 / (f / 2)))
    assert dm["mean_loss_diff"] == pytest.approx(d_ref, rel=1e-12) and dm["t"] < 0
    # 已实现方差为 0 的观测上 QLIKE 是 +∞：不给数、写明原因；MSE 不受影响
    r0 = r2.copy()
    r0[7] = 0.0
    pd.DataFrame({"r2": r0, "f": f}).to_csv(cwd / "ev0.csv", index=False)
    z = V.run({"action": "evaluate", "file": "ev0.csv", "realized": "r2", "forecasts": ["f"]}, cwd)["by_forecast"]["f"]
    assert z["qlike"] is None and "为 0" in z["qlike_note"] and z["mse"] == pytest.approx(np.mean((f - r0) ** 2), rel=1e-12)
