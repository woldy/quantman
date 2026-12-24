"""2026-12-22 第二轮数值配方复查：factors_build 的 factors / RMW / CMA（D12-02），pairs 的常数价差与篮子缺值（D12-03 / D12-04）。

RMW / CMA 的对拍是独立的 numpy 实现：按 Fama–French 五因子的 2×3 定义，每条腿用「组合价值逐期递推」算
（被测代码用的是逐期重归一的权重）——两条路算的是同一个量，不是拿修改后的代码自己比自己。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("numpy")

from quantman.lab import LabError  # noqa: E402
from quantman.lab import assetpricing as AP  # noqa: E402


def _panel(n_days: int = 400, n_codes: int = 60, seed: int = 3) -> pd.DataFrame:
    """长表：收益与 op 正相关、与 inv 负相关（其余是噪声）——RMW / CMA 按定义应当显著为正。"""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2023-01-02", periods=n_days)
    codes = [f"S{i:03d}" for i in range(n_codes)]
    ch = pd.DataFrame({"code": codes, "mv": np.exp(rng.normal(10.0, 1.0, n_codes)),
                       "bm": rng.normal(1.0, 0.4, n_codes), "mom": rng.normal(0.1, 0.3, n_codes),
                       "op": rng.normal(0.12, 0.05, n_codes), "inv": rng.normal(0.08, 0.04, n_codes).clip(0.0)})
    frames = []
    for d in dates:
        ret = 0.004 * ch["op"] - 0.01 * ch["inv"] + rng.normal(0.0, 0.004, n_codes)
        frames.append(pd.DataFrame({"date": d, "code": codes, "ret": ret.to_numpy(),
                                    "mv": (ch["mv"] * np.exp(rng.normal(0, 0.01, n_codes))).to_numpy(),
                                    "bm": ch["bm"].to_numpy(), "mom": ch["mom"].to_numpy(),
                                    "op": ch["op"].to_numpy(), "inv": ch["inv"].to_numpy()}))
    return pd.concat(frames, ignore_index=True)


def _leg(cs: pd.DataFrame, wide: pd.DataFrame, mask) -> np.ndarray:
    """独立实现：期初按市值买入持有，组合价值 V_t = Σ w_i·Π(1+r_i)，日收益 = V_t / V_(t−1) − 1；缺收益按 0。"""
    sub = cs[mask]
    R = wide[sub["code"]].fillna(0.0).to_numpy(dtype=float)
    w = sub["mv"].to_numpy(dtype=float)
    val = (w[None, :] * np.cumprod(1.0 + R, axis=0)).sum(axis=1)
    return val / np.r_[float(w.sum()), val[:-1]] - 1.0  # 期初的组合价值是 Σw


def _independent_first_formation(df: pd.DataFrame, char: str | None):
    """第一个调仓期（形成日 = 第一个月的最后一个交易日）：按 FF 的 2×3 定义独立算 MKT 与某个特征的「高减低」。"""
    dates = pd.DatetimeIndex(sorted(df["date"].unique()))
    month_end = pd.Series(dates).groupby([dates.year, dates.month]).max()
    f0, f1 = month_end.iloc[0], month_end.iloc[1]
    period = dates[(dates > f0) & (dates <= f1)]
    wide = df[(df["date"] > f0) & (df["date"] <= f1)].pivot(index="date", columns="code", values="ret")
    cs_all = df[(df["date"] == f0) & (df["mv"] > 0)].dropna(subset=["mv"])
    mkt = _leg(cs_all, wide, np.ones(len(cs_all), dtype=bool))
    if char is None:
        return period, mkt, None
    cs = cs_all.dropna(subset=[char])
    s_lo, s_hi = np.percentile(cs["mv"], [30, 70])
    c_lo, c_hi = np.percentile(cs[char], [30, 70])
    small, big = cs["mv"] <= s_lo, cs["mv"] >= s_hi
    high, low = cs[char] >= c_hi, cs[char] <= c_lo
    high_minus_low = (_leg(cs, wide, small & high) + _leg(cs, wide, big & high)) / 2 \
        - (_leg(cs, wide, small & low) + _leg(cs, wide, big & low)) / 2
    return period, mkt, high_minus_low


def test_factors_build_builds_rmw_and_cma_matching_an_independent_ff5_implementation(tmp_path):
    df = _panel()
    df.to_csv(tmp_path / "long.csv", index=False)
    out = AP.run({"action": "factors_build", "file": "long.csv", "factors": ["HML", "MOM", "RMW", "CMA"],
                  "out": "fac.csv"}, tmp_path)
    assert out["columns"] == ["MKT", "HML", "MOM", "RMW", "CMA"], "此前 factors 参数无效：只有前四列，RMW / CMA 悄悄缺席"
    assert out["factors"] == ["HML", "MOM", "RMW", "CMA"]
    fac = pd.read_csv(tmp_path / "fac.csv", index_col=0, parse_dates=True)
    for name, char, low_minus_high in (("MKT", None, False), ("RMW", "op", False), ("CMA", "inv", True)):
        period, mkt, hml = _independent_first_formation(df, char)
        ref = mkt if char is None else (-hml if low_minus_high else hml)
        assert fac.loc[period, name].to_numpy() == pytest.approx(ref, abs=1e-12), name
    assert fac["RMW"].mean() > 0 and fac["CMA"].mean() > 0, "FF 的定义方向：盈利高的、投资低的收益高"
    # 旧名 specs 照旧可用
    alt = AP.run({"action": "factors_build", "file": "long.csv", "specs": ["SMB", "RMW"]}, tmp_path)
    assert alt["columns"] == ["MKT", "SMB", "RMW"]


def test_factors_build_missing_column_hint_follows_factors_and_names_what_it_got(tmp_path):
    df = _panel().drop(columns=["op", "inv"])
    df.to_csv(tmp_path / "long.csv", index=False)
    with pytest.raises(LabError) as e:
        AP.run({"action": "factors_build", "file": "long.csv", "factors": ["RMW"]}, tmp_path)
    msg = str(e.value)
    assert "RMW" in msg and "op" in msg and "HML" not in msg, "缺列提示跟着 factors 走，不再报没要的 HML / MOM"
    with pytest.raises(LabError) as e:
        AP.run({"action": "factors_build", "file": "long.csv", "factors": ["XXX"]}, tmp_path)
    assert "不认识的因子 XXX" in str(e.value)
    with pytest.raises(LabError) as e:
        AP.run({"action": "factors_build", "file": "long.csv", "factors": "RMW"}, tmp_path)
    assert "factors 要是因子名的列表" in str(e.value)
    # 要建的因子一个调仓期都建不出来：报错写明原因，不在输出里悄悄缺席
    thin = _panel().assign(op=np.nan)
    thin.to_csv(tmp_path / "thin.csv", index=False)
    with pytest.raises(LabError) as e:
        AP.run({"action": "factors_build", "file": "thin.csv", "factors": ["HML", "RMW"]}, tmp_path)
    assert "RMW" in str(e.value) and "op" in str(e.value) and "30" in str(e.value)


# ------------------------------------------------------------------ pairs
def _px(cols: dict, n: int = 900) -> pd.DataFrame:
    idx = pd.bdate_range("2020-01-01", periods=n, name="date")
    return pd.DataFrame(cols, index=idx)


def _rw(n: int, seed: int, sd: float = 0.01) -> np.ndarray:
    return np.exp(np.cumsum(np.random.default_rng(seed).normal(0, sd, n)))


def test_pairs_constant_spread_is_undefined_not_a_1e31_half_life(tmp_path):
    x = _rw(900, 1)
    _px({"X1": x, "X2": 2.0 * x, "K": 100.0, "X3": x}).to_csv(tmp_path / "pair_lin.csv")
    out = AP.run({"action": "pairs", "file": "pair_lin.csv", "y": "X1", "x": "X2", "formation": 252, "cost_bps": 2},
                 tmp_path)
    s = out["spread"]
    assert s["half_life_status"] == "undefined" and s["half_life_periods"] is None and s["ar1_slope"] is None
    assert "常数" in s["half_life_note"] and "容差" in s["half_life_note"]
    assert out["pair"]["hedge_beta"] == pytest.approx(1.0, abs=1e-9)
    assert out["cointegration"]["p_value"] is None and "常数" in out["cointegration"]["note"]
    assert out["backtest"]["round_trips"] == 0 and out["backtest"]["total_return"] == 0.0, "z 没有定义：不交易"
    # 两列相同 / x 是常数：一句人话，不再是 statsmodels 的「Invalid input, x is constant」
    with pytest.raises(LabError) as e:
        AP.run({"action": "pairs", "file": "pair_lin.csv", "y": "X1", "x": "X3", "formation": 252}, tmp_path)
    assert "同一列" in str(e.value)
    with pytest.raises(LabError) as e:
        AP.run({"action": "pairs", "file": "pair_lin.csv", "y": "X1", "x": "K", "formation": 252}, tmp_path)
    assert "常数" in str(e.value) and "K" in str(e.value)
    # 斜率 ≥ 0 的样本照旧记不均值回复（半衰期为 null）
    _px({"Y": _rw(900, 2), "Z": _rw(900, 3)}).to_csv(tmp_path / "rw.csv")
    ref = AP.run({"action": "pairs", "file": "rw.csv", "y": "Y", "x": "Z", "formation": 252}, tmp_path)
    assert ref["spread"]["half_life_status"] in ("not_mean_reverting", "ok")


def test_pairs_basket_drops_rows_per_pair_and_explains_exclusions(tmp_path):
    rng = np.random.default_rng(5)
    a = np.exp(np.cumsum(rng.normal(0, 0.01, 900)))
    e = np.zeros(900)
    for t in range(1, 900):
        e[t] = 0.9 * e[t - 1] + rng.normal(0, 0.005)
    b = a ** 1.5 * np.exp(e)  # 对数价格协整：log b = 1.5·log a + 平稳的残差
    late = np.full(900, np.nan)
    late[300:] = np.exp(np.cumsum(rng.normal(0, 0.01, 600)))
    short = np.r_[np.full(820, np.nan), np.exp(np.cumsum(rng.normal(0, 0.01, 80)))]
    _px({"A": a, "B": b, "LATE": late, "FLAT": 50.0, "SHORT": short}).to_csv(tmp_path / "basket.csv")
    # 篮子外的列（LATE 开头缺值）不该拖累 A / B：以前整表 dropna 后形成窗整段被丢，报「没有一对能完成协整检验」
    for basket in (["A", "B"], ["A", "B", "LATE", "FLAT"]):
        out = AP.run({"action": "pairs", "file": "basket.csv", "basket": basket, "formation": 504, "cost_bps": 2}, tmp_path)
        assert (out["pair"]["y"], out["pair"]["x"]) == ("A", "B")
        # 独立复算：形成窗（前 504 行共同样本）上 log A 对 log B 带截距 OLS 的斜率
        # 独立复算：形成窗（前 504 行共同样本）上 log A 对 log B 带截距 OLS 的斜率（y 是 A：x 的对数价格做自变量）
        assert out["pair"]["hedge_beta"] == pytest.approx(float(np.polyfit(np.log(b[:504]), np.log(a[:504]), 1)[0]), abs=1e-6)
        assert out["cointegration"]["p_value"] is not None and out["cointegration"]["n"] == 504
    with pytest.raises(LabError) as e:
        AP.run({"action": "pairs", "file": "basket.csv", "basket": ["A", "FLAT", "SHORT"], "formation": 504}, tmp_path)
    msg = str(e.value)
    for pair in ("A/FLAT", "A/SHORT", "FLAT/SHORT"):
        assert pair in msg, "报错里逐对写出被排除的原因"
    assert "常数" in msg and "80 行" in msg


def test_pairs_formation_too_short_for_the_test_says_so_instead_of_nulls(tmp_path):
    """形成窗不足 60 期时协整检验做不出：此前 beta 是 nan、价差全是 nan，被当成「价差是常数」照样出一份各数 null、
    rc=0 的结果（2026-12-24 终验复验 F1-N1）。现在与 basket 模式同一句：做不出检验就说清为什么。"""
    _px({"X": _rw(900, 21), "Y": _rw(900, 22)}).to_csv(tmp_path / "short.csv")
    with pytest.raises(LabError, match="做不出协整检验：共同样本只有 20 行"):
        AP.run({"action": "pairs", "file": "short.csv", "y": "Y", "x": "X", "formation": 20}, tmp_path)
