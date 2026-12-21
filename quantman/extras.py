"""可选依赖组：按**安装形态**给出「怎么装」的命令。

同一个人话提示，两种形态要给两种命令——源码检出是 ``pip install -e ".[lab]"``，pip 安装（PyPI 或发布页的 wheel）
是 ``pip install "quantman[lab]"``。2026-12-22 净室实测：pip 安装的用户看到提示里写着 ``pip install -e``，照做会报错；
只装核心的人跑 ``quantman demo seed`` 直接吃到一段 numpy 的回溯。这里把判定收在一处。

形态判定看包的 ``direct_url.json``（PEP 610）：可编辑安装带 ``dir_info.editable = true``。
"""
from __future__ import annotations

import json
from importlib import metadata

# 组 → 一句话说明（给没读过 pyproject 的人看）
GROUPS = {
    "lab": "数值栈（numpy / pandas / scipy / statsmodels / arch / cvxpy / pyarrow）",
    "lab-quantlib": "QuantLib（期权与固收定价）",
    "lab-factor": "alphalens-reloaded（因子对拍）",
    "lab-perf": "empyrical-reloaded / quantstats（绩效对拍）",
    "lab-portfolio": "skfolio（组合优化对拍）",
    "lab-talib": "TA-Lib（技术指标对拍）",
    "open-data": "开源日线接口 akshare",
    "open-data-yf": "港美股的第三条路 yfinance",
    "open-data,open-data-yf": "开源日线接口 akshare 与 yfinance",
    "lab,lab-quantlib,open-data": "数值栈 / QuantLib / 开源日线接口",
}


def is_editable() -> bool:
    """quantman 是不是可编辑安装（源码检出）。读不到安装记录时按「是」——开发树里跑测试属于这种情况。"""
    try:
        raw = metadata.distribution("quantman").read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        return True
    if not raw:
        return False
    try:
        return bool((json.loads(raw).get("dir_info") or {}).get("editable"))
    except ValueError:
        return False


def install_hint(*groups: str) -> str:
    """装上给定可选组的命令（按安装形态选写法）。"""
    spec = ",".join(groups)
    return f'pip install -e ".[{spec}]"' if is_editable() else f'pip install "quantman[{spec}]"'


def describe(groups: str) -> str:
    return GROUPS.get(groups, groups)
