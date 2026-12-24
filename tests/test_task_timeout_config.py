"""研究员派出的子代理的超时可配（quantman 侧）。

起因：两个研究任务的独立复核（审稿人 / 风控官）连派 6 次都撞 loadn 写死的 300 秒——
到点被掐、成果不回传。现在取值链（高→低）：命令行 ``--task-timeout`` > 任务书
``budget.task_timeout_s``（两者都走引擎的 ``--task-timeout``）> 数据根 config.yaml 的
``engines.helmopc.task_timeout_s``（环境变量 ``HELMOPC_TASK_TIMEOUT_S``）> 引擎缺省 3600。

三条纪律各有对赌：
- 没给就不传旗标（钉着旧引擎的部署缺省路径零影响）；
- 给了必须在取值域内（任务书解析、research 入口两处同一把尺）；
- ``doctor`` 认旗标不认版本号——装的是不支持它的旧引擎时如实告警并指路。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from quantman import agent, doctor
from quantman.agent import (
    TASK_TIMEOUT_MAX_S,
    TASK_TIMEOUT_MIN_S,
    build_cmd,
    research,
)
from quantman.cli import main
from quantman.doctor import TASK_TIMEOUT_FLAG, exit_code, probe_task_timeout
from quantman.engine import ENGINE

_STUB_ENGINE = (
    "import json,sys\n"
    "print(json.dumps({'type':'system','subtype':'init','session_id':'sid-stub'}))\n"
    "print(json.dumps({'type':'result','subtype':'success','result':'ok','session_id':'sid-stub'}))\n"
)


# ------------------------------------------------------------------ argv 契约

def test_build_cmd_carries_task_timeout_before_separator():
    cmd = build_cmd("想法", session_id="sid-1", task_timeout_s=900)
    assert cmd[cmd.index("--task-timeout") + 1] == "900"
    assert cmd.index("--task-timeout") < cmd.index("--"), "全部旗标在 -- 之前"
    assert cmd[-1] == "想法", "想法恒为 argv[-1]"
    c2 = build_cmd("x", task_timeout_s=900.7)
    assert c2[c2.index("--task-timeout") + 1] == "900", "取整成秒"


@pytest.mark.parametrize("unset", [None, 0, 0.0])
def test_build_cmd_omits_flag_when_unset(unset):
    """没给就不传：钉着旧引擎（不认该旗标）的部署，缺省路径零影响。"""
    assert "--task-timeout" not in build_cmd("x", task_timeout_s=unset)


def test_doctor_probe_and_build_cmd_agree_on_flag():
    """doctor 认的旗标必须就是 build_cmd 写进 argv 的那个（两处各写一份字符串，靠对赌防漂移）。"""
    assert TASK_TIMEOUT_FLAG in build_cmd("x", task_timeout_s=60)


# ------------------------------------------------------------------ research 入口

@pytest.mark.parametrize("bad", [TASK_TIMEOUT_MIN_S - 1, TASK_TIMEOUT_MAX_S + 1, -5, float("nan")])
def test_research_rejects_out_of_range_task_timeout(tmp_path, bad):
    with pytest.raises(ValueError, match="task_timeout_s 需在"):
        research("想法", root=tmp_path, provider="fake", task_timeout_s=bad)
    assert not (tmp_path / "research").exists(), "坏值在起引擎之前就拒，不留半截工作区"


@pytest.mark.parametrize("ok", [TASK_TIMEOUT_MIN_S, 900, TASK_TIMEOUT_MAX_S])
def test_research_accepts_boundary_values_without_spawning(tmp_path, monkeypatch, ok):
    """取值域两端可用：这里只验证入口不拒（引擎换成不执行的桩，避免真起子进程）。"""
    def _boom(*a, **k):   # 入口校验之后才会走到起引擎；本用例只关心校验
        raise RuntimeError("不应走到这里")
    monkeypatch.setattr(agent, "research_env", _boom)
    with pytest.raises(RuntimeError, match="不应走到这里"):
        research("想法", root=tmp_path, provider="fake", task_timeout_s=ok)


def test_research_passes_flag_to_engine_and_records_it(tmp_path, monkeypatch):
    """端到端（桩引擎，与装的是哪一代引擎无关）：旗标进了引擎 argv、本轮上限落进会话记录。"""
    seen: dict = {}
    real_build = agent.build_cmd

    def _build(idea, **kw):        # 记下真正交给引擎的 argv（其余照旧）
        seen["cmd"] = real_build(idea, **kw)
        return seen["cmd"]

    monkeypatch.setattr(agent, "build_cmd", _build)
    monkeypatch.setattr(agent, "resolve_engine_bin", lambda: [sys.executable, "-c", _STUB_ENGINE])
    monkeypatch.setattr(agent, "analysis_python", lambda: None)
    rc, result = research("quantman task-timeout smoke", root=tmp_path, provider="fake",
                          task_timeout_s=1200, out=lambda _x: None)
    assert rc == 0 and result.get("subtype") == "success"
    assert seen["cmd"][seen["cmd"].index("--task-timeout") + 1] == "1200"
    meta = json.loads(next((tmp_path / "research").glob("*/work/session.json")).read_text(encoding="utf-8"))
    assert meta["task_timeout_s"] == 1200, "这一轮给子代理的上限要落盘，事后能对账"


def test_research_without_task_timeout_records_null(tmp_path):
    rc, _ = research("quantman smoke test", root=tmp_path, provider="fake", out=lambda _x: None)
    assert rc == 0
    meta = json.loads(next((tmp_path / "research").glob("*/work/session.json")).read_text(encoding="utf-8"))
    assert meta["task_timeout_s"] is None


def test_research_real_engine_accepts_the_flag(tmp_path):
    """真引擎：装的引擎必须认 ``--task-timeout``——不认就是钉点太旧
    （loadn 2026-12-15 之前的提交写死 300 秒；HelmOPC 全系支持），`quantman doctor` 的 task_timeout 会同时告警。"""
    rc, result = research("quantman task-timeout real engine", root=tmp_path, provider="fake",
                          task_timeout_s=900, out=lambda _x: None)
    assert rc == 0, "已安装的引擎不认 --task-timeout：升级引擎（见 quantman doctor）"
    assert result.get("subtype") == "success"


# ------------------------------------------------------------------ 任务书预算

_TASK = ("---\nid: tt-demo\ntitle: 子代理上限演示\ngate: none\nwrites: read-only\n"
         "budget: {{max_turns: 60, task_timeout_s: {tt}}}\n---\n正文\n")


def test_task_book_budget_task_timeout_is_parsed_and_shown():
    from quantman.tasks import parse_task
    t = parse_task(_TASK.format(tt="1800"))
    assert t.task_timeout_s == 1800
    assert "子代理 ≤1800s" in t.summary() and "预算：60 轮" in t.summary()


@pytest.mark.parametrize("tt", ["29", "86401", "-5"])
def test_task_book_budget_task_timeout_rejects_out_of_range(tt):
    from quantman.tasks import TaskError, parse_task
    with pytest.raises(TaskError, match="不能为负|task_timeout_s 需在"):   # -5 走「不能为负」那道门
        parse_task(_TASK.format(tt=tt))


def test_task_book_without_task_timeout_means_engine_default():
    from quantman.tasks import parse_task
    t = parse_task(_TASK.format(tt="0"))
    assert t.task_timeout_s == 0, "0 = 不给（走引擎缺省），与 max_turns 的缺省语义一致"
    assert "子代理 ≤" not in t.summary(), "没给就不显示这一项"


# ------------------------------------------------------------------ 命令行：旗标 > 任务书 > 不给

class _Fake:
    def __init__(self):
        self.calls = []

    def __call__(self, idea, **kw):
        self.calls.append(kw)
        return 0, {"subtype": "success"}


def _root(tmp_path: Path, task_timeout: str) -> Path:
    (tmp_path / "tasks").mkdir()
    budget = f"\nbudget: {{task_timeout_s: {task_timeout}}}" if task_timeout else ""
    (tmp_path / "tasks" / "tt-cli.md").write_text(
        "---\nid: tt-cli\ntitle: 命令行对照\ngate: none\nwrites: read-only" + budget + "\n---\n正文\n",
        encoding="utf-8")
    return tmp_path


def test_task_run_takes_task_book_value(tmp_path, monkeypatch):
    fake = _Fake()
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "tt-cli", "--home", str(_root(tmp_path, "1800"))])
    assert rc == 0 and fake.calls[0]["task_timeout_s"] == 1800.0


def test_task_run_flag_overrides_task_book(tmp_path, monkeypatch):
    fake = _Fake()
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "tt-cli", "--home", str(_root(tmp_path, "1800")), "--task-timeout", "900"])
    assert rc == 0 and fake.calls[0]["task_timeout_s"] == 900.0, "命令行显式给了就以它为准"


def test_task_run_without_either_passes_none(tmp_path, monkeypatch):
    fake = _Fake()
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "tt-cli", "--home", str(_root(tmp_path, ""))])
    assert rc == 0 and fake.calls[0]["task_timeout_s"] is None


def test_task_run_rejects_out_of_range_flag(tmp_path, monkeypatch, capsys):
    """真 research 入口校验（不替身）：坏值在起引擎之前拒，退出码 2、stderr 说明取值域。"""
    def _no_engine(*a, **k):       # 校验不过就不该走到起引擎这一步
        raise AssertionError("坏值不该走到起引擎")
    monkeypatch.setattr(agent, "build_cmd", _no_engine)
    rc = main(["task", "run", "tt-cli", "--home", str(_root(tmp_path, "")), "--task-timeout", "5"])
    assert rc == 2 and "task_timeout_s 需在" in capsys.readouterr().err


# ------------------------------------------------------------------ 数据根配置 → 引擎环境

def test_config_engines_task_timeout_becomes_engine_env(tmp_path, monkeypatch):
    """config.yaml 引擎段的 task_timeout_s 是部署级缺省：命令行研究经 llm_overrides 进引擎环境
    （dashboard 那条路由控制面自己读同一个键）。进程里已有的同名变量优先。"""
    from quantman.bootstrap import llm_overrides
    monkeypatch.delenv("HELMOPC_TASK_TIMEOUT_S", raising=False)
    (tmp_path / "config.yaml").write_text(
        "engines:\n  helmopc:\n    task_timeout_s: 2400\n", encoding="utf-8")
    # 过渡期正式名与旧名镜像各一份：哪一代的引擎都读得到
    assert llm_overrides(tmp_path, {}) == {"HELMOPC_TASK_TIMEOUT_S": "2400", "LOADN_TASK_TIMEOUT_S": "2400"}
    assert "HELMOPC_TASK_TIMEOUT_S" not in llm_overrides(tmp_path, {"HELMOPC_TASK_TIMEOUT_S": "900"})
    assert "HELMOPC_TASK_TIMEOUT_S" not in llm_overrides(tmp_path, {"LOADN_TASK_TIMEOUT_S": "900"}), "旧名镜像设了也算"
    (tmp_path / "config.yaml").write_text("engines:\n  helmopc: {}\n", encoding="utf-8")
    assert llm_overrides(tmp_path, {}) == {}


# ------------------------------------------------------------------ doctor：装的是旧引擎要说

class _CP:
    def __init__(self, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = 0, stdout, stderr


def test_doctor_probe_ok_when_flag_present(monkeypatch):
    monkeypatch.setattr(doctor, "resolve_engine_bin", lambda: ["/bin/helmopc"])
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **k: _CP("usage: … [--task-timeout SECONDS] …"))
    p = probe_task_timeout()
    assert p.status == "ok" and p.required is False and exit_code([p]) == 0


def test_doctor_probe_warns_on_old_loadn(monkeypatch):
    """旧 loadn 的 --help 里没有这个旗标：可选项告警（不拦使用），文案说清后果并指路。"""
    monkeypatch.setattr(doctor, "resolve_engine_bin", lambda: ["/bin/helmopc"])
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **k: _CP("usage: … [--max-turns N] …"))
    p = probe_task_timeout()
    assert p.status == "warn" and p.required is False
    assert "300" in p.detail and "成果不回传" in p.detail
    assert f"升级 {ENGINE}" in p.hint
    assert exit_code([p]) == 0, "只是告警，不把体检判红"


def test_doctor_probe_survives_unrunnable_engine(monkeypatch):
    def _boom(*a, **k):
        raise OSError("no such file")
    monkeypatch.setattr(doctor, "resolve_engine_bin", lambda: ["/nope/helmopc"])
    monkeypatch.setattr(doctor.subprocess, "run", _boom)
    p = probe_task_timeout()
    assert p.status == "warn" and "无法向引擎 --help 探测" in p.detail


def test_env_layer_task_timeout_below_the_floor_falls_back_to_default(tmp_path, monkeypatch):
    """30 秒的下限此前只在旗标与任务书两层把门，环境变量写 10 也照用（2026-12-24 终验复验 F6d-N2）。"""
    from quantman import cli

    monkeypatch.setenv("HELMOPC_TASK_TIMEOUT_S", "10")
    assert cli._effective_task_timeout_s(tmp_path, None, None) == (3600.0, "default")
    monkeypatch.setenv("HELMOPC_TASK_TIMEOUT_S", "45")
    assert cli._effective_task_timeout_s(tmp_path, None, None) == (45.0, "env")


def test_wall_clock_seconds_are_written_in_plain_words():
    """`--timeout 0.2` 的超时提示此前写成「超过 0s」（2026-12-24 终验复验 F6d-N5）。"""
    assert agent._fmt_secs(0.2) == "0.2s" and agent._fmt_secs(1.5) == "1.5s" and agent._fmt_secs(12.4) == "12s"
