"""跨平台进程控制：有进程组就用进程组，没有就退回单进程。

QuantMan 的研究引擎会拉起回测与分析子进程。Linux/macOS 上把这些一起带走靠进程组（``setsid`` +
``killpg``）；Windows 没有 ``setsid`` / ``SIGKILL`` / ``killpg``，硬调会 ``AttributeError``。
这里把差异收在一处：能整组杀就整组杀，不能就退回 ``terminate`` → ``kill``，至少不让主进程漏掉。

``start_new_session`` 在 Windows 上被 CPython 忽略（参数存在但不生效），所以拉起子进程时统一用
:func:`spawn_kwargs`，调用方不必判断平台。
"""
from __future__ import annotations

import os
import signal
import subprocess
import time

HAS_PROCESS_GROUP = hasattr(os, "killpg") and hasattr(os, "setsid") and hasattr(signal, "SIGKILL")


def spawn_kwargs() -> dict:
    """``Popen`` 的进程组参数：POSIX 上开新会话（控制面重启不连带杀掉研究），Windows 上什么也不加。"""
    return {"start_new_session": True} if HAS_PROCESS_GROUP else {}


def terminate_group(p: subprocess.Popen, grace_s: float = 5.0) -> None:
    """终止子进程及其进程组：SIGTERM，宽限后 SIGKILL。已退出则无操作，任何平台都不抛。"""
    if p.poll() is not None:
        return
    if not HAS_PROCESS_GROUP:
        try:
            p.terminate()
            p.wait(timeout=grace_s)
            return
        except subprocess.TimeoutExpired:
            p.kill()
            try:
                p.wait(timeout=grace_s)
            except subprocess.TimeoutExpired:
                pass
            return
        except OSError:
            return
    try:
        pgid = os.getpgid(p.pid)
    except (ProcessLookupError, PermissionError, OSError):
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            return
        try:
            p.wait(timeout=grace_s)
            return
        except subprocess.TimeoutExpired:
            continue


def alive(pid: int) -> bool:
    """进程是否还在。

    POSIX：``os.kill(pid, 0)`` 只探测不发信号。**Windows 上不能这么写**——CPython 的 ``os.kill``
    对非 CTRL 信号一律调 ``TerminateProcess``，传 0 会把进程真的杀掉。改用 ``OpenProcess`` +
    ``GetExitCodeProcess`` 查退出码（``STILL_ACTIVE = 259``）。
    """
    if os.name == "nt":                                   # pragma: no cover - 仅 Windows 执行
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32     # type: ignore[attr-defined]
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def wait_until_gone(pid: int, deadline_s: float) -> bool:
    """等到进程消失或超时；返回是否真的消失了。"""
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.2)
    return not alive(pid)
