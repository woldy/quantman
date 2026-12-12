"""QuantMan 自有 HTTP 路由（经 entry point 组 ``loadn.webui.routers`` 挂进 loadn-web 控制面）。

挂载位置契约（loadn commit 2b585c8 起）：晚于全部内建路由、早于 SPA 通配兜底；
中间件栈同样生效——挂在 /api 下即受 token 门与 Host 白名单管辖。

本模块在 loadn-web 装配期被 import，必须轻：不读数据根、不连数据库、不 import 引擎内核。
"""
from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from fastapi import APIRouter, HTTPException

from . import __version__

router = APIRouter(prefix="/api/qm", tags=["quantman"])

_FINHACK_ENV = "QUANTMAN_FINHACK_SERVER"
_FINHACK_DEFAULT = "http://127.0.0.1:5000"


def _pkg_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


@router.get("/health")
def health() -> dict[str, Any]:
    """QuantMan 面探活：身份、版本、依赖的 loadn 版本。无副作用。"""
    return {
        "name": "QuantMan",
        "version": __version__,
        "loadn": _pkg_version("loadn"),
    }


@router.get("/config")
def runtime_config() -> dict[str, Any]:
    """运行期非敏感配置（给 dashboard 用；不含任何密钥）。"""
    from .paths import data_root

    return {
        "data_root": str(data_root()),
        "finhack_server": os.environ.get(_FINHACK_ENV, _FINHACK_DEFAULT),
        "trading": "read-only",
    }


@router.get("/finhack/{path:path}")
def finhack_proxy(path: str) -> Any:
    """只读反代 finhack 自带 HTTP 服务：/api/qm/finhack/vendors → finhack /api/vendors。

    只放行 GET 与只读端点（与 FinhackAPI 工具同一套白名单）；触发类与删除类一律 400，
    服务不可达 503 并带修复提示。
    """
    from . import finhack as fh

    try:
        return fh.api_get("/api/" + path.lstrip("/"),
                          base_url=os.environ.get(_FINHACK_ENV, _FINHACK_DEFAULT))
    except fh.FinhackError as e:
        raise HTTPException(status_code=503 if "不可达" in str(e) else 400,
                            detail=str(e)) from None
