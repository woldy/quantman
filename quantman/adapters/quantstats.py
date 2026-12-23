"""quantstats 适配器（独立裁判）：在 quantstats 自己的解释器里出 HTML 报表与数值指标，QuantMan 不 import 它。

解释器：``QUANTSTATS_PYTHON`` > 数值解释器（装了 quantstats 就用它）> None。报表文件由 quantstats 写在研究工作区里。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field

from ..doctor import NO_BYTECODE_ENV, safe_path_flags

MARK = "QUANTMAN_QS "

SCRIPT = r'''
import json, sys
import numpy as np
import pandas as pd
import quantstats as qs
src, dest, opts = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
r = pd.read_csv(src, index_col=0, parse_dates=True).iloc[:, 0].dropna()
ppy, rf = int(opts.get("periods_per_year", 252)), float(opts.get("rf", 0.0))
qs.reports.html(r, output=dest, title=opts.get("title", "Strategy"), rf=rf, periods_per_year=ppy)
def num(fn, *a, **k):
    try:
        v = float(fn(*a, **k))
        return v if np.isfinite(v) else None
    except Exception as e:
        return "ERR:" + type(e).__name__
m = {"sharpe": num(qs.stats.sharpe, r, rf=rf, periods=ppy),
     "sortino": num(qs.stats.sortino, r, rf=rf, periods=ppy),
     "max_drawdown": num(qs.stats.max_drawdown, r),
     "calmar": num(qs.stats.calmar, r),
     "volatility_annual": num(qs.stats.volatility, r, periods=ppy),   # volatility() 没有 rf 参数：减常数不改变标准差
     "cagr": num(qs.stats.cagr, r, rf=rf, periods=ppy)}
print("QUANTMAN_QS " + json.dumps({"metrics": m, "version": qs.__version__}))
'''


@dataclass
class QsResult:
    returncode: int
    duration_s: float
    output_tail: str
    python: str
    version: str | None = None
    metrics: dict = field(default_factory=dict)


def python_bin(explicit: str | None = None) -> str | None:
    """quantstats 所在解释器：显式 > ``QUANTSTATS_PYTHON`` > 数值解释器（它装了 quantstats 才算）> None。"""
    if explicit:
        return explicit
    env = os.environ.get("QUANTSTATS_PYTHON")
    if env:
        return env
    from ..lab import runtime

    ok, py = runtime.resolved()
    return py if ok else None


def resolved(explicit: str | None = None) -> tuple[bool, str]:
    """(可用, 解释器)：体检与执行看同一个解释器。"""
    py = python_bin(explicit)
    if not py:
        return False, ""
    try:
        p = subprocess.run([py, *safe_path_flags(py), "-c", "import quantstats, pandas"], capture_output=True,
                           timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False, py
    return p.returncode == 0, py


def report(returns_csv, out_html, *, title: str = "Strategy", periods_per_year: int = 252, rf: float = 0.0,
           python: str | None = None, timeout: float = 600.0) -> QsResult:
    """用 quantstats 生成一份 HTML 报表并回报它的数值指标。找不到解释器就明确报错，不静默降级。"""
    py = python_bin(python)
    if not py:
        raise FileNotFoundError("未找到装了 quantstats 的解释器：设 QUANTSTATS_PYTHON，"
                                "或在数值解释器里 pip install quantstats（可选依赖 [lab-perf]）")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update(NO_BYTECODE_ENV)
    env["MPLBACKEND"] = "Agg"  # 无显示环境：quantstats 会 import matplotlib
    opts = json.dumps({"title": title, "periods_per_year": int(periods_per_year), "rf": float(rf)}, ensure_ascii=False)
    cmd = [py, *safe_path_flags(py), "-c", SCRIPT, str(returns_csv), str(out_html), opts]
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False, env=env)
        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired as e:
        rc, out = 124, str(e.stdout or "") + f"\n超时（>{timeout:.0f}s）"
    res = QsResult(returncode=rc, duration_s=round(time.monotonic() - t0, 2), output_tail=out[-2000:], python=py)
    for line in reversed((out or "").splitlines()):
        if line.startswith(MARK):
            try:
                data = json.loads(line[len(MARK):])
                res.version, res.metrics = data.get("version"), data.get("metrics") or {}
            except ValueError:
                pass
            break
    return res
