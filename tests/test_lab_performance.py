"""绩效与对拍：两种 Sortino 的手算真值、empyrical / quantstats 两个独立裁判、tearsheet 自包含。"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
pytest.importorskip("pyarrow")

from quantman.lab import LabError  # noqa: E402
from quantman.lab import performance as P  # noqa: E402
from quantman.lab.portfolio import metrics  # noqa: E402

# 四期收益：均值 0.03；标准下行偏差 = sqrt((0.04² + 0.02²) / 4) × sqrt(4) = 0.0447214
# 负收益子集的样本标准差 = std([−0.04, −0.02], ddof=1) × sqrt(4) = 0.0282843
FOUR = [0.10, -0.04, 0.08, -0.02]
R4 = pd.Series(FOUR, index=pd.date_range("2024-03-31", periods=4, freq="QE"))


def test_two_sortino_definitions_match_hand_computation():
    dd = P.downside_deviation(R4, 0.0, 4)
    assert dd == pytest.approx(math.sqrt((0.04 ** 2 + 0.02 ** 2) / 4) * 2, rel=1e-12)
    assert P.sortino_ddr(R4, 0.0, 4) == pytest.approx(0.12 / dd, rel=1e-12), "年化超额 0.03×4 / 标准下行偏差"
    assert P.sortino_ddr(R4, 0.0, 4) == pytest.approx(2.68328, rel=1e-5)
    legacy = metrics(R4, 4, 0.0)["sortino"]
    assert legacy == pytest.approx(0.12 / (0.0141421356 * 2), rel=1e-6), "旧口径：负收益子集样本标准差"
    assert legacy == pytest.approx(4.24264, rel=1e-5)
    # 年化超额扣掉无风险利率：rf=8% → 每期目标 2%；超额均值 1%；下行偏差按目标 2% 重算
    dd_rf = math.sqrt((0.06 ** 2 + 0.04 ** 2) / 4) * 2
    assert P.downside_deviation(R4, 0.02, 4) == pytest.approx(dd_rf, rel=1e-12)
    assert P.sortino_ddr(R4, 0.08, 4) == pytest.approx(0.04 / dd_rf, rel=1e-12)


def _series(seed: int, n: int = 504, drift: float = 0.0005, vol: float = 0.01) -> pd.Series:
    return pd.Series(np.random.default_rng(seed).normal(drift, vol, n),
                     index=pd.bdate_range("2024-01-02", periods=n))


def _write(tmp_path, df: pd.DataFrame, name: str = "rets.csv") -> str:
    p = tmp_path / name
    df.to_csv(p, index_label="date")
    return str(p)


def test_date_column_parses_as_iso8601_and_rejects_other_writings(tmp_path):
    """日期列按 ISO 8601 一次解析，不走 pandas 的「逐个猜格式」回退（pandas 3 起每读一次净值文件告警一次；
    同一列里两种写法还会被猜成两个口径）。不是 ISO 写法就明说怎么改。2026-12-22 全量测试里每次读文件都出 UserWarning。"""
    import warnings

    df = pd.DataFrame({"date": ["2024-01-02", "2024-01-03 00:00:00", "2024-01-04"], "a": [0.01, -0.02, 0.03]})
    f = tmp_path / "iso.csv"
    df.to_csv(f, index=False)
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        warnings.simplefilter("error", FutureWarning)
        out = P.run({"action": "stats", "file": str(f), "periods_per_year": 252}, tmp_path)
    assert list(out["strategies"]) == ["a"]
    bad = tmp_path / "bad.csv"
    pd.DataFrame({"date": ["31/01/2019", "01/02/2019"], "a": [0.01, 0.02]}).to_csv(bad, index=False)
    with pytest.raises(LabError, match="ISO 8601"):
        P.load_returns({"file": str(bad), "periods_per_year": 252}, tmp_path)


def test_cross_check_matches_empyrical_on_three_series(tmp_path):
    pytest.importorskip("empyrical")
    cols = {"mixed": _series(1), "all_up": pd.Series(np.abs(_series(2)) + 0.0005, index=_series(2).index),
            "volatile": _series(3, drift=0.0, vol=0.05)}
    df = pd.DataFrame(cols)
    out = P.run({"action": "stats", "file": _write(tmp_path, df), "rf": 0.02}, tmp_path)
    for name, cc in out["cross_check"].items():
        if name == "all_up":
            # 全程上涨：最大回撤为 0，卡玛 / 索提诺没有定义（裁判给的是非有限数）——状态不记 match，其余指标照样逐项对上
            assert cc["status"] == "undefined" and {d["metric"] for d in cc["differences"]} == {"calmar", "sortino_ddr"}
        else:
            assert cc["status"] == "match", (name, cc["differences"])
        assert cc["engine"] == "empyrical-reloaded" and cc["engine_version"]
        assert cc["max_abs_diff"] < 1e-8, f"{name}：夏普 / 年化 / 波动 / 回撤 / 卡玛 / 标准索提诺逐项对上"
        assert cc["sortino_legacy_vs_ddr"]["ours_legacy"] == pytest.approx(out["strategies"][name]["sortino"])
    # 口径没对齐就该报出来：把 rf 传错（按年化当逐期）夏普必然对不上
    r = cols["mixed"]
    ours = metrics(r, 252, 0.0)
    ours["sortino_ddr"] = P.sortino_ddr(r, 0.0, 252)
    bad = P.cross_check(r, ours, 0.02, 252)
    assert bad["status"] == "differences" and {"sharpe", "sortino_ddr"} <= {d["metric"] for d in bad["differences"]}


def test_cross_check_says_so_when_the_referee_is_missing(monkeypatch):
    monkeypatch.setattr(P, "_empyrical_available", lambda: False)
    r = _series(9)
    cc = P.cross_check(r, metrics(r, 252, 0.0), 0.0, 252)
    assert cc["status"] == "unavailable" and "lab-perf" in cc["note"]
    assert "empyrical" not in cc


def test_stats_reads_nav_and_infers_monthly_frequency(tmp_path):
    nav = pd.DataFrame({"strategy": [100.0, 101.0, 99.0, 102.0]},
                       index=pd.date_range("2024-01-31", periods=4, freq="ME"))
    out = P.run({"action": "stats", "file": _write(tmp_path, nav, "nav.csv"), "nav": True}, tmp_path)
    a = out["alignment"]
    assert a["input"] == "nav" and a["n_periods"] == 3 and a["periods_per_year"] == 12
    assert a["periods_per_year_inferred"] is True, "月度净值不指定年化因子也必须推断成 12，不能回落 252 算出十倍年化"
    m = out["strategies"]["strategy"]
    assert m["total_return"] == pytest.approx(0.02, abs=1e-12)
    assert m["annual_return"] == pytest.approx(1.02 ** 4 - 1, abs=1e-12), "净值^(12/3) − 1"
    assert m["max_drawdown"] == pytest.approx(0.99 / 1.01 - 1, abs=1e-12)
    assert m["n_periods"] == 3 and out["cross_check"]["strategy"]["status"] in ("match", "unavailable")


def test_stats_reports_excess_against_a_benchmark_and_rejects_bad_input(tmp_path):
    df = pd.DataFrame({"s": _series(4), "b": _series(5)})
    out = P.run({"action": "stats", "file": _write(tmp_path, df), "benchmark": "b", "cross_check": False}, tmp_path)
    assert "excess_vs_b" in out["strategies"]["s"] and "excess_vs_b" not in out["strategies"]["b"]
    with pytest.raises(LabError, match="benchmark"):
        P.run({"action": "stats", "file": _write(tmp_path, df), "benchmark": "nope"}, tmp_path)
    with pytest.raises(LabError, match="没有这些列"):
        P.run({"action": "stats", "file": _write(tmp_path, df), "column": "nope"}, tmp_path)
    bad_nav = pd.DataFrame({"x": [1.0, -2.0, 3.0]}, index=pd.bdate_range("2024-01-02", periods=3))
    with pytest.raises(LabError, match="非正数"):
        P.run({"action": "stats", "file": _write(tmp_path, bad_nav, "bad.csv"), "nav": True}, tmp_path)
    # 没有日期列又不给年化因子：不能悄悄回落 252
    nodate = tmp_path / "nodate.csv"
    pd.DataFrame({"x": [0.01, 0.02, -0.01]}).to_csv(nodate, index=False)
    with pytest.raises(LabError, match="没有日期列"):
        P.run({"action": "stats", "file": str(nodate)}, tmp_path)
    ok = P.run({"action": "stats", "file": str(nodate), "periods_per_year": 12, "cross_check": False}, tmp_path)
    assert ok["alignment"]["periods_per_year"] == 12 and ok["alignment"]["range"] is None
    with pytest.raises(LabError, match="日期列不是 ISO 8601 写法"):
        bad_date = tmp_path / "bad_date.csv"
        pd.DataFrame({"date": ["x", "y", "z"], "r": [0.1, 0.2, 0.3]}).to_csv(bad_date, index=False)
        P.run({"action": "stats", "file": str(bad_date)}, tmp_path)
    with pytest.raises(LabError, match="日期列是整数"):
        bad_int = tmp_path / "bad_int.csv"
        pd.DataFrame({"date": [0, 1, 2], "r": [0.1, 0.2, 0.3]}).to_csv(bad_int, index=False)
        P.run({"action": "stats", "file": str(bad_int)}, tmp_path)
    with pytest.raises(LabError, match="要给 file"):
        P.run({"action": "stats"}, tmp_path)
    with pytest.raises(LabError, match="action 须是"):
        P.run({"action": "nope", "file": _write(tmp_path, df)}, tmp_path)


def test_tearsheet_is_self_contained(tmp_path):
    df = pd.DataFrame({"策略A": _series(6), "策略B": _series(7, vol=0.02)})
    p = _write(tmp_path, df)
    with pytest.raises(LabError, match="需要 out"):
        P.run({"action": "tearsheet", "file": p}, tmp_path)
    with pytest.raises(LabError, match="越出研究工作区"):
        P.run({"action": "tearsheet", "file": p, "out": "../x.html"}, tmp_path)
    out = P.run({"action": "tearsheet", "file": p, "out": "work/tearsheet.html", "title": "对拍<样例>"}, tmp_path)
    text = (tmp_path / "work" / "tearsheet.html").read_text(encoding="utf-8")
    assert out["engine"] == "quantman" and out["bytes"] == len(text.encode("utf-8")) > 5000
    assert "<script" not in text and "<link" not in text and "cdn" not in text.lower(), "自包含：不引外部脚本与样式"
    assert 'src="http' not in text and "<img" not in text
    assert text.count("<svg") == 2 and text.count("<path") == 4, "净值与回撤两张图，各两条曲线"
    assert "策略A" in text and "策略B" in text and "对拍&lt;样例&gt;" in text, "标题要做 HTML 转义"
    assert "月度收益：策略A" in text and "年化因子 252" in text
    assert set(out["strategies"]) == {"策略A", "策略B"} and "sortino_ddr" in out["strategies"]["策略A"]


def _qs_python() -> str | None:
    env = os.environ.get("QUANTSTATS_PYTHON")
    if env:
        return env
    try:
        import quantstats  # noqa: F401
    except ImportError:
        return None
    return sys.executable


@pytest.mark.skipif(_qs_python() is None, reason="没有装 quantstats 的解释器（设 QUANTSTATS_PYTHON）就不做这一项对拍")
def test_quantstats_report_and_its_numbers(tmp_path, monkeypatch):
    from quantman.adapters import quantstats as QSA

    r = _series(8)
    df = pd.DataFrame({"s": r})
    p = _write(tmp_path, df)
    monkeypatch.setenv("QUANTSTATS_PYTHON", _qs_python())
    ok, py = QSA.resolved()
    assert ok and py == _qs_python(), "体检与执行看同一个解释器"
    out = P.run({"action": "tearsheet", "engine": "quantstats", "file": p, "out": "work/qs.html",
                 "title": "裁判"}, tmp_path)
    text = (tmp_path / "work" / "qs.html").read_text(encoding="utf-8")
    assert out["engine"] == "quantstats" and out["engine_version"] and text
    assert '<script src="http' not in text and "cdn.plot.ly" not in text, "quantstats 0.0.86 的报表是内联 SVG，无外链脚本"
    assert not (tmp_path / ".perf").exists(), "临时收益文件与它的目录用完即删"
    # 数值裁判：quantstats 的夏普 / 最大回撤 / CAGR / 标准索提诺与自有口径逐项对上
    res = QSA.report(p, tmp_path / "qs2.html", title="x", periods_per_year=252, rf=0.0, timeout=300)
    assert res.returncode == 0 and res.metrics and res.version
    m = metrics(r, 252, 0.0)
    assert res.metrics["sharpe"] == pytest.approx(m["sharpe"], abs=1e-8)
    assert res.metrics["max_drawdown"] == pytest.approx(m["max_drawdown"], abs=1e-8)
    assert res.metrics["cagr"] == pytest.approx(m["annual_return"], abs=1e-8), "quantstats 的 CAGR 也按期数折年"
    assert res.metrics["sortino"] == pytest.approx(P.sortino_ddr(r, 0.0, 252), abs=1e-8), \
        "quantstats 的索提诺用的是标准下行偏差（分母为全部期数），与旧口径的 sortino 不同"
    vol = res.metrics["volatility_annual"]
    assert isinstance(vol, float) and vol == pytest.approx(m["annual_volatility"], abs=1e-8), \
        "年化波动此前给 quantstats 的 volatility() 传了它不认的 rf=，回的是错误串（2026-12-24 终验复验 F3-libs-N6）"


def test_adapter_resolves_interpreter_in_order_and_fails_loudly(tmp_path, monkeypatch):
    from quantman.adapters import quantstats as QSA

    monkeypatch.setenv("QUANTSTATS_PYTHON", "/env/python")
    assert QSA.python_bin("/explicit/python") == "/explicit/python" and QSA.python_bin() == "/env/python"
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("QUANTSTATS_PYTHON", str(fake))
    assert QSA.resolved() == (True, str(fake))
    fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    assert QSA.resolved() == (False, str(fake))
    monkeypatch.delenv("QUANTSTATS_PYTHON")
    monkeypatch.setattr(QSA, "python_bin", lambda explicit=None: explicit)
    with pytest.raises(FileNotFoundError, match="QUANTSTATS_PYTHON"):
        QSA.report("x.csv", tmp_path / "o.html", python=None)
    res = QSA.report("x.csv", tmp_path / "o.html", python=sys.executable, timeout=60)
    assert res.returncode != 0 and res.metrics == {}, "解释器里没有 quantstats：退出码非 0，不编指标"


def test_cli_entry_runs_the_recipe_in_a_subprocess(tmp_path):
    """``python -m quantman.lab performance`` 这条真入口（JSON 进 JSON 出）走一遍。"""
    df = pd.DataFrame({"s": _series(10, n=60)})
    p = _write(tmp_path, df)
    pin, pout = tmp_path / "p.json", tmp_path / "o.json"
    pin.write_text(json.dumps({"action": "stats", "file": p, "cross_check": False}), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "quantman.lab", "performance", "--params", str(pin), "--out", str(pout)],
                          capture_output=True, text=True, cwd=tmp_path, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-1500:]
    data = json.loads(pout.read_text(encoding="utf-8"))
    assert data["strategies"]["s"]["n_periods"] == 60 and data["alignment"]["periods_per_year"] == 252


# ------------------------------------------------------------------ 2026-12-22 净室复查：回撤含起点净值、非有限数
def test_max_drawdown_counts_the_starting_nav_as_a_peak(tmp_path):
    """开局亏损也是回撤：收益 [−5%, +1%, −2%] 此前报 −2.0%，empyrical 报 −5.97%。"""
    r = pd.Series([-0.05, 0.01, -0.02], index=pd.bdate_range("2024-01-02", periods=3))
    nav = np.cumprod(1 + r.to_numpy())
    dd_ref = nav / np.maximum.accumulate(np.r_[1.0, nav])[1:] - 1.0  # 独立实现：历史最高含起点 1.0
    assert dd_ref.tolist() == pytest.approx([-0.05, -0.0405, -0.05969], abs=1e-12)
    m = P.drawdown_metrics(metrics(r, 252, 0.0), r)
    assert m["max_drawdown"] == pytest.approx(float(dd_ref.min()), abs=1e-12)
    assert m["calmar"] == pytest.approx(m["annual_return"] / abs(float(dd_ref.min())), rel=1e-12)
    # 回撤的起点是峰值日（开局就连亏：峰值是起点净值，记第一天），谷底另给 max_dd_trough——
    # 此前 max_dd_start 写的是谷底日期（2026-12-24 终验复验 F3-libs-N1）
    assert m["max_dd_start"] == "2024-01-02" and m["max_dd_trough"] == str(r.index[dd_ref.argmin()].date())
    pytest.importorskip("empyrical")
    import empyrical

    assert m["max_drawdown"] == pytest.approx(float(empyrical.max_drawdown(r)), abs=1e-12)
    assert m["calmar"] == pytest.approx(float(empyrical.calmar_ratio(r, annualization=252)), abs=1e-12)
    # 走完整配方：开局连跌、此后一路缓涨（后面没有比开局更深的回撤）——开局这段亏损就是最大回撤，
    # 与裁判逐项对上（此前 max_drawdown / calmar 两项 differences）。旧口径（峰值不含起点 1.0）报的是第三期那 −2%，
    # 两者确实不同——这条序列踩中了缺陷（净室 D5-01 的「趋势」序列换到这份实现后最深回撤不在开局，换掉）
    trend = pd.Series([-0.05, 0.01, -0.02] + [0.0006, 0.0002, 0.0009, 0.0004] * 64,
                      index=pd.bdate_range("2024-01-02", periods=3 + 256), name="trend")
    out = P.run({"action": "stats", "file": _write(tmp_path, trend.to_frame(), "trend.csv"), "rf": 0.02}, tmp_path)
    cc = out["cross_check"]["trend"]
    assert cc["status"] == "match" and cc["differences"] == [], cc
    m = out["strategies"]["trend"]
    assert m["max_drawdown"] == pytest.approx(float(empyrical.max_drawdown(trend)), abs=1e-12)
    assert m["max_drawdown"] == pytest.approx(-0.05969, abs=1e-6), "开局这段亏损就是最大回撤"
    assert m["max_dd_start"] == "2024-01-02" and m["max_dd_trough"] == "2024-01-04", "起点是峰值日（开局＝起点净值），谷底是第三期"
    assert metrics(trend, 252, 0.02)["max_drawdown"] == pytest.approx(-0.05969, abs=1e-6), \
        "portfolio.metrics 也含起点净值 1.0 了（D12-01 下沉）：旧口径报的是第三期那 −2%"
    html = P.run({"action": "tearsheet", "file": str(tmp_path / "trend.csv"), "out": "t.html"}, tmp_path)
    assert html["strategies"]["trend"]["max_drawdown"] == pytest.approx(m["max_drawdown"], abs=1e-12)


def test_non_finite_values_become_null_and_the_verdict_is_never_match(tmp_path):
    """常数序列：裁判的夏普是 Infinity、卡玛是 NaN（净室 D5-08）。JSON 里不许出现这两个字面量，对拍不许报 match。"""
    pytest.importorskip("empyrical")
    import empyrical

    flat = _series(30, n=250)
    flat[:] = 0.0004
    out = P.run({"action": "stats", "file": _write(tmp_path, flat.rename("flat").to_frame(), "flat.csv")}, tmp_path)
    assert out["strategies"]["flat"]["sharpe"] is None and out["strategies"]["flat"]["annual_volatility"] == 0.0
    cc = out["cross_check"]["flat"]
    assert not math.isfinite(float(empyrical.sharpe_ratio(flat))), "前提：裁判在这条序列上给的夏普本来就不是有限数"
    assert cc["status"] == "undefined" and cc["empyrical"]["sharpe"] is None
    assert cc["non_finite"]["sharpe"]["empyrical"] in ("Infinity", "-Infinity", "NaN") and cc["non_finite"]["sharpe"]["ours"] is None
    assert cc["differences"] and all(d["kind"] == "non_finite" for d in cc["differences"])
    json.dumps(cc, allow_nan=False)  # 对拍结果本身不许带 NaN / Infinity（否则这里抛 ValueError）
    # 真正的出口是数值栈入口（命令行 / 工具都走它）：整段结果里没有 NaN / Infinity 字面量，位置记在 non_finite
    from quantman.lab.__main__ import main

    pin, pout = tmp_path / "p.json", tmp_path / "o.json"
    pin.write_text(json.dumps({"action": "stats", "file": str(tmp_path / "flat.csv")}), encoding="utf-8")
    assert main(["performance", "--params", str(pin), "--out", str(pout)]) == 0
    data = json.loads(pout.read_text(encoding="utf-8"), parse_constant=_reject_constant)
    assert data["cross_check"]["flat"]["status"] == "undefined"
    assert any(x.startswith("strategies.flat.") for x in data["non_finite"]["values"])


def _reject_constant(name):
    raise ValueError(f"不是合法 JSON 数值: {name}")
