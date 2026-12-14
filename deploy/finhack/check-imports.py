#!/usr/bin/env python3
"""镜像构建期自检：把环境里装着的每个发行版的顶层模块都 import 一遍，缺系统共享库就地失败。

为什么要有它（2026-12-14 实测）：python:3.12-slim 里没有 libgomp。finhack 的数据体检与回测都不碰 lightgbm，
一路是绿的；到 `finhack server run` 才在 import lightgbm 时崩（`OSError: libgomp.so.1: cannot open shared
object file`）。pip 装得上不等于跑得起来——原生扩展依赖的系统库只在真正加载时才暴露，所以装完立刻全量 import。

用法：check-imports.py [--skip 模块名 ...]
  退出码：0 = 全部可导入；1 = 有模块导入失败（逐个点名）。
  只检查当前解释器环境（镜像里就是 /opt/fh 这个 venv）。
"""
from __future__ import annotations

import argparse
import importlib
import importlib.metadata as md
import os
import sys
import warnings

# 不是「顶层可导入模块」的名字，或按设计缺可选依赖才导入失败的模块：
#   adbc_driver_duckdb：duckdb 自带的 ADBC 驱动壳，要另装 adbc-driver-manager 才能导入；
#   finhack 走 duckdb 自己的 DB-API，用不到（锁文件里也没有 ADBC）。
DEFAULT_SKIP = {
    "bin", "scripts", "tests", "test", "doc", "docs", "examples", "share", "etc", "data",
    "__pycache__", "finhack_trainer", "finhack_library", "_distutils_hack", "pkg_resources",
    "adbc_driver_duckdb",
}


def _top_levels(dist: md.Distribution) -> list[str]:
    names: list[str] = []
    text = dist.read_text("top_level.txt")
    if text:
        names += [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not names:
        seen = set()
        for f in dist.files or []:
            parts = str(f).split("/")
            if len(parts) > 1 and parts[0] not in seen and not str(f).endswith(".dist-info/" + str(f).split("/")[-1]):
                if ".dist-info" not in parts[0] and not parts[0].endswith(".egg-info") and "." not in parts[0]:
                    seen.add(parts[0])
                    names.append(parts[0])
    return [n for n in dict.fromkeys(names) if n and not n.startswith("_")]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip", action="append", default=[], help="额外跳过的顶层模块名")
    a = ap.parse_args()
    os.environ.setdefault("MPLBACKEND", "Agg")
    skip = DEFAULT_SKIP | set(a.skip)
    failures: list[tuple[str, str, str]] = []
    checked = 0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for dist in sorted(md.distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
            for name in _top_levels(dist):
                if name in skip:
                    continue
                checked += 1
                try:
                    importlib.import_module(name)
                except Exception as e:  # noqa: BLE001 — 任何导入失败都要点名
                    failures.append((dist.metadata["Name"] or "?", name, f"{type(e).__name__}: {e}"[:300]))
    print(f"[check-imports] 已 import {checked} 个顶层模块，失败 {len(failures)} 个")
    for pkg, name, err in failures:
        print(f"[check-imports]   {pkg} → import {name}: {err}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
