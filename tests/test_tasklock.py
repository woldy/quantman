"""同一任务同时只许一份：命令行、网页、MCP 三条下发路共用一把按任务加的运行锁。

2026-12-22 净室实测：命令行 task run seasonality 在跑，经 MCP 再下发同一个任务——第二份真的起来了（两份并发写、白烧 token）。
此前下发器只看得到自己起的记录，命令行那份不在里面。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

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
    # 路径分隔符、「..」、大写、下划线、空串一律进不了锁目录；合法 id 的锁文件就在 var/task_locks/ 下
    for bad in ("../etc", "a/b", "a\\b", "..", "", "A", "a_b"):
        with pytest.raises(tasklock.Busy, match="任务 id 只能是"):
            tasklock._path(tmp_path, bad)
    assert tasklock._path(tmp_path, TASK) == tmp_path / "var" / "task_locks" / f"{TASK}.lock"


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


def test_lock_source_follows_the_launch_env(tmp_path, monkeypatch):
    """网页 / MCP 下发的子进程也是 task run，光看进程分不出来：来源由下发器经环境变量告诉它，拒绝文案才说得对是谁在跑
    （2026-12-22 文档验证 D10-09）。没设、写坏的都按命令行算。"""
    monkeypatch.delenv(tasklock.LAUNCH_SOURCE_ENV, raising=False)
    for raw, want in ((None, "命令行下发的一份"), ("web", "网页下发的一份"), ("mcp", "MCP下发的一份"),
                      ("web --yolo", "命令行下发的一份"), (" ", "命令行下发的一份")):
        if raw is None:
            monkeypatch.delenv(tasklock.LAUNCH_SOURCE_ENV, raising=False)
        else:
            monkeypatch.setenv(tasklock.LAUNCH_SOURCE_ENV, raw)
        with tasklock.hold(tmp_path, TASK):
            assert tasklock.holder(tmp_path, TASK).startswith(want), raw


def test_cli_refusal_names_the_path_that_actually_launched(tmp_path):
    """整条路：网页下发在跑（经下发器起的真子进程），命令行再跑一次——退出码 6，文案说「网页下发的一份」。"""
    home = _init(tmp_path)
    rec = launcher.launch(TASK, yolo=True, root=tmp_path / "data", provider="fake", max_turns=1)
    try:
        deadline = time.monotonic() + 120
        while tasklock.holder(home, TASK) is None and time.monotonic() < deadline:
            time.sleep(0.2)                   # 等子进程真正拿到锁
        r = _run_cli(home)
    finally:
        launcher.cancel(rec.token, root=tmp_path / "data")
    assert r.returncode == 6 and "网页下发的一份" in r.stderr and "命令行下发的一份" not in r.stderr, r.stderr[-500:]


def test_mcp_launches_are_labelled_mcp(tmp_path, monkeypatch):
    """MCP 这条路下发时把自己标成 mcp（MCP 工具 → 下发器 → 子进程的环境变量）：否则经 MCP 下发的在跑，
    命令行被拒的文案又说成「命令行下发的一份」（2026-12-22 文档验证 D10-09）。"""
    from types import SimpleNamespace

    from quantman import mcp_server
    from quantman import tasks as tk

    seen: dict = {}
    monkeypatch.setattr(tk, "load_tasks", lambda *a, **k: [SimpleNamespace(id="a")])
    monkeypatch.setattr(launcher, "launch", lambda *a, **kw: seen.update(kw) or launcher.Launch(
        token="t", task_id=a[0], pid=1, started_at="2026-01-01T12:00:00+0800", log="x", args=[], running=True))
    out, err = mcp_server.call_tool("quantman_run_task", {"task_id": "a", "yolo": True}, root=tmp_path)
    assert err is False and seen["source"] == "mcp" and seen["yolo"] is True, out
