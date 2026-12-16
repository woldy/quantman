"""进程组管理的对赌用例（POSIX）：研究引擎会拉起回测与分析子进程，终止时必须整组带走、不留孤儿。

这一层此前覆盖率 45%（Linux 的终止路径没有用例，Windows 分支显式不测）——评审点名的欠账 R10。
Windows 上整组杀没有对应机制（见 quantman/_proc.py 的模块说明），这些用例只在 POSIX 上跑。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from quantman import _proc

posix_only = pytest.mark.skipif(os.name == "nt" or not _proc.HAS_PROCESS_GROUP, reason="进程组是 POSIX 的机制")


def _spawn(script: str, cwd: Path) -> subprocess.Popen:
    return subprocess.Popen(["/bin/sh", "-c", script], cwd=str(cwd), **_proc.spawn_kwargs(),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _read_pid(path: Path) -> int:
    for _ in range(50):                      # 等子进程把孙进程的 pid 写出来
        if path.is_file() and path.read_text().strip():
            return int(path.read_text().strip())
        time.sleep(0.1)
    raise AssertionError("子进程没有写出孙进程的 pid")


@posix_only
def test_terminate_group_takes_grandchildren_along(tmp_path):
    """引擎在同一个进程组里拉起子进程（回测、分析）：终止时整组带走——只杀主进程会留下占着 CPU 的孤儿。"""
    pid_file = tmp_path / "grand.pid"
    p = _spawn(f"sleep 300 & echo $! > {pid_file}; sleep 300", tmp_path)
    try:
        grand = _read_pid(pid_file)
        assert _proc.alive(p.pid) and _proc.alive(grand)
        assert os.getpgid(grand) == os.getpgid(p.pid), "孙进程与主进程同组（start_new_session 开的新会话）"
        t0 = time.monotonic()
        _proc.terminate_group(p, grace_s=3)
        assert p.poll() is not None, "主进程结束了"
        assert time.monotonic() - t0 < 2.5, "孙进程跟着 SIGTERM 一起走，不该等到宽限期后的 SIGKILL"
        assert _proc.wait_until_gone(grand, 5), f"孙进程 {grand} 还活着：没有被整组带走"
    finally:
        _proc.terminate_group(p, grace_s=1)


@posix_only
def test_terminate_group_escalates_to_sigkill_when_the_group_ignores_sigterm(tmp_path):
    """组里忽略 SIGTERM（trap '' TERM，子进程继承忽略位）：宽限后 SIGKILL，否则控制面的取消按钮按了没反应。"""
    p = _spawn("trap '' TERM; sleep 300", tmp_path)
    try:
        time.sleep(0.3)
        t0 = time.monotonic()
        _proc.terminate_group(p, grace_s=0.6)
        assert p.returncode == -9, f"应被 SIGKILL 杀掉（-9），实际 {p.returncode}"
        assert 0.6 <= time.monotonic() - t0 < 5, "先给了一段宽限期，再升级"
    finally:
        _proc.terminate_group(p, grace_s=1)


@posix_only
def test_terminate_group_is_a_no_op_after_exit_and_survives_a_race(tmp_path):
    """已退出：无操作、不抛。主进程在「判活着」与「取进程组」之间退出（竞态）：同样不抛。"""
    p = subprocess.Popen([sys.executable, "-c", "pass"], **_proc.spawn_kwargs())
    p.wait(10)
    _proc.terminate_group(p, grace_s=0.1)
    assert p.returncode == 0

    class Gone:
        pid = 2_000_000_000 - 17                # 不存在的 pid；poll() 说它还活着

        @staticmethod
        def poll():
            return None

        @staticmethod
        def wait(timeout=None):
            raise subprocess.TimeoutExpired("race", timeout or 0)

    _proc.terminate_group(Gone(), grace_s=0.1)      # 取不到进程组：静默返回


def test_spawn_kwargs_and_alive_on_this_platform():
    assert _proc.spawn_kwargs() == ({"start_new_session": True} if _proc.HAS_PROCESS_GROUP else {})
    assert _proc.alive(os.getpid()) is True, "自己当然活着"
    deadline = 0.3
    t0 = time.monotonic()
    assert _proc.wait_until_gone(os.getpid(), deadline) is False, "自己不会消失：等到超时返回 False"
    assert time.monotonic() - t0 >= deadline - 0.05, "真的等了，不是立刻返回"
