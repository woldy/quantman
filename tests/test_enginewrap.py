"""引擎包装的用例：补齐的环境、跳过指向自己的 HELMOPC_ENGINE_BIN、找不到数据根时不动手就退。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from quantman import enginewrap, server
from quantman.bootstrap import CONFIG_NAME


def test_wrapper_is_installed_next_to_the_interpreter():
    exe = enginewrap.wrapper_path()
    if exe is None:
        pytest.skip("quantman-engine 未安装（需要 pip install -e . 生成入口脚本）")
    assert exe.parent == Path(sys.executable).parent and os.access(exe, os.X_OK)


def test_serve_env_points_the_control_plane_at_the_wrapper(tmp_path):
    """控制面数据根、引擎数据根、引擎包装三样都要给——且两套名字都给：正式名给这一代，旧名镜像给另一代
    （v1.0 之前上游两套都认；只给一套，换一代引擎的控制面就落到别的数据根上）。"""
    from quantman.engine import legacy_prefix, var

    env = server.serve_env(tmp_path)
    wrapper = enginewrap.wrapper_path()
    for suffix, want in (("WEBUI_HOME", str(tmp_path)), ("HOME", str(tmp_path / "engine_home")),
                         ("ENGINE_BIN", str(wrapper) if wrapper else None)):
        official, legacy = var(suffix), legacy_prefix() + suffix
        assert env.get(official) == want, official
        assert env.get(legacy) == want, f"旧名镜像 {legacy} 也要给（过渡期）"
    # 模型端点不往 serve 进程里灌（两套名字都不留）：控制面自己读 config.yaml
    for prefix in (var("X")[:-1], legacy_prefix()):
        for suffix in ("PROVIDER", "BASE_URL", "API_KEY", "MODEL"):
            assert prefix + suffix not in env, prefix + suffix


def test_main_fills_quantman_env_and_never_execs_itself(tmp_path, monkeypatch):
    root = tmp_path / "home"
    (root / "engine_home").mkdir(parents=True)
    (root / CONFIG_NAME).write_text("quantman:\n  finhack_server: http://127.0.0.1:5055\n", encoding="utf-8")
    # 包装是就地改环境再 exec（进程被替换，不留痕迹）；测试里 exec 被拦下，用副本接住改动，免得漏进后面的用例
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setenv("HELMOPC_HOME", str(root / "engine_home"))
    monkeypatch.setenv("HELMOPC_ENGINE_BIN", "/x/quantman-engine")   # 控制面就是这么起本包装的
    for k in ("HELMOPC_SESSION_ID", "LOADN_STEER_FILE"):   # 从平台会话里起服务：宿主会话的标识不能带进引擎
        monkeypatch.setenv(k, f"/host/{k}")
    monkeypatch.delenv("QUANTMAN_HOME", raising=False)
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    monkeypatch.setattr(enginewrap, "resolve_engine_bin", lambda: ["/opt/venv/bin/helmopc"])
    calls = []
    monkeypatch.setattr(os, "execvp", lambda file, cmd: calls.append((file, list(cmd), dict(os.environ))))
    assert enginewrap.main(["-p", "--verbose", "--", "idea"]) == 0
    file, cmd, env = calls[-1]
    assert file == "/opt/venv/bin/helmopc" and cmd[-1] == "idea", "参数原样转交，可执行文件是真正的引擎"
    assert env["QUANTMAN_HOME"] == str(root) and env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["QUANTMAN_FINHACK_SERVER"] == "http://127.0.0.1:5055", "数据根配置里的服务地址随环境下发"
    assert env["PATH"].split(os.pathsep)[0] == str(Path(sys.executable).parent), "quantman 命令行排到 PATH 最前"
    # 包装不摘任何会话标识变量：控制面正是用它们把本会话交给引擎（插话文件 / 轮次标识），
    # 在这里摘会让 dashboard 的运行中插话与重启后的收养判活双双失效；宿主的值由 serve 摘（见下一条用例）
    assert env["HELMOPC_SESSION_ID"] == "/host/HELMOPC_SESSION_ID", "控制面给的会话标识原样转交"
    assert env["LOADN_STEER_FILE"] == "/host/LOADN_STEER_FILE", "两套名字都不动"


def test_main_passes_the_control_plane_session_markers_through(tmp_path, monkeypatch):
    """控制面用 STEER_FILE / TURN_ID 把本会话交给引擎：引擎只从环境变量取插话文件，重启后的收养判活
    也读引擎进程环境里的轮次标识。包装在 exec 前摘掉它们 = 运行中插话与收养判活双双失效
    （2026-12-19 独立评审 B-01：修订 5baf89e 曾在这里多摘一遍）。"""
    root = tmp_path / "home"
    (root / "engine_home").mkdir(parents=True)
    (root / CONFIG_NAME).write_text("quantman:\n  finhack_server: http://127.0.0.1:5055\n", encoding="utf-8")
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setenv("HELMOPC_HOME", str(root / "engine_home"))
    monkeypatch.setenv("HELMOPC_ENGINE_BIN", "/x/quantman-engine")
    for k in ("HELMOPC_STEER_FILE", "HELMOPC_TURN_ID", "LOADN_STEER_FILE", "LOADN_TURN_ID"):
        monkeypatch.setenv(k, f"/ctl/{k}")
    monkeypatch.setattr(enginewrap, "resolve_engine_bin", lambda: ["/opt/venv/bin/helmopc"])
    calls = []
    monkeypatch.setattr(os, "execvp", lambda file, cmd: calls.append((file, list(cmd), dict(os.environ))))
    assert enginewrap.main(["-p"]) == 0
    env = calls[-1][2]
    for k in ("HELMOPC_STEER_FILE", "HELMOPC_TURN_ID", "LOADN_STEER_FILE", "LOADN_TURN_ID"):
        assert env[k] == f"/ctl/{k}", f"控制面给引擎的 {k} 不能在包装里被摘掉"


def test_apply_serve_env_drops_host_session_vars(tmp_path, monkeypatch):
    """从平台会话里起 serve：宿主会话的 id / 插话文件不能留在控制面的环境里（它会经白名单传给引擎）。"""
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setenv("HELMOPC_SESSION_ID", "host")
    monkeypatch.setenv("LOADN_STEER_FILE", "/host/steer.jsonl")
    server.apply_serve_env(tmp_path)
    assert "HELMOPC_SESSION_ID" not in os.environ and "LOADN_STEER_FILE" not in os.environ
    assert os.environ["HELMOPC_WEBUI_HOME"] == str(tmp_path)


def test_main_refuses_without_a_data_root(monkeypatch, capsys):
    monkeypatch.delenv("HELMOPC_HOME", raising=False)
    monkeypatch.setattr(os, "execvp", lambda *a: pytest.fail("不该走到 exec"))
    assert enginewrap.main(["-p"]) == 2
    assert "找不到 QuantMan 数据根" in capsys.readouterr().err
