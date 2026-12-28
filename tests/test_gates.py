"""研究门禁的对赌用例：每道门至少一个「不该通过」的反向用例。夹具是门禁逻辑用的合成记录，
不冒充行情数据（真实回测的读取在 test_finhack 里另测）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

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


def test_lookahead_scan_covers_scripts_under_work(tmp_path):
    """issue #33：研究脚本按任务书落在 work/——扫描跳过它时，对这类研究「lookahead 通过」是空转。"""
    d = _research(tmp_path)
    (d / "work" / "factor.py").write_text("import pandas as pd\nfactor_rev = close.shift(-5) / close - 1\n",
                                          encoding="utf-8")
    res = _by(gates.check(d, RESULTS))
    assert not res["lookahead"].passed, "work/ 下的脚本必须被扫"
    assert "work/factor.py" in res["lookahead"].detail


def test_lookahead_scan_still_skips_artifacts_and_notes(tmp_path):
    """artifacts / notes 是产物与记录、不是研究代码：里面的 .py 不算扫描对象（只把 work/ 纳入）。"""
    d = _research(tmp_path)
    (d / "artifacts" / "snippet.py").write_text("factor = close.shift(-1)\n", encoding="utf-8")
    (d / "notes" / "snippet.py").write_text("factor = close.shift(-1)\n", encoding="utf-8")
    res = _by(gates.check(d, RESULTS))
    assert res["lookahead"].passed, res["lookahead"].detail


# 第三方代码目录：研究脚本在 work/ 下自建虚拟环境是常见动作，里面的 .py 不是研究代码
# （独立评审 R6：此前 7724 个 .py 让 gate check 从 0.1 秒变 13 秒，lookahead 判不通过、90 条命中全来自 site-packages）
THIRD_PARTY_CODE = ("import pandas as pd\n"
                    "factor_rev = close.shift(-5) / close - 1\n"
                    "df['roe_ttm'] = df['income'] / df['pb_']\n")   # 负向 shift + 财务字段词：两类命中都占
THIRD_PARTY_DIRS = ["venv/lib/python3.12/site-packages", ".venv/lib/python3.12/site-packages",
                    "env/lib/python3.12/dist-packages", "node_modules/pkg/lib", "pkg/__pypackages__/x86_64",
                    ".tox/py312/lib/python3.12/site-packages", ".nox/lib/python3.12/site-packages"]


@pytest.mark.parametrize("rel", THIRD_PARTY_DIRS)
def test_lookahead_scan_skips_third_party_dirs_under_work(tmp_path, rel):
    """R6：work/ 下 site-packages / venv / node_modules / __pypackages__ / .tox / .nox / dist-packages 里的 .py 不扫。"""
    d = _research(tmp_path)
    p = d / "work" / rel / "x.py"
    p.parent.mkdir(parents=True)
    p.write_text(THIRD_PARTY_CODE, encoding="utf-8")
    assert p not in gates._py_files(d)
    res = _by(gates.check(d, RESULTS))
    assert res["lookahead"].passed, res["lookahead"].detail
    # 同样的内容放在 work/ 下的研究脚本里仍被点名（既有正例不能坏）
    (d / "work" / "factor.py").write_text(THIRD_PARTY_CODE, encoding="utf-8")
    res = _by(gates.check(d, RESULTS))
    assert not res["lookahead"].passed and "work/factor.py" in res["lookahead"].detail
    assert "x.py" not in res["lookahead"].detail


@pytest.mark.parametrize("rel", ["build", "env", "dist", "lib"])
def test_lookahead_scan_does_not_skip_broadly_named_dirs(tmp_path, rel):
    """跳过集合只收第三方的固定目录名：build / env / dist / lib 这类太泛的名字不跳——研究脚本常放在这些目录下。"""
    d = _research(tmp_path)
    p = d / "work" / rel / "x.py"
    p.parent.mkdir(parents=True)
    p.write_text("factor_rev = close.shift(-5) / close - 1\n", encoding="utf-8")
    assert p in gates._py_files(d)
    assert not _by(gates.check(d, RESULTS))["lookahead"].passed


