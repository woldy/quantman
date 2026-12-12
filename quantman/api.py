"""QuantMan 自有 HTTP 路由（经 entry point 组 ``loadn.webui.routers`` 挂进 loadn-web 控制面）。

挂载位置契约（loadn commit 2b585c8 起）：晚于全部内建路由、早于 SPA 通配兜底；
中间件栈同样生效——挂在 /api 下即受 token 门与 Host 白名单管辖。

本模块在 loadn-web 装配期被 import，必须轻：不读数据根、不连数据库、不 import 引擎内核。
"""
from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from typing import Any

from fastapi import APIRouter

from . import __version__

router = APIRouter(prefix="/api/qm", tags=["quantman"])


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
