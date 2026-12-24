"""同解释器对拍库的体检（empyrical / skfolio / TA-Lib）：数值解释器里 import 得到才算可用。

这些库与数值栈装在同一个解释器里（都是可选 extras），所以不需要像 qlib / quantstats 那样另找解释器；
体检必须看「数值解释器」而不是当前进程——配方是在数值解释器里跑的。

探测不带 ``PYTHONPATH``：靠别的环境的 site-packages 蒙混过关的不算装了（与 :func:`quantman.lab.runtime.missing_libs` 同口径）。
此前子进程的 ``PYTHONPATH`` 指向 quantman 包的上一级目录（pip 安装形态就是 site-packages），一个只有 pip 的空 venv 当数值
解释器时 ``tools doctor`` 照样 ✓、还把借来的版本记在它名上——而同一屏 quantlab 写「未安装 numpy、pandas」（2026-12-24 终验复验
F7-N2，G-162 的根因）。探测脚本只用标准库，不需要找到 quantman。
"""
from __future__ import annotations

import json
import os
import subprocess

from ..doctor import NO_BYTECODE_ENV, safe_path_flags
from ..extras import install_hint

_PROBE = (
    "import importlib, importlib.metadata as md, json, sys\n"
    "mod, dist = sys.argv[1], sys.argv[2]\n"
    "try:\n"
    "    importlib.import_module(mod)\n"
    "    print(json.dumps({'ok': True, 'version': md.version(dist)}))\n"
    "except Exception as e:\n"
    "    print(json.dumps({'ok': False, 'error': type(e).__name__ + ': ' + str(e)[:160]}))\n"
)

# 发行包名 → 可选依赖组（pyproject.toml 的 [project.optional-dependencies]）：未装时点名该装哪一个
_EXTRAS = {"empyrical-reloaded": "lab-perf", "skfolio": "lab-portfolio", "TA-Lib": "lab-talib", "alphalens-reloaded": "lab-factor"}


def probe_lab_lib(module: str, dist: str, python: str | None = None) -> tuple[bool, str]:
    """(是否可用, 说明)：在数值解释器 ``python``（缺省是解析出的数值解释器）里 import ``module``（发行包名 ``dist``）。

    只看这个解释器自己装了什么：子进程的环境只有 PATH / HOME / 语言环境，不带 ``PYTHONPATH``。
    """
    from ..lab import runtime

    py = python or runtime.lab_python()
    if not py:
        return False, "没有带 numpy / pandas 的解释器"
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update(NO_BYTECODE_ENV)
    try:
        p = subprocess.run([py, *safe_path_flags(py), "-c", _PROBE, module, dist], capture_output=True, text=True,
                           timeout=120, check=False, env=env)
        data = json.loads((p.stdout or "").strip().splitlines()[-1]) if p.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        data = {}
    if data.get("ok"):
        return True, f"{py} → {dist} {data.get('version')}"
    extra = _EXTRAS.get(dist)
    how = f"{extra}（{install_hint(extra)}）" if extra else "对应的可选依赖"
    return (False, f"未装或 import 失败（{data.get('error', '解释器无输出')}）——数值解释器 {py} 里缺 {dist}，"
                   f"装上对应的可选依赖 {how}")
