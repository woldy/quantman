"""empyrical-reloaded 适配器（同解释器的独立裁判）：绩效指标的交叉核对，见 quantman/lab/performance.py。"""
from __future__ import annotations

from ._lablib import probe_lab_lib


def available() -> bool:
    return probe_lab_lib("empyrical", "empyrical-reloaded")[0]


def resolved() -> tuple[bool, str]:
    return probe_lab_lib("empyrical", "empyrical-reloaded")
