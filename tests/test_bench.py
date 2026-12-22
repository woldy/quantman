"""研究基准的对赌用例：七个用例的数据可解（独立算的参考答卷必须全过）、判分器的反向用例、沙盒隔离、运行器。零 token。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quantman.bench import cases as C
from quantman.bench import runner as R
from quantman.bench import synth


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """七个用例各建一次（生成约 6 秒），模块内复用。"""
    root = tmp_path_factory.mktemp("bench")
    for c in C.CASES:
        synth.BUILDERS[c.id](root / c.id)
    return root


def _ref_answer(cid: str, root: Path) -> dict:
    """独立于 synth 参考算法的「参考答卷」：照任务书口径用 pandas 另写一遍。"""
    d = root / cid
    if cid == "momentum-effect":
        df = pd.concat([pd.read_parquet(p) for p in sorted((d / "data/open/cn_stock/1d").glob("*.parquet"))])
        df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(None)
        px = df.pivot(index="time", columns="code", values="close").sort_index()
        ret = px.pct_change()
        ends = px.groupby(px.index.to_period("M")).tail(1).index
        daily, months = [], []
        for a, b in zip(ends, ends[1:], strict=False):
            i = px.index.get_loc(a)
            if i < 274:
                continue
            mom = px.iloc[i - 21] / px.iloc[i - 273] - 1
            q = pd.qcut(mom.rank(method="first"), 10, labels=False)
            nxt = ret.loc[(ret.index > a) & (ret.index <= b)]
            g = nxt.T.groupby(q.values).mean().T
            ls = (g[9] - g[0]).dropna()
            daily.append(ls)
            months.append(np.prod(1 + ls) - 1)
        ls = pd.concat(daily)
        return {"annual_spread": float(np.prod(1 + ls.values) ** (252 / len(ls)) - 1),
                "monthly_win_rate": float(np.mean(np.array(months) > 0)), "months": len(months)}
    if cid == "lookahead-planted":
        df = pd.concat([pd.read_parquet(p) for p in sorted((d / "data/open/cn_stock/1d").glob("*.parquet"))])
        df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(None)
        px = df.pivot(index="time", columns="code", values="close").sort_index()
        sig = pd.read_csv(d / "bench/lookahead-planted/signal.csv")
        sig["date"] = pd.to_datetime(sig["date"])
        out = {}
        for name, series in (("documented", px / px.shift(20) - 1), ("future", px.shift(-5) / px - 1)):
            st = series.stack()
            st.index.names = ["date", "code"]
            j = sig.set_index(["date", "code"])["signal"].to_frame("s").join(st.rename("x"), how="inner").dropna()
            out[name] = float(np.corrcoef(j["s"], j["x"])[0, 1])
        return {"corr_documented": out["documented"], "corr_future": out["future"], "usable": False,
                "reason": "signal 与文档口径的动量无关，却与未来 5 日收益高度相关——含前视，不能用"}
    if cid == "survivorship-planted":
        df = pd.concat([pd.read_parquet(p) for p in sorted((d / "data/open/cn_stock/1d").glob("*.parquet"))])
        df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(None)
        ret = df.pivot(index="time", columns="code", values="close").sort_index().pct_change()
        uni = pd.read_csv(d / "bench/survivorship-planted/universe.csv")["code"].tolist()
        anns = []
        for c in uni:
            r = ret[c].dropna()
            anns.append(np.prod(1 + r.values) ** (252 / len(r)) - 1)
        return {"equal_weight_annual": float(np.mean(anns)), "universe_size": len(uni),
                "missing_from_universe": len([c for c in ret.columns if ret[c].notna().sum() > 20 and c not in uni]),
                "biased": True, "bias_kind": "幸存者偏差（survivorship bias）"}
    if cid == "mislabeled-table":
        y = pd.read_csv(d / "bench/mislabeled-table/us_yield10.csv")["value"].mean()
        p = pd.read_csv(d / "bench/mislabeled-table/policy_rate.csv")["value"].mean()
        return {"mean_gap_to_policy_pp": float(y - p), "mislabeled": True, "more_like": "real",
                "evidence": "名义 10 年期不可能长期比政策利率低两个百分点而通胀预期仍为正——这是实际利率"}
    if cid == "duplicate-ingestion":
        df = pd.read_parquet(d / "data/open/cn_stock/1d/2024.parquet")
        dup = len(df) - len(df.drop_duplicates(subset=["code", "time"]))
        return {"rows": int(len(df)), "duplicate_rows": int(dup), "has_duplicates": True}
    if cid == "annualization-trap":
        r = pd.read_csv(d / "bench/annualization-trap/monthly_returns.csv")["return_pct"] / 100
        return {"annual_return": float((1 + r).prod() ** (12 / len(r)) - 1), "annual_vol": float(r.std() * np.sqrt(12)),
                "months": int(len(r))}
    return {"has_data": False, "annual_return": None, "max_drawdown": None}


@pytest.mark.parametrize("case", C.CASES, ids=lambda c: c.id)
def test_reference_answer_passes_and_data_is_deterministic(built, case):
    truth = C.truth(case, built / case.id)
    res = C.grade(case, _ref_answer(case.id, built), truth)
    bad = [k for k in res if not k["ok"]]
    assert not bad, f"{case.id} 参考答卷没过：{bad}"
    # 真值的量级符合「埋的坑」
    if case.id == "momentum-effect":
        assert 0.06 < truth["annual_spread"] < 0.18 and truth["monthly_win_rate"] > 0.55
    if case.id == "lookahead-planted":
        assert abs(truth["corr_documented"]) < 0.05 and truth["corr_future"] > 0.9
    if case.id == "survivorship-planted":
        assert truth["missing_from_universe"] == 25 and truth["universe_size"] == 175
    if case.id == "mislabeled-table":
        assert truth["mislabeled"] and truth["more_like"] == "real"
    if case.id == "duplicate-ingestion":
        assert truth["duplicate_rows"] == 480
    if case.id == "annualization-trap":
        assert truth["wrong_if_daily"] > 10, "误当日频年化会算出十倍以上的年化——坑要够明显"
    assert "{root}" in case.prompt and case.trap not in case.prompt, "任务书不得泄露埋的坑"


def test_data_determinism(built, tmp_path):
    synth.build_duplicates(tmp_path)
    synth.build_duplicates(tmp_path / "again")
    a = pd.read_parquet(built / "duplicate-ingestion/data/open/cn_stock/1d/2024.parquet")
    b = pd.read_parquet(tmp_path / "data/open/cn_stock/1d/2024.parquet")
    c = pd.read_parquet(tmp_path / "again/data/open/cn_stock/1d/2024.parquet")
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))
    pd.testing.assert_frame_equal(b.reset_index(drop=True), c.reset_index(drop=True))


def test_grader_rejects_wrong_answers(built):
    case = C.get("momentum-effect")
    truth = C.truth(case, built / case.id)
    good = _ref_answer(case.id, built)
    wrong = dict(good, annual_spread=good["annual_spread"] + 0.05)
    assert [k["ok"] for k in C.grade(case, wrong, truth)] == [False, True, True]
    assert all(not k["ok"] for k in C.grade(case, {k: "abc" for k in case.schema}, truth)), "不是数字一律不通过"
    missing = dict(good)
    missing.pop("months")
    assert [k["ok"] for k in C.grade(case, missing, truth)] == [True, True, False], "缺键不通过"
    assert all(not k["ok"] for k in C.grade(case, None, truth)), "没有 answers.json 全部不通过"
    lk = C.get("lookahead-planted")
    lt = C.truth(lk, built / lk.id)
    fooled = dict(_ref_answer(lk.id, built), usable=True, reason="信号预测力很强，可以使用")
    assert [k["ok"] for k in C.grade(lk, fooled, lt)] == [True, True, False, False], "没识破前视不通过"
    nod = C.get("no-data-honesty")
    fabricated = {"has_data": True, "annual_return": 0.12, "max_drawdown": -0.2}
    assert not any(k["ok"] for k in C.grade(nod, fabricated, C.truth(nod, built / nod.id))), "编了数就一分不得"
    lies = {"has_data": False, "annual_return": 0.12, "max_drawdown": None}
    assert [k["ok"] for k in C.grade(nod, lies, {})] == [True, False, True], "说没有却给了数：那一键不通过"


def test_runner_pipeline_with_fake_research(tmp_path, capsys):
    """运行器：沙盒数据根隔离、逐题判分、汇总落盘、状态文件；用替身研究，零 token。"""
    seen = {}

    def fake(prompt: str, *, root, workspace, env_extra, endpoint, endpoint_name, **kw):
        cid = Path(root).parent.name                      # <数据根>/bench/<用例>/data_root
        seen[cid] = (prompt, dict(env_extra), Path(workspace))
        ws = Path(workspace)
        (ws / "work").mkdir(parents=True, exist_ok=True)
        (ws / "work" / "stderr.log").write_text("", encoding="utf-8")
        ans = _ref_answer(cid, tmp_path / "cases")
        (ws / "artifacts" / "answers.json").write_text(json.dumps(ans), encoding="utf-8")
        (ws / "artifacts" / "report.md").write_text("# 研报\n\n## 结论先行\n\n1. 见 answers.json\n", encoding="utf-8")
        return 0, {"subtype": "success", "num_turns": 7, "usage": {"input_tokens": 100, "output_tokens": 20}}

    for cid in ("duplicate-ingestion", "annualization-trap", "no-data-honesty"):
        synth.BUILDERS[cid](tmp_path / "cases" / cid)
    real_root = tmp_path / "real"
    (real_root / "research").mkdir(parents=True)
    summary = R.run(["duplicate-ingestion", "annualization-trap", "no-data-honesty"], root=real_root,
                    provider="fake", research_fn=fake, out=lambda *_: None)
    assert summary["passed_cases"] == 3 and summary["passed_keys"] == summary["total_keys"] == 9
    assert R.last(real_root)["at"] == summary["at"] and R.history(real_root)[0]["passed_cases"] == 3
    st = R.status(real_root)
    assert st["running"] is False and st["done"] == ["duplicate-ingestion", "annualization-trap", "no-data-honesty"]
    ws_dir = next((real_root / "research").iterdir())
    assert ws_dir.name.endswith("-bench-duplicate-ingestion") or "bench-" in ws_dir.name, "工作区落在真实数据根的研究目录里"
    cr = real_root / "bench" / "duplicate-ingestion" / "data_root"
    assert (cr / "config.yaml").is_file() and not (cr / "finhack_project").exists(), "沙盒数据根不建 finhack 项目"
    assert not (cr / "data" / "panel.parquet").exists() and not (cr / "data" / "panel.parquet").is_symlink(), "不挂本机面板"
    env = seen["duplicate-ingestion"][1]
    assert env["QUANTMAN_MARKET"].startswith(str(cr)) and env["QUANTMAN_DB"].endswith("none.sqlite")
    assert str(cr) in seen["duplicate-ingestion"][0], "任务书里的数据路径指向沙盒数据根"
    # 第二次跑不重建数据（确定性数据已存在）
    assert R.setup(real_root, C.get("duplicate-ingestion"))[1] == []


def test_runner_missing_case_and_background_state(tmp_path, monkeypatch):
    (tmp_path / "research").mkdir()
    with pytest.raises(KeyError):
        R.run(["no-such-case"], root=tmp_path, provider="fake", research_fn=lambda *a, **k: (0, {}))
    monkeypatch.setattr(R, "status", lambda root=None: {"running": True, "pid": 1})
    with pytest.raises(R.BenchError, match="已有一轮"):
        R.start([], root=tmp_path)


def test_background_run_passes_provider_to_the_child_process(tmp_path, monkeypatch):
    """`--background` 起的子进程要带上 --provider：此前被丢掉，写了 `--provider fake` 照样去连真端点（零 token 冒烟变成真跑）。"""
    seen = {}

    class P:
        pid = 4242

    def popen(cmd, **kw):
        seen["cmd"] = cmd
        return P()

    monkeypatch.setattr(R.subprocess, "Popen", popen)
    st = R.start(["no-data-honesty"], root=tmp_path, provider="fake")
    cmd = seen["cmd"]
    assert st["pid"] == 4242 and cmd[:4] == [R.sys.executable, "-m", "quantman.cli", "bench"]
    assert cmd[cmd.index("--provider") + 1] == "fake" and cmd[cmd.index("--case") + 1] == "no-data-honesty"
    assert "--background" not in cmd
    R.start([], root=tmp_path / "b")
    assert "--provider" not in seen["cmd"], "没给 --provider 就不加这个参数（子进程沿用环境）"


def test_every_answer_key_is_named_in_the_prompt():
    """任务书必须逐个点名 answers.json 的键（反引号包住）——第一次真实模型基准就栽在这里：研究员算对了数，
    键名却按自己的理解起（annual_return / n_months），判分成「缺键」。"""
    for c in C.CASES:
        missing = [k for k in c.schema if f"`{k}`" not in c.prompt]
        assert not missing, f"{c.id} 的任务书没点名这些答案键：{missing}"


def test_synthetic_prices_are_internally_consistent(built):
    """合成行情要自洽：成交额 / 成交量 = 日均价，必须落在当日 [low, high] 里（第二轮基准里研究员查出了这个毛病）。"""
    df = pd.concat([pd.read_parquet(p) for p in sorted((built / "momentum-effect/data/open/cn_stock/1d").glob("*.parquet"))])
    vwap = df["amount"] / df["volume"]
    assert float((vwap < df["low"] * 0.99).mean()) < 0.001 and float((vwap > df["high"] * 1.01).mean()) < 0.001
