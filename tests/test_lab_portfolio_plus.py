"""组合扩展：CVaR / CDaR / 最大回撤 / 鲁棒 / 持仓只数 / 嵌套走样本外。

手算真值当裁判；skfolio（BSD-3）当独立裁判——同一问题两边都解出来比目标值。
"""
from __future__ import annotations

import math
import sys

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
pytest.importorskip("pyarrow")

from quantman.lab import LabError  # noqa: E402
from quantman.lab import portfolio as P  # noqa: E402


def _cvar_two_assets() -> np.ndarray:
    """A：8 天 +1%、2 天 −10%；B：8 天 +1%、2 天 −6%（坏日子错开）。β=0.8、T=10 → 最差 2 天的平均损失。"""
    rA = np.array([-0.10, -0.10] + [0.01] * 8)
    rB = np.array([0.01, 0.01, -0.06, -0.06] + [0.01] * 6)
    return np.column_stack([rA, rB])


def test_min_cvar_matches_hand_computed_interior_solution():
    R = _cvar_two_assets()
    # 权重 x 给 A（A 的坏日子里 B 是 +1%）：最差 2 天的损失 = max(0.11x − 0.01, 0.06 − 0.07x)
    # 两者相等处最优：0.18x = 0.07 → x = 7/18；CVaR* = 0.11·(7/18) − 0.01 = 0.032778
    x = 0.07 / 0.18
    w, note = P.cvar_weights(R, beta=0.8)
    assert w == pytest.approx([x, 1 - x], abs=1e-5), note
    assert P._cvar_of(R, w, 0.8) == pytest.approx(0.11 * x - 0.01, abs=1e-6)
    assert "线性规划" in note


def test_min_cvar_highs_fallback_gives_the_same_answer(monkeypatch):
    monkeypatch.setitem(sys.modules, "cvxpy", None)  # 装作没装 cvxpy：走 scipy 的 HiGHS
    R = _cvar_two_assets()
    w, note = P.cvar_weights(R, beta=0.8)
    assert note.endswith("HiGHS 精确解（未装 cvxpy）") and w == pytest.approx([0.07 / 0.18, 1 - 0.07 / 0.18], abs=1e-6)
    w_cd, note_cd = P.cdar_weights(np.random.default_rng(1).normal(0.0002, 0.01, (80, 3)), beta=0.9)
    assert note_cd.endswith("HiGHS 精确解（未装 cvxpy）"), "CDaR 的 HiGHS 分支也要能跑"
    assert abs(w_cd.sum() - 1) < 1e-6 and (w_cd >= -1e-9).all()


def test_cdar_measures_drawdown_from_the_peak_not_loss_since_inception():
    """单资产、单调上涨：从起点算的「累计损失」是负数，回撤是 0——CDaR 必须是后者。

    实跑教训：最初的实现套用了「累计收益的 CVaR」，在这条序列上给出负的 CDaR（像没有风险）。
    """
    up = np.array([[0.001], [0.002], [0.001], [-0.0005], [0.001], [0.002]])
    w = np.array([1.0])
    assert P._cdar_of(up, w, 0.5) == pytest.approx(0.0005 / 3, abs=1e-15), "最差一半的回撤 = [0.0005, 0, 0] 的均值"
    # 有一个 2% 的回撤：最差 1/3 的平均 = 0.02
    dd = np.array([[0.01], [0.01], [-0.02], [0.005], [0.005], [0.01]])
    assert P._cdar_of(dd, w, 2 / 3) == pytest.approx((0.02 + 0.015) / 2, abs=1e-15), "最差 1/3 = [0.02, 0.015] 的均值"


def test_tail_risk_rejects_bad_beta_and_short_samples():
    R = _cvar_two_assets()
    with pytest.raises(LabError, match="beta 须在"):
        P.cvar_weights(R, beta=1.0)
    with pytest.raises(LabError, match="观测太少"):
        P.cvar_weights(R, beta=0.999)  # 10 期里最差 0.1% 不足 1 期
    with pytest.raises(LabError, match="观测太少"):
        P.cdar_weights(R, beta=0.999)


