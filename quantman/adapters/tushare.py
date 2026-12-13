"""tushare 适配器（期权行情源）：只回答「令牌配了没有、能不能通」，不打印令牌。

令牌来源：``TUSHARE_TOKEN`` 环境变量，或 ``QUANTMAN_TUSHARE_CONF`` 指向的 ini（``[ts] token=…``）。
期权日线与合约表由 ``quantman data fetch-options`` 采到 QuantMan 数据根，不进共享行情目录。
"""
from __future__ import annotations

import os
from pathlib import Path


def _source() -> str | None:
    if os.environ.get("TUSHARE_TOKEN"):
        return "TUSHARE_TOKEN"
    conf = os.environ.get("QUANTMAN_TUSHARE_CONF")
    if not conf:  # 数据根 config.yaml 里的 tushare_conf（只是一个路径，令牌本身不进 QuantMan）
        try:
            from ..bootstrap import read_config
            from ..paths import data_root

            whole = read_config(data_root(), whole=True)
            conf = str(read_config(data_root()).get("tushare_conf") or (whole.get("tushare_conf") if isinstance(whole, dict) else "")
                       or "").strip()
        except Exception:  # noqa: BLE001 — 配置读不了就当没配
            conf = ""
    if conf and Path(conf).is_file():
        return f"ini：{conf}"
    return None


def available() -> bool:
    return _source() is not None


def resolved() -> tuple[bool, str]:
    src = _source()
    return (True, src) if src else (False, "")
