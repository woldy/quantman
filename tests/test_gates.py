"""研究门禁的对赌用例：每道门至少一个「不该通过」的反向用例。夹具是门禁逻辑用的合成记录，
不冒充行情数据（真实回测的读取在 test_finhack 里另测）。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from quantman import cli, gates

PKL = "/r/a.pkl"
INDICATORS = {  # 结构与真实回测结果一致（数值取自一次真实 buyhold 回测）
    "total_return": 0.0004432100000000272, "annual_return": 0.0019270988951574086,
    "sharpe_ratio": -45.349024586483054, "max_drawdown": -0.00021988495399310825,
    "excess_return": -0.026188574031482448, "information_ratio": -0.1429066353142491,
}
RESULTS = {PKL: {"indicators": INDICATORS, "cash": 1000443.21, "strategy": "buyhold"}}
ATT = {"lookahead": "标签用未来收益的负向 shift；财务因子按公告日 +1 对齐",
       "survivorship": "股票池取自 panel.parquet，含退市股",
       "rule_mode": "回测均设置 FINHACK_RULE_MODE=versioned"}
RUN = {"returncode": 0, "cmd": ["finhack", "trader", "run", "--vendor=backtest", "market=cn_stock",
                                "cash=1000000", "strategy=buyhold"],
       "env": {"FINHACK_RULE_MODE": "versioned"}, "saved_result": PKL}
REPORT = ("# 研报\n\n总收益 0.0443%，夏普 -45.35，最大回撤 -0.02%，信息比率 -0.14，"
          "期末权益 1,000,443.21 元，初始资金 1000000 元。区间 2024-01-02 至 2024-03-29，"
          "标的 600036.SH。\n\n```python\nrate = 0.99  # 代码块里的数字不计\n```\n")


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _research(tmp_path: Path, *, att=ATT, run=RUN, report: str | None = REPORT,
              code: str | None = None, name: str = "research") -> Path:
    d = tmp_path / name
    for sub in ("work", "artifacts", "notes"):
        (d / sub).mkdir(parents=True)
    if att is not None:
        _write_json(d / "attestations.json", att)
    if run is not None:
        _write_json(d / "work/finhack_runs/20260101-000000-1-trader.json", run)
    if report is not None:
        (d / "artifacts/report.md").write_text(report, encoding="utf-8")
    if code is not None:
        (d / "strategy.py").write_text(code, encoding="utf-8")
    return d


def _by(results):
    return {r.gate: r for r in results}


def test_all_gates_pass_on_a_compliant_research_dir(tmp_path):
    res = gates.check(_research(tmp_path), RESULTS)
    assert gates.passed(res), gates.render(res)
    assert [r.gate for r in res] == ["attestations", "rule_mode", "universe", "lookahead", "numbers"]


def test_missing_attestations_fails_closed(tmp_path):
    res = _by(gates.check(_research(tmp_path, att=None), RESULTS))
    assert not res["attestations"].passed and not res["universe"].passed and not res["lookahead"].passed
    assert res["rule_mode"].passed and res["numbers"].passed, "其余各门独立裁决"


def test_partial_attestations_name_the_missing_one(tmp_path):
    res = gates.gate_attestations({"lookahead": "ok", "survivorship": "  ", "rule_mode": "x"})
    assert not res.passed and "survivorship" in res.detail and "lookahead" not in res.detail


def test_backtest_without_versioned_rule_mode_fails(tmp_path):
    bad = dict(RUN, env={"FINHACK_RULE_MODE": "anachronistic"})
    res = _by(gates.check(_research(tmp_path, run=bad), RESULTS))
    assert not res["rule_mode"].passed and "anachronistic" in res["rule_mode"].detail


def test_unset_rule_mode_fails(tmp_path):
    bad = dict(RUN, env={})
    res = gates.gate_rule_mode([bad])
    assert not res.passed and "未设" in res.detail


def test_no_run_record_at_all_fails(tmp_path):
    res = _by(gates.check(_research(tmp_path, run=None), {}))
    assert not res["rule_mode"].passed and "未发现回测运行记录" in res["rule_mode"].detail
    assert not res["numbers"].passed, "没有结果文件也不能默认通过"


def test_check_trading_is_not_counted_as_backtest():
    assert gates._is_backtest({"cmd": ["finhack", "check", "--target=data"]}) is False
    assert gates._is_backtest({"cmd": ["finhack", "trader", "run"]}) is True


def test_current_constituents_universe_fails(tmp_path):
    att = dict(ATT, survivorship="用沪深300现行成分股回溯")
    res = gates.gate_universe(att)
    assert not res.passed and "退市" in res.detail


def test_negative_shift_in_feature_assignment_fails(tmp_path):
    code = "import pandas as pd\nfactor_rev = close.shift(-5) / close - 1\nlabel_5 = close.shift(-5) / open.shift(-1) - 1\n"
    assert gates.scan_lookahead_code(code), "特征赋值里的负向 shift 必须被抓到"
    res = _by(gates.check(_research(tmp_path, code=code), RESULTS))
    assert not res["lookahead"].passed and "strategy.py" in res["lookahead"].detail


def test_negative_shift_only_in_labels_is_fine():
    code = "label_5 = close.shift(-5) / open.shift(-1) - 1\nsignal = close / close.shift(5) - 1\n"
    assert gates.scan_lookahead_code(code) == []


def test_financial_fields_without_ann_date_fails():
    code = "df['pe'] = df['peTtm_0']\ndf['x'] = df['pb_0'].rank()\n"
    problems = gates.scan_lookahead_code(code)
    assert any("ann_date" in p for p in problems)


def test_untraced_number_fails_and_is_named(tmp_path):
    report = REPORT + "\n年化收益 0.99%。\n"
    res = gates.gate_numbers(_research(tmp_path, report=report), [RUN], RESULTS)
    assert not res.passed and "0.99%" in res.detail


def test_numbers_gate_fails_when_result_file_cannot_be_read(tmp_path):
    res = gates.gate_numbers(_research(tmp_path), [RUN], {})
    assert not res.passed and "未能读取" in res.detail


def test_numbers_gate_can_be_skipped_explicitly(tmp_path):
    assert gates.gate_numbers(_research(tmp_path), [RUN], {}, enabled=False).passed


def test_untraced_numbers_rules():
    cands = [0.18325652950889404, 0.00044321, 1000443.21, 1000000.0]
    text = "跟踪误差 18.33%，18% 也算；共 50 只，252 日；2024-01-02；600036.SH；共 1,000,443.21 元；0.0443%"
    assert gates.untraced_numbers(text, cands) == []
    assert gates.untraced_numbers("跟踪误差 20.00%", cands) == ["20.00%"]
    assert gates.untraced_numbers("总收益 0.05%", cands) == ["0.05%"], "打印精度对不上就是追不到"


def test_sign_convention_of_drawdown_is_tolerated():
    cands = [-0.00021988495399310825]
    assert gates.untraced_numbers("最大回撤 0.02%", cands) == []
    assert gates.untraced_numbers("最大回撤 0.03%", cands) == ["0.03%"]


def test_cli_gate_check_exit_code_is_the_verdict(tmp_path, capsys):
    d = _research(tmp_path)
    assert cli.main(["gate", "check", str(d), "--no-numbers"]) == 0
    assert "门禁结论：通过" in capsys.readouterr().out
    assert cli.main(["gate", "check", str(d), "--json", "--no-numbers"]) == 0
    assert json.loads(capsys.readouterr().out)["passed"] is True
    (d / "attestations.json").unlink()
    assert cli.main(["gate", "check", str(d), "--no-numbers"]) == 1
    assert "门禁结论：不通过" in capsys.readouterr().out


def test_cli_gate_check_missing_dir_is_usage_error(capsys, tmp_path):
    assert cli.main(["gate", "check", str(tmp_path / "nope")]) == 2
    assert "不存在" in capsys.readouterr().err
    assert cli.main(["gate"]) == 2


# ------------------------------------------------------------------ 证据登记（自己算的数字）
FACTOR_REPORT = "# 因子研报\n\nIC 均值 0.0312，ICIR 0.45，t 值 2.31。\n"
NO_BT = "本研究为因子筛洗，未回测；组合收益由自写 pandas 脚本计算"


def _factor_research(tmp_path: Path, *, evidence, report: str = FACTOR_REPORT, name: str) -> Path:
    att = dict(ATT, rule_mode=NO_BT, evidence=evidence)
    return _research(tmp_path, att=att, run=None, report=report, name=name)


def _write_evidence(d: Path) -> None:
    (d / "work/ic.py").write_text("print('ic')\n", encoding="utf-8")
    (d / "work/ic.json").write_text(
        json.dumps({"ic_mean": 0.03123, "icir": 0.452, "t": 2.312}), encoding="utf-8")


def test_declared_no_backtest_passes_rule_mode_but_silence_fails():
    assert gates.gate_rule_mode([], {"rule_mode": NO_BT}).passed
    assert gates.gate_rule_mode([], {"rule_mode": ATT["rule_mode"]}).passed is False
    assert gates.gate_rule_mode([], None).passed is False, "没有声明也没有回测记录：fail-closed"
    assert gates.gate_rule_mode([RUN], {"rule_mode": NO_BT}).passed, "有回测记录时照常核对记录"


def test_evidence_makes_self_computed_numbers_traceable(tmp_path):
    ev = [{"result": "work/ic.json", "script": "work/ic.py"}]
    d = _factor_research(tmp_path, evidence=ev, name="r1")
    _write_evidence(d)
    res = gates.check(d, {})
    assert gates.passed(res), gates.render(res)
    assert "1 个登记的证据文件" in _by(res)["numbers"].detail
    # 没登记证据：同样的研报，数字追不到来源
    d = _factor_research(tmp_path, evidence=[], name="r2")
    _write_evidence(d)
    res = _by(gates.check(d, {}))
    assert not res["numbers"].passed and "0.0312" in res["numbers"].detail
    # 登记了证据但研报里掺了别的数字：点名拦下
    d = _factor_research(tmp_path, evidence=ev, report=FACTOR_REPORT + "\n年化 12.34%。\n", name="r3")
    _write_evidence(d)
    res = _by(gates.check(d, {}))
    assert not res["numbers"].passed and "12.34%" in res["numbers"].detail


def test_evidence_registration_problems_fail_closed(tmp_path):
    good = [{"result": "work/ic.json", "script": "work/ic.py"}]
    cases: dict[str, Path] = {}
    n = 0

    def fresh(evidence) -> Path:
        nonlocal n
        n += 1
        return _factor_research(tmp_path, evidence=evidence, name=f"r{n}")

    cases["证据文件不存在"] = fresh(good)                        # 没写结果文件
    d = fresh([{"result": "work/ic.json", "script": "work/no.py"}])
    _write_evidence(d)
    cases["脚本不存在"] = d
    cases["不在工作区内"] = fresh([{"result": "../../../etc/hostname"}])
    d = fresh(good)
    (d / "work/ic.json").write_text("{not json", encoding="utf-8")
    (d / "work/ic.py").write_text("print('ic')\n", encoding="utf-8")
    cases["读不出"] = d
    d = fresh(good)
    _write_evidence(d)
    now = time.time()
    os.utime(d / "work/ic.json", (now - 500, now - 500))
    os.utime(d / "work/ic.py", (now, now))
    cases["早于其脚本"] = d
    for why, d in cases.items():
        res = _by(gates.check(d, {}))
        assert not res["numbers"].passed, why
        assert "证据" in res["numbers"].detail, (why, res["numbers"].detail)
    assert "早于其脚本" in _by(gates.check(cases["早于其脚本"], {}))["numbers"].detail
    assert "未做回测" in _by(gates.check(cases["早于其脚本"], {}))["rule_mode"].detail


def test_evidence_entry_forms():
    got = gates.load_evidence({"evidence": ["work/a.json", {"result": "work/b.json"}, 42, "  "]})
    assert got == [{"result": "work/a.json"}, {"result": "work/b.json"}]
    assert gates.load_evidence(None) == [] and gates.load_evidence({"evidence": "work/a.json"}) == []


# ------------------------------------------------------------------ 诊断（警告级，不参与裁决）
def test_diagnose_flags_non_causal_writings():
    from quantman.gates import diagnose
    import tempfile
    from pathlib import Path as _P
    ws = _P(tempfile.mkdtemp())
    (ws / "a.py").write_text("x = df.close.shift(-1)\ny = filtfilt(b, a, x)\n", encoding="utf-8")
    out = diagnose(ws)
    kinds = [x["kind"] for x in out]
    assert "non_causal" in kinds
    hit = next(x for x in out if x["kind"] == "non_causal")
    assert hit["count"] == 2 and "filtfilt" in hit["detail"]


def test_diagnose_reports_warmup_sensitivity_on_a_trending_nav():
    from quantman.gates import diagnose
    import tempfile
    from pathlib import Path as _P
    ws = _P(tempfile.mkdtemp())
    # 前半段猛涨、后半段横盘：去掉前 20% 后年化会显著变化
    vals = [1.0 * (1.02 ** i) for i in range(60)] + [1.0 * (1.02 ** 59)] * 60
    (ws / "nav.csv").write_text("date,nav\n" + "".join(f"2024-01-01,{v}\n" for v in vals), encoding="utf-8")
    out = diagnose(ws)
    kinds = [x["kind"] for x in out]
    assert "warmup_sensitivity" in kinds, out
    assert next(x for x in out if x["kind"] == "warmup_sensitivity")["deltas"], "要给出各起点的年化差"


def test_check_with_diagnostics_never_fails_the_verdict():
    from quantman.gates import check, passed
    import tempfile
    from pathlib import Path as _P
    ws = _P(tempfile.mkdtemp())
    (ws / "a.py").write_text("x = df.close.shift(-1)\n", encoding="utf-8")
    (ws / "attestations.json").write_text("{}", encoding="utf-8")
    gates = check(ws, diagnostics=True)
    assert all(g.passed for g in gates if g.gate.startswith("diag:")), "诊断是警告，不能参与裁决"