def _rand_returns(seed: int = 3, t: int = 240, n: int = 4) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    vol = np.linspace(0.008, 0.03, n)
    corr = np.full((n, n), 0.3)
    np.fill_diagonal(corr, 1.0)
    cov = np.outer(vol, vol) * corr
    x = rng.multivariate_normal(np.linspace(0.0004, 0.0001, n), cov, t)
    return pd.DataFrame(x, columns=[f"x{i}" for i in range(n)], index=pd.bdate_range("2023-01-02", periods=t))


@pytest.mark.parametrize("measure,beta", [("cvar", 0.8), ("cvar", 0.95), ("cdar", 0.8)])
def test_cross_check_with_skfolio(measure, beta):
    """独立裁判：skfolio 对同一份数据、同一个 β、同样的只做多与满仓约束解出的权重与目标值。"""
    pytest.importorskip("skfolio")
    from skfolio import RiskMeasure
    from skfolio.optimization import MeanRisk

    df = _rand_returns()
    R = df.to_numpy()
    ours, _ = (P.cvar_weights if measure == "cvar" else P.cdar_weights)(R, beta=beta)
    model = MeanRisk(risk_measure=RiskMeasure.CVAR if measure == "cvar" else RiskMeasure.CDAR,
                     cvar_beta=beta, cdar_beta=beta, min_weights=0.0, max_weights=1.0)
    model.fit(df)
    theirs = np.asarray(model.weights_, dtype=float)
    obj = P._cvar_of if measure == "cvar" else P._cdar_of
    obj_ours, obj_theirs = obj(R, ours, beta), obj(R, theirs, beta)
    assert obj_ours == pytest.approx(obj_theirs, abs=1e-7), "两边目标值必须一致（谁低谁就更优）"
    assert obj_ours <= obj_theirs + 1e-9
    assert ours == pytest.approx(theirs, abs=2e-3), (measure, beta, ours, theirs)


def test_min_drawdown_heuristic_picks_the_asset_without_drawdowns():
    rng = np.random.default_rng(5)
    steady = np.full(60, 0.001)
    risky = np.concatenate([np.full(30, 0.02), np.full(30, -0.10)]) + rng.normal(0, 0.001, 60)
    w, info = P.mdd_weights(np.column_stack([steady, risky]))
    assert w[0] > 0.99 and info["max_drawdown"] < 1e-4, "几乎全仓稳健资产：真实最大回撤接近 0"
    assert "不是全局最优" in info["note"]


def test_robust_shrinks_toward_less_estimation_risk():
    df = _rand_returns(seed=11)
    R = df.to_numpy()
    cov, mu = np.cov(R.T), R.mean(axis=0)
    mv, _ = P.optimize(cov, mu, "mean_variance", risk_aversion=5.0)
    same, note = P.robust_weights(cov, mu, kappa=0.0, risk_aversion=5.0, n_obs=len(R))
    assert same == pytest.approx(mv, abs=1e-5), "κ=0 就是均值方差"
    rob, note2 = P.robust_weights(cov, mu, kappa=2.0, risk_aversion=5.0, n_obs=len(R))
    assert "椭球" in note2 and np.abs(rob - mv).sum() > 1e-3
    est = lambda x: float(np.sqrt(max(x @ (cov / len(R)) @ x, 0.0)))  # noqa: E731
    assert est(rob) <= est(mv) + 1e-6, "鲁棒解的均值估计风险（均值的标准误）不高于均值方差解"
    with pytest.raises(LabError, match="n_obs"):
        P.robust_weights(cov, mu)


