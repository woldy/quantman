"""路径与常量：数据根解析（QUANTMAN_HOME 覆盖，缺省 ~/.quantman）。"""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "QuantMan"
DEFAULT_PORT = 8793


def data_root() -> Path:
    """QuantMan 数据根（config.yaml / finhack_project / var 都在其下）。"""
    return Path(os.environ.get("QUANTMAN_HOME") or Path.home() / ".quantman").expanduser()
