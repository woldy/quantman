"""引擎包装（``quantman-engine``）：控制面起引擎用的可执行文件，补齐 QuantMan 环境后再 exec 真 loadn。

为什么需要它：loadn-web 控制面拉起引擎子进程时，环境走的是 loadn 的白名单（只放行 ``LOADN_`` / ``WORKDADDY_``
等前缀），**拿不到** ``QUANTMAN_*``——dashboard 会话里的工具层与技能因此找不到数据根。2026-12-12 实测：
宿主上因为数据根恰好是 ``~/.quantman`` 才没暴露；容器里 ``QUANTMAN_HOME=/data`` 就错位。

做法：:func:`quantman.server.serve_env` 把本包装设为 ``LOADN_ENGINE_BIN``（控制面解析引擎可执行文件时认它，
``config.yaml`` 的 ``engines.loadn.bin`` 显式给了则优先）；本进程在 exec 之前按数据根补齐与命令行研究同一份环境
（:func:`quantman.agent.engine_env`）。数据根从 ``$LOADN_HOME`` 反推（它在白名单里，一定在）。
exec 保留 pid，控制面的收尸与判活不受影响。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .bootstrap import CONFIG_NAME
from .doctor import resolve_engine_bin
from .paths import engine_data_root


def wrapper_path() -> Path | None:
    """本包装的可执行文件（与本解释器同目录的 ``quantman-engine``）；没装返回 None。"""
    exe = Path(sys.executable).parent / "quantman-engine"
    return exe if exe.is_file() and os.access(exe, os.X_OK) else None


def real_engine_cmd() -> list[str]:
    """真正的 loadn 命令行：忽略 ``LOADN_ENGINE_BIN``——它指向的就是本包装，照它会无限自我 exec。"""
    from .engine import legacy_prefix, var
    names = (var("ENGINE_BIN"), legacy_prefix() + "ENGINE_BIN")
    saved = {n: os.environ.pop(n, None) for n in names}
    try:
        return list(resolve_engine_bin())
    finally:
        for n, v in saved.items():
            if v is not None:
                os.environ[n] = v


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = engine_data_root()
    if root is None or not (root / CONFIG_NAME).is_file():
        from .engine import var
        print(f"quantman-engine：找不到 QuantMan 数据根（${var('HOME')} 应为 <数据根>/engine_home）——"
              "本命令由 `quantman serve` 间接使用，不直接调用", file=sys.stderr)
        return 2
    from .agent import engine_env

    os.environ.update(engine_env(root))
    from .agent import strip_host_session

    strip_host_session(os.environ)      # 宿主平台会话的标识变量不进引擎（与命令行研究同一份清单）
    cmd = [*real_engine_cmd(), *args]
    try:
        os.execvp(cmd[0], cmd)
    except OSError as e:  # pragma: no cover — exec 失败才会到这里
        print(f"quantman-engine：无法执行 {cmd[0]}：{e}", file=sys.stderr)
        return 126
    return 0  # pragma: no cover — exec 成功后不会回来