def test_pruned_dirs_are_never_entered(tmp_path, monkeypatch):
    """剪枝是真的没下去：被跳过的目录里放一个不可读的子目录（chmod 000），遍历不报错；
    同时盯住 os.scandir——跳过目录底下的任何路径都没被列过。"""
    d = _research(tmp_path)
    third = d / "work" / "venv" / "lib" / "python3.12" / "site-packages"
    locked = third / "locked"
    locked.mkdir(parents=True)
    (third / "x.py").write_text(THIRD_PARTY_CODE, encoding="utf-8")
    (locked / "y.py").write_text(THIRD_PARTY_CODE, encoding="utf-8")
    locked.chmod(0o000)
    listed: list[str] = []
    real_scandir = os.scandir

    def spy(path="."):
        listed.append(os.path.abspath(os.fspath(path)))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", spy)
    try:
        assert gates._py_files(d) == []
        assert not any(p.startswith(str(third) + os.sep) for p in listed), "跳过的目录不该被列目录"
    finally:
        locked.chmod(0o700)   # 让 tmp_path 的清理删得掉


# 名为 .py 的命名管道：研究工作区是 agent 可写的，读 FIFO 会一直阻塞（独立复核 L4：gate check 被外层 timeout 杀）
@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="这个平台没有命名管道")
def test_py_files_collects_regular_files_only(tmp_path):
    """``_py_files`` 只收常规文件：FIFO / 套接字 / 设备文件不收（按目录项的类型在打开之前筛，不靠读的时候超时）；
    指向常规文件的符号链接照旧收，普通研究脚本照旧收。"""
    d = _research(tmp_path)
    real = d / "work" / "factor.py"
    real.write_text("factor_rev = close.shift(-5) / close - 1\n", encoding="utf-8")
    fifo = d / "work" / "pipe.py"
    os.mkfifo(fifo)
    link = d / "work" / "link.py"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):      # 平台不支持符号链接：只核常规文件与 FIFO
        link = None
    files = gates._py_files(d)
    assert fifo not in files, "命名管道不是研究代码，读了会一直阻塞"
    assert real in files
    assert link is None or link in files, "指向常规文件的符号链接照旧收"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="这个平台没有命名管道")
