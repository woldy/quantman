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
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from quantman.engine import pair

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


def _status(url: str) -> int:
    """同 _get，但把 4xx/5xx 也如实返回（HTTPError 是 OSError 的子类，_get 会把它吞成 0）——
    「未带令牌必须 401 才算就绪」那类判定要看它。"""
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=2) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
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
           **pair("PROVIDER", "fake"), **pair("FAKE_DIR", str(fake_dir))}   # 两代名字都给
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


@pytest.mark.skipif(_playwright_python() is None, reason="没有带 playwright 的解释器")
def test_dashboard_gate_severity_declarations_and_broken_tasks(served, tmp_path):
    """门禁条目的分级（! 提醒 / ‼ 风险标红）、研究声明清单、任务库对写错任务书的点名——都要真的渲染出来。
    放在本文件最后一个跑：往共享的数据根里加了一份写错的任务书。"""
    base, home, _fake = served
    ws = home / "research" / "20260101-000000-ui-decl"
    for sub in ("work", "artifacts", "notes"):
        ws.joinpath(sub).mkdir(parents=True)
    ws.joinpath("work", "session.json").write_text(json.dumps({
        "idea": "ui decl", "session_id": "s-decl", "started_at": "2026-01-01T00:00:00+0800",
        "finished_at": "2026-01-01T00:01:00+0800", "exit_code": 0, "model": "glm-4.6"}), encoding="utf-8")
    ws.joinpath("artifacts", "report.md").write_text("# 研报\n\n## 研究声明\n\n略。\n", encoding="utf-8")
    ws.joinpath("attestations.json").write_text(json.dumps({
        "lookahead": "无负向 shift", "survivorship": "股票池含退市", "rule_mode": "versioned",
        "attempt": 3, "cumulative_backtests": 7, "model": "glm-4.6", "knowledge_cutoff": "2025-04",
        "backtest_start": "2018-01-02"}, ensure_ascii=False), encoding="utf-8")
    judged = [{"gate": g, "passed": True, "detail": "通过"} for g in
              ("attestations", "rule_mode", "universe", "lookahead", "numbers")]
    ws.joinpath("work", "verdict.json").write_text(json.dumps({
        "verdict": "pass", "code": 0, "at": "2026-01-01T00:02:00+0800", "by": "quantman task run", "gates": [
            *judged,
            {"gate": "diag:decl:multiple_testing", "passed": True, "severity": "warn",
             "detail": "这是第 3 次尝试、累计 7 次回测，研报没有说明多重检验的影响（警告，不参与裁决）"},
            {"gate": "diag:decl:cutoff_violation", "passed": True, "severity": "risk",
             "detail": "回测起点（2018-01-02）早于模型知识截止日（2025-04）：参数化前视无法排除（风险提示，不参与裁决）"},
        ]}, ensure_ascii=False), encoding="utf-8")
    (home / "tasks" / "zz-broken.md").write_text("---\nid: zz-broken\ntitle: 坏: 标题\n---\n正文\n", encoding="utf-8")
    env = {**os.environ}
    xdg = tmp_path / "xdg-runtime"
    xdg.mkdir(mode=0o700, exist_ok=True)
    env.setdefault("XDG_RUNTIME_DIR", str(xdg))
    out = subprocess.run(
        [_playwright_python(), str(REPO / "web" / "e2e" / "ui_decl.py"), base, str(tmp_path / "decl.png"), ws.name],
        capture_output=True, text=True, timeout=300, env=env)
    assert out.returncode == 0, (out.stdout[-3000:] + out.stderr[-2000:])
    report = json.loads(out.stdout)
    assert report["PASS"] is True, report["failed_checks"]


@pytest.mark.skipif(_playwright_python() is None, reason="没有带 playwright 的解释器")
def test_dashboard_token_gate(tmp_path):
    """远程访问的 401 必须是一扇看得见的门（2026-12-15 实况：换网络打开面板，接口全 401，页面上只有一行
    unauthorized——用户以为「登录上去就 401」）。真起一份带访问令牌的控制面：无令牌 → 门 + 取令牌方法 +
    不再刷 401；填错 → 仍是门；填对 → 概览恢复、轮询回到 200。"""
    if not (REPO / "web" / "dist" / "index.html").is_file():
        pytest.skip("dashboard 未构建：先在 web/ 执行 npm run build")
    import secrets

    from quantman.bootstrap import init

    home = tmp_path / "qm-gate"
    init(home, skip_finhack=True)
    # 预置访问令牌（线上形态：serve 启动时文件已存在就沿用它）→ /api 未带令牌一律 401。
    # 宽限期按令牌文件的 mtime 起算（14 天，期间匿名请求放行）——线上部署是把 mtime 前移关掉宽限的，这里照做
    token = "gate" + secrets.token_hex(16)
    (home / "var").mkdir(parents=True, exist_ok=True)
    (home / "var" / "server_token").write_text(token + "\n", encoding="utf-8")
    expired = time.time() - 20 * 86400
    os.utime(home / "var" / "server_token", (expired, expired))
    port = _free_port()
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(home),
           **pair("PROVIDER", "fake")}
    log = open(home / "serve.log", "w", encoding="utf-8")  # noqa: SIM115
    proc = subprocess.Popen(
        [sys.executable, "-m", "quantman.cli", "serve", "--home", str(home), "--port", str(port)],
        env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 90
    try:
        while _status(base + "/api/qm/health") != 401:    # 未带令牌必须 401 才算就绪
            if proc.poll() is not None or time.time() > deadline:
                log.flush()
                raise RuntimeError(f"quantman serve（带令牌）未就绪，日志：{(home / 'serve.log').read_text()[-1500:]}")
            time.sleep(0.5)
        # 浏览器进程继承本进程环境（playwright 的依赖可能在真实 HOME 的用户站点包里——换 HOME 会缺 greenlet）；
        # 令牌经环境变量传给它，不进命令行
        browser_env = {**os.environ, "QM_GATE_TOKEN": token}
        xdg = tmp_path / "xdg-runtime"
        xdg.mkdir(mode=0o700, exist_ok=True)
        browser_env.setdefault("XDG_RUNTIME_DIR", str(xdg))
        out = subprocess.run(
            [_playwright_python(), str(REPO / "web" / "e2e" / "ui_gate.py"), base, str(tmp_path / "gate.png")],
            capture_output=True, text=True, timeout=300, env=browser_env)
        assert out.returncode == 0, (out.stdout[-3000:] + out.stderr[-2000:])
        report = json.loads(out.stdout)
        assert report["PASS"] is True, report["failed_checks"]
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
