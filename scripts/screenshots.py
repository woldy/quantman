#!/usr/bin/env python3
"""用真浏览器给 README 截图：在一个全新的数据根上 init → demo seed → serve（fake provider），逐页截图到
docs/assets/screenshots/。不含任何私有研究内容——示例数据是确定性的合成数据。

    python3 scripts/screenshots.py                    # 起 serve 用仓库的 .venv；运行本脚本的解释器里要有 playwright
    python3 scripts/screenshots.py --python ~/.venvs/qm/bin/python   # 仓库没有 .venv 时，指定一个装了 quantman 依赖的解释器
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "assets" / "screenshots"


def _server_python() -> Path:
    """起 init / demo seed / serve 的解释器：--python 指定 > 仓库的 .venv > 运行本脚本的这个（它得装了 quantman 的依赖）。"""
    if "--python" in sys.argv:
        i = sys.argv.index("--python")
        if i + 1 >= len(sys.argv):
            raise SystemExit("--python 后面要跟解释器的路径")
        return Path(sys.argv[i + 1])
    venv = REPO / ".venv" / "bin" / "python"
    return venv if venv.is_file() else Path(sys.executable)


PY = _server_python()
# 端口现找：开发机上常有上一轮巡检留下的 serve 还占着固定端口，连上去会截到别的数据根
with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    PORT = _s.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"
PAGES = [
    ("overview", "/", 1600),
    ("studies", "/studies", 1200),
    ("run-result", "/runs/20260101-000000-demo-momentum", 1400),
    ("run-context", "/runs/20260101-000000-demo-momentum", 1100),   # 切到「上下文」页签
    ("topics", "/topics", 1200),                                    # 研究记录的「按问题」看法
    ("topic-detail", "/topics", 900),          # 点进第一个问题后截（问题详情是独立路由）
    ("tasks", "/tasks", 1400),
    ("cases", "/cases", 1200),                                      # 研究记录的「案例」看法
    ("capabilities", "/capabilities", 1400),
    ("bench", "/bench", 1300),
    ("lessons", "/lessons", 900),
    ("settings", "/settings", 1500),
    ("cost", "/cost", 900),
]
# 每页等它的内容画出来再截（示例研究要读完事件流才列出；空等两秒会截到「加载中」）
READY = {
    "overview": "text=可核查的研报", "studies": "tbody tr", "run-result": ".tabs", "topics": "tr.clickable",
    "tasks": ".card.task", "cases": ".case", "capabilities": ".toolcard", "bench": ".stats", "lessons": ".cards",
    "settings": "h2", "cost": "h1",
}


def wait_up() -> None:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(60):
        try:
            with op.open(BASE + "/api/qm/health", timeout=2) as r:
                if r.status == 200:
                    return
        except OSError:
            time.sleep(0.5)
    raise SystemExit("serve 没起来")


def main() -> int:
    if (REPO / "web" / "dist" / "index.html").is_file() is False:
        raise SystemExit("先在 web/ 里 npm run build")
    home = Path(tempfile.mkdtemp(prefix="qm-shots-"))
    env = {**os.environ, "HELMOPC_PROVIDER": "fake"}
    for k in ("HELMOPC_API_KEY", "HELMOPC_BASE_URL", "HELMOPC_MODEL", "LOADN_API_KEY", "LOADN_BASE_URL", "LOADN_MODEL",
             "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)
    subprocess.run([str(PY), "-m", "quantman.cli", "init", "--home", str(home), "--skip-finhack"], env=env, check=True,
                   capture_output=True, timeout=180)
    subprocess.run([str(PY), "-m", "quantman.cli", "demo", "seed", "--home", str(home)], env=env, check=True,
                   capture_output=True, timeout=180)
    serve = subprocess.Popen([str(PY), "-m", "quantman.cli", "serve", "--home", str(home), "--host", "127.0.0.1", "--port", str(PORT)],
                             env=env, cwd=str(home), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    OUT.mkdir(parents=True, exist_ok=True)
    made = {}
    try:
        wait_up()
        with sync_playwright() as p:
            b = p.chromium.launch()
            page = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5, locale="zh-CN")
            for name, path, _height in PAGES:
                if name == "topic-detail":
                    page.goto(BASE + "/#/topics", wait_until="domcontentloaded")
                    page.wait_for_selector("tr.clickable", timeout=30000)
                    page.click("tr.clickable >> nth=0")
                    page.wait_for_selector("text=次尝试", timeout=15000)
                elif name == "run-context":
                    page.goto(BASE + "/#/runs/20260101-000000-demo-momentum", wait_until="domcontentloaded")
                    page.locator(".tabs button", has_text="上下文").click()
                    page.wait_for_selector("text=吃上下文最多的工具", timeout=15000)
                else:
                    page.goto(BASE + "/#" + path, wait_until="domcontentloaded")
                    if name in READY:
                        page.wait_for_selector(READY[name], timeout=45000)
                    page.wait_for_timeout(1200)
                page.wait_for_timeout(600)
                shot = OUT / f"{name}.jpg"
                page.screenshot(path=str(shot), full_page=False, type="jpeg", quality=86)   # JPEG：README 加载快
                made[name] = round(shot.stat().st_size / 1024)
            b.close()
    finally:
        serve.terminate()
        try:
            serve.wait(timeout=10)
        except subprocess.TimeoutExpired:
            serve.kill()
        shutil.rmtree(home, ignore_errors=True)
    print(json.dumps(made, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
