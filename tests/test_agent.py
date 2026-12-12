"""quantman research（loadn 引擎子进程 + stream-json）的用例：argv 契约、环境隔离、fake provider 端到端。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from quantman import agent
from quantman.agent import build_cmd, new_workspace, research, research_env


def test_build_cmd_contract_idea_last_and_flags_before_separator():
    cmd = build_cmd("verify low-vol factor", session_id="11111111-2222-3333-4444-555555555555",
                    model="sonnet", max_turns=7)
    assert cmd[-1] == "verify low-vol factor" and cmd[-2] == "--"
    i_sep = cmd.index("--")
    assert all(cmd.index(f) < i_sep for f in ("--verbose", "--output-format", "--model", "--max-turns",
                                               "--session-id"))
    assert "--dangerously-skip-permissions" not in cmd, "默认不得跳过引擎权限"
    assert cmd[cmd.index("--session-id") + 1] == "11111111-2222-3333-4444-555555555555"


def test_build_cmd_yolo_is_opt_in_and_resume_replaces_session_id():
    assert "--dangerously-skip-permissions" in build_cmd("x", yolo=True)
    cmd = build_cmd("x", session_id="new-id", resume="old-id")
    assert "--resume" in cmd and cmd[cmd.index("--resume") + 1] == "old-id"
    assert "--session-id" not in cmd


def test_build_cmd_completion_gate_is_on_by_default():
    """完工自检（--grind）缺省开：模型以纯文本收工前要核对任务里提到的产物真的存在。"""
    assert "--grind" in build_cmd("x")
    assert "--grind" not in build_cmd("x", grind=False)


def test_research_env_strips_host_session_vars_and_sets_engine_home(tmp_path, monkeypatch):
    for k, v in {"LOADN_SESSION_ID": "host", "LOADN_STEER_FILE": "/x", "LOADN_WEBUI_HOME": "/host",
                 "LOADN_STEALTH": "cc", "KEEP_ME": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("LOADN_PROVIDER", raising=False)
    env = research_env(tmp_path, provider="fake")
    assert "LOADN_SESSION_ID" not in env and "LOADN_STEER_FILE" not in env
    assert "LOADN_WEBUI_HOME" not in env and "LOADN_STEALTH" not in env
    assert env["LOADN_HOME"] == str(tmp_path / "engine_home") and env["LOADN_PROVIDER"] == "fake"
    assert env["KEEP_ME"] == "1"


def test_workspace_slug_and_dirs(tmp_path):
    ws = new_workspace(tmp_path, "检验 低波动因子 在 A 股 2023 年的表现！")
    assert ws.parent == tmp_path / "research"
    assert all((ws / d).is_dir() for d in ("artifacts", "notes", "work"))
    assert "低波动因子" in ws.name and "！" not in ws.name


def test_research_empty_idea_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        research("   ", root=tmp_path, provider="fake")


def test_research_fake_provider_end_to_end(tmp_path):
    """真跑 loadn 子进程（fake provider，零 token）：拿到 result 事件、落审计文件。"""
    lines: list[str] = []
    rc, result = research("quantman smoke test", root=tmp_path, provider="fake", out=lines.append)
    assert rc == 0, lines
    assert result.get("subtype") == "success"
    assert "usage" in result and "modelUsage" in result and "num_turns" in result
    sessions = list((tmp_path / "research").glob("*/work/session.json"))
    assert len(sessions) == 1, "一次研究恰好一个工作区"
    ws = sessions[0].parent.parent
    raw = (ws / agent.STREAM_FILE).read_text(encoding="utf-8").splitlines()
    assert any(json.loads(x).get("type") == "result" for x in raw if x.startswith("{"))
    meta = json.loads((ws / agent.SESSION_FILE).read_text(encoding="utf-8"))
    assert meta["session_id"] == result["session_id"] and meta["exit_code"] == 0
    assert meta["yolo"] is False and meta["resumed"] is False and meta["grind"] is True
    assert any("[完成] success" in x for x in lines)
    assert any("quantman" in x for x in lines), "工作区路径应回显给用户"
    # 任务书：新工作区带 CLAUDE.md（引擎读作项目宪法）——任务、环境指针、完成判据、角色都在
    brief = (ws / agent.BRIEF_FILE).read_text(encoding="utf-8")
    assert "quantman smoke test" in brief and "完成判据" in brief and "量化研究员" in brief
    assert "{{" not in brief, "占位符必须全部替换"


def test_research_env_carries_the_quantman_runtime(tmp_path, monkeypatch):
    """引擎拿到的环境：数据根、quantman 命令行、不写字节码、配置文件里的 finhack 服务地址、分析解释器。"""
    for k in ("QUANTMAN_PYTHON", "QUANTMAN_FINHACK_SERVER", "QUANTMAN_FINHACK_BIN",
              "QUANTMAN_MARKET_READONLY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(agent, "analysis_python", lambda: "/opt/py/bin/python")
    (tmp_path / "config.yaml").write_text(
        'server:\n  port: 8793\nquantman:\n  finhack_bin: ""\n'
        '  finhack_server: "http://127.0.0.1:5555"\n  finhack_market_readonly: "/mnt/market"\n',
        encoding="utf-8")
    env = research_env(tmp_path, provider="fake")
    assert env["QUANTMAN_HOME"] == str(tmp_path)
    assert env["PYTHONDONTWRITEBYTECODE"] == "1", "agent 拉起的一切 Python 都不落字节码缓存"
    assert env["QUANTMAN_PYTHON"] == "/opt/py/bin/python"
    assert env["QUANTMAN_FINHACK_SERVER"] == "http://127.0.0.1:5555"
    assert env["QUANTMAN_MARKET_READONLY"] == "/mnt/market"
    assert "QUANTMAN_FINHACK_BIN" not in env, "空值不导出：否则会把 finhack 的自动探测带偏"
    assert env["PATH"].split(agent.os.pathsep)[0] == str(Path(sys.executable).parent)


def test_process_env_wins_over_config_file(tmp_path, monkeypatch):
    """命令行 / 部署环境已设的变量不被 config.yaml 覆盖。"""
    monkeypatch.setenv("QUANTMAN_FINHACK_SERVER", "http://127.0.0.1:9999")
    monkeypatch.setattr(agent, "analysis_python", lambda: None)
    (tmp_path / "config.yaml").write_text(
        'quantman:\n  finhack_server: "http://127.0.0.1:5555"\n', encoding="utf-8")
    env = agent.engine_env(tmp_path)
    assert "QUANTMAN_FINHACK_SERVER" not in env, "进程里已有同名变量：配置文件不覆盖、也不重复导出"
    assert research_env(tmp_path)["QUANTMAN_FINHACK_SERVER"] == "http://127.0.0.1:9999"
    assert "QUANTMAN_PYTHON" not in env, "没有带 pandas 的解释器就不设——让 doctor 去告警"


def test_brief_is_never_overwritten(tmp_path, monkeypatch):
    """续跑或人工改过的任务书不动；没有模板时不写。"""
    monkeypatch.setattr(agent, "_pack_file", lambda rel, root: None)
    ws = new_workspace(tmp_path, "x")
    assert agent.write_brief(ws, "x", tmp_path, {}) is None and not (ws / agent.BRIEF_FILE).exists()
    (ws / agent.BRIEF_FILE).write_text("# 人工任务书\n", encoding="utf-8")
    assert agent.write_brief(ws, "另一个任务", tmp_path, {}) == ws / agent.BRIEF_FILE
    assert (ws / agent.BRIEF_FILE).read_text(encoding="utf-8") == "# 人工任务书\n"


def test_research_writes_private_dir_rules_into_the_engine_home(tmp_path, monkeypatch):
    """别人的研究目录：启动前把拒绝规则写进引擎数据根的全局 settings.json（没跑过 init 的数据根也生效）。"""
    (tmp_path / "config.yaml").write_text(
        "quantman:\n  private_dirs: ['/others/research']\n", encoding="utf-8")
    monkeypatch.setattr(agent, "analysis_python", lambda: None)
    lines: list[str] = []
    assert research("smoke", root=tmp_path, provider="fake", out=lines.append)[0] == 0
    rules = json.loads((tmp_path / "engine_home" / "settings.json").read_text(encoding="utf-8"))
    assert "Read:/others/research/*" in rules["permissions"]["deny"]
    assert "Bash:*/others/research*" in rules["permissions"]["deny"]
    assert "--disallowedTools" not in " ".join(build_cmd("x")), "规则不走 argv（几十条规则会撑爆命令行）"


def test_wall_clock_timeout_kills_the_engine_process_group(tmp_path, monkeypatch):
    """墙钟上限：网关挂死后引擎不退（2026-12-12 实测）——超时必须整组终止、返回 124、元数据如实记录。"""
    marker = tmp_path / "engine.pid"
    slow = (f"import os,sys,time\n"
            f"open({str(marker)!r},'w').write(str(os.getpid()))\n"
            f"print('{{\"type\": \"system\", \"subtype\": \"init\"}}', flush=True)\n"
            f"child = os.fork()\n"
            f"if child == 0:\n    time.sleep(120)\n    os._exit(0)\n"
            f"time.sleep(120)\n")
    monkeypatch.setattr(agent, "resolve_loadn_bin", lambda: [sys.executable, "-c", slow])
    monkeypatch.setattr(agent, "analysis_python", lambda: None)
    lines: list[str] = []
    t0 = time.monotonic()
    rc, _ = research(str(marker), root=tmp_path, provider="fake", timeout_s=1.5, out=lines.append)
    assert rc == 124 and time.monotonic() - t0 < 20
    assert any("[超时]" in x for x in lines)
    time.sleep(0.3)
    pid = int(marker.read_text(encoding="utf-8"))
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    # 它 fork 出来的子进程也在同一进程组里，一并终止：按进程组找不应再有存活者
    pgid = pid          # start_new_session=True → 引擎 pid 即组长
    left = []
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            if os.getpgid(int(p.name)) == pgid:
                left.append(p.name)
        except (ProcessLookupError, PermissionError):
            continue
    assert not [x for x in left if int(x) != os.getpid()], left
    meta = json.loads(next((tmp_path / "research").glob("*/work/session.json")).read_text(encoding="utf-8"))
    assert meta["exit_code"] == 124 and meta["timed_out"] is True
