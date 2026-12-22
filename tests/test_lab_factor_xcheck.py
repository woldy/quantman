"""2026-12-22 第二轮数值配方复查：factor cross_check 与 alphalens 的逐日对拍（D12-06 日期键、D5-02 末尾覆盖）。

D12-06：真实行情导出的日期带收盘时刻（16:00:00），逐日 IC 的日期键全对不上（只在一侧有值的日期 = 全部日期、
max_abs_diff 为 null），汇总数却 match。D5-02：价格表比因子表多出的天数少于 lag + 最大持有期时报 differences、
likely_cause 却是 null，而共同日期上逐日一致。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("numpy")
pytest.importorskip("alphalens")

from quantman.lab import factor as FCT  # noqa: E402


def _write(tmp_path, n_days: int, factor_days: int, at_close: str | bool = False, n_codes: int = 8):
    """宽表价格（n_days 天）+ 长表因子（前 factor_days 天）。

    at_close 是真实行情导出的两种日期写法，**两张表都带上**（只给因子表带，价格表那一头的归一就没被测到）：
    "stamp"：两张表都写 16:00 收盘时间戳；"tz"：价格表写 +08:00 时区的时间戳、因子表写无时区的 16:00。
    """
    rng = np.random.default_rng(11)
    days = pd.bdate_range("2024-01-02", periods=n_days)
    codes = [f"S{i}" for i in range(n_codes)]
    close = pd.DataFrame(100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, (n_days, n_codes)), axis=0)), index=days, columns=codes)
    factor = rng.normal(0, 1, n_days * n_codes)
    stamp = days + pd.Timedelta(hours=16) if at_close else days
    px, fl = tmp_path / "px.csv", tmp_path / "f.csv"
    tmp_path.mkdir(parents=True, exist_ok=True)
    close.index = stamp.tz_localize("Asia/Shanghai") if at_close == "tz" else stamp
    close.index.name = "date"
    close.to_csv(px)
    pd.DataFrame({"date": np.repeat(stamp.strftime("%Y-%m-%d %H:%M:%S" if at_close else "%Y-%m-%d"), n_codes),
                  "code": np.tile(codes, n_days),
                  "factor": factor}).iloc[: factor_days * n_codes].to_csv(fl, index=False)
    return px, fl


@pytest.mark.parametrize("at_close", ["stamp", "tz"])
def test_daily_ic_dates_line_up_when_the_files_carry_a_closing_timestamp(tmp_path, at_close):
    px, fl = _write(tmp_path, n_days=300, factor_days=297, at_close=at_close)
    out = FCT.run({"action": "cross_check", "prices": str(px), "factor": str(fl), "lag": 1, "periods": [1], "quantiles": 5},
                  tmp_path)
    daily = out["ic_daily_max_abs_diff"]["1D"]
    assert daily["max_abs_diff"] is not None and daily["max_abs_diff"] <= 1e-10, daily
    assert daily["only_ours"] == 0 and daily["only_ref"] == 0, "此前 only_ours = only_ref = 全部日期"
    assert out["status"] == "match" and "日期键对不上" not in out["note"]
    assert out["alignment"]["n_dates"] == 297 and out["alignment"]["range"] == ["2024-01-02", "2025-02-19"]


def test_short_price_tail_is_explained_instead_of_a_causeless_differences(tmp_path):
    px, fl = _write(tmp_path, n_days=70, factor_days=67)  # 价格只比因子多 3 天 < lag 1 + 最大持有期 5
    out = FCT.run({"action": "cross_check", "prices": str(px), "factor": str(fl), "lag": 1, "periods": [1, 5], "quantiles": 5},
                  tmp_path)
    assert out["status"] == "differences" and sum(out["gap_cells_by_period"].values()) == 0
    assert out["likely_cause"] and "日期集合不同、共同日期上逐日一致" in out["likely_cause"], out["likely_cause"]
    assert "6 个交易日" in out["likely_cause"]
    assert all((d["max_abs_diff"] or 0.0) <= 1e-10 for d in out["ic_daily_max_abs_diff"].values())
    # 价格表多备出 lag + 最大持有期：逐项对上，不再报 differences
    px2, _ = _write(tmp_path / "long", n_days=80, factor_days=67)
    good = FCT.run({"action": "cross_check", "prices": str(px2), "factor": str(fl), "lag": 1, "periods": [1, 5],
                    "quantiles": 5}, tmp_path)
    assert good["status"] == "match" and good["likely_cause"] is None, good["differences"]
