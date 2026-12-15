"""TA-Lib 适配器（同解释器的独立裁判）：技术指标的交叉核对，见 quantman/lab/signals.py 与 tests/test_lab_signals.py。

ta-lib-python 的 wheel 自带 TA-Lib 的 C 库（官方安装文档：Binary wheels include the TA-Lib C library and do not
require a compiler）；平台没有预编译 wheel 时要自己编 C 库——体检会如实报 import 失败，产品指标不依赖它。
"""
from __future__ import annotations

from ._lablib import probe_lab_lib


def available() -> bool:
    return probe_lab_lib("talib", "TA-Lib")[0]


def resolved() -> tuple[bool, str]:
    return probe_lab_lib("talib", "TA-Lib")
