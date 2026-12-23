"""因子诊断：手算真值当裁判（不让「跑通」代替「算对」），外加一条「前视因子在 lag=0 下 IC 虚高」的反向用例。

alphalens-reloaded 的对拍用例只在设了 ALPHALENS_PYTHON（指向装了 alphalens-reloaded 的解释器）时跑——
产品工具是 QuantMan 自己的实现，alphalens 只当独立裁判（docs/libraries.md）。对拍脚本随包分发，
另有一条「安装形态（包目录外没有 tests/）下 cross_check 可用」的冒烟用例。
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
pytest.importorskip("pyarrow")

import quantman  # noqa: E402
from quantman.adapters import alphalens as ADAPTER  # noqa: E402
from quantman.lab import LabError  # noqa: E402
from quantman.lab import factor as FCT  # noqa: E402

XCHECK = ADAPTER.SCRIPT  # 对拍脚本在包内（quantman/adapters/xcheck/），不在这份源码树的 tests/ 里


def _long(df: pd.DataFrame, name: str) -> pd.DataFrame:
    """宽表转长表（缺失行保留——行情比因子多出的那几天，因子留空）。"""
    out = df.stack().rename(name).reset_index()
    out.columns = ["date", "code", name]
    return out


def _write_panel(tmp_path, P: pd.DataFrame, factor: pd.DataFrame, name: str = "panel") -> Path:
    """P / factor 都是宽表（date × code）；写成长表：行情日期全给（因子最后一天之后只有价格、因子留空）。"""
    df = _long(factor.reindex(P.index), "factor").merge(_long(P, "close"), on=["date", "code"], how="left")
    p = tmp_path / f"{name}.csv"
    df.to_csv(p, index=False)
    return p


def _predictive_panel(n_dates: int = 24, n_codes: int = 12, seed: int = 0, extra: int = 3):
    """RN[t] = P(t+1)/P(t) − 1 是已知的「下一期收益」；因子 = RN[t] + 小噪声（只对 lag=0 有预测力）。"""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-02", periods=n_dates + extra)
    codes = [f"S{i:02d}" for i in range(n_codes)]
    RN = pd.DataFrame(rng.normal(0.0003, 0.01, (len(dates) - 1, n_codes)), index=dates[:-1], columns=codes)
    P = 100 * np.vstack([np.ones((1, n_codes)), np.cumprod(1 + RN.to_numpy(), axis=0)])
    P = pd.DataFrame(P, index=dates, columns=codes)
    factor = RN + pd.DataFrame(rng.normal(0, 0.001, RN.shape), index=RN.index, columns=codes)
    return P, factor.iloc[:n_dates]


def test_ic_of_a_rank_factor_is_exactly_one_at_lag0(tmp_path):
    """因子就是下一期收益的秩：lag=0 时逐日 Spearman 恒为 1，均值必须是 1.0（不是「差不多」）。"""
    P, _ = _predictive_panel(n_dates=10)
    # 因子就是「下一期收益」的秩（不带噪声——带噪声的秩与收益的秩会换位，IC 就不是 1）
    f = (P.shift(-1) / P - 1.0).rank(axis=1).iloc[:10]
    p = _write_panel(tmp_path, P, f)
    out = FCT.run({"action": "ic", "file": str(p), "lag": 0, "periods": [1], "min_obs": 5}, tmp_path)
    row = out["ic"][0]
    assert row["ic_mean"] == pytest.approx(1.0, abs=1e-12)
    assert row["ic_std"] == pytest.approx(0.0, abs=1e-12)
    assert row["n_dates"] == 10, "10 个因子日都有下期收益（价格表多备了 3 行）"
    assert out["alignment"]["lag"] == 0 and "lag=0" in out["alignment"]["label"]


def test_ic_counts_only_dates_with_enough_pairs(tmp_path):
    P, factor = _predictive_panel(n_dates=8)
    f = factor.copy()
    f.iloc[-1, 5:] = np.nan  # 最后一天只剩 5 个标的
    f.iloc[-2, 6:] = np.nan  # 倒数第二天只剩 6 个
    p = _write_panel(tmp_path, P, f)
    out = FCT.run({"action": "ic", "file": str(p), "lag": 0, "periods": [1], "min_obs": 6}, tmp_path)
    assert out["ic"][0]["n_dates"] == 7, "min_obs=6：8 个因子里日去掉只剩 5 个标的的最后一天；倒数第二天恰好 6 个，算"


def test_quantile_means_and_long_short_match_hand_computation(tmp_path):
    """每天 4 个标的、因子秩固定、下期收益固定为 [−2%, −1%, +1%, +2%]：分 4 组后各组均值就是这四个数。"""
    dates = pd.bdate_range("2024-01-02", periods=6)
    codes = ["a", "b", "c", "d"]
    RN = pd.DataFrame([[-0.02, -0.01, 0.01, 0.02]] * 5, index=dates[:-1], columns=codes)
    P = pd.DataFrame(100 * np.vstack([np.ones((1, 4)), np.cumprod(1 + RN.to_numpy(), axis=0)]), index=dates, columns=codes)
    factor = pd.DataFrame([[-2.0, -1.0, 1.0, 2.0]] * 5, index=dates[:-1], columns=codes)
    p = _write_panel(tmp_path, P, factor)
    out = FCT.run({"action": "quantile", "file": str(p), "lag": 0, "periods": [1], "quantiles": 4}, tmp_path)
    means = [r["mean_per_period"] for r in out["by_quantile"]]
    # 每天都是同样的四组：均值逐位等于四个数（浮点复利只有 5 天，误差在 1e-15 量级）
    assert means == pytest.approx([-0.02, -0.01, 0.01, 0.02], abs=1e-12)
    assert out["long_short"]["mean_per_period"] == pytest.approx(0.04, abs=1e-12), "多空 = 2% − (−2%)"
    assert out["long_short"]["annual_return"] == pytest.approx(0.04 * 252, abs=1e-9)
    assert out["monotonicity_spearman"] == pytest.approx(1.0)
    assert all(r["mean_names_per_date"] == pytest.approx(1.0) for r in out["by_quantile"])


def test_leaky_factor_scores_high_only_at_lag0(tmp_path):
    """反向用例：因子偷用了下一天收益（P(t+1)/P(t)−1）——lag=0 下 IC=1，lag=1 下塌到噪声水平。"""
    P, _ = _predictive_panel(n_dates=30, n_codes=12, seed=3)
    RN = P.shift(-1) / P - 1.0
    leaky = RN.iloc[:30]
    p = _write_panel(tmp_path, P, leaky)
    out = FCT.run({"action": "summary", "file": str(p), "lag": 1, "periods": [1], "quantiles": 5,
                   "max_shift": 3}, tmp_path)
    ls = out["lag_sensitivity"]
    assert ls["ic_lag0"]["ic_mean"] == pytest.approx(1.0, abs=1e-12), "偷看下一天：lag=0 的 IC 是 1"
    assert abs(ls["ic_lag_used"]["ic_mean"]) < 0.25, "晚一天建仓就只剩噪声"
    assert "两倍以上" in ls["note"] and "信号日收盘才有的信息" in ls["note"], "必须把这件事说出来"
    # 默认 lag=1：同一个偷看的因子，缺省口径下分层多空不该显著
    assert abs(out["quantile"]["long_short"]["mean_per_period"]) < 0.004


def test_default_lag_is_one_and_it_is_echoed(tmp_path):
    P, factor = _predictive_panel(n_dates=20)
    p = _write_panel(tmp_path, P, factor)
    out = FCT.run({"action": "ic", "file": str(p), "periods": [1]}, tmp_path)
    assert out["alignment"]["lag"] == 1, "缺省必须是 lag=1：t 日收盘算因子、t+1 日收盘建仓"
    assert out["alignment"]["label"].endswith("lag=1") and out["alignment"]["input"] == "file: close"


def test_ret_convention_must_be_explicit_and_both_conventions_agree(tmp_path):
    """同一份数据的四种给法（价格、close、ret=prev、ret=next）必须给出同一个 IC。"""
    P, factor = _predictive_panel(n_dates=20)
    base = _write_panel(tmp_path, P, factor)
    RN = P.shift(-1) / P - 1.0
    prev = RN.shift(1)  # pandas pct_change：t−1 → t
    fl = _long(factor.reindex(P.index), "factor")  # 因子最后一天之后只有收益、因子留空
    ref = FCT.run({"action": "ic", "file": str(base), "lag": 1, "periods": [1]}, tmp_path)["ic"][0]
    via_px = FCT.run({"action": "ic", "prices": _wide_csv(tmp_path, P, "prices"),
                      "factor": _wide_csv(tmp_path, factor, "factor"), "lag": 1, "periods": [1]}, tmp_path)["ic"][0]
    assert via_px["ic_mean"] == pytest.approx(ref["ic_mean"], abs=1e-12)
    got = {}
    for col, src, conv in (("ret_next", RN, "next"), ("ret_prev", prev, "prev")):
        p = tmp_path / f"ret_{conv}.csv"
        fl.merge(_long(src, col), on=["date", "code"], how="left").rename(columns={col: "ret"}).to_csv(p, index=False)
        got[conv] = FCT.run({"action": "ic", "file": str(p), "lag": 1, "periods": [1],
                             "ret_convention": conv}, tmp_path)["ic"][0]
        assert got[conv]["ic_mean"] == pytest.approx(ref["ic_mean"], abs=1e-12), f"ret_convention={conv}"
        assert got[conv]["n_dates"] == ref["n_dates"]
    with pytest.raises(LabError, match="ret_convention"):
        FCT.run({"action": "ic", "file": str(tmp_path / "ret_next.csv"), "lag": 1, "periods": [1]}, tmp_path)
    # 把「上一期收益」声明成「下一期收益」：等于拿 P(t)/P(t−1)−1 当 P(t+1)/P(t)−1 用，
    # 配上 lag=1 实际拿因子去对「t → t+1」——答案是 lag=0 的数，不是对齐后的 lag=1
    wrong = FCT.run({"action": "ic", "file": str(tmp_path / "ret_prev.csv"), "lag": 1, "periods": [1],
                     "ret_convention": "next"}, tmp_path)["ic"][0]
    assert abs(wrong["ic_mean"] - got["prev"]["ic_mean"]) > 0.2, "声明错了口径就全错——所以要强制声明"


def _wide_csv(tmp_path, df: pd.DataFrame, name: str) -> str:
    p = tmp_path / f"{name}.csv"
    df.to_csv(p)
    return str(p)


def test_a_gap_inside_the_holding_window_makes_the_forward_return_missing(tmp_path):
    """持有期里缺一天：复利口径记缺失，不拿首尾价格比跳过缺口（那是 alphalens 的口径）——gap_cells 数得出这种格子。"""
    P, _ = _predictive_panel(n_dates=12, extra=8)
    P2 = P.copy()
    P2.iloc[6, 0] = np.nan  # S00 在第 6 天缺行情
    fw = FCT.forward(P2.shift(-1) / P2 - 1.0, lag=2, h=5)
    assert np.isnan(fw.loc[P.index[3], "S00"]), "窗口 [5, 9] 里第 6 天缺 → 记缺失"
    clean = FCT.forward(P.shift(-1) / P - 1.0, 2, 5)
    assert [str(d.date()) for d in P.index[fw["S00"].isna() & clean["S00"].notna()]] == [str(d.date()) for d in P.index[:5]], \
        "缺的一天让两个单期收益为缺失，落在信号日 0–4 的持有窗口里"
    assert float(fw.loc[P.index[5], "S00"]) == pytest.approx(float(clean.loc[P.index[5], "S00"]), rel=1e-12), "窗口不含缺口的日子照常"
    # alphalens 的口径：先 ffill 再取首尾价格比——缺口日照算（信号日 4 的建仓价被填成第 5 天的价），所以是 5 个格子
    assert FCT.gap_cells(P2, 2, 5) == 5 and FCT.gap_cells(P, 2, 5) == 0


def test_forward_return_multi_period_compounds(tmp_path):
    """5 期前瞻收益 = 五个单期收益复利 − 1（与逐期连乘逐位一致）。"""
    P, _ = _predictive_panel(n_dates=12, extra=8)
    RN = P.shift(-1) / P - 1.0
    fw = FCT.forward(RN, lag=2, h=5)
    t = P.index[3]
    expect = float(np.prod(1 + RN.loc[P.index[5]:P.index[9], "S00"].to_numpy()) - 1)
    assert float(fw.loc[t, "S00"]) == pytest.approx(expect, rel=1e-12, abs=1e-15)
    assert np.isnan(fw.loc[P.index[-6], "S00"]), "不够 5 期行情的日子必须是缺失，不能拿残缺窗口凑数"


def test_tied_values_bin_together_and_rank_binning_is_the_escape_hatch():
    dates = pd.bdate_range("2024-01-02", periods=3)
    F = pd.DataFrame([[1.0, 1.0, 1.0, 2.0, 2.0, 2.0]] * 3, index=dates, columns=list("abcdef"))
    Q = FCT.assign_quantiles(F, 2)
    assert Q.iloc[0].tolist() == [1.0, 1.0, 1.0, 2.0, 2.0, 2.0], "并列值落同一组（alphalens 同口径）"
    with pytest.raises(LabError, match="binning=rank"):
        FCT.assign_quantiles(F, 3)
    Qr = FCT.assign_quantiles(F, 3, "rank")
    assert Qr.iloc[0].tolist() == [1.0, 1.0, 2.0, 2.0, 3.0, 3.0], "按秩先到先得：并列值被拆开"
    with pytest.raises(LabError, match="至少 2 组"):
        FCT.assign_quantiles(F, 1)


def test_turnover_counts_new_names_only(tmp_path):
    dates = pd.bdate_range("2024-01-02", periods=4)
    F = pd.DataFrame([[3, 2, 1, 4], [3, 2, 4, 1], [3, 2, 1, 4], [1, 2, 3, 4]], index=dates, columns=list("abcd"), dtype=float)
    Q = FCT.assign_quantiles(F, 2)
    top = FCT.quantile_turnover(Q, 2, 1)
    # 第 2 天：头组 {a,c}，前一天头组 {a,d} → 新进 1 个，占比 1/2
    assert top.iloc[1] == pytest.approx(0.5)
    # 第 3 天：头组 {a,d}，前一天 {a,c} → 新进 1 个，占比 1/2
    assert top.iloc[2] == pytest.approx(0.5)
    # 第 4 天：头组 {c,d}，前一天 {a,d} → 新进 1 个，占比 1/2
    assert top.iloc[3] == pytest.approx(0.5)
    assert np.isnan(top.iloc[0]), "第一天没有「上一期」"
    ra = FCT.rank_autocorr(F, 1)
    assert ra.iloc[1] == pytest.approx(-0.8), "秩 [3,2,4,1] 对 [3,2,1,4] 的 Pearson 相关手算 = −0.8"
    out = FCT.run({"action": "turnover", "file": str(_write_panel(tmp_path, F * 0 + 100, F)), "lag": 0,
                   "quantiles": 2}, tmp_path)
    assert out["top_quantile_turnover"]["mean"] == pytest.approx(0.5)
    # 三天的秩自相关手算：−0.8、−0.8、+0.2 → 均值 −1.4/3
    assert out["rank_autocorrelation"]["mean"] == pytest.approx(-1.4 / 3)


def test_decay_moves_the_factor_back_in_time(tmp_path):
    P, factor = _predictive_panel(n_dates=30, extra=6)
    p = _write_panel(tmp_path, P, factor)
    out = FCT.run({"action": "decay", "file": str(p), "lag": 0, "periods": [1], "max_shift": 2}, tmp_path)
    rows = {r["shift"]: r for r in out["ic_by_shift"]}
    assert rows[0]["ic_mean"] > 0.9, "当期因子预测当期之后的收益"
    assert abs(rows[1]["ic_mean"]) < 0.3 and abs(rows[2]["ic_mean"]) < 0.3, "因子往前挪：信息变旧，预测力消失"
    assert out["half_life_shift"] == 1 and rows[1]["info_age"] == 1


def test_out_files_stay_inside_the_workspace(tmp_path):
    P, factor = _predictive_panel(n_dates=20)
    p = _write_panel(tmp_path, P, factor)
    with pytest.raises(LabError, match="越出研究工作区"):
        FCT.run({"action": "ic", "file": str(p), "lag": 1, "periods": [1], "out": "../escape.csv"}, tmp_path)
    out = FCT.run({"action": "ic", "file": str(p), "lag": 1, "periods": [1, 2], "out": "work/ic.csv"}, tmp_path)
    assert (tmp_path / "work" / "ic.csv").is_file() and out["columns"] == ["ic_1d", "ic_2d"]
    with pytest.raises(LabError, match="action 须是"):
        FCT.run({"action": "nope", "file": str(p)}, tmp_path)
    with pytest.raises(LabError, match="数据要给"):
        FCT.run({"action": "ic"}, tmp_path)
    with pytest.raises(LabError, match="lag 不能为负"):
        FCT.run({"action": "ic", "file": str(p), "lag": -1}, tmp_path)


def _xcheck_python() -> str | None:
    return os.environ.get("ALPHALENS_PYTHON") or None


@pytest.mark.skipif(_xcheck_python() is None, reason="设 ALPHALENS_PYTHON 指向装了 alphalens-reloaded 的解释器才做对拍")
@pytest.mark.parametrize("lag", [0, 1])
def test_cross_check_with_alphalens(tmp_path, lag):
    """独立裁判：IC、分层均值、秩自相关、换手与 alphalens-reloaded 逐项对上（lag=L 对应 alphalens 的 prices.shift(-L)）。"""
    P, factor = _predictive_panel(n_dates=40, n_codes=20, seed=5, extra=6)
    P.index.name = "date"
    px = _wide_csv(tmp_path, P, "prices")
    fl = tmp_path / "factor.csv"
    fd = _long(factor, "factor")
    fd.to_csv(fl, index=False)
    spec = json.dumps({"prices": px, "factor": str(fl), "lag": lag, "periods": [1, 5], "quantiles": 5})
    proc = subprocess.run([_xcheck_python(), str(XCHECK), spec], capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-2000:]
    ref = json.loads(proc.stdout.strip().splitlines()[-1])
    ours_ic = FCT.run({"action": "ic", "prices": px, "factor": str(fl), "lag": lag, "periods": [1, 5]}, tmp_path)
    for row in ours_ic["ic"]:
        h = f"{row['period']}D"  # alphalens 给前瞻收益列起名「1D」「5D」
        assert row["ic_mean"] == pytest.approx(ref["ic_mean"][h], abs=1e-10), f"IC（持有 {h} 期）与 alphalens 不一致"
        assert row["n_dates"] == ref["ic_n"][h], "有效日期数必须一致（缺口的处理口径相同）"
    ours_q = FCT.run({"action": "quantile", "prices": px, "factor": str(fl), "lag": lag, "periods": [1],
                      "quantiles": 5}, tmp_path)
    for row in ours_q["by_quantile"]:
        k = str(row["quantile"])
        assert row["mean_per_period"] == pytest.approx(ref["quantile_mean"][k], abs=1e-12), f"第 {k} 组均值"
    ours_t = FCT.run({"action": "turnover", "prices": px, "factor": str(fl), "lag": lag, "quantiles": 5}, tmp_path)
    assert ours_t["rank_autocorrelation"]["mean"] == pytest.approx(ref["rank_autocorr_mean"], abs=1e-10)
    assert all(v["max_abs_diff"] < 1e-10 and v["n_dates_diff_over_1e-10"] == 0 for v in ref["ic_daily_max_abs_diff"].values()), \
        "无缺口的数据：逐日 IC 也逐位一致"
    cc = FCT.run({"action": "cross_check", "prices": px, "factor": str(fl), "lag": lag, "periods": [1, 5], "quantiles": 5}, tmp_path)
    assert cc["status"] == "match" and cc["likely_cause"] is None and cc["gap_cells_by_period"] == {1: 0, 5: 0}
    assert max(v["max_abs_diff"] for v in cc["ic_daily_max_abs_diff"].values()) < 1e-10
    assert ours_t["top_quantile_turnover"]["mean"] == pytest.approx(ref["turnover_top_mean"], abs=1e-10)
    assert ours_t["bottom_quantile_turnover"]["mean"] == pytest.approx(ref["turnover_bottom_mean"], abs=1e-10)


def test_cross_check_script_ships_inside_the_package():
    """对拍脚本随包分发：pip / wheel 安装形态没有源码树的 tests/，脚本必须在 quantman/ 里。

    修前固定去找 <包>/../../tests/xcheck_alphalens_factor.py——装出来的包里永远是「对拍脚本不在源码树里」。
    """
    pkg = Path(quantman.__file__).resolve().parent
    assert ADAPTER.SCRIPT == pkg / "adapters" / "xcheck" / "xcheck_alphalens_factor.py" and ADAPTER.SCRIPT.is_file()
    # 脚本按路径在别的解释器里执行：不带 -P 时 sys.path[0] 是它所在的目录，同目录若有 alphalens.py（QuantMan 的适配器）
    # 会抢在真正的 alphalens 包前面——所以它单独占一个目录
    assert sorted(p.name for p in ADAPTER.SCRIPT.parent.iterdir() if p.suffix == ".py") == [
        "__init__.py", "xcheck_alphalens_factor.py"]
    tree = ast.parse(ADAPTER.SCRIPT.read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {str(n.module).split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "quantman" not in mods, "跑它的解释器里不一定装了 QuantMan：脚本只能依赖 alphalens / numpy / pandas"


@pytest.mark.skipif(importlib.util.find_spec("alphalens") is None, reason="当前解释器装了 alphalens-reloaded 才做安装形态的对拍")
def test_cross_check_works_from_an_installed_package_that_has_no_tests_dir(tmp_path):
    """安装形态的冒烟：只把 quantman/ 这个包目录拷到一个「site-packages」里（没有 tests/、没有源码树），
    从别的工作目录起子进程做 cross_check——必须出结果，而不是「对拍脚本不在源码树里」。"""
    site = tmp_path / "site-packages"
    shutil.copytree(Path(quantman.__file__).resolve().parent, site / "quantman",
                    ignore=shutil.ignore_patterns("__pycache__", "static"))
    assert not (site / "tests").exists() and not (site / "quantman" / "tests").exists()
    P, factor = _predictive_panel(n_dates=40, n_codes=20, seed=5, extra=6)
    P.index.name = "date"
    px, fl = _wide_csv(tmp_path, P, "prices"), tmp_path / "factor.csv"
    _long(factor, "factor").to_csv(fl, index=False)
    code = """
