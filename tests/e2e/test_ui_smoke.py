"""dashboard 端到端：真起 quantman serve（fake provider，零 token）+ 真浏览器。

前置：web/ 已 `npm run build`；机器上有一个装了 playwright 与 chromium 的解释器（缺任一项自动跳过）。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "web" / "e2e" / "ui_smoke.py"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _playwright_python() -> str | None:
    for py in (sys.executable, "/usr/bin/python3", "python3"):
        try:
            r = subprocess.run([py, "-c", "import playwright.sync_api"], capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0:
            return py
    return None


def _get(url: str) -> int:
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=2) as r:
            return r.status
    except OSError:
        return 0


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    """真起 quantman serve（fake provider，零 token）：返回 (base_url, 数据根, fake 控制文件目录)。"""
    if not (REPO / "web" / "dist" / "index.html").is_file():
        pytest.skip("dashboard 未构建：先在 web/ 执行 npm run build")
    from quantman.bootstrap import init

    home = tmp_path_factory.mktemp("qm-ui")
    init(home, skip_finhack=True)
    port = _free_port()
    fake_dir = home / "fake-control"
    fake_dir.mkdir()
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(home),
           "LOADN_PROVIDER": "fake", "LOADN_FAKE_DIR": str(fake_dir)}
    log = open(home / "serve.log", "w", encoding="utf-8")  # noqa: SIM115
    proc = subprocess.Popen(
        [sys.executable, "-m", "quantman.cli", "serve", "--home", str(home), "--port", str(port)],
        env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 90
    try:
        while _get(base + "/api/qm/health") != 200:
            if proc.poll() is not None or time.time() > deadline:
                log.flush()
                raise RuntimeError(f"quantman serve 未就绪，日志：{(home / 'serve.log').read_text()[-1500:]}")
            time.sleep(0.5)
        yield base, home, fake_dir
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


@pytest.mark.skipif(_playwright_python() is None, reason="没有带 playwright 的解释器")
def test_dashboard_end_to_end(served, tmp_path):
    base, home, fake_dir = served
    # Chromium 在没有 XDG_RUNTIME_DIR 的干净环境（env -i / 某些 CI）下截图会报
    # "Page.captureScreenshot: Unable to capture screenshot"（2026-12-15 体检实证）；
    # 本用例自备 0700 的运行目录兜底，不让环境决定截图能否成功。
    env = {**os.environ}
    xdg = tmp_path / "xdg-runtime"
    xdg.mkdir(mode=0o700, exist_ok=True)
    env.setdefault("XDG_RUNTIME_DIR", str(xdg))
    report_text = subprocess.run(
        [_playwright_python(), str(SCRIPT), base, str(tmp_path / "ui.png"), str(fake_dir), str(home)],
        capture_output=True, text=True, timeout=900, env=env)
    assert report_text.returncode == 0, (report_text.stdout[-3000:] + report_text.stderr[-2000:])
    report = json.loads(report_text.stdout)
    assert report["PASS"] is True
    assert report["failed_checks"] == [] and report["upstream_brand_leak"] is False
    assert report["approval_created"][0] == 200