def test_cardinality_exhausts_subsets_and_matches_hand_computation():
    vols = np.array([0.10, 0.20, 0.30, 0.40, 0.50])
    rho = 0.1
    cov = rho * np.outer(vols, vols) + np.diag(vols ** 2 * (1 - rho))
    w, info = P.cardinality_weights(2, "min_variance", cov=cov, mu=None)
    # 等相关下两只资产的最小方差权重：w1 = (σ2² − ρσ1σ2) / (σ1² + σ2² − 2ρσ1σ2)
    w1 = (0.04 - rho * 0.02) / (0.01 + 0.04 - 2 * rho * 0.02)
    assert info["picked"] == ["0", "1"], "波动最小的两只"
    assert w == pytest.approx([w1, 1 - w1, 0, 0, 0], abs=1e-5)
    assert info["n_nonzero"] == 2 and info["subsets_evaluated"] == 10 and info["selection"].startswith("穷举 10")
    # 不加约束时五只都有权重——约束确实起了作用
    full, _ = P.optimize(cov, None, "min_variance")
    assert (full > 1e-4).sum() == 5
    _, heur = P.cardinality_weights(2, "min_variance", cov=cov, mu=None, max_subsets=3)
    assert "启发式" in heur["selection"] and heur["subsets_evaluated"] == 1
    with pytest.raises(LabError, match="max_assets 须在"):
        P.cardinality_weights(5, "min_variance", cov=cov, mu=None)
    with pytest.raises(LabError, match="不支持"):
        P.cardinality_weights(2, "hrp", cov=cov, mu=None)


def _numpy_portfolio_stats(R: np.ndarray, w: np.ndarray, ppy: int = 252, rf: float = 0.0) -> dict:
    """独立实现（只用 numpy）：样本协方差（ddof=1）下，按给定权重 w 直接算组合的五个数。"""
    cov = np.cov(R.T, ddof=1)
    mu = R.mean(axis=0)
    var = float(w @ cov @ w)
    sd = math.sqrt(var)
    return {"expected_return_annual": float(mu @ w) * ppy,
            "expected_sharpe": float(mu @ w - rf / ppy) / sd * math.sqrt(ppy),
            "port_vol_annual": sd * math.sqrt(ppy),
            "risk_contributions": w * (cov @ w) / var,
            "diversification_ratio": float(np.sqrt(np.diag(cov)) @ w) / sd}


def _assert_stats_describe_the_weights(out: dict, R: np.ndarray, columns, has_mu: bool = True) -> None:
    w = np.array([out["weights"][c] for c in columns])
    ref = _numpy_portfolio_stats(R, w)
    assert out["port_vol_annual"] == pytest.approx(ref["port_vol_annual"], rel=1e-4)
    assert out["diversification_ratio"] == pytest.approx(ref["diversification_ratio"], rel=1e-4)
    if has_mu:
        assert out["expected_return_annual"] == pytest.approx(ref["expected_return_annual"], rel=1e-4)
        assert out["expected_sharpe"] == pytest.approx(ref["expected_sharpe"], rel=1e-4)
    for i, c in enumerate(columns):
        assert out["risk_contributions"][c] == pytest.approx(ref["risk_contributions"][i], abs=1e-4), c
    assert sum(out["risk_contributions"].values()) == pytest.approx(1.0, abs=1e-3), "风险贡献按定义求和为 1"


@pytest.mark.parametrize("k", [1, 2, 3])
def test_max_assets_stats_describe_the_constrained_portfolio(k, tmp_path):
    """max_assets=k 时，波动 / 风险贡献 / 分散比必须与 weights 是同一个组合（修前是无约束解的数）。

    真值由 numpy 按「样本协方差 + 最终权重」直接算，不借产品代码；k=1 另有解析真值——单资产组合的
    风险贡献是 {该资产: 1.0}、分散比恰为 1、波动就是这只资产的波动。
    """
    df = _rand_returns(seed=7, n=5)
    df.to_csv(tmp_path / "r.csv", index_label="date")
    base = {"action": "optimize", "file": "r.csv", "method": "min_variance"}
    full = P.run(base, tmp_path)
    assert sum(v > 1e-6 for v in full["weights"].values()) > k, "前提：无约束解持有的只数多于 k，约束才真的改变了组合"
    _assert_stats_describe_the_weights(full, df.to_numpy(), df.columns, has_mu=False)  # 不带约束时本来就一致
    out = P.run({**base, "max_assets": k}, tmp_path)
    _assert_stats_describe_the_weights(out, df.to_numpy(), df.columns, has_mu=False)
    assert 1 <= sum(v > 1e-6 for v in out["weights"].values()) <= k and abs(out["sum"] - 1) < 1e-9  # 最多 k 只
    if k == 1:
        R = df.to_numpy()
        picked = [c for c, v in out["weights"].items() if v > 0.5]
        assert len(picked) == 1 and out["risk_contributions"] == {**{c: 0.0 for c in df.columns if c != picked[0]}, picked[0]: 1.0}
        assert out["diversification_ratio"] == pytest.approx(1.0, abs=1e-9)
        col = R[:, df.columns.get_loc(picked[0])]
        assert out["port_vol_annual"] == pytest.approx(np.std(col, ddof=1) * math.sqrt(252), rel=1e-6)


