"""alphalens-reloaded 适配器（独立裁判）：因子诊断的交叉核对，见 quantman/lab/factor.py 与 tests/test_lab_factor.py。

产品工具是 QuantMan 自己的因子诊断；alphalens 只在测试与 `quantman lab factor --json '{"action": "cross_check", …}'`
里当裁判。解释器：``ALPHALENS_PYTHON`` > 数值解释器（0.5.1 起不再钉 pandas<3，与数值栈同装可行，实测）> None。
对拍脚本 ``xcheck/xcheck_alphalens_factor.py`` 随包分发——pip / wheel 安装形态没有源码树的 ``tests/``，照样可用。
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from time import monotonic

from ..doctor import NO_BYTECODE_ENV, safe_path_flags

SCRIPT = Path(__file__).resolve().parent / "xcheck" / "xcheck_alphalens_factor.py"


def python_bin(explicit: str | None = None) -> str | None:
    if explicit:
        return explicit
    env = os.environ.get("ALPHALENS_PYTHON")
    if env:
        return env
    from ._lablib import probe_lab_lib

    ok, _ = probe_lab_lib("alphalens", "alphalens-reloaded")
    return _lab_python() if ok else None


def _lab_python() -> str | None:
    from ..lab import runtime

    return runtime.lab_python()


def resolved(explicit: str | None = None) -> tuple[bool, str]:
    py = python_bin(explicit)
    if not py:
        return False, ""
    try:
        p = subprocess.run([py, *safe_path_flags(py), "-c", "import alphalens"], capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False, py
    return p.returncode == 0, py


def cross_check(spec: dict, *, python: str | None = None, timeout: float = 600.0) -> dict:
    """在 alphalens 的解释器里对同一份数据算 IC / 分层 / 秩自相关 / 换手（参数见 xcheck/xcheck_alphalens_factor.py）。"""
    py = python_bin(python)
    if not py:
        raise FileNotFoundError("未找到装了 alphalens-reloaded 的解释器：设 ALPHALENS_PYTHON，"
                                "或在数值解释器里 pip install alphalens-reloaded（可选依赖 [lab-factor]）")
    if not SCRIPT.is_file():
        raise FileNotFoundError(f"对拍脚本不在安装的包里（安装不完整？重装一次）：{SCRIPT}")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update(NO_BYTECODE_ENV)
    env["MPLBACKEND"] = "Agg"
    t0 = monotonic()
    # 参数走临时文件而不走 argv：真实数据的逐日 IC 有几千个点，命令行会超长（Errno 7 Argument list too long）
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False)
        spec_path = fh.name
    try:
        p = subprocess.run([py, *safe_path_flags(py), str(SCRIPT), spec_path],
                           capture_output=True, text=True, timeout=timeout, check=False, env=env)
    finally:
        os.unlink(spec_path)
    if p.returncode != 0:
        raise RuntimeError(f"alphalens 对拍脚本失败（退出码 {p.returncode}）：{(p.stderr or '')[-600:]}")
    return {**json.loads(p.stdout.strip().splitlines()[-1]), "python": py, "seconds": round(monotonic() - t0, 2)}
