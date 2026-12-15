"""技术指标：递推公式的手算真值（EMA / RSI / ATR / 布林带 / WMA / ROC / OBV）、TA-Lib 独立对拍、warm-up 敏感性、事件。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
pytest.importorskip("pyarrow")

from quantman.lab import LabError  # noqa: E402
from quantman.lab import signals as S  # noqa: E402


def _df(close, high=None, low=None, volume=None) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-02", periods=len(close))
    df = pd.DataFrame({"close": np.asarray(close, dtype=float)}, index=idx)
    if high is not None:
        df["high"], df["low"] = np.asarray(high, dtype=float), np.asarray(low, dtype=float)
    if volume is not None:
        df["volume"] = np.asarray(volume, dtype=float)
    return df


def test_sma_wma_ema_match_the_recursion_by_hand():
    df = _df([1, 2, 3, 4])
    out, info = S.compute(df, ["sma(3)", "wma(3)", "ema(3)"])
    assert out["sma(3)"].isna().tolist() == [True, True, False, False] and out["sma(3)"].tolist()[2:] == [2.0, 3.0]
    assert out["wma(3)"].iloc[2] == pytest.approx(14 / 6) and out["wma(3)"].iloc[3] == pytest.approx(20 / 6)
    # EMA(3)：种子 = 前 3 个的均值 2，α = 2/(3+1) = 0.5 → (4 − 2)×0.5 + 2 = 3
    assert out["ema(3)"].iloc[2] == pytest.approx(2.0) and out["ema(3)"].iloc[3] == pytest.approx(3.0)
    assert info["ema(3)"]["warmup"] == 2 and info["sma(3)"]["warmup"] == 2
    out2, info2 = S.compute(df, ["ema(3)"], ema_seed="first")
    assert out2["ema(3,seed=first)"].tolist() == pytest.approx([1.0, 1.5, 2.25, 3.125]), "从第一个值起递推"
    assert info2["ema(3,seed=first)"]["warmup"] == 0, "有定义 ≠ 稳定：这种口径开头就有值，但受起点影响"


def test_rsi_uses_wilder_smoothing_and_seeds_with_a_simple_mean():
    # 收盘 10, 11, 10, 12, 13：涨跌 +1, −1, +2, +1 → 第 3 个变化值上种子：avg_up=1，avg_down=1/3 → RSI=75
    # 下一期：avg_up = 1 + (1−1)/3 = 1；avg_down = 1/3 + (0−1/3)/3 = 2/9 → RSI = 100·1/(1+2/9) = 81.818
    out, info = S.compute(_df([10, 11, 10, 12, 13]), ["rsi(3)"])
    assert out["rsi(3)"].iloc[:3].isna().all()
    assert out["rsi(3)"].iloc[3] == pytest.approx(75.0) and out["rsi(3)"].iloc[4] == pytest.approx(100 * 9 / 11)
    assert info["rsi(3)"]["warmup"] == 3


def test_atr_boll_roc_obv_match_hand_computation():
    df = _df([10, 11, 10, 12], high=[11, 12, 11, 13], low=[9, 10, 10, 12])
    out, info = S.compute(df, ["atr(2)"])
    # TR = [2, 2, 1, 3]；ATR(2) 种子 = mean(TR[1..2]) = 1.5；下一期 1.5 + (3 − 1.5)/2 = 2.25
    assert out["atr(2)"].iloc[2] == pytest.approx(1.5) and out["atr(2)"].iloc[3] == pytest.approx(2.25)
    assert info["atr(2)"]["warmup"] == 2
    roc, _ = S.compute(_df([10, 11, 12, 13]), ["roc(2)"])
    assert roc["roc(2)"].iloc[2] == pytest.approx(0.2) and roc["roc(2)"].iloc[3] == pytest.approx(2 / 11), "小数，不是百分数"
    boll, _ = S.compute(_df([1, 2, 3, 4]), ["boll(3,2)"])
    sd = np.sqrt(2.0 / 3.0)  # [1, 2, 3] 的总体标准差（ddof=0）
    assert boll["boll_mid(3)"].iloc[2] == 2.0 and boll["boll_up(3,2)"].iloc[2] == pytest.approx(2.0 + 2 * sd) \
        and boll["boll_low(3,2)"].iloc[2] == pytest.approx(2.0 - 2 * sd), "总体标准差（ddof=0，TA-Lib 同口径）"
    assert boll["boll_up(3,2)"].iloc[3] == pytest.approx(3.0 + 2 * sd) and boll["boll_low(3,2)"].iloc[3] == pytest.approx(3.0 - 2 * sd)
    obv, _ = S.compute(_df([10, 11, 11, 10], volume=[1, 2, 3, 4]), ["obv"])
    assert obv["obv"].tolist() == [0.0, 2.0, 2.0, -2.0]


def test_macd_signal_starts_after_both_lookbacks():
    df = _df(np.arange(1, 12, dtype=float))
    out, info = S.compute(df, ["macd(3,5,2)"])
    assert info["macd(3,5,2)"]["warmup"] == 4 and info["macd_signal(3,5,2)"]["warmup"] == 5, "慢线 5 个值、信号线再 2 个"
    line = out["macd(3,5,2)"]
    seed = line.iloc[4:6].mean()
    assert out["macd_signal(3,5,2)"].iloc[5] == pytest.approx(seed), "信号线的种子 = 前两个 MACD 值的均值"
    assert out["macd_hist(3,5,2)"].iloc[5] == pytest.approx(line.iloc[5] - seed)
    assert out["macd_signal(3,5,2)"].iloc[6] == pytest.approx((line.iloc[6] - seed) * 2 / 3 + seed)


def test_kdj_starts_from_fifty_and_stays_in_range():
    rng = np.random.default_rng(0)
    px = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300)))
    df = _df(px, high=px * 1.01, low=px * 0.99)
    out, info = S.compute(df, ["kdj(9,3,3)"])
    k = out["kdj_k(9,3,3)"]
    assert info["kdj_k(9,3,3)"]["warmup"] == 8
    hi, lo = df["high"].to_numpy(), df["low"].to_numpy()
    rsv_first = 100 * (px[8] - lo[:9].min()) / (hi[:9].max() - lo[:9].min())
    assert k.iloc[8] == pytest.approx((2 * 50 + rsv_first) / 3), "K 的初值 50，国内口径 ⅔/⅓"
    assert k.dropna().between(0, 100).all() and out["kdj_j(9,3,3)"].dropna().between(-50, 150).all()


def test_bad_specs_and_inputs_are_rejected(tmp_path):
    df = _df([1, 2, 3, 4])
    with pytest.raises(LabError, match="不认识的指标"):
        S.compute(df, ["nope(3)"])
    with pytest.raises(LabError, match="需要 3 个参数"):
        S.compute(df, ["macd(3,5)"])
    with pytest.raises(LabError, match="快线须短于慢线"):
        S.compute(df, ["macd(5,3,2)"])
    with pytest.raises(LabError, match="需要这些列"):
        S.compute(df, ["atr(2)"])
    p = tmp_path / "x.csv"
    df.to_csv(p, index_label="date")
    with pytest.raises(LabError, match="action 须是"):
        S.run({"action": "nope", "file": str(p)}, tmp_path)
    with pytest.raises(LabError, match="要给 file"):
        S.run({"action": "indicators"}, tmp_path)
    multi = pd.DataFrame({"date": df.index, "code": ["a", "a", "b", "b"], "close": [1, 2, 3, 4]})
    mp = tmp_path / "multi.csv"
    multi.to_csv(mp, index=False)
    with pytest.raises(LabError, match="一次只看一个标的"):
        S.run({"action": "indicators", "file": str(mp)}, tmp_path)
    with pytest.raises(LabError, match="ema_seed 须是"):
        S.run({"action": "indicators", "file": str(p), "ema_seed": "x"}, tmp_path)
    with pytest.raises(LabError, match="越出研究工作区"):
        S.run({"action": "indicators", "file": str(p), "out": "../x.csv"}, tmp_path)


def _ohlcv(seed: int = 3, n: int = 400) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(rng.normal(0.0002, 0.012, n)))
    high = close * (1 + np.abs(rng.normal(0, 0.006, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.006, n)))
    return _df(close, high=high, low=low, volume=rng.integers(1000, 5000, n).astype(float))


def _talib_available() -> bool:
    try:
        import talib  # noqa: F401
    except ImportError:
        return False
    return True


@pytest.mark.skipif(not _talib_available(), reason="没有装 TA-Lib（可选依赖 [lab-talib]）就不做对拍")
def test_cross_check_with_talib():
    """独立裁判：TA-Lib 0.8.4 对同一份 OHLCV 的 SMA / WMA / EMA / RSI / 布林带 / ATR / ROC / OBV 逐位对上。

    MACD 单列：TA-Lib 的 MACD 开头与教科书定义不同——它从零初始化的缓冲区起递推，约 150 根 K 线后才与
    「快慢两条 EMA（SMA 种子）之差」一致（实测：第 33 个值差 8.6e-2，第 100 个差 1.2e-6，第 200 个起 < 1e-12）。
    QuantMan 用教科书定义：线从第 25 个值起可用、信号线从第 33 个值起；所以只在尾段比数值，并把这个差异本身写成断言。
    """
    import talib

    df = _ohlcv()
    close, high, low, vol = (df[c].to_numpy(dtype=float) for c in ("close", "high", "low", "volume"))
    out, _ = S.compute(df, ["sma(10)", "wma(10)", "ema(12)", "rsi(14)", "macd(12,26,9)", "boll(20,2)", "atr(14)", "roc(10)", "obv"])
    pairs = {
        "sma(10)": talib.SMA(close, 10), "wma(10)": talib.WMA(close, 10), "ema(12)": talib.EMA(close, 12),
        "rsi(14)": talib.RSI(close, 14), "roc(10)": talib.ROC(close, 10) / 100.0,
        "atr(14)": talib.ATR(high, low, close, 14),
    }
    up, mid, lo = talib.BBANDS(close, 20, 2, 2, 0)
    pairs.update({"boll_up(20,2)": up, "boll_mid(20)": mid, "boll_low(20,2)": lo})
    for col, ref in pairs.items():
        ours = out[col].to_numpy(dtype=float)
        same_nan = np.array_equal(np.isnan(ours), np.isnan(ref))
        finite = np.isfinite(ref)
        diff = float(np.max(np.abs(ours[finite] - ref[finite]) / np.maximum(np.abs(ref[finite]), 1e-12)))
        assert same_nan, f"{col}：缺失的位置（warm-up）与 TA-Lib 不一致"
        assert diff < 1e-8, f"{col}：与 TA-Lib 的最大相对差 {diff:.2e}"
    macd, signal, hist = talib.MACD(close, 12, 26, 9)
    assert signal[33] != signal[32] or np.isfinite(signal[33]), "TA-Lib 三列都从第 33 个值起"
    line = out["macd(12,26,9)"].to_numpy(dtype=float)
    assert abs(line[33] - macd[33]) > 1e-3, "开头确实不一样：TA-Lib 从零初始化缓冲区起递推"
    assert abs(line[100] - macd[100]) < 1e-5 and abs(line[200] - macd[200]) < 1e-10, "差异按指数衰减，约 200 根后一致"
    for col, ref in (("macd(12,26,9)", macd), ("macd_signal(12,26,9)", signal), ("macd_hist(12,26,9)", hist)):
        ours = out[col].to_numpy(dtype=float)
        assert float(np.max(np.abs(ours[200:] - ref[200:]))) < 1e-9, f"{col}：尾段与 TA-Lib 不一致"
    # OBV 是累计量，绝对水平取决于初值：TA-Lib 把首日成交量算成流入（昨收取 0），QuantMan 首日记 0——
    # 逐日流量必须完全相同，差只能是一个等于首日成交量的常数
    flow_ours = np.diff(out["obv"].to_numpy(dtype=float))
    flow_talib = np.diff(talib.OBV(close, vol))
    assert np.array_equal(flow_ours, flow_talib), "OBV 的逐日流量与 TA-Lib 完全相同"
    assert abs(out["obv"].iloc[-1] - talib.OBV(close, vol)[-1]) == pytest.approx(vol[0])


def test_cross_events_report_the_day_of_the_cross_only(tmp_path):
    idx = pd.bdate_range("2024-01-02", periods=6)
    fast = pd.Series([1, 2, 3, 2, 1, 2], index=idx)
    slow = pd.Series([2, 2, 2, 2, 2, 2], index=idx)
    g, d = S.cross_events(fast, slow, "golden"), S.cross_events(fast, slow, "dead")
    assert list(idx[g]) == [idx[2]] and list(idx[d]) == [idx[4]], "第 3 天上穿、第 5 天下穿；相等与回到 2 都不算"
    with pytest.raises(LabError, match="kind 须是"):
        S.cross_events(fast, slow, "x")
    nan = fast.copy()
    nan.iloc[1] = np.nan  # 按位置置缺失（按标签写 1 会在日期索引上追加一个标签）
    assert not S.cross_events(nan, slow, "golden").iloc[2], "昨天缺值，无法判断是否「今天才在上」"
    p = tmp_path / "x.csv"
    _ohlcv(seed=6, n=80).to_csv(p, index_label="date")
    spec = {"action": "events", "file": "x.csv", "indicators": ["ema(5)", "sma(20)"], "fast": "ema(5)", "slow": "sma(20)"}
    ev = S.run({**spec, "out": "work/events.csv"}, tmp_path)
    frame = S.compute(_ohlcv(seed=6, n=80), ["ema(5)", "sma(20)"])[0]
    # 独立数一遍：warm-up 里两列还没都有值的日子不算（没有「昨天」就谈不上穿越）
    valid = frame["ema(5)"].notna() & frame["sma(20)"].notna()
    above = (frame["ema(5)"] > frame["sma(20)"]).where(valid & valid.shift(1))
    assert ev["golden"] == int((above.diff() == 1).sum()) and ev["dead"] == int((above.diff() == -1).sum())
    assert (tmp_path / "work" / "events.csv").is_file() and ev["events"][0]["event"] in ("golden", "dead")
    zero = S.run({**spec, "indicators": ["macd(3,8,3)"], "fast": "macd_hist(3,8,3)", "slow": 0}, tmp_path)
    assert zero["golden"] + zero["dead"] >= 1, "slow 也可以是数值（如 0：柱状线过零）"
    with pytest.raises(LabError, match="需要 fast 与 slow"):
        S.run({"action": "events", "file": "x.csv"}, tmp_path)
    with pytest.raises(LabError, match="不在算出来的列里"):
        S.run({**spec, "fast": "ema(3)"}, tmp_path)


def test_warmup_sensitivity_shows_recursive_indicators_need_far_more_history(tmp_path):
    df = _ohlcv(seed=9, n=400)
    p = tmp_path / "x.csv"
    df.to_csv(p, index_label="date")
    out = S.run({"action": "warmup", "file": str(p), "indicators": ["sma(5)", "ema(12)", "rsi(14)"],
                 "tail": 3, "tol": 1e-6}, tmp_path)
    rows = {r["spec"]: r for r in out["rows"]}
    s5, e12, r14 = rows["sma(5)"], rows["ema(12)"], rows["rsi(14)"]
    assert s5["warmup"] == 4 and s5["stable_history"] == 10, "简单均线：末尾 3 行只需要 5+3−1 行历史，候选里 10 行就精确"
    assert all(d["max_rel_diff"] <= 1e-12 for d in s5["by_history"] if d["history"] >= 10 and d["max_rel_diff"] is not None)
    for r in (e12, r14):
        assert r["monotone"], "历史越长，与全长计算的差应当不增"
        assert r["stable_history"] is not None and r["stable_history"] >= 60, \
            f"{r['spec']}：递推型指标要远多于 warm-up 的历史才稳定（{r['stable_history']} 行）"
    first_diff = next(d["max_rel_diff"] for d in e12["by_history"] if d["max_rel_diff"] is not None)
    assert first_diff > 1e-3, "只给「刚好够末尾有定义」的历史，末尾的值明显不一样"
    with pytest.raises(LabError, match="tail 须"):
        S.run({"action": "warmup", "file": str(p), "tail": 0}, tmp_path)


def test_indicators_action_writes_the_frame_and_reports_warmup(tmp_path):
    df = _ohlcv(seed=5, n=120)
    p = tmp_path / "x.csv"
    df.to_csv(p, index_label="date")
    out = S.run({"action": "indicators", "file": str(p), "indicators": ["ema(12)", "rsi(14)"], "out": "work/sig.parquet"}, tmp_path)
    assert out["written"] == "work/sig.parquet" and out["n_rows"] == 120
    got = pd.read_parquet(tmp_path / "work" / "sig.parquet")
    assert {"ema(12)", "rsi(14)", "close", "high"} <= set(got.columns) and got["ema(12)"].isna().sum() == 11
    assert {i["spec"]: i["warmup"] for i in out["indicators"]} == {"ema(12)": 11, "rsi(14)": 14}
    assert all(i["causal"] for i in out["indicators"])
    head = S.run({"action": "indicators", "file": str(p), "indicators": ["sma(5)"]}, tmp_path)
    assert len(head["tail"]) == 3 and "date" in head["tail"][0]
    with pytest.raises(LabError, match="indicators 须是"):
        S.run({"action": "indicators", "file": str(p), "indicators": []}, tmp_path)
