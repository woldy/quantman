"""quantman research（loadn 引擎子进程 + stream-json）的用例：argv 契约、环境隔离、fake provider 端到端。"""
from __future__ import annotations

import json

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
    assert meta["yolo"] is False
    assert any("[完成] success" in x for x in lines)
    assert any("quantman" in x for x in lines), "工作区路径应回显给用户"
