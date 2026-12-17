"""同解释器对拍库的体检（empyrical / skfolio / TA-Lib）：数值解释器里 import 得到就算可用。

这些库与数值栈装在同一个解释器里（都是可选 extras），所以不需要像 qlib / quantstats 那样另找解释器；
体检必须看「数值解释器」而不是当前进程——配方是在数值解释器里跑的。
"""
from __future__ import annotations

import json
import os
import subprocess

from ..doctor import NO_BYTECODE_ENV, safe_path_flags

_PROBE = (
    "import importlib, importlib.metadata as md, json, sys\n"
    "mod, dist = sys.argv[1], sys.argv[2]\n"
    "try:\n"
    "    importlib.import_module(mod)\n"
    "    print(json.dumps({'ok': True, 'version': md.version(dist)}))\n"
    "except Exception as e:\n"
    "    print(json.dumps({'ok': False, 'error': type(e).__name__ + ': ' + str(e)[:160]}))\n"
)


def probe_lab_lib(module: str, dist: str, python: str | None = None) -> tuple[bool, str]:
    """(是否可用, 说明)：在数值解释器里 import ``module``（发行包名 ``dist``）。"""
    from ..lab import runtime

    py = python or runtime.lab_python()
    if not py:
        return False, "没有带 numpy / pandas 的解释器"
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update(NO_BYTECODE_ENV)
    env["PYTHONPATH"] = runtime._pkg_parent()
    try:
        p = subprocess.run([py, *safe_path_flags(py), "-c", _PROBE, module, dist], capture_output=True, text=True,
                           timeout=120, check=False, env=env)
        data = json.loads((p.stdout or "").strip().splitlines()[-1]) if p.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        data = {}
    if data.get("ok"):
        return True, f"{py} → {dist} {data.get('version')}"
    return False, f"未装或 import 失败（{data.get('error', '解释器无输出')}）——装上对应的可选依赖（源码检出：在仓库目录 pip install -e \".[…]\"；发布页的 wheel：带上 extras 重新安装同一个 wheel）"
