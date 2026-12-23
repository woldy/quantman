"""2026-12-22 第二轮数值配方复查（D12-01）：组合回测与 portfolio.metrics 的最大回撤含起点净值。

对拍一律用独立的 numpy 实现（历史最高含起点 1.0），不拿修改后的代码自己比自己。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("numpy")

from quantman.lab import performance as PERF  # noqa: E402
from quantman.lab import portfolio as P  # noqa: E402


def _dd_indep(r) -> np.ndarray:
    """独立实现：复利净值 / 历史最高（含起点净值 1.0）− 1。"""
    nav = np.cumprod(1.0 + np.asarray(r, dtype=float))
    peak = np.maximum.accumulate(np.r_[1.0, nav])[1:]
    return nav / peak - 1.0


def test_metrics_max_drawdown_counts_the_starting_nav():
    r = [-0.30, 0.05, -0.01, 0.02, 0.01]
    ref = _dd_indep(r)
    assert ref.min() == pytest.approx(-0.30, abs=1e-12) and ref.argmin() == 0
    ser = pd.Series(r, index=pd.bdate_range("2024-12-19", periods=5))
    m = P.metrics(ser, 252, 0.0)
    assert m["max_drawdown"] == pytest.approx(float(ref.min()), abs=1e-12), "旧口径（峰值不含起点 1.0）报 −0.01"
    assert m["calmar"] == pytest.approx(m["annual_return"] / 0.30, rel=1e-12) and m["max_dd_start"] == "2024-12-19"
    # 绩效配方在 metrics 外面包的那一层不再改变结论；裁判（装了才比）同口径
    assert PERF.drawdown_metrics(P.metrics(ser, 252, 0.0), ser)["max_drawdown"] == pytest.approx(-0.30, abs=1e-12)
    try:
        import empyrical
    except ImportError:
        return
    assert m["max_drawdown"] == pytest.approx(float(empyrical.max_drawdown(ser)), abs=1e-12)


def test_backtest_max_drawdown_when_oos_opens_with_a_loss(tmp_path):
    """样本外首期 −30%：此前 strategy.max_drawdown = equal_weight.max_drawdown = −0.01（只看到后面的 −1%）。"""
    tail = [-0.30, 0.05, -0.01, 0.02, 0.01]
    idx = pd.bdate_range("2024-01-02", periods=252 + len(tail))
    df = pd.DataFrame({"date": idx.strftime("%Y-%m-%d"), "A": [0.001] * 252 + tail, "B": [0.0005] * 252 + tail})
    p = tmp_path / "dd_bt.csv"
    df.to_csv(p, index=False)
    out = P.run({"action": "backtest", "file": str(p), "method": "equal", "rebalance": "Q", "lookback": 252,
                 "cost_bps": 0}, tmp_path)
    ref = _dd_indep(tail)  # 两只资产样本外的收益相同：等权组合的收益就是这五个数
    for who in ("strategy", "equal_weight"):
        m = out[who]
        assert m["n_periods"] == 5 and m["max_drawdown"] == pytest.approx(float(ref.min()), abs=1e-12), who
        assert m["calmar"] == pytest.approx(m["annual_return"] / abs(float(ref.min())), rel=1e-12)
        assert m["max_dd_start"] == str(idx[252 + int(ref.argmin())].date())
    assert out["range"] == [str(idx[252].date()), str(idx[-1].date())]


def test_in_sample_and_tail_risk_drawdown_use_the_same_peak():
    """optimize 输出里的 tail_risk.max_drawdown 与 in_sample.max_drawdown 是同一个口径（同一份输出里两个数不能打架）。"""
    R = np.array([[-0.02, 0.0], [0.01, -0.01], [-0.01, 0.02], [0.03, 0.01]])
    w = np.array([0.5, 0.5])
    ref = float(_dd_indep(R @ w).min())
    assert ref == pytest.approx(-0.01, abs=1e-15) and P._max_drawdown_of(R, w) == pytest.approx(ref, abs=1e-15), "开局 −1% 之前不算回撤"
    assert P.metrics(R @ w, 252, 0.0)["max_drawdown"] == pytest.approx(ref, abs=1e-15)


def test_max_dd_start_is_the_peak_day_and_the_trough_is_given_separately():
    """``max_dd_start`` 是回撤的起点（谷底之前净值最高的那一天），谷底另给 ``max_dd_trough``。

    此前 ``max_dd_start`` 写的是谷底日期（``dd.idxmin()``），字段名与内容对不上（2026-12-24 终验复验 F3-libs-N1）。"""
    idx = pd.bdate_range("2023-01-02", periods=40)
    opening = pd.Series([-0.05, -0.04, -0.03, -0.02, -0.01, -0.03] + [0.0] * 34, index=idx)   # 一开局就连跌，谷底在第 6 期
    m = P.metrics(opening, 252)
    assert m["max_dd_start"] == "2023-01-02" and m["max_dd_trough"] == str(idx[5].date())
    pm = PERF.drawdown_metrics(dict(m), opening)
    assert (pm["max_dd_start"], pm["max_dd_trough"]) == ("2023-01-02", str(idx[5].date())), "绩效配方与组合同一个口径"
    rise_then_fall = pd.Series([0.02, 0.03, -0.10, -0.05, 0.0] + [0.0] * 35, index=idx)
    m2 = P.metrics(rise_then_fall, 252)
    assert m2["max_dd_start"] == str(idx[1].date()) and m2["max_dd_trough"] == str(idx[3].date()), "先涨后跌：起点是峰值日"
    assert P.metrics(pd.Series([0.01] * 10, index=pd.RangeIndex(10)), 12)["max_dd_start"] is None, "索引不是日期：两个都留空"
