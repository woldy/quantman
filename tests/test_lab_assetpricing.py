"""资产定价配方的参数校验与静默错数回归：缺列一次报全、Fama-MacBeth 横截面的配对、pairs 半衰期为 null 的原因。

真值不借产品代码：横截面回归的系数用 numpy 的最小二乘另写一遍，半衰期对生成过程的已知 AR(1) 速度。
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from quantman.lab import LabError  # noqa: E402
from quantman.lab import assetpricing as A  # noqa: E402


def _panel(n_dates: int = 140, n_assets: int = 20, seed: int = 5) -> pd.DataFrame:
    """宽表：MKT 因子 + 载荷递增的资产收益。"""
    rng = np.random.default_rng(seed)
    mkt = rng.normal(0.0005, 0.01, n_dates)
    cols = {"MKT": mkt}
    for i in range(n_assets):
        cols[f"A{i}"] = 0.0001 + (0.5 + i / n_assets) * mkt + rng.normal(0, 0.005, n_dates)
    return pd.DataFrame(cols, index=pd.bdate_range("2024-01-01", periods=n_dates)).rename_axis("date")


def _cross_section(df: pd.DataFrame, factors: list[str], assets: list[str], end: int, window: int) -> tuple[np.ndarray, np.ndarray]:
    """独立实现：第 end 期调仓日的横截面回归——每只资产在估计窗上对因子做带截距 OLS，再回归自己下一期的收益。

    返回 (设计矩阵 X, 下一期收益 y)；行数即进了横截面的资产数。
    """
    chunk, nxt = df.iloc[end - window:end], df.iloc[end]
    X, y = [], []
    for a in assets:
        pair = chunk[[a] + factors].dropna()
        if len(pair) < window * 0.8 or not np.isfinite(nxt[a]):
            continue
        b = np.linalg.lstsq(np.column_stack([np.ones(len(pair)), pair[factors].to_numpy(dtype=float)]),
                            pair[a].to_numpy(dtype=float), rcond=None)[0]
        X.append([1.0, *b[1:]])
        y.append(float(nxt[a]))
    return np.array(X), np.array(y)


def test_fama_macbeth_pairs_each_beta_with_its_own_assets_return(tmp_path, monkeypatch):
    """横截面的每一行必须是「一只资产的 beta」配「这只资产的下一期收益」。

    修前：y 另按「有下一期收益的资产」取一遍再截断——A0 在估计窗里缺了 40 天（被跳过）但当天有收益，
    它的收益配到了 A1 的 beta 上，后面整体错一位，回归照样出数。
    """
    monkeypatch.chdir(tmp_path)
    df = _panel(n_dates=400)
    df.loc[df.index[70:110], "A0"] = np.nan  # 调仓日 110 的估计窗 [50, 110) 里缺 40 天：A0 进不了这一天的横截面
    df.loc[df.index[110], "A0"] = 0.08  # 但当天的收益在——修前它会被错配给 A1 的 beta
    df.to_csv("fm.csv")
    assets = [c for c in df.columns if c != "MKT"]
    r = A.run({"action": "fama_macbeth", "file": "fm.csv", "factors": ["MKT"], "window": 60, "step": 50, "out": "work/fm.csv"},
              tmp_path)
    ends = [e for e in range(60, len(df), 50)]  # 60、110、…、360：估计窗结束后的下一期是调仓日，共 7 个
    assert r["points"] == len(ends) == 7 and r["assets"] == 20
    ser = pd.read_csv(tmp_path / "work" / "fm.csv")
    lambdas = []
    for end in ends:
        X, y = _cross_section(df, ["MKT"], assets, end, 60)
        assert len(y) == (19 if end == 110 else 20)  # 110 这一天 A0 被跳过，横截面 19 行
        lam = np.linalg.lstsq(X, y, rcond=None)[0]
        lambdas.append(lam)
        row = ser.loc[ser["date"] == df.index[end].strftime("%Y-%m-%d")].iloc[0]
        got = np.array([row["const"], row["MKT"]])
        assert got == pytest.approx(lam, abs=1e-9), f"调仓日 {df.index[end].date()} 的风险溢价与独立实现不一致"
    assert r["risk_premium"]["MKT"]["mean_per_period"] == pytest.approx(float(np.mean([x[1] for x in lambdas])), abs=1e-12)
    # 反向对照：修前的算法（收益名单与 beta 名单各取各的）在 110 这一天给出的是另一组数——用例咬得住
    X110, y110 = _cross_section(df, ["MKT"], assets, 110, 60)
    old_y = np.array([df.iloc[110][a] for a in assets if np.isfinite(df.iloc[110][a])][: len(y110)])
    assert old_y[0] != y110[0]
    assert np.linalg.lstsq(X110, old_y, rcond=None)[0] != pytest.approx(lambdas[1], abs=1e-4)


def test_fama_macbeth_says_why_there_is_no_cross_section(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _panel(n_assets=6).to_csv("six.csv")
    with pytest.raises(LabError, match="看了 4 个调仓日，其中 4 个可用于回归的资产不足 15 只"):
        A.run({"action": "fama_macbeth", "file": "six.csv", "factors": ["MKT"], "window": 60, "step": 20}, tmp_path)
    with pytest.raises(LabError, match="样本只有 140 期，放不下 window=500"):
        A.run({"action": "fama_macbeth", "file": "six.csv", "factors": ["MKT"], "window": 500}, tmp_path)
    idx = pd.bdate_range("2024-01-01", periods=70)
    pd.DataFrame({"date": [d.strftime("%Y-%m-%d") for d in idx for _ in range(2)], "code": ["X", "Y"] * 70,
                  "ret": 0.01}).to_csv("long.csv", index=False)
    with pytest.raises(LabError, match="要宽表"):
        A.run({"action": "fama_macbeth", "file": "long.csv", "factors": ["MKT"]}, tmp_path)


def test_factors_build_reports_every_missing_column_at_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    idx = pd.bdate_range("2024-01-02", periods=80)
    pd.DataFrame({"date": [d.strftime("%Y-%m-%d") for d in idx for _ in range(2)], "code": ["X", "Y"] * 80,
                  "ret": np.random.default_rng(1).normal(0, 0.01, 160)}).to_csv("long.csv", index=False)
    with pytest.raises(LabError) as e:  # 缺 mv、bm、mom：一次报全，不是补一列跑一次
        A.run({"action": "factors_build", "file": "long.csv", "specs": ["SMB", "HML", "MOM"]}, tmp_path)
    msg = str(e.value)
    assert "缺必填列 ['mv']" in msg and "因子 HML 需要列 bm" in msg and "因子 MOM 需要列 mom" in msg and "宽表" not in msg
    _panel().to_csv("wide.csv")
    with pytest.raises(LabError, match="宽表先转成长表"):
        A.run({"action": "factors_build", "file": "wide.csv"}, tmp_path)


def _pair_frame(n: int, kind: str, seed: int) -> tuple[pd.DataFrame, float]:
    """对数价差 s 的两种生成方式；返回 (价格宽表, 真半衰期——不均值回复时为 nan)。

    ``ar``：s_t = 0.9·s_(t−1) + e_t，真半衰期 = −ln 2 / ln 0.9 ≈ 6.58 期。
    ``trend``：s_t = 0.002·e^{0.0008 t} + 很小的随机游走——Δs ∝ s，斜率恒正，价差不均值回复。
    """
    rng = np.random.default_rng(seed)
    x = np.log(np.cumprod(1 + rng.normal(0.0003, 0.01, n)))
    t = np.arange(n)
    if kind == "ar":
        sp = np.zeros(n)
        e = rng.normal(0, 0.02, n)
        for j in range(1, n):
            sp[j] = 0.9 * sp[j - 1] + e[j]
        half = -math.log(2) / math.log(0.9)
    else:
        sp = 0.002 * np.exp(0.0008 * t) + 0.0005 * rng.normal(0, 1, n).cumsum()
        half = float("nan")
    df = pd.DataFrame({"X": np.exp(x), "Y": np.exp(0.8 * x + 0.3 + sp)}, index=pd.bdate_range("2019-01-01", periods=n))
    df.index.name = "date"
    return df, half


@pytest.mark.parametrize("kind,status", [("ar", "ok"), ("trend", "not_mean_reverting")])
def test_pairs_half_life_matches_the_generating_process_or_says_why_it_is_null(tmp_path, monkeypatch, kind, status):
    """半衰期为 null 不是「没算」：价差的 AR(1) 斜率 ≥ 0（不均值回复）时它无定义——输出要写明是哪一种。"""
    monkeypatch.chdir(tmp_path)
    pytest.importorskip("statsmodels")
    df, true_half = _pair_frame(6000, kind, seed=9)
    df.to_csv("pairs.csv")
    r = A.run({"action": "pairs", "file": "pairs.csv", "y": "Y", "x": "X", "formation": 3000}, tmp_path)
    sp = r["spread"]
    assert sp["half_life_status"] == status, sp["half_life_note"]
    # 独立复算：形成窗上带截距 OLS 得对冲比率，全样本上 Δs 对 s_(t−1) 带截距 OLS 的斜率
    lx, ly = np.log(df["X"].to_numpy()), np.log(df["Y"].to_numpy())
    beta = np.linalg.lstsq(np.column_stack([np.ones(3000), lx[:3000]]), ly[:3000], rcond=None)[0][1]
    s = ly - beta * lx
    slope = np.linalg.lstsq(np.column_stack([np.ones(len(s) - 1), s[:-1]]), np.diff(s), rcond=None)[0][1]
    assert r["pair"]["hedge_beta"] == pytest.approx(beta, abs=1e-6) and sp["ar1_slope"] == pytest.approx(slope, abs=1e-9)
    assert "形成窗" in r["estimation"]["hedge_beta"] and "maxlag=1" in r["estimation"]["adf"]
    if status == "ok":
        assert slope < 0 and sp["half_life_periods"] == pytest.approx(-math.log(2) / math.log(1 + slope), rel=1e-9)
        assert sp["half_life_periods"] == pytest.approx(true_half, rel=0.2), "与生成过程的 AR(1) 速度对得上（精确式；余量留给斜率的抽样误差）"
    else:
        assert slope >= 0 and sp["half_life_periods"] is None and "不均值回复" in sp["half_life_note"]


@pytest.mark.parametrize("b,expected,status", [
    (-0.1, -math.log(2) / math.log(0.9), "ok"),      # 冲击每期乘 0.9：6.5788 期（近似式给 6.9315）
    (-0.01, -math.log(2) / math.log(0.99), "ok"),    # 68.97 对近似的 69.31：|b| 小的时候两种写法才几乎一样
    (-0.5, 1.0, "ok"),                               # 每期乘 0.5：恰好一期
    (-1.0, 0.0, "ok"),                               # 下一期就归零
    (-1.5, 1.0, "ok"),                               # 交替变号、每期幅度乘 0.5：也是一期
    (-1.999, -math.log(2) / math.log(0.999), "ok"),  # 每期变号、幅度几乎不减（×0.999）：692.8 期
    (-2.0, None, "non_stationary"),                  # |1+b| = 1：不收敛
    (-2.5, None, "non_stationary"),                  # 近似式在这里会给 0.28 期——一个像模像样的正数
    (0.01, None, "not_mean_reverting"),
    (1e-13, None, "undefined"),
    (-1e-13, None, "undefined"),
    (None, None, "undefined"),
])
def test_half_life_from_slope_is_the_exact_decay_not_the_small_b_approximation(b, expected, status):
    """半衰期的定义：偏离每期乘以 1+b，衰减到一半要 −ln 2 / ln|1+b| 期；按定义直接数出来应当一致。"""
    half, got = A._half_life_from_slope(b)
    assert got == status
    assert half == (pytest.approx(expected, rel=1e-12, abs=1e-12) if expected is not None else None)
    if status == "ok" and abs(1 + b) > 0.5:
        # 按定义数：从 1 衰减到不高于一半要几期（离散期数是向上取整，所以落在 h−1 与 h 之间）
        h = 0
        shock = 1.0
        while shock > 0.5:
            shock *= abs(1 + b)
            h += 1
        assert h - 1 <= expected <= h


def _oscillating_frame(n: int, phi: float, seed: int, noise: float = 0.02) -> pd.DataFrame:
    """对数价差 s_t = φ·s_(t−1) + e_t（φ 可以是负的）；价格 X、Y = exp(·)，返回宽表与真实半衰期。"""
    rng = np.random.default_rng(seed)
    x = np.log(np.cumprod(1 + rng.normal(0.0003, 0.01, n)))
    sp = np.zeros(n)
    e = rng.normal(0, noise, n)
    for j in range(1, n):
        sp[j] = phi * sp[j - 1] + e[j]
    df = pd.DataFrame({"X": np.exp(x), "Y": np.exp(0.8 * x + 0.3 + sp)}, index=pd.bdate_range("2019-01-01", periods=n))
    df.index.name = "date"
    return df, -math.log(2) / math.log(abs(phi))


def test_pairs_half_life_of_an_oscillating_spread_counts_absolute_decay(tmp_path, monkeypatch):
    """φ = −0.5 的价差：每期变号、幅度减半，真实半衰期 1 期。近似式 −ln 2 / b（b = −1.5）会说 0.46 期。"""
    monkeypatch.chdir(tmp_path)
    pytest.importorskip("statsmodels")
    df, true_half = _oscillating_frame(6000, -0.5, seed=4)
    df.to_csv("pairs.csv")
    r = A.run({"action": "pairs", "file": "pairs.csv", "y": "Y", "x": "X", "formation": 3000}, tmp_path)
    sp = r["spread"]
    assert sp["half_life_status"] == "ok", sp["half_life_note"]
    assert sp["ar1_slope"] == pytest.approx(-1.5, abs=0.05) and sp["half_life_periods"] == pytest.approx(true_half, abs=0.1)
    assert "−ln 2 / ln|1+b|" in sp["half_life_note"]


def test_pairs_explosive_oscillation_is_non_stationary_not_a_half_life(tmp_path, monkeypatch):
    """尾段价差每期变号、幅度放大 5%（b ≈ −2.05）：不收敛，没有半衰期——近似式会给出 0.34 期。"""
    monkeypatch.chdir(tmp_path)
    pytest.importorskip("statsmodels")
    n, t0 = 900, 770
    rng = np.random.default_rng(6)
    x = np.log(np.cumprod(1 + rng.normal(0.0003, 0.01, n)))
    sp = rng.normal(0, 1e-6, n)  # 前段只是很小的噪声，尾段接上一个发散的交替序列
    amp = 1e-3
    for j in range(t0, n):
        sp[j] = amp if (j - t0) % 2 == 0 else -amp
        amp *= 1.05
    df = pd.DataFrame({"X": np.exp(x), "Y": np.exp(0.8 * x + 0.3 + sp)}, index=pd.bdate_range("2019-01-01", periods=n))
    df.index.name = "date"
    df.to_csv("pairs.csv")
    r = A.run({"action": "pairs", "file": "pairs.csv", "y": "Y", "x": "X", "formation": 600}, tmp_path)
    sp_out = r["spread"]
    assert sp_out["ar1_slope"] < -2.0 and sp_out["half_life_status"] == "non_stationary", sp_out["half_life_note"]
    assert sp_out["half_life_periods"] is None and "不收敛" in sp_out["half_life_note"]
