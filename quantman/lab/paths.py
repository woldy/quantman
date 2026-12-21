"""数值栈看到的数据路径（只读）：行情目录、数据中枢 sqlite、面板、期权数据目录。

行情目录与 sqlite 属于数据中枢，**只读**：这里不提供任何写它们的函数。唯一会写的是期权数据目录
（``<数据根>/data/options/``，QuantMan 自己的目录，由 ``quantman data fetch-options`` 采集）。
"""
from __future__ import annotations

import os
from pathlib import Path

from ..paths import data_root
from . import LabError


def home() -> Path:
    return data_root()


MARKET_READONLY_ENV = "QUANTMAN_MARKET_READONLY"      # 数据根 config.yaml 的 finhack_market_readonly，启动引擎时同值注入


def _configured_market() -> Path | None:
    """数据根配置里的行情目录（``config.yaml`` 的 ``finhack_market_readonly``，``quantman init --finhack-market`` 写的）。

    挂接点建不出来时（Windows 没有符号链接权限、挂载点被占用）它就是唯一的登记——此前只写不读：配置里写着行情目录，
    目录、行情工具却一律说「本机没有数据中枢」。读不了配置（文件坏了、不在数据根里）当作没配。
    """
    value = os.environ.get(MARKET_READONLY_ENV, "").strip()
    if not value:
        try:
            from ..bootstrap import read_config

            value = str(read_config(home()).get("finhack_market_readonly") or "").strip()
        except Exception:  # noqa: BLE001 — 配置读不了就是没配，不让一次目录查询因它失败
            value = ""
    if not value:
        return None
    p = Path(value).expanduser()
    return p if p.is_dir() else None


def market_root() -> Path | None:
    """数据中枢的行情目录。解析序（前面的说了算）：

    1. ``QUANTMAN_MARKET``（显式指到别处时用）；
    2. 数据根里 finhack 项目的挂接点（``quantman init --finhack-market`` 建的符号链接）——finhack 自己回测读的就是它，
       两个都认它才不会「目录里是一份、回测跑的是另一份」；
    3. 数据根 ``config.yaml`` 的 ``finhack_market_readonly``（引擎子进程里是同值注入的 ``QUANTMAN_MARKET_READONLY``）。

    都没有就返回 None——这台机器没有数据中枢，行情由调用方改读开源数据。这里不回落到任何写死的示例位置：
    运行时悄悄用上真实数据中枢，「没有数据中枢的机器」这种情形在自己的机器上就永远测不到
    （要把本机数据遮掉才能复现新部署）。本机有数据中枢的人由 ``quantman init`` 在安装时显式挂接。
    """
    env = os.environ.get("QUANTMAN_MARKET")
    if env:
        return Path(env).expanduser()
    c = home() / "finhack_project" / "data" / "market"
    if c.is_dir():
        return c
    return _configured_market()


def hub_root() -> Path | None:
    """行情目录真实所在的数据根（挂接点是符号链接时取其真实位置）——sqlite 基础表在它的 ``db/`` 下。"""
    m = market_root()
    if m is None:
        return None
    return m.resolve().parent


def db_path() -> Path | None:
    """数据中枢 sqlite（只读打开）：``QUANTMAN_DB`` > 数据根 ``db/tushare.sqlite``。"""
    env = os.environ.get("QUANTMAN_DB")
    if env:
        return Path(env).expanduser()
    hub = hub_root()
    if hub is not None:
        p = hub / "db" / "tushare.sqlite"
        if p.is_file():
            return p
    return None


def panel_path() -> Path | None:
    """面板文件：``QUANTMAN_PANEL`` > 数据根里的只读挂接点（``quantman init --panel`` 建的）；都没有返回 None。

    不回落到任何写死的示例位置——面板是私有数据，哪台机器上有没有它只有那台机器知道。
    """
    env = os.environ.get("QUANTMAN_PANEL")
    if env:
        return Path(env).expanduser()
    for c in (home() / "data" / "panel.parquet",):
        if c.exists():
            return c
    return None


def options_dir() -> Path:
    """期权行情的落盘目录（QuantMan 自己的数据根，不进共享行情目录）。"""
    env = os.environ.get("QUANTMAN_OPTIONS_DIR")
    d = Path(env).expanduser() if env else home() / "data" / "options"
    d.mkdir(parents=True, exist_ok=True)
    return d


def in_cwd(path: str | Path, cwd: Path) -> Path:
    """把「工作区内相对路径 / 绝对路径」解析成落在 cwd 里的路径；越界即拒绝（配方只往研究工作区写）。"""
    p = Path(path)
    if not p.is_absolute():
        p = cwd / p
    rp = p.resolve()
    rc = cwd.resolve()
    if rp != rc and rc not in rp.parents:
        raise LabError(f"输出路径越出研究工作区：{p}")
    rp.parent.mkdir(parents=True, exist_ok=True)
    return rp


def read_input(path: str | Path, cwd: Path) -> Path:
    """配方的输入文件：工作区内的相对路径，或面板 / 期权数据这类只读挂接的绝对路径。"""
    p = Path(path)
    if not p.is_absolute():
        p = cwd / p
    if not p.is_file():
        raise LabError(f"输入文件不存在：{p}")
    return p