def test_max_assets_stats_follow_final_weights_for_mean_variance_and_given_cov(tmp_path):
    df = _rand_returns(seed=13, n=4)
    df.to_csv(tmp_path / "r.csv", index_label="date")
    R = df.to_numpy()
    full = P.run({"action": "optimize", "file": "r.csv", "method": "mean_variance"}, tmp_path)
    assert sum(v > 1e-6 for v in full["weights"].values()) >= 2
    one = P.run({"action": "optimize", "file": "r.csv", "method": "mean_variance", "max_assets": 1}, tmp_path)
    _assert_stats_describe_the_weights(one, R, df.columns)
    # 直接给协方差与均值（不读文件）走的是同一条路
    given = P.run({"action": "optimize", "method": "mean_variance", "max_assets": 2, "names": list(df.columns),
                   "cov": np.cov(R.T).tolist(), "mu": R.mean(axis=0).tolist()}, tmp_path)
    _assert_stats_describe_the_weights(given, R, df.columns)
    assert 1 <= sum(v > 1e-6 for v in given["weights"].values()) <= 2


def test_black_litterman_view_validation_speaks_in_plain_words(tmp_path):
    df = _rand_returns(seed=4, n=3)
    df.to_csv(tmp_path / "r.csv", index_label="date")
    base = {"action": "optimize", "file": "r.csv", "method": "black_litterman"}
    with pytest.raises(LabError, match="还要另给观点 bl: \\{P, Q\\}") as e:
        P.run(base, tmp_path)
    assert "q_annual" in str(e.value) and "缺省 0.05" in str(e.value), "缺省值与年化写法一次说清"
    with pytest.raises(LabError, match=r"观点缺 \['Q'\]"):
        P.run({**base, "bl": {"P": [[1.0, -1.0, 0.0]]}}, tmp_path)
    with pytest.raises(LabError, match=r"观点缺 \['P', 'Q'\]"):
        P.run({**base, "bl": {"tau": 0.05}}, tmp_path)
    with pytest.raises(LabError, match="观点形状不对"):
        P.run({**base, "bl": {"P": [[1.0, -1.0]], "Q": [0.001]}}, tmp_path)  # 两列对不上三只资产
    with pytest.raises(LabError, match="观点形状不对"):
        P.run({**base, "bl": {"P": [[1.0, -1.0, 0.0]], "Q": [0.001, 0.002]}}, tmp_path)  # 一个观点配了两个数
    ok = P.run({**base, "bl": {"P": [[1.0, -1.0, 0.0]], "Q": [0.1], "q_annual": True}}, tmp_path)
    assert abs(ok["sum"] - 1) < 1e-6 and "Black-Litterman" in ok["solver"]
    # 只有一个观点时 P 写成一维（n 个数）、Q 写成一个数：当成 1×n，与写成矩阵的结果逐位相同
    flat = P.run({**base, "bl": {"P": [1.0, -1.0, 0.0], "Q": 0.001}}, tmp_path)
    matrix = P.run({**base, "bl": {"P": [[1.0, -1.0, 0.0]], "Q": [0.001]}}, tmp_path)
    assert flat["weights"] == matrix["weights"] and list(flat["weights"]) == list(matrix["weights"])
    # 一维但长度对不上资产数 / Q 不止一个数：仍然报形状不对，并点明一维的用法
    with pytest.raises(LabError, match="观点形状不对") as short:
        P.run({**base, "bl": {"P": [1.0, -1.0], "Q": 0.001}}, tmp_path)
    assert "一维时只当一个观点用" in str(short.value)
    with pytest.raises(LabError, match="观点形状不对"):
        P.run({**base, "bl": {"P": [1.0, -1.0, 0.0], "Q": [0.001, 0.002]}}, tmp_path)


