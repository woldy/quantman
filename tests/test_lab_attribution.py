"""归因三个模块：用**手算得出**的数当真值，不让「跑通」代替「算对」。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
pytest.importorskip("pyarrow")

from quantman.lab import LabError  # noqa: E402
from quantman.lab import attribution as A  # noqa: E402

WP, WB = {"金融": 0.6, "消费": 0.4}, {"金融": 0.5, "消费": 0.5}
RP, RB = {"金融": 0.10, "消费": 0.04}, {"金融": 0.08, "消费": 0.05}


def test_brinson_matches_hand_computed_effects():
    out = A.brinson(WP, WB, RP, RB)
    # 配置 = Σ(wp−wb)·rb = 0.1×0.08 + (−0.1)×0.05 = 0.003
    assert out["allocation"] == pytest.approx(0.003, abs=1e-12)
    # 选股 = Σwb·(rp−rb) = 0.5×0.02 + 0.5×(−0.01) = 0.005
    assert out["selection"] == pytest.approx(0.005, abs=1e-12)
    # 交互 = Σ(wp−wb)(rp−rb) = 0.1×0.02 + (−0.1)(−0.01) = 0.003
    assert out["interaction"] == pytest.approx(0.003, abs=1e-12)
    assert out["excess"] == pytest.approx(0.011, abs=1e-12)
    assert out["residual"] == pytest.approx(0.0, abs=1e-12), "三效应之和必须恒等于超额收益"


def test_brinson_reports_missing_categories_instead_of_guessing():
    out = A.brinson(WP, WB, {"金融": 0.10}, RB)
    assert out["missing"] == ["消费"]
    row = next(x for x in out["by_category"] if x["category"] == "消费")
    assert row["return_p"] == 0.0, "缺的类别按 0 计，但必须点名"


def test_brinson_rejects_empty_and_bad_table():
    with pytest.raises(LabError, match="至少要一个类别"):
        A.brinson({}, {}, {}, {})
    df = pd.DataFrame({"板块": ["a"], "wp": [1.0]})
    with pytest.raises(LabError, match="缺列 'weight_b'"):
        A.brinson_table(df, cat="板块", weight_p="wp", weight_b="weight_b",
                        return_p="rp", return_b="rb")
    with pytest.raises(LabError, match="没有可用行"):
        A.brinson_table(pd.DataFrame({"板块": [None], "wp": [1], "wb": [1], "rp": [0], "rb": [0]}),
                        cat="板块", weight_p="wp", weight_b="wb", return_p="rp", return_b="rb")


def test_brinson_table_reads_long_table():
    df = pd.DataFrame({"板块": ["金融", "消费"], "wp": [0.6, 0.4], "wb": [0.5, 0.5],
                       "rp": [0.10, 0.04], "rb": [0.08, 0.05]})
    out = A.brinson_table(df, cat="板块", weight_p="wp", weight_b="wb", return_p="rp", return_b="rb")
    assert out["allocation"] == pytest.approx(0.003, abs=1e-12)


def test_factor_contrib_recovers_known_alpha_and_beta():
    rng = np.random.default_rng(0)
    f = pd.Series(rng.normal(0.001, 0.01, 300))
    y = 0.001 + 0.8 * f
    out = A.factor_contrib(y, pd.DataFrame({"f": f}))
    assert out["alpha_annual"] == pytest.approx(0.001 * 252, rel=1e-9)
    assert out["factors"][0]["beta"] == pytest.approx(0.8, rel=1e-9)
    assert out["r2"] == pytest.approx(1.0, abs=1e-9), "无噪声时 R² 必须是 1（曾写成恒 0）"
    assert out["factors"][0]["contribution_annual"] == pytest.approx(0.8 * f.mean() * 252, rel=1e-9)


def test_factor_contrib_refuses_short_sample_and_collinear_factors():
    f = pd.DataFrame({"a": np.arange(10, dtype=float), "b": np.arange(10, dtype=float) * 2})
    with pytest.raises(LabError, match="样本太少"):
        A.factor_contrib(pd.Series(np.arange(10, dtype=float)), f)
    big = pd.DataFrame({"a": np.arange(100, dtype=float), "b": np.arange(100, dtype=float) * 2})
    with pytest.raises(LabError, match="回归不可解"):
        A.factor_contrib(pd.Series(np.arange(100, dtype=float)), big)


def test_pnl_by_instrument_splits_realized_and_unrealized():
    trades = pd.DataFrame({"code": ["A", "A", "A"], "qty": [100, -40, 50],
                           "price": [10.0, 12.0, 11.0],
                           "date": pd.to_datetime(["2024-01-01", "2024-02-01", "2024-03-01"])})
    prices = pd.DataFrame({"date": pd.to_datetime(["2024-03-31"]), "A": [13.0]})
    out = A.pnl_by_instrument(trades, prices)
    row = out["by_instrument"][0]
    assert row["realized"] == pytest.approx(40 * (12 - 10)), "先买先配对：40 股赚 2 元"
    assert row["qty_left"] == pytest.approx(110) and row["avg_cost_left"] == pytest.approx(1150 / 110)
    assert row["unrealized"] == pytest.approx(110 * 13 - 1150)
    assert out["total"] == pytest.approx(out["realized"] + out["unrealized"])


def test_pnl_refuses_missing_columns_and_empty_prices():
    with pytest.raises(LabError, match="缺列 'qty'"):
        A.pnl_by_instrument(pd.DataFrame({"code": ["A"], "price": [1]}), pd.DataFrame({"A": [1]}))
    t = pd.DataFrame({"code": ["A"], "qty": [1], "price": [1], "date": ["2024-01-01"]})
    with pytest.raises(LabError, match="价格表为空"):
        A.pnl_by_instrument(t, pd.DataFrame())


def test_run_dispatches_three_actions_and_rejects_unknown():
    from pathlib import Path
    with pytest.raises(LabError, match="action 须是"):
        A.run({}, Path("."))
    out = A.run({"action": "brinson", "weights_p": WP, "weights_b": WB,
                 "returns_p": RP, "returns_b": RB}, Path("."))
    assert out["excess"] == pytest.approx(0.011)
    with pytest.raises(LabError, match="brinson 需要 weights_p"):
        A.run({"action": "brinson"}, Path("."))
