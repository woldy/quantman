"""2026-12-22 第二轮数值配方复查（D2b-11 / D2b-12）：所有配方、所有 action 都核对未知参数；参数形态错给一句人话。

参数面的来源见 quantman/lab/__main__.py 的 unknown_params：登记过 KNOWN_PARAMS 的以它为准，其余按配方源码静态读出
「这个 action 实际读取的键」。这里既验那个读法本身（一份合成配方），也验覆盖面（每个配方每个 action）与文档里的每条命令。
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import re
import textwrap
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("numpy")

from quantman.lab import (  # noqa: E402
    LabError,  # noqa: E402
    assetpricing,
    options,
    portfolio,
    pricing,
    signals,
)
from quantman.lab import __main__ as ENTRY  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _run_entry(recipe: str, params: dict, tmp_path) -> tuple[int, dict]:
    pin, pout = tmp_path / "p.json", tmp_path / "o.json"
    pin.write_text(json.dumps(params), encoding="utf-8")
    rc = ENTRY.main([recipe, "--params", str(pin), "--out", str(pout)])
    return rc, json.loads(pout.read_text(encoding="utf-8"))


FAKE = textwrap.dedent('''
    def helper(spec, cwd):
        return spec.get("window", 5) + len(spec["file"])

    def _loader(params):
        return params.get("panel")

    def _dyn(p):
        return p.get(p.get("which"))

    def run(params, cwd):
        action = str(params.get("action") or "")
        common = _loader(params)
        if action == "alpha":
            p = params
            kw = {k: params[k] for k in ("lb", "ub") if k in params}
            return {"a": p.get("tol"), "b": kw, "c": helper({**params, "out": None}, cwd)}
        if action == "beta":
            return {"d": params.get("x0")}
        if action == "gamma":
            return _dyn(params)
        return helper(params, cwd)
''')


def test_param_surface_is_read_from_the_source(tmp_path):
    """分发 → 公共装载、别名、在字面量元组上循环的键、{**params, …} 透传给别的函数：都算这个 action 读的键；拿不准记 None。"""
    path = tmp_path / "fake_recipe.py"
    path.write_text(FAKE, encoding="utf-8")
    mod = importlib.util.module_from_spec(importlib.util.spec_from_file_location("fake_recipe", path))
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), mod.__dict__)
    assert sorted(ENTRY.dispatch_actions(mod)) == ["alpha", "beta", "gamma"]
    assert ENTRY.action_params(mod, "alpha") == {"action", "panel", "tol", "lb", "ub", "window", "file"}
    # 链尾那句 return helper(params, cwd) 不在任何分支里：按「公共语句」算给每个 action——宁可多认，不误伤
    assert ENTRY.action_params(mod, "beta") == {"action", "panel", "x0", "window", "file"}
    assert ENTRY.action_params(mod, "gamma") is None, "键不是字面量：拿不准就不查，不猜"
    assert ENTRY.action_params(mod, "nope") is None, "action 不在分发里：交给配方报它认哪些 action"


def test_every_recipe_every_action_has_a_param_surface():
    """覆盖面：每个配方的每个 action 都读得出参数面（一个拿不准的都没有），且与配方自己报的 action 清单一致。"""
    for recipe, name in ENTRY.RECIPES.items():
        mod = importlib.import_module(name)
        acts = ENTRY.dispatch_actions(mod)
        assert acts, recipe
        gaps = sorted(a for a in acts if ENTRY.action_params(mod, a) is None)
        assert not gaps, f"{recipe} 的这些 action 参数面拿不准：{gaps}"
        listed = re.search(r'action 须是 ([^"]+)"', inspect.getsource(mod.run))
        if listed:
            assert set(listed.group(1).split(" / ")) == acts, recipe


def test_some_actions_read_what_the_docs_say_they_read():
    known = ENTRY.action_params
    assert {"file", "panel", "method", "lookback", "rebalance", "cost_bps", "lb", "ub", "risk_aversion", "bl", "out_weights",
            "periods_per_year", "rf", "out"} <= known(portfolio, "backtest")
    assert {"file", "panel", "factors", "specs", "pct", "weight", "rebalance", "out"} <= known(assetpricing, "factors_build")
    assert {"file", "panel", "y", "x", "basket", "formation", "entry", "exit", "cost_bps", "periods_per_year", "prices",
            "out"} <= known(assetpricing, "pairs")
    assert {"prices", "factor", "file", "lag", "periods", "quantiles", "binning", "method", "factor_col", "ret_convention"} \
        <= known(importlib.import_module("quantman.lab.factor"), "cross_check")
    assert {"file", "indicators", "specs", "ema_seed", "out", "tail"} <= known(signals, "indicators")
    assert {"file", "fast", "slow", "ema_seed", "limit", "out"} <= known(signals, "events")


def test_unknown_params_are_rejected_end_to_end(tmp_path):
    rc, data = _run_entry("asset-pricing", {"action": "factors_build", "file": "x.csv", "factors": ["RMW"],
                                            "zzz_unknown": 1}, tmp_path)
    assert rc == 1 and data["type"] == "UsageError" and data["unknown_params"] == ["zzz_unknown"]
    assert "factors" in data["error"] and "specs" in data["error"] and "trace" not in data
    rc, data = _run_entry("signals", {"action": "indicators", "file": "x.csv", "names": ["boll(20,2)"]}, tmp_path)
    assert rc == 1 and data["unknown_params"] == ["names"] and "indicators" in data["error"], "names 此前被静默忽略"
    assert ENTRY.unknown_params(portfolio, {"action": "backtest", "file": "a.csv", "rebalance": "Q", "lookbak": 252}) == ["lookbak"]
    assert ENTRY.unknown_params(assetpricing, {"action": "pairs", "file": "a.csv", "y": "A", "x": "B"}) == []
    assert ENTRY.unknown_params(assetpricing, {"action": "nope", "zzz": 1}) == []


def test_every_lab_command_in_the_docs_only_uses_params_its_action_reads():
    """文档里每条 quantman lab 命令的参数，都得是这个 action 真读的键——文档写了却不生效，正是这次查出的问题。"""
    seen = 0
    for doc in sorted((ROOT / "docs").glob("*.md")):
        for line in doc.read_text(encoding="utf-8").splitlines():
            for recipe, body in re.findall(r"quantman lab ([a-z-]+) --json '([^']+)'", line):
                try:
                    params = json.loads(body)
                except ValueError:  # 文档里的省略写法（…、<占位>）
                    continue
                if recipe not in ENTRY.RECIPES:
                    continue          # 文档里故意写错的配方名（quantman lab nope：让人看报错里列出的配方清单）
                bad = ENTRY.unknown_params(importlib.import_module(ENTRY.RECIPES[recipe]), params)
                assert not bad, f"{doc.name}：{recipe} {params} 里有这个 action 不读的参数 {bad}"
                seen += 1
    assert seen >= 5, seen  # 其余命令在文档里是省略写法（…），解析不出 JSON


# ------------------------------------------------------------------ D2b-12：参数形态错给一句人话
def test_event_study_rejects_a_list_of_dates_with_a_readable_message(tmp_path):
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2023-01-02", periods=320)
    pd.DataFrame({"date": idx.strftime("%Y-%m-%d"), "600519.SH": rng.normal(0, 0.01, 320),
                  "000300.SH": rng.normal(0, 0.01, 320)}).to_csv(tmp_path / "ret.csv", index=False)
    bad = {"action": "event_study", "file": str(tmp_path / "ret.csv"), "market": "000300.SH", "events": ["2024-02-05"]}
    with pytest.raises(LabError) as e:  # 此前 AttributeError: 'str' object has no attribute 'get'
        assetpricing.run(bad, tmp_path)
    assert "events" in str(e.value) and "code" in str(e.value) and "日期" in str(e.value)
    rc, data = _run_entry("asset-pricing", bad, tmp_path)
    assert rc == 1 and data["type"] == "LabError" and "trace" not in data
    ok = assetpricing.run({**bad, "events": [{"code": "600519.SH", "date": "2024-02-05"}]}, tmp_path)
    assert ok["events"] == 1


def test_options_greeks_and_strategy_say_what_file_they_need(tmp_path):
    name = sorted(options.STRATEGIES)[0]
    for params, what in (({"action": "greeks"}, "greeks"), ({"action": "strategy", "strategy": name}, "strategy")):
        with pytest.raises(LabError) as e:  # 此前「输入文件不存在：<工作目录>」
            options.run(params, tmp_path)
        assert str(e.value).startswith(f"{what} 需要 file"), str(e.value)
        rc, data = _run_entry("options", params, tmp_path)
        assert rc == 1 and "trace" not in data and data["error"].startswith(f"{what} 需要 file")


def test_unknown_model_name_is_an_error_not_silently_black_scholes(tmp_path):
    """python 引擎对不认识的 model 此前一路落到最后一个 else、按 bs 定价、退出码 0——拼错模型名会拿到「看着像样」的价格
    （2026-12-24 终验复验 F1-N4）。"""
    base = {"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.05, "q": 0, "sigma": 0.2}
    with pytest.raises(LabError, match="不认识的 model 'bsm'"):
        pricing.run({**base, "model": "bsm", "engine": "python"}, tmp_path)
    assert pricing.run({**base, "model": "bs", "engine": "python"}, tmp_path)["model"] == "black_scholes_merton"


def test_wrong_shape_parameters_are_blamed_by_name_without_a_traceback(tmp_path):
    """`S` 给成列表、`K` 给成 'abc'：此前回的是 TypeError / ValueError 的英文原文加一段回溯，不点明是哪个参数
    （2026-12-24 终验复验 G-142）。"""
    for name, bad in (("S", [100, 101]), ("K", "abc")):
        params = {"action": "price", "kind": "call", "S": bad if name == "S" else 100, "K": bad if name == "K" else 100,
                  "T": 1, "r": 0.05, "q": 0, "sigma": 0.2}
        pin, pout = tmp_path / f"{name}-in.json", tmp_path / f"{name}-out.json"
        pin.write_text(json.dumps(params), encoding="utf-8")
        rc = ENTRY.main(["pricing", "--params", str(pin), "--out", str(pout)])
        data = json.loads(pout.read_text(encoding="utf-8"))
        assert rc == 1 and data["type"] == "UsageError" and f"参数 ['{name}']" in data["error"] and "trace" not in data, data
    # 找不到是哪个参数的内部错误：照原样报，回溯留着
    pin, pout = tmp_path / "ok-in.json", tmp_path / "ok-out.json"
    pin.write_text(json.dumps({"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.05, "q": 0, "sigma": 0.2}), encoding="utf-8")
    assert ENTRY.main(["pricing", "--params", str(pin), "--out", str(pout)]) == 0

