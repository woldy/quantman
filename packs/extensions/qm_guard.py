"""QuantMan 命令守卫（loadn.ext 进程内钩子）：别人的研究目录，Bash / 代码写入层面逐段判。

引擎的权限拒绝规则对 Bash 是「每个子命令都命中才拒」；这里补那道缝——``find … | head``、
``cd x && cat …``、heredoc 与脚本正文里的私有路径都拦（判定核心在 ``quantman.guard``）。
私有目录来自 ``QUANTMAN_PRIVATE_DIRS``（``quantman init --private-dir`` 写进 config.yaml，启动引擎时注入）；
没配就什么都不拦。bypass / --yolo 同样生效（钩子在权限引擎之后、工具执行之前）。
"""
from __future__ import annotations

from quantman.guard import hook


def load(ext) -> None:
    ext.on("PreToolUse", hook)
