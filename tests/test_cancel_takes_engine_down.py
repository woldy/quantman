"""取消下发时引擎也要被带走。

引擎是用 ``start_new_session`` 起的，自成一会话 / 进程组：下发器取消时 ``killpg(<这次下发的 pid>)`` 只杀得到 ``task run`` 这一层。
此前 SIGTERM 让 ``task run`` 立刻退出、不走 ``finally``，引擎成了孤儿——继续烧 token、继续往那个工作区里写
（2026-12-24 终验复验 F6d-N1：网页取消后四五分钟引擎还在）。
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from quantman import bootstrap
from quantman._proc import HAS_PROCESS_GROUP

pytestmark = pytest.mark.skipif(not HAS_PROCESS_GROUP, reason="要有进程组")

REPO = Path(__file__).resolve().parents[1]
FAKE_ENGINE = """#!/bin/sh
# 假引擎：报一声 init，把自己的 pid 留在文件里，然后「在跑」120 秒（exec 之后 pid 不变，杀得到的还是这一组）
echo '{"type":"system","subtype":"init","model":"fake-slow","session_id":"s1"}'
echo $$ > "$HELMOPC_QM_TEST_PIDFILE"
exec sleep 120
"""


def _alive(pid: int) -> bool:
    """进程还在且不是僵尸才算活着（退出后没人收尸的会留在 /proc 里，状态是 Z）。"""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return not stat.rsplit(")", 1)[-1].strip().startswith("Z")


def _kill_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def test_cancelling_the_launch_takes_the_engine_down_too(tmp_path):
    home = tmp_path / "home"
    bootstrap.init(home, skip_finhack=True)
    engine = tmp_path / "fake-engine.sh"
    engine.write_text(FAKE_ENGINE, encoding="utf-8")
    engine.chmod(0o755)
    pidfile = tmp_path / "engine.pid"
    env = {"HOME": str(tmp_path / "h"), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "HELMOPC_ENGINE_BIN": str(engine), "HELMOPC_PROVIDER": "fake",
           "HELMOPC_QM_TEST_PIDFILE": str(pidfile)}
    (tmp_path / "h").mkdir()
    cli = subprocess.Popen([sys.executable, "-m", "quantman.cli", "research", "取消测试", "--home", str(home), "--provider", "fake"],
                           cwd=str(REPO), env=env, start_new_session=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    epid = 0
    try:
        deadline = time.time() + 40
        while not pidfile.exists() and time.time() < deadline:
            time.sleep(0.1)
        assert pidfile.exists(), "假引擎没起来"
        time.sleep(0.5)
        epid = int(pidfile.read_text(encoding="utf-8").strip())
        assert _alive(epid) and cli.poll() is None, "引擎在跑、task run 这一层也在等它"
        # 下发器取消的做法（launcher.cancel）：给这次下发的进程组发 SIGTERM
        os.killpg(cli.pid, signal.SIGTERM)
        cli.wait(timeout=20)
        deadline = time.time() + 8
        while _alive(epid) and time.time() < deadline:
            time.sleep(0.2)
        assert not _alive(epid), "取消了下发，引擎却还活着"
    finally:
        if cli.poll() is None:
            _kill_group(cli.pid)
            cli.wait(timeout=10)
        if epid and _alive(epid):
            _kill_group(epid)
