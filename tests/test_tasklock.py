"""同一任务同时只许一份：命令行、网页、MCP 三条下发路共用一把按任务加的运行锁。

2026-12-22 净室实测：命令行 task run seasonality 在跑，经 MCP 再下发同一个任务——第二份真的起来了（两份并发写、白烧 token）。
此前下发器只看得到自己起的记录，命令行那份不在里面。
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from quantman import cli, launcher, tasklock

TASK = "seasonality"


def _init(tmp_path) -> str:
    home = tmp_path / "data"
    assert cli.main(["init", "--home", str(home), "--skip-finhack"]) == 0
    return str(home)


def _run_cli(home: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "quantman.cli", "task", "run", TASK, "--home", home, "--provider", "fake",
                           "--max-turns", "1", "--attempts", "1", *extra],
                          capture_output=True, text=True, timeout=240, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})


def test_lock_is_held_by_one_and_tells_who(tmp_path):
    with tasklock.hold(tmp_path, TASK):
        assert tasklock.holder(tmp_path, TASK) is not None and "pid" in tasklock.holder(tmp_path, TASK)
        with pytest.raises(tasklock.Busy, match="已有一份在跑"):
            with tasklock.hold(tmp_path, TASK, source="mcp"):
                pass
    assert tasklock.holder(tmp_path, TASK) is None, "放手后别人能拿"
    with tasklock.hold(tmp_path, TASK, source="web"):
        text = tasklock.holder(tmp_path, TASK)
        assert "网页" in text and f"pid {os.getpid()}" in text
    with pytest.raises(tasklock.Busy, match="任务 id 只能是"):
        with tasklock.hold(tmp_path, "../etc"):
            pass


def test_cli_refuses_while_another_run_holds_the_lock(tmp_path):
    home = _init(tmp_path)
    with tasklock.hold(home, TASK):
        r = _run_cli(home)
    assert r.returncode == 6 and "已有一份在跑" in r.stderr and "命令行" in r.stderr, r.stderr[-500:]
    assert not list((tmp_path / "data" / "research").glob("*seasonality*")), "被拒的那次没有起研究"


def test_cli_runs_normally_when_the_lock_is_free(tmp_path):
    home = _init(tmp_path)
    r = _run_cli(home)
    assert r.returncode != 6 and "已有一份在跑" not in r.stderr, r.stderr[-500:]
    assert tasklock.holder(home, TASK) is None, "跑完锁要放手"


def test_launcher_refuses_when_the_cli_run_holds_the_lock(tmp_path):
    home = _init(tmp_path)
    with tasklock.hold(home, TASK):
        with pytest.raises(launcher.LaunchError, match="已有一份在跑.*命令行"):
            launcher.launch(TASK, yolo=True, root=tmp_path / "data", provider="fake")
    assert launcher.launches(tmp_path / "data") == [], "被拒时不留下发记录"


def test_lock_file_name_follows_the_task_id(tmp_path):
    with tasklock.hold(tmp_path, "my-task"):
        p = tmp_path / "var" / "task_locks" / "my-task.lock"
        assert p.is_file() and f"pid={os.getpid()}" in p.read_text(encoding="utf-8")
