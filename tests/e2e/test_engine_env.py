"""端到端：dashboard（HelmOPC 控制面）拉起的引擎子进程必须拿得到 QuantMan 的环境变量。

2026-12-12 实测过反例：控制面起引擎时环境走白名单（只放行 HELMOPC_ 等前缀），``QUANTMAN_*`` 一个都到不了引擎——
dashboard 会话里的工具层因此找不到数据根（宿主上因为数据根恰好是 ~/.quantman 才没暴露，容器里就错位）。
现在控制面经引擎包装 ``quantman-engine`` 起引擎，这里用真 serve + fake 引擎（零 token）核对。

做法：建会话 → fake 引擎按控制文件调一次 ``printenv`` → 从引擎转录里读完整输出。
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from quantman import enginewrap
from quantman.bootstrap import init
from quantman.engine import pair, var


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _call(op, base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with op.open(req, timeout=30) as r:
        return json.loads(r.read())


@pytest.mark.skipif(enginewrap.wrapper_path() is None, reason="quantman-engine 未安装（pip install -e . 才有入口脚本）")
def test_dashboard_engine_sees_quantman_env(tmp_path):
    home = tmp_path / "home"
    init(home, skip_finhack=True)
    fake = home / "fake"
    fake.mkdir()
    (fake / "tools").write_text(json.dumps([{"name": "Bash", "input": {"command": "printenv"}}]), encoding="utf-8")
    port = _free_port()
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(home),
           **pair("PROVIDER", "fake"), **pair("FAKE_DIR", str(fake))}   # 两代名字都给：哪一代的控制面都读得到
    log = open(home / "serve.log", "w", encoding="utf-8")  # noqa: SIM115
    proc = subprocess.Popen(
        [sys.executable, "-m", "quantman.cli", "serve", "--home", str(home), "--port", str(port)],
        env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        deadline = time.time() + 90
        while True:
            try:
                _call(op, base, "GET", "/api/qm/health")
                break
            except OSError:
                assert proc.poll() is None and time.time() < deadline, (home / "serve.log").read_text()[-1500:]
                time.sleep(0.5)
        # 角色用研究员：纯聊天角色不执行工具，printenv 跑不起来
        sess = _call(op, base, "POST", "/api/sessions",
                     {"title": "env probe", "profile": "quant-researcher", "plan_mode": 0})
        sid = (sess.get("session") or sess)["id"]
        _call(op, base, "POST", f"/api/sessions/{sid}/messages", {"text": "print env"})
        lines: list[str] = []
        deadline = time.time() + 90
        while time.time() < deadline:
            time.sleep(1)
            detail = _call(op, base, "GET", f"/api/sessions/{sid}")
            if all(t["status"] not in ("running", "queued") for t in detail.get("turns", [])):
                break
        assert any(t["status"] == "done" for t in detail.get("turns", [])), (home / "serve.log").read_text()[-1500:]
        transcripts = sorted((home / "engine_home" / "sessions").glob("*/transcript.jsonl"),
                             key=lambda p: p.stat().st_mtime)
        assert transcripts, "引擎没有留下转录"
        for line in transcripts[-1].read_text(encoding="utf-8").splitlines():
            try:
                payload = (json.loads(line).get("payload") or {})
            except ValueError:
                continue
            if payload.get("type") == "tool_result" and isinstance(payload.get("content"), str):
                lines += payload["content"].splitlines()
        seen = dict(ln.split("=", 1) for ln in lines if "=" in ln)
        assert seen.get("QUANTMAN_HOME") == str(home), "dashboard 会话里的工具层靠它找数据根"
        assert seen.get(var("HOME")) == str(home / "engine_home")
        assert seen.get("PYTHONDONTWRITEBYTECODE") == "1", "finhack 源码树只读：agent 拉起的一切 Python 都不落字节码"
        assert seen.get("QUANTMAN_FINHACK_SERVER", "").startswith("http://127.0.0.1:")
        assert str(Path(sys.executable).parent) == seen.get("PATH", "").split(":")[0], "quantman 命令行排到 PATH 最前"
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
