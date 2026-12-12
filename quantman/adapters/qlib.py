"""qlib 适配器（外部工具接入路径 B）：以 qlib 自己的解释器调用，QuantMan 不 import qlib。

qlib 是可选工具：本机没装就如实报告「未安装」，不影响其他能力。工作流入口是 qlib 的命令行
``qrun <workflow.yaml>``（初始化数据目录用 ``python -m qlib.run.get_data``）。本适配器只负责
定位解释器、转发命令、保留输出，不做任何结果口径的换算。

状态：调用链已实现并有参数级用例；**端到端实测未做**（本次执行环境未确认可用的 qlib 环境）。
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class QlibResult:
    returncode: int
    cmd: list[str]
    duration_s: float
    output_tail: str


def available() -> bool:
    """当前解释器里是否装了 qlib（仅用于体检；实际执行用 ``python_bin`` 指定的解释器）。"""
    try:
        return importlib.util.find_spec("qlib") is not None
    except (ImportError, ValueError):
        return False


def resolved() -> tuple[bool, str]:
    """qlib 实际在哪个解释器里可用：(可用, 解释器)。

    执行用的是 :func:`python_bin` 解析出的解释器，体检也得看同一个——否则 ``QLIB_PYTHON`` 指着一个装好的环境，
    QuantMan 自己的解释器没装也会被报成「未安装」。
    """
    py = python_bin() or sys.executable
    try:
        rc = subprocess.run([py, "-P", "-c", "import qlib"], capture_output=True, timeout=120).returncode
    except (OSError, subprocess.TimeoutExpired):
        return False, py
    return rc == 0, py


def python_bin(explicit: str | None = None) -> str | None:
    """qlib 所在解释器：显式指定 > 环境变量 QLIB_PYTHON > PATH 上的 qrun 同目录 > None。"""
    if explicit:
        return explicit
    env = os.environ.get("QLIB_PYTHON")
    if env:
        return env
    qrun = shutil.which("qrun")
    if qrun:
        py = Path(qrun).parent / "python"
        if py.exists():
            return str(py)
    return None


def build_cmd(py: str, argv: list[str]) -> list[str]:
    """qrun 工作流 → [python, -m, qlib.workflow.cli, qrun, …]；其余原样跟在解释器后面。"""
    if argv and argv[0] == "qrun":
        return [py, "-m", "qlib.workflow.cli", "qrun", *argv[1:]]
    return [py, *argv]


def run(argv: list[str], *, cwd: Path, python: str | None = None, timeout: float = 3600.0,
        env_extra: dict[str, str] | None = None) -> QlibResult:
    """在研究工作区里跑一条 qlib 命令。找不到 qlib 解释器时明确报错，不静默降级。"""
    py = python_bin(python)
    if not py:
        raise FileNotFoundError("未找到 qlib 解释器：设 QLIB_PYTHON 或把 qrun 所在环境加进 PATH")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update(env_extra or {})
    cmd = build_cmd(py, [str(a) for a in argv])
    import time

    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True,
                           timeout=timeout, check=False)
        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired as e:
        rc, out = 124, str(e.stdout or "") + f"\n超时（>{timeout:.0f}s）"
    return QlibResult(returncode=rc, cmd=cmd, duration_s=round(time.monotonic() - t0, 2),
                      output_tail=out[-2000:])