def test_gate_check_returns_promptly_when_a_fifo_is_named_py(tmp_path):
    """同上的命令行面，套看门狗：子进程里跑 ``gate check``，超过 20 秒没结束就判卡住（旧代码读 FIFO 一直阻塞，
    被外层 timeout 杀）。新代码不读它，正常给出门禁结论。"""
    d = _research(tmp_path)
    os.mkfifo(d / "work" / "pipe.py")
    repo = Path(gates.__file__).resolve().parents[1]
    code = ("import sys; from quantman import cli; "
            "sys.exit(cli.main(['gate', 'check', sys.argv[1], '--no-numbers']))")
    try:
        r = subprocess.run([sys.executable, "-c", code, str(d)], cwd=repo,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        pytest.fail("gate check 遇到名为 .py 的命名管道卡住（看门狗 20 秒）")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "门禁结论：通过" in r.stdout


@pytest.mark.parametrize("field", ["n_income_attr_p", "roe_ttm"])
def test_financial_fields_still_hit_by_prefix(field):
    """跳过第三方代码靠剪枝，不靠给 FIN_FIELDS_RE 加词边界：真实字段靠前缀命中，加了词边界这两个就漏判。"""
    assert any("ann_date" in p for p in gates.scan_lookahead_code(f"df['x'] = df['{field}'].rank()\n"))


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
    import tempfile
    from pathlib import Path as _P

    from quantman.gates import diagnose
    ws = _P(tempfile.mkdtemp())
    (ws / "a.py").write_text("x = df.close.shift(-1)\ny = filtfilt(b, a, x)\n", encoding="utf-8")
    out = diagnose(ws)
    kinds = [x["kind"] for x in out]
    assert "non_causal" in kinds
    hit = next(x for x in out if x["kind"] == "non_causal")
    assert hit["count"] == 2 and "filtfilt" in hit["detail"]


def test_diagnose_reports_warmup_sensitivity_on_a_trending_nav():
    import tempfile
    from pathlib import Path as _P

    from quantman.gates import diagnose
    ws = _P(tempfile.mkdtemp())
    # 前半段猛涨、后半段横盘：去掉前 20% 后年化会显著变化
    vals = [1.0 * (1.02 ** i) for i in range(60)] + [1.0 * (1.02 ** 59)] * 60
    (ws / "nav.csv").write_text("date,nav\n" + "".join(f"2024-01-01,{v}\n" for v in vals), encoding="utf-8")
    out = diagnose(ws)
    kinds = [x["kind"] for x in out]
    assert "warmup_sensitivity" in kinds, out
    assert next(x for x in out if x["kind"] == "warmup_sensitivity")["deltas"], "要给出各起点的年化差"


def test_check_with_diagnostics_never_fails_the_verdict():
    import tempfile
    from pathlib import Path as _P

    from quantman.gates import check
    ws = _P(tempfile.mkdtemp())
    (ws / "a.py").write_text("x = df.close.shift(-1)\n", encoding="utf-8")
    (ws / "attestations.json").write_text("{}", encoding="utf-8")
    gates = check(ws, diagnostics=True)
    assert all(g.passed for g in gates if g.gate.startswith("diag:")), "诊断是警告，不能参与裁决"


# ------------------------------------------------------------------ 研究声明（警告级：参数化前视 / 试验台账）
# 评审点名的两处最致命、成本却最低的缺口：模型的知识截止日此前没有任何声明要求；试验次数只写在部分任务书的
# 「如实讨论」里，门禁既不记「这是第几次尝试」也不数回测次数。
DECLARED = {**ATT, "attempt": 1, "cumulative_backtests": 1, "model": "glm-4.6",
            "knowledge_cutoff": "2017-12", "backtest_start": "2018-01-02"}
DECLARED_REPORT = ("# 研报\n\n## 研究声明\n\n本次第 1 次尝试，累计 1 次回测；模型 `glm-4.6`，知识截止 2017-12，"
                   "回测起点 2018-01-02。\n\n" + REPORT)


def _kinds(ws):
    return {d["kind"]: d for d in gates.declarations(ws)}


def test_declarations_are_clean_when_declared_consistently(tmp_path):
    ws = _research(tmp_path, att=DECLARED, report=DECLARED_REPORT)
    _write_json(ws / "work/session.json", {"session_id": "s", "model": "glm-4.6"})
    assert gates.declarations(ws) == []
    res = gates.check(ws, RESULTS, diagnostics=True)
    assert gates.passed(res) and not [g for g in res if g.gate.startswith("diag:decl:")]


def test_missing_declarations_are_named_with_how_to_fix(tmp_path):
    ws = _research(tmp_path)
    hit = _kinds(ws)
    assert {"attempts_missing", "model_missing", "cutoff_unknown", "backtest_start_missing",
            "report_section_missing"} <= set(hit), hit.keys()
    assert "attempt" in hit["attempts_missing"]["hint"] and "cumulative_backtests" in hit["attempts_missing"]["hint"]
    res = gates.check(ws, RESULTS, diagnostics=True)
    assert gates.passed(res), "声明缺失只是警告，不参与裁决"
    assert all(g.passed and g.severity == "warn" for g in res if g.gate.startswith("diag:"))
    text = gates.render(res)
    assert "[!]" in text and "[‼]" not in text
    assert json.loads(gates.to_json(res))["gates"][-1]["severity"] == "warn", "分级随 JSON 一起落盘"


def test_backtest_start_before_knowledge_cutoff_is_flagged_red(tmp_path):
    """参数化前视：模型的训练语料里可能已经含有回测期之后的事，样本内收益不能当作无前视的证据——关系不满足的标红。"""
    ws = _research(tmp_path, att={**DECLARED, "knowledge_cutoff": "2025-04", "backtest_start": "2024-06"},
                   report=DECLARED_REPORT)
    hit = _kinds(ws)
    assert hit["cutoff_violation"]["severity"] == "risk" and "参数化前视" in hit["cutoff_violation"]["detail"]
    res = gates.check(ws, RESULTS, diagnostics=True)
    red = [g for g in res if g.severity == "risk"]
    assert red and all(g.passed for g in red), "标红，但不参与裁决"
    assert "[‼]" in gates.render(res) and "风险提示" in gates.render(res)
    # 截止日只写到月：按那个月底算（可能见过月底之前的数据）——同月里的起点也算早于
    assert "cutoff_violation" in _kinds(_research(tmp_path, att={**DECLARED, "knowledge_cutoff": "2018-01"},
                                                  report=DECLARED_REPORT, name="r2"))
    # 起点不早于截止日：不点名；只写到年时截止日按 12-31、起点按 01-01
    assert "cutoff_violation" not in _kinds(_research(tmp_path, att={**DECLARED, "knowledge_cutoff": "2018-01",
                                                       "backtest_start": "2018-02-01"},
                                                       report=DECLARED_REPORT, name="r3"))
    assert "cutoff_violation" not in _kinds(_research(tmp_path, att={**DECLARED, "knowledge_cutoff": "2017",
                                                                  "backtest_start": "2018"},
                                                       report=DECLARED_REPORT, name="r4"))


def test_unknown_or_unparseable_cutoff_is_a_warning_not_a_guess(tmp_path):
    for i, value in enumerate(("unknown", "未知", "", None, "2024Q1")):
        hit = _kinds(_research(tmp_path, att={**DECLARED, "knowledge_cutoff": value}, report=DECLARED_REPORT, name=f"u{i}"))
        assert "cutoff_unknown" in hit and "cutoff_violation" not in hit, value
    assert "backtest_start_missing" in _kinds(_research(tmp_path, att={**DECLARED, "backtest_start": None},
                                                         report=DECLARED_REPORT, name="u9"))
    # 没有回测记录的研究（纯因子筛洗）不要求回测起点
    no_bt = _kinds(_research(tmp_path, att={**DECLARED, "backtest_start": None}, run=None,
                             report=DECLARED_REPORT, name="u10"))
    assert "backtest_start_missing" not in no_bt


def test_trial_ledger_counts_backtests_and_asks_about_multiple_testing(tmp_path):
    """声明齐全时：累计回测次数少于本工作区的回测记录 = 台账少记；多次尝试而研报不提多重检验 = 点名。"""
    assert "backtests_understated" in _kinds(_research(tmp_path, att={**DECLARED, "attempt": 3, "cumulative_backtests": 0},
                                                        report=DECLARED_REPORT))
    hit = _kinds(_research(tmp_path, att={**DECLARED, "attempt": 3, "cumulative_backtests": 12},
                           report=DECLARED_REPORT, name="m1"))
    assert hit["multiple_testing"]["severity"] == "warn" and "第 3 次尝试" in hit["multiple_testing"]["detail"]
    fixed = _research(tmp_path, att={**DECLARED, "attempt": 3, "cumulative_backtests": 12},
                      report=DECLARED_REPORT.replace("## 研究声明", "## 研究声明\n\n经 BH（Benjamini-Hochberg）多重检验校正后不显著。"),
                      name="m2")
    assert "multiple_testing" not in _kinds(fixed)
    assert "multiple_testing" not in _kinds(_research(tmp_path, att=DECLARED, report=DECLARED_REPORT, name="m3")), \
        "第一次尝试、一次回测：不要求多重检验"
    half = _kinds(_research(tmp_path, att={**DECLARED, "cumulative_backtests": "many"}, report=DECLARED_REPORT, name="m4"))
    assert "attempts_missing" in half and "累计回测次数" in half["attempts_missing"]["detail"], "写成字符串的次数读不出来：点名"


def test_declared_model_is_checked_against_the_session_record(tmp_path):
    ws = _research(tmp_path, att=DECLARED, report=DECLARED_REPORT)
    _write_json(ws / "work/session.json", {"session_id": "s", "model": "deepseek-chat"})
    hit = _kinds(ws)
    assert "model_mismatch" in hit and "deepseek-chat" in hit["model_mismatch"]["detail"]
    _write_json(ws / "work/session.json", {"session_id": "s", "model": "GLM-4.6"})
    assert "model_mismatch" not in _kinds(ws), "大小写差异不算不一致"
    (ws / "work/session.json").unlink()
    assert "model_mismatch" not in _kinds(ws), "没有会话记录（手工放进来的工作区）不乱点"
