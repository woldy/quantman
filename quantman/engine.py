"""引擎身份与名字解析：QuantMan 建在 HelmOPC 之上（曾用名 loadn，2026-12 更名）。

为什么要有这个模块：HelmOPC v0.9 起包名、命令名、环境变量名、配置节名全部从 loadn 改成 helmopc，
v1.0 之前上游保留兼容层（``import loadn`` / ``loadn`` 命令 / ``LOADN_*`` 环境变量 / ``engines.loadn``），
之后移除。QuantMan 这边：

- 新装只依赖 ``helmopc[webui]``，一律用正式名——不靠兼容层；
- 老环境里只装了 loadn（0.7.x）的也还能跑：解析不到 helmopc 就按 loadn 那一代的名字走（兜底）；
- 过渡期写出去的引擎环境变量两套名字都给（正式名 + 旧名镜像）：无论引擎是哪一代都读得到，
  上游 v1.0 去掉旧名之后旧名镜像只是没人读，不出错。

名字对照（这里解析一次，其余模块不写死任何一侧）：

| | HelmOPC（正式） | loadn（曾用名） |
|---|---|---|
| Python 包 | ``helmopc`` / ``helmopc_webui`` | ``loadn`` / ``loadn_webui`` |
| 命令 | ``helmopc`` / ``helmopc-web`` | ``loadn`` / ``loadn-web`` |
| 环境变量 | ``HELMOPC_HOME``、``HELMOPC_PROVIDER`` … | ``LOADN_HOME`` … |
| ``config.yaml`` | ``engines.helmopc``（``default: helmopc``） | ``engines.loadn`` |
| 路由入口点组 | ``helmopc.webui.routers`` | ``loadn.webui.routers`` |

读环境变量一律「正式名 > 旧名」；读配置一律「新节 > 旧节」。写配置只写新节（旧节在写入时搬过去）。

上游 v1.0 移除旧名之后要一起删的东西（依赖上界 ``<0.10`` 挡在那之前）：这里的 ``LOADN`` / ``legacy_prefix`` /
``legacy_config_key`` / ``legacy_routers_group`` 与 ``pair`` 的镜像项（改成只给正式名）、``exe_names`` 里的旧命令名、
``detect`` 的 loadn 分支；pyproject 的 ``loadn.webui.routers`` 入口点组；compose / install.sh 对旧 ``.env`` 的回退；
体检里对旧入口点组名的认领；``engines.loadn`` 旧节的读取与迁移；文档里的「曾用名」说明。
"""
from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

HELMOPC = "helmopc"
LOADN = "loadn"
PREFIX = {HELMOPC: "HELMOPC_", LOADN: "LOADN_"}


def _installed(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):   # 已被别名壳占住的模块名等
        return name in sys.modules


def detect() -> str:
    """装的是哪一代：helmopc 优先；找不到才认 loadn；都没装按 helmopc 报（提示里让装 helmopc[webui]）。

    只查包在不在、不导入：引擎的包一导入就会同步环境变量别名，留给真正要用它的时候再做。
    """
    if _installed(HELMOPC):
        return HELMOPC
    if _installed(LOADN):
        return LOADN
    return HELMOPC


# 模块导入时解析一次（测试可以改它来模拟「只装了 loadn」的环境）
ENGINE = detect()


def prefix(engine: str | None = None) -> str:
    return PREFIX[engine or ENGINE]


def both_prefixes() -> tuple[str, ...]:
    """两代前缀（正式名在前）：白名单 / 要摘掉的宿主变量都按它展开——别在别处手写两个字面量。"""
    return (prefix(), legacy_prefix())


def legacy_prefix(engine: str | None = None) -> str:
    eng = engine or ENGINE
    return PREFIX[LOADN if eng == HELMOPC else HELMOPC]


def var(name: str, engine: str | None = None) -> str:
    """正式的环境变量名：``var("HOME")`` → ``HELMOPC_HOME``（loadn 那一代是 ``LOADN_HOME``）。"""
    return prefix(engine) + name


def pair(name: str, value: str, engine: str | None = None) -> dict[str, str]:
    """过渡期的写法：正式名与旧名镜像各给一份，值相同。哪一代的引擎读的都是正式名那一份。"""
    return {var(name, engine): value, legacy_prefix(engine) + name: value}


