"""skfolio 适配器（同解释器的独立裁判）：CVaR / CDaR 组合的交叉核对，见 quantman/lab/portfolio.py 与 tests/test_lab_portfolio_plus.py。"""
from __future__ import annotations

from ._lablib import probe_lab_lib


def available() -> bool:
    return probe_lab_lib("skfolio", "skfolio")[0]


def resolved() -> tuple[bool, str]:
    return probe_lab_lib("skfolio", "skfolio")
