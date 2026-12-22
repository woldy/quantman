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

# 等组里残余进程退出的轮询间隔（秒）
_GROUP_POLL_S = 0.05


def spawn_kwargs() -> dict:
    """``Popen`` 的进程组参数：POSIX 上开新会话（控制面重启不连带杀掉研究），Windows 上什么也不加。"""
    return {"start_new_session": True} if HAS_PROCESS_GROUP else {}


def _proc_stat(pid: int) -> tuple[str, int] | None:
    """/proc/<pid>/stat 里的 (状态字母, 进程组号)；没有 /proc（macOS / Windows）或进程已不在返回 None。

    格式是 ``pid (comm) state pgrp …``——comm 里可以有空白和括号，所以从最后一个 ``)`` 之后开始切。
    """
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            line = fh.read()
    except OSError:
        return None
    close = line.rfind(b")")
    fields = line[close + 2:].split() if close >= 0 else []
    if len(fields) < 3:
        return None
    try:
        return fields[0].decode("ascii", "replace"), int(fields[2])
    except ValueError:
        return None


def group_alive(pgid: int) -> bool:
    """进程组里还有没有**没退出**的进程。僵尸不算（它已经退出，只等父进程收尸；没人收时会一直挂着）。

    Linux 读 /proc 逐个看；没有 /proc 的平台退回 ``os.killpg(pgid, 0)``——那个分不出僵尸，宁可多等一个宽限期。
    """
    try:
        names = os.listdir("/proc")
    except OSError:
        try:
            os.killpg(pgid, 0)
        except OSError:
            return False
        return True
    for name in names:
        if not name.isdigit():
            continue
        st = _proc_stat(int(name))
        if st is not None and st[1] == pgid and st[0] != "Z":
            return True
    return False


def terminate_group(p: subprocess.Popen, grace_s: float = 5.0) -> None:
    """终止子进程及其进程组：SIGTERM，宽限后对**整个进程组** SIGKILL。已退出则无操作，任何平台都不抛。

    「组长退了」不等于「整组退了」：同组里拦了 SIGTERM 的孙进程（回测脚本自己装了信号处理）会在组长死后留下来
    继续跑（2026-12-22 实测：两个子进程在 terminate_group 返回 1 秒后仍在运行）。所以组长退出后还要看一眼组里
    有没有活的，有就把剩下的宽限期等完再 ``killpg(SIGKILL)``——只按组号杀，不会误伤别人：进程组在最后一个成员
    退出后才消失，组号不会在它还有成员时被复用。
    """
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
    deadline = time.monotonic() + grace_s
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        return                         # 组已经不在（或不是我们的）：没有可杀的
    try:
        p.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        pass                           # 组长无视 SIGTERM：下面照计划升级
    while time.monotonic() < deadline:
        if not group_alive(pgid):
            return
        time.sleep(_GROUP_POLL_S)
    if group_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        p.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        pass
    # SIGKILL 落地是异步的（信号排队、目标进程被调度到才死）：等组真的空了再返回，调用方紧接着查「还在不在」才准
    end = time.monotonic() + grace_s
    while time.monotonic() < end and group_alive(pgid):
        time.sleep(_GROUP_POLL_S)


def alive(pid: int) -> bool:
    """进程是否还在。**僵尸不算在**：它已经退出，只是没人收尸——当成「还在」会让等它消失的调用方白等满超时。

    POSIX：``os.kill(pid, 0)`` 只探测不发信号（僵尸也探测得到，所以先看 /proc 的状态）。**Windows 上不能这么写**——
    CPython 的 ``os.kill`` 对非 CTRL 信号一律调 ``TerminateProcess``，传 0 会把进程真的杀掉。
    改用 ``OpenProcess`` + ``GetExitCodeProcess`` 查退出码（``STILL_ACTIVE = 259``）。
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
    st = _proc_stat(pid)
    if st is not None and st[0] == "Z":
        return False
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
