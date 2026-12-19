"""路径与常量：数据根、包内资产（packs / 前端产物）的解析。"""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "QuantMan"
DEFAULT_PORT = 8793
# 行情目录与面板都**没有**缺省路径：`quantman init --finhack-market / --panel` 显式挂接，或设环境变量
# QUANTMAN_MARKET / QUANTMAN_PANEL。这里以前写着维护者机器上的两个示例位置并被当作缺省值到处用——
# 没配面板的新用户，研究员会被派去读一个不存在的文件（开源项目自检 F-06）。

_PKG_DIR = Path(__file__).resolve().parent


def data_root() -> Path:
    """QuantMan 数据根（QUANTMAN_HOME 覆盖，缺省 ~/.quantman）。"""
    return Path(os.environ.get("QUANTMAN_HOME") or Path.home() / ".quantman").expanduser()


def engine_data_root() -> Path | None:
    """从引擎数据根反推 QuantMan 数据根：``$LOADN_HOME`` 是 ``<数据根>/engine_home`` 时取其上一级。

    控制面拉起的引擎子进程拿不到 ``QUANTMAN_HOME``（loadn 起引擎用的是环境白名单，只放行 ``LOADN_`` 等前缀），
    但 ``LOADN_HOME`` 一定在——引擎包装与工具层据此找到数据根，不靠环境变量碰巧存在。
    """
    from .engine import get_env
    home = get_env("HOME")
    if not home:
        return None
    p = Path(home).expanduser()
    return p.parent if p.name == "engine_home" else None


def _first_existing(candidates: list[Path], marker: str) -> Path | None:
    for c in candidates:
        if (c / marker).exists():
            return c
    return None


def packs_dir() -> Path | None:
    """packs/ 目录：仓库检出形态在包的上一级，随包分发形态在包内。都没有返回 None。"""
    env = os.environ.get("QUANTMAN_PACKS")
    if env:
        # pip 安装形态（非 editable）下包外没有 packs/：显式指向仓库的 packs 目录
        return Path(env).expanduser() if (Path(env).expanduser() / "profiles").exists() else None
    return _first_existing([_PKG_DIR.parent / "packs", _PKG_DIR / "packs"], "profiles")


def web_dist() -> Path | None:
    """QuantMan 前端构建产物目录；未构建返回 None（init 会落一个占位页，绝不回落上游界面）。"""
    env = os.environ.get("QUANTMAN_WEB_DIST")
    if env:
        return Path(env).expanduser()
    return _first_existing([_PKG_DIR.parent / "web" / "dist", _PKG_DIR / "static"], "index.html")