import json, sys, quantman
from quantman.adapters import alphalens
from quantman.lab import factor
out = factor.run({"action": "cross_check", "prices": sys.argv[1], "factor": sys.argv[2], "lag": 1,
                  "periods": [1, 5], "quantiles": 5}, sys.argv[3])
print(json.dumps({"pkg": quantman.__file__, "status": out["status"], "diff": out["max_abs_diff"],
                  "script": str(alphalens.SCRIPT)}))
"""
    work = tmp_path / "work"
    work.mkdir()
    env = {**os.environ, "PYTHONPATH": str(site), "ALPHALENS_PYTHON": sys.executable, "MPLBACKEND": "Agg",
           "QUANTMAN_HOME": str(tmp_path / "root"), "HELMOPC_WEBUI_HOME": str(tmp_path / "webui")}
    proc = subprocess.run([sys.executable, "-P", "-c", code, str(px), str(fl), str(work)], capture_output=True, text=True,
                          timeout=300, check=False, env=env, cwd=work)
    assert proc.returncode == 0, proc.stderr[-2000:]
    got = json.loads(proc.stdout.strip().splitlines()[-1])
    assert got["pkg"].startswith(str(site)), "被测的必须是拷出去的那一份包，不是工作树里的"
    assert Path(got["script"]).is_relative_to(site) and got["status"] == "match", got
    assert got["diff"]["ic"] < 1e-10 and got["diff"]["quantile_mean"] < 1e-12, got