def test_optimize_action_routes_new_methods_and_reports_tail_risk(tmp_path):
    df = _rand_returns()
    p = tmp_path / "r.csv"
    df.to_csv(p, index_label="date")
    base = {"action": "optimize", "file": str(p)}
    out = P.run({**base, "method": "cvar", "beta": 0.9}, tmp_path)
    assert "CVaR" in out["solver"] and out["tail_risk"]["beta"] == 0.9 and out["tail_risk"]["cvar"] >= 0
    assert out["in_sample"]["n_periods"] == 240 and abs(out["sum"] - 1) < 1e-6
    ls = P.run({**base, "method": "min_variance"}, tmp_path)
    assert out["tail_risk"]["cvar"] <= ls["tail_risk"]["cvar"] + 1e-7, "同一 β 下最小 CVaR 组合的 CVaR 不高于最小方差组合"
    cd = P.run({**base, "method": "cdar"}, tmp_path)
    assert "CDaR" in cd["solver"]
    md = P.run({**base, "method": "mdd"}, tmp_path)
    assert "启发式" in md["solver"] and md["mdd"]["candidates"]
    rb = P.run({**base, "method": "robust", "kappa": 2.0}, tmp_path)
    assert rb["kappa"] == 2.0
    card = P.run({**base, "method": "min_variance", "max_assets": 2}, tmp_path)
    assert card["cardinality"]["n_nonzero"] <= 2 and "持仓只数约束" in card["solver"]
    with pytest.raises(LabError, match="需要每期收益历史"):
        P.run({"action": "optimize", "method": "cvar", "cov": [[1.0, 0.1], [0.1, 1.0]]}, tmp_path)
    bt = P.run({**base, "action": "backtest", "method": "cvar", "lookback": 120, "rebalance": 60}, tmp_path)
    assert bt["rebalances"] == 2 and bt["strategy"]["n_periods"] == 120, "第 120、180 天各调一次"
    with pytest.raises(LabError, match="method 须是"):
        P.run({**base, "method": "nope"}, tmp_path)


def test_nested_cv_selection_is_recomputable_and_never_peeks_at_the_test_fold():
    df = _rand_returns(seed=21, t=400, n=3)
    d = df.index
    grid = [{"risk_aversion": 1.0}, {"risk_aversion": 5.0}, {"risk_aversion": 50.0}]
    out = P.nested_cv(df, "mean_variance", grid, train=160, test=40, inner=40)
    assert out["n_inner_folds"] == 2 and out["n_folds"] == 6
    assert out["range"] == [str(d[160].date()), str(d[399].date())]
    f0 = out["folds"][0]
    assert f0["train"] == [str(d[0].date()), str(d[159].date())] and f0["test"] == [str(d[160].date()), str(d[199].date())]
    # 独立重算第一折：内层两段样本外的分数、被选中的参数、测试窗上的分数——全部只靠测试窗之前的数据
    scores = []
    for p in grid:
        vals = []
        for a in (80, 120):  # 内层测试段 [a, a+40)，内层训练段 [a−80, a)
            block = df.iloc[a - 80:a]
            w, _ = P.optimize(np.cov(block.to_numpy().T), block.to_numpy().mean(axis=0), "mean_variance",
                              risk_aversion=p["risk_aversion"])
            vals.append(P.metrics(df.iloc[a:a + 40].to_numpy() @ w, 252, 0.0)["sharpe"])
        scores.append(float(np.mean(vals)))
    assert f0["inner_scores"] == pytest.approx(scores, abs=1e-9)
    assert f0["picked"] == grid[int(np.argmax(scores))]
    tr = df.iloc[:160]
    w, _ = P.optimize(np.cov(tr.to_numpy().T), tr.to_numpy().mean(axis=0), "mean_variance",
                      risk_aversion=f0["picked"]["risk_aversion"])
    assert list(f0["weights"].values()) == pytest.approx(list(w), abs=1e-6)
    assert f0["test_sharpe"] == pytest.approx(P.metrics(df.iloc[160:200].to_numpy() @ w, 252, 0.0)["sharpe"], abs=1e-9)
    # 外层样本外序列 = 各折测试窗收益首尾相接；乐观差 = 被选中参数的内层分数均值 − 样本外夏普
    assert out["nested_oos"]["n_periods"] == 240 and out["optimism_gap"] == pytest.approx(
        np.mean([max(f["inner_scores"]) for f in out["folds"]]) - out["nested_oos"]["sharpe"])


