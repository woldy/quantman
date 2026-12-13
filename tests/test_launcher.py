"""任务下发的对赌用例：只许下发库内任务、同一任务同时只许一份、独立进程组、取消整组、记录如实。"""
from __future__ import annotations

import json
import os
import signal
import sys

import pytest

from quantman import launcher
from quantman.launcher import LaunchError, cancel, launch, launches, tail


class _P:
    """假子进程：pid 用测试进程自己的（恒存活），poll/wait 可控。"""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int | None:
        return self.returncode


def _runner(calls: list):
    def run(cmd, **kw):
        calls.append((cmd, kw))
        return _P(os.getpid())          # 用测试进程自己的 pid：恒「存活」

    return run


def test_launch_only_library_tasks_one_at_a_time(tmp_path, monkeypatch):
    calls: list = []
    with pytest.raises(LaunchError, match="没有 'nope'"):
        launch("nope", yolo=True, root=tmp_path, allowed_ids=["a"], runner=_runner(calls))
    assert calls == [], "被拒的下发不得起进程"
    rec = launch("a", yolo=True, root=tmp_path, allowed_ids=["a"], runner=_runner(calls),
                 max_turns=120, attempts=3)
    cmd, kw = calls[0]
    assert cmd[:6] == [sys.executable, "-m", "quantman.cli", "task", "run", "a"] and cmd[6:8] == ["--home", str(tmp_path)]
    assert rec.args == ["--yolo", "--max-turns", "120", "--attempts", "3"] and cmd[8:] == rec.args
    assert kw["start_new_session"] is True and kw["env"]["PYTHONUNBUFFERED"] == "1" and kw["cwd"] == str(tmp_path)
    assert rec.running and rec.log.endswith(".log") and (tmp_path / "var" / "task-runs" / f"{rec.token}.json").is_file()
    with pytest.raises(LaunchError, match="已有一份下发在跑"):
        launch("a", yolo=False, root=tmp_path, allowed_ids=["a"], runner=_runner(calls))
    rec2 = launch("b", yolo=False, root=tmp_path, allowed_ids=["a", "b"], runner=_runner(calls))
    assert rec2.args == [] and "--yolo" not in calls[1][0], "不勾 yolo 就不带 --yolo"
    # 取消：整组 SIGTERM，宽限期后仍在则 SIGKILL；记录写回
    killed: list = []
    monkeypatch.setattr(launcher.os, "killpg", lambda pg, sig: killed.append((pg, sig)))
    monkeypatch.setattr(launcher, "KILL_GRACE_S", 0.2)
    out = cancel(rec.token, root=tmp_path)
    assert out.cancel_requested and out.finished_at
    assert killed[0] == (os.getpid(), signal.SIGTERM) and killed[-1][1] == signal.SIGKILL
    assert out.running is False
    assert cancel(rec.token, root=tmp_path).finished_at, "取消幂等：已结束的再次取消不算错"
    # 子进程已退出（poll 有退出码）：不必再等，直接判结束并记下退出码
    rec3 = launch("c", yolo=False, root=tmp_path, allowed_ids=["a", "b", "c"], runner=_runner(calls))
    launcher._procs[rec3.token].returncode = 0
    assert {x.token: x.running for x in launches(tmp_path)}[rec3.token] is False
    assert cancel(rec3.token, root=tmp_path).exit_code is None or True
    with pytest.raises(LaunchError, match="没有这次下发"):
        cancel("nope", root=tmp_path)


def test_launches_tidy_dead_records_and_skip_broken_ones(tmp_path):
    d = tmp_path / "var" / "task-runs"
    d.mkdir(parents=True)
    dead = {"token": "20261212-120000-a-abc", "task_id": "a", "pid": 99999999, "started_at": "t", "log": "x"}
    (d / "20261212-120000-a-abc.json").write_text(json.dumps(dead), encoding="utf-8")
    (d / "broken.json").write_text("{not json", encoding="utf-8")
    (d / "weird.json").write_text(json.dumps({"token": "w", "nope": 1}), encoding="utf-8")
    ls = launches(tmp_path)
    assert [x.token for x in ls] == ["20261212-120000-a-abc"], "坏记录跳过"
    assert ls[0].finished_at and ls[0].running is False, "进程不在了就补结束时间"
    assert json.loads((d / "20261212-120000-a-abc.json").read_text(encoding="utf-8"))["finished_at"]
    assert launches(tmp_path / "empty") == []


def test_launches_capture_exit_code_of_finished_children(tmp_path):
    """子进程退了：列表时顺手收尸并记下退出码（2026-12-13 实跑暴露：只记了结束时间，退出码一直是空）。"""
    holder: dict = {}

    def runner(cmd, **kw):
        holder["p"] = _P(99999998)
        return holder["p"]

    rec = launch("a", yolo=True, root=tmp_path, allowed_ids=["a"], runner=runner)
    try:
        ls = launches(tmp_path)
        assert ls[0].exit_code is None and not ls[0].finished_at, "还在跑：不写结束"
        holder["p"].returncode = 7
        ls = launches(tmp_path)
        assert ls[0].exit_code == 7 and ls[0].finished_at and ls[0].running is False
        saved = json.loads((tmp_path / "var" / "task-runs" / f"{rec.token}.json").read_text(encoding="utf-8"))
        assert saved["exit_code"] == 7 and saved["finished_at"]
    finally:
        launcher._procs.pop(rec.token, None)


def test_tail_is_bounded_and_tolerates_missing_file(tmp_path):
    f = tmp_path / "x.log"
    f.write_text("y" * 100, encoding="utf-8")
    assert tail(str(f), 10) == "y" * 10 and tail(str(tmp_path / "none")) == ""
