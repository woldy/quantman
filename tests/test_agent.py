"""quantman research（引擎子进程 + stream-json）的用例：argv 契约、环境隔离、fake provider 端到端。"""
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
    # 平台会话里正式名与旧名镜像同时存在（helmopc 平台两套都注入）：两套都要摘，只摘一套就会串台
    for k, v in {"HELMOPC_SESSION_ID": "host", "HELMOPC_STEER_FILE": "/x", "HELMOPC_WEBUI_HOME": "/host",
                 "HELMOPC_STEALTH": "cc", "KEEP_ME": "1",
                 "LOADN_SESSION_ID": "host", "LOADN_STEER_FILE": "/x", "LOADN_WEBUI_HOME": "/host",
                 "LOADN_STEALTH": "cc"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("HELMOPC_PROVIDER", raising=False)
    monkeypatch.delenv("LOADN_PROVIDER", raising=False)
    env = research_env(tmp_path, provider="fake")
    for name in ("SESSION_ID", "STEER_FILE", "WEBUI_HOME", "STEALTH"):
        assert f"HELMOPC_{name}" not in env and f"LOADN_{name}" not in env, name
    assert env["HELMOPC_HOME"] == str(tmp_path / "engine_home") and env["HELMOPC_PROVIDER"] == "fake"
    # 旧名镜像同样给到（只装了旧 loadn 的环境读这一套）
    assert env["LOADN_HOME"] == str(tmp_path / "engine_home") and env["LOADN_PROVIDER"] == "fake"
    assert "KEEP_ME" not in env, "不在白名单里的宿主变量不透传给研究子进程（R12）"


def test_research_env_is_an_allowlist(tmp_path, monkeypatch):
    """实证过的问题（R12）：研究子进程继承控制面的全部环境变量——从带第三方令牌的终端启动时，--yolo 下的研究员
    读得到每一个密钥。现在是白名单：无关变量不透传；PATH / HOME / 代理 / 证书 / 外部工具指针照常；
    config.yaml 的 engines.loadn.pass_env 可以点名额外透传（名字，或以 _ 结尾的前缀）。"""
    for k in ("QM_CANARY", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "MYAPP_KEY", "SSH_AUTH_SOCK"):
        monkeypatch.setenv(k, "secret-" + k)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7897")
    monkeypatch.setenv("QLIB_PYTHON", "/opt/qlib/bin/python")
    monkeypatch.setenv("QUANTMAN_HOME", "/somewhere/else")
    env = research_env(tmp_path, provider="fake")
    for k in ("QM_CANARY", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "MYAPP_KEY", "SSH_AUTH_SOCK"):
        assert k not in env, k
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:7897" and env["QLIB_PYTHON"] == "/opt/qlab/bin/python".replace("qlab", "qlib")
    assert env["PATH"] and env["HOME"] and env["HELMOPC_PROVIDER"] == "fake"
    assert env["QUANTMAN_HOME"] == str(tmp_path), "显式注入盖过宿主里同名变量"
    (tmp_path / "config.yaml").write_text("engines:\n  helmopc:\n    pass_env: [SSH_AUTH_SOCK, MYAPP_]\n", encoding="utf-8")
    env = research_env(tmp_path, provider="fake")
    assert env["SSH_AUTH_SOCK"] == "secret-SSH_AUTH_SOCK" and env["MYAPP_KEY"] == "secret-MYAPP_KEY"
    assert "GITHUB_TOKEN" not in env and "QM_CANARY" not in env, "没点名的不透传"
    (tmp_path / "config.yaml").write_text("engines:\n  helmopc:\n    pass_env: [\"A B;\"]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="pass_env"):
        research_env(tmp_path, provider="fake"), "写错的透传项直接报错：静默忽略会让人以为生效了"


def test_engine_process_never_sees_unlisted_host_variables(tmp_path, monkeypatch):
    """端到端：以 QM_CANARY=x 起一次研究，引擎进程自己的环境里看不到它。用一个会把环境原样落盘的假引擎。"""
    out = tmp_path / "engine-environ.json"
    fake = tmp_path / "fake-engine"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "json.dump(dict(os.environ), open(os.environ['QM_FAKE_ENV_OUT'], 'w'))\n"
        "print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'duration_ms': 1, 'num_turns': 1,\n"
        "                  'session_id': 'fake-env', 'usage': {'input_tokens': 1, 'output_tokens': 1}}))\n",
        encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("HELMOPC_ENGINE_BIN", str(fake))
    monkeypatch.setenv("QM_CANARY", "x")
    monkeypatch.setenv("THIRD_PARTY_TOKEN", "y")
    monkeypatch.setattr(agent, "analysis_python", lambda: None)
    lines: list[str] = []
    # 输出路径走 env_extra 显式注入：它自己就是个「不在白名单里的宿主变量」，靠继承是到不了引擎的
    rc, _ = research("quantman env smoke", root=tmp_path, provider="fake", out=lines.append,
                      env_extra={"QM_FAKE_ENV_OUT": str(out)})
    assert rc == 0, lines
    seen = json.loads(out.read_text(encoding="utf-8"))
    assert "QM_CANARY" not in seen and "THIRD_PARTY_TOKEN" not in seen
    assert seen["HELMOPC_PROVIDER"] == "fake" and seen["QUANTMAN_HOME"] == str(tmp_path) and seen["HOME"]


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
    monkeypatch.setattr(agent, "resolve_engine_bin", lambda: [sys.executable, "-c", slow])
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


def test_brief_without_panel_says_so_instead_of_a_machine_path(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    agent.write_brief(ws, "看看动量", tmp_path, {})
    brief = (ws / agent.BRIEF_FILE).read_text(encoding="utf-8")
    assert "/data/" not in brief and "panel.parquet" not in brief, "没配面板时任务书里不得出现任何机器上的面板路径"
    assert "本机未配置面板" in brief and "{{PANEL}}" not in brief


def test_brief_with_panel_names_the_configured_path(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    agent.write_brief(ws, "看看动量", tmp_path, {"QUANTMAN_PANEL": "/somewhere/panel.parquet"})
    brief = (ws / agent.BRIEF_FILE).read_text(encoding="utf-8")
    assert "`/somewhere/panel.parquet`" in brief and "本机未配置面板" not in brief
