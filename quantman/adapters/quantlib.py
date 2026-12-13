"""QuantLib 适配器（外部工具接入路径 B 的轻量形态）：只回答「数值解释器里有没有 QuantLib」。

定价公式在 :mod:`quantman.lab.pricing`，经数值解释器（:mod:`quantman.lab.runtime`）执行；本模块供注册表体检，
不 import QuantLib。
"""
from __future__ import annotations

import os
import subprocess

from ..doctor import safe_path_flags


def _probe(name: str) -> tuple[bool, str]:
    from ..lab.runtime import lab_python

    py = lab_python()
    if not py:
        return False, ""
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    code = (f"import json, importlib\n"
            f"m = importlib.import_module({name!r})\n"
            "print(json.dumps(getattr(m, '__version__', '?')))\n")
    try:
        p = subprocess.run([py, *safe_path_flags(py), "-c", code], capture_output=True, text=True, timeout=120,
                           check=False, env=env)
        return p.returncode == 0, py
    except (OSError, subprocess.TimeoutExpired):
        return False, py


def available() -> bool:
    try:
        import QuantLib  # noqa: F401
    except ImportError:
        return False
    return True


def resolved() -> tuple[bool, str]:
    return _probe("QuantLib")