def get_env(name: str, environ: Mapping[str, str] | None = None, engine: str | None = None) -> str:
    """读环境变量：正式名 > 旧名（两代都认旧名——上游自己也是这么解析的）。"""
    env = os.environ if environ is None else environ
    official = str(env.get(var(name, engine)) or "").strip()
    if official:
        return official
    return str(env.get(legacy_prefix(engine) + name) or "").strip()


def config_key(engine: str | None = None) -> str:
    """``config.yaml`` 里引擎那一节的名字：``engines.helmopc``（loadn 那一代是 ``engines.loadn``）。"""
    return engine or ENGINE


def legacy_config_key(engine: str | None = None) -> str:
    return LOADN if (engine or ENGINE) == HELMOPC else HELMOPC


def section(engines: object) -> dict:
    """``engines`` 节里的引擎段：新节 > 旧节；都不是映射就当没有。"""
    if not isinstance(engines, dict):
        return {}
    for key in (config_key(), legacy_config_key()):
        sub = engines.get(key)
        if isinstance(sub, dict):
            return sub
    return {}


def routers_group(engine: str | None = None) -> str:
    """控制面装配期挂第三方路由的 entry point 组名。"""
    return f"{engine or ENGINE}.webui.routers"


def legacy_routers_group(engine: str | None = None) -> str:
    return f"{legacy_config_key(engine)}.webui.routers"


def webui() -> Any:
    """控制面包：``helmopc_webui``（loadn 那一代是 ``loadn_webui``）。"""
    return importlib.import_module(f"{ENGINE}_webui")


def tools_base() -> Any:
    """引擎的工具基类模块（``helmopc.tools.base`` / ``loadn.tools.base``）。"""
    return importlib.import_module(f"{ENGINE}.tools.base")


def core_ext() -> Any:
    """引擎的扩展机制模块（``helmopc.core.ext`` / ``loadn.core.ext``）。"""
    return importlib.import_module(f"{ENGINE}.core.ext")


def exporter(name: str):
    """控制面的 Markdown 导出器（``md_to_html`` / ``md_to_docx``），返回带 ``convert`` / ``convert_file`` 的对象。

    两代的结构不同：loadn 0.7.x 里 ``exporter`` 是一个模块、``md_to_html`` 是它的函数；
    helmopc 里 ``exporter`` 是个包、``md_to_html`` / ``md_to_docx`` 是子模块。调用方式（``convert`` / ``convert_file``）相同。
    """
    pkg = f"{webui().__name__}.exporter"
    pkg_mod = importlib.import_module(pkg)       # 导出器整体不可用时这里就抛 ImportError（不静默用缓存里的子模块）
    obj: Any
    try:
        obj = importlib.import_module(f"{pkg}.{name}")
    except ImportError:
        obj = getattr(pkg_mod, name, None)
    if obj is None or not hasattr(obj, "convert"):
        raise ImportError(f"控制面的导出器不可用：{pkg}.{name}")
    return obj


def util() -> Any:
    """引擎的通用工具模块（``helmopc.util`` / ``loadn.util``：``parse_frontmatter`` 等）。"""
    return importlib.import_module(f"{ENGINE}.util")


def version() -> str | None:
    """已安装引擎的版本号；没装返回 None。"""
    try:
        return importlib.metadata.version(ENGINE)
    except importlib.metadata.PackageNotFoundError:
        return None


def exe_names(engine: str | None = None) -> tuple[str, ...]:
    """引擎可执行文件的名字，按优先级：helmopc 那一代也认旧名 ``loadn``（v1.0 前）。"""
    return (HELMOPC, LOADN) if (engine or ENGINE) == HELMOPC else (LOADN,)


def resolve_bin() -> list[str]:
    """引擎可执行文件：环境变量覆盖（正式名 > 旧名）> PATH > 同 venv 兄弟 > ``python -m <包>``。"""
    for name in (var("ENGINE_BIN"), legacy_prefix() + "ENGINE_BIN"):
        override = os.environ.get(name)
        if override:
            return [override]
    for name in exe_names():
        which = shutil.which(name)
        if which:
            return [which]
    for name in exe_names():
        sibling = Path(sys.executable).parent / name
        if sibling.exists():
            return [str(sibling)]
    return [sys.executable, "-m", ENGINE]