def test_nested_cv_reports_the_out_of_sample_number_not_the_inner_score():
    """参数在训练窗里完美、测试窗里失效：内层分数很高，外层样本外如实报很差——不拿内层分数充当成绩。"""
    rng = np.random.default_rng(2)
    n_tr, n_te = 200, 60
    y = np.concatenate([rng.normal(0.004, 0.005, n_tr), rng.normal(-0.012, 0.005, n_te)])  # 训练窗里的大牛、测试窗里崩掉
    x = rng.normal(0.0005, 0.002, n_tr + n_te)  # 安静的资产
    df = pd.DataFrame({"Y": y, "X": x}, index=pd.bdate_range("2023-01-02", periods=n_tr + n_te))
    grid = [{"risk_aversion": 1.0}, {"risk_aversion": 50.0}]
    out = P.nested_cv(df, "mean_variance", grid, train=n_tr, test=n_te, inner=60)
    assert out["n_folds"] == 1
    f0 = out["folds"][0]
    assert f0["weights"]["Y"] > 0.8, "内层挑出来的组合重仓 Y（训练窗里的大牛）"
    assert f0["picked"] == grid[int(np.argmax(f0["inner_scores"]))] and max(f0["inner_scores"]) > 2.0
    assert out["nested_oos"]["sharpe"] < -3.0, "测试窗里 Y 崩了：样本外的数如实很差"
    assert out["optimism_gap"] > 5.0, "内层分数与样本外的差就是乐观差"
    assert out["naive_in_sample_selection"]["sharpe"] == pytest.approx(out["nested_oos"]["sharpe"], abs=1e-9)


def test_nested_cv_beats_equal_weight_when_one_asset_really_is_better(tmp_path):
    rng = np.random.default_rng(4)
    good = rng.normal(0.001, 0.005, 600)
    noise = rng.normal(0.0, 0.01, (600, 3))
    df = pd.DataFrame(np.column_stack([good, noise]), columns=["g", "n1", "n2", "n3"],
                      index=pd.bdate_range("2022-01-03", periods=600))
    grid = [{"risk_aversion": 1.0}, {"risk_aversion": 50.0}]
    out = P.nested_cv(df, "mean_variance", grid, train=300, test=60, inner=60)
    assert out["folds"][0]["weights"]["g"] > 0.8, "内层挑出来的组合重仓真正好的资产"
    assert out["nested_oos"]["sharpe"] > out["equal_weight"]["sharpe"], "真有更好的资产：嵌套选出来的组合样本外胜过等权"
    with pytest.raises(LabError, match="grid 不能为空"):
        P.nested_cv(df, "mean_variance", [], train=300, test=60, inner=60)
    with pytest.raises(LabError, match="样本不够"):
        P.nested_cv(df, "mean_variance", grid, train=560, test=60, inner=60)
    with pytest.raises(LabError, match="inner"):
        P.nested_cv(df, "mean_variance", grid, train=300, test=60, inner=300)
    # 用 pytest 的临时目录：不往写死的 /tmp 路径写（同机别的用户会撞权限，跑完也没人清）
    tmp = tmp_path
    (tmp / "x.csv").write_text(df.to_csv(index_label="date"), encoding="utf-8")
    with pytest.raises(LabError, match="grid 须是参数字典的列表"):
        P.run({"action": "nested_cv", "file": "x.csv", "grid": [1, 2]}, tmp)
    r = P.run({"action": "nested_cv", "file": "x.csv", "grid": grid, "train": 300, "test": 60, "inner": 60}, tmp)
    assert r["n_folds"] == 5, "命令行入口：600 期、训练 300、测试 60 → 5 折"


