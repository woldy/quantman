"""命令行输出接管道：下游提前关闭时安静退出、退出码 0。

2026-12-22 净室实测：照文档把列表接 head 看前几行（``quantman task list | head``），末尾多一行「[错误] [Errno 32] Broken pipe」，
像命令失败了。标准输出接管道时是块缓冲，管道常常要到收尾那次刷新才断——所以断点要落在命令行入口能处理的地方。
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys

from quantman import cli


def _home(tmp_path) -> str:
    home = tmp_path / "data"
    assert cli.main(["init", "--home", str(home), "--skip-finhack"]) == 0
    return str(home)


def _pipe(home: str, downstream: str) -> subprocess.CompletedProcess:
    cmd = f"{shlex.quote(sys.executable)} -m quantman.cli task list --home {shlex.quote(home)} | {downstream}"
    return subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=180,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})


def test_downstream_closing_early_is_not_an_error(tmp_path):
    home = _home(tmp_path)
    r = _pipe(home, "head -n 1")
    assert r.returncode == 0 and r.stderr == "" and r.stdout.count("\n") == 1, (r.returncode, r.stderr[-300:])
    r = _pipe(home, "head -c 0")               # 读者立刻退出：管道一定断在某一次写上
    assert r.returncode == 0 and "Broken pipe" not in r.stderr and "Exception ignored" not in r.stderr, r.stderr[-300:]
    r = _pipe(home, "grep -q seasonality")     # 文档里的典型用法：筛到一个就停
    assert r.returncode == 0 and "Broken pipe" not in r.stderr, r.stderr[-300:]