def test_flat_series_has_no_sharpe_even_when_bottleneck_is_installed(monkeypatch):
    """常数收益序列：夏普没有定义（None）、年化波动是 0——不能因为 pandas 走了 bottleneck 就算出 4e15。"""
    flat = pd.Series([0.01] * 252)
    for use_bn in (True, False):
        monkeypatch.setattr(pd, "get_option", lambda key, _u=use_bn: _u)
        m = P.metrics(flat, 252, 0.0)
        assert m["sharpe"] is None and m["annual_volatility"] == 0.0, f"bottleneck={use_bn}"
    import quantman.lab.__main__ as entry

    calls: list = []
    monkeypatch.setattr(pd, "get_option", lambda key: True)
    monkeypatch.setattr(pd, "set_option", lambda key, val: calls.append((key, val)))
    entry._pin_pandas_numeric_backend()
    assert calls == [("compute.use_bottleneck", False)], "配方入口把 bottleneck 关掉，数值不取决于装没装可选库"


def test_min_drawdown_picks_the_candidate_with_the_smallest_drawdown(monkeypatch):
    """真实实跑（portfolio-cvar-vs-variance）查出的符号错误：回撤是负数，按有符号数取 min 选中的是回撤最深的候选。"""
    # 两个资产：资产 0 有一段 −10% 的回撤，资产 1 最大回撤只有 −2%
    nav0 = np.r_[np.ones(30), np.cumprod(np.full(10, 1 - 0.0105)), np.full(30, (1 - 0.0105) ** 10)]
    nav1 = np.r_[np.ones(30), np.cumprod(np.full(10, 1 - 0.00202)), np.full(30, (1 - 0.00202) ** 10)]
    R = np.diff(np.column_stack([nav0, nav1]), axis=0) / np.column_stack([nav0, nav1])[:-1]  # 逐期简单收益
    monkeypatch.setattr(P, "cdar_weights", lambda rr, lb=0.0, ub=1.0, beta=0.95: (np.array([1.0, 0.0]), "x"))
    monkeypatch.setattr(P, "optimize", lambda *a, **k: (np.array([0.0, 1.0]), "x"))
    w, info = P.mdd_weights(R)
    assert info["picked"] == "min_variance" and w == pytest.approx([0.0, 1.0]), "候选里回撤最小的是最小方差解"
    assert info["max_drawdown"] == pytest.approx((1 - 0.00202) ** 10 - 1, abs=1e-6)
    assert {c["method"]: c["max_drawdown"] for c in info["candidates"]}["cdar β=0.9"] == pytest.approx((1 - 0.0105) ** 10 - 1, abs=1e-6)


def test_nested_cv_skips_candidates_that_cannot_be_solved_on_a_window():
    """β=0.99 的 CVaR 至少要 100 期：内层训练窗不够时这个候选在那一折算不出来——记进 grid_errors，不让整次验证报错。"""
    rng = np.random.default_rng(12)
    df = pd.DataFrame(rng.normal(0.0003, 0.01, (420, 3)), columns=list("abc"), index=pd.bdate_range("2023-01-02", periods=420))
    grid = [{"beta": 0.95}, {"beta": 0.99}]
    # train=300、inner=120 → 内层 2 折、训练窗 300−240=60 期：β=0.95 能算（60 ≥ 20），β=0.99 不能（要 100 期）
    out = P.nested_cv(df, "cvar", grid, train=300, test=60, inner=120)
    assert set(out["grid_errors"]) == {"{\"beta\": 0.99}"} and "内层第 1 折" in out["grid_errors"]["{\"beta\": 0.99}"]
    assert all(f["picked"] == {"beta": 0.95} for f in out["folds"]), "算不出来的候选不参与选择"
    assert out["folds"][0]["inner_scores"][0] > -1e9 and out["folds"][0]["inner_scores"][1] == float("-inf")
    assert "grid_errors" in out["note_grid_errors"]
    with pytest.raises(LabError, match="所有候选在内层都算不出来"):
        P.nested_cv(df, "cvar", [{"beta": 0.99}], train=300, test=60, inner=120)
