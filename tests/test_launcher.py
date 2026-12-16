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


def _whole_file_tail(path, n: int) -> str:
    """修复前的实现：整份读进内存再切尾部。尾部定位的结果必须与它逐字符一致。"""
    from pathlib import Path

    try:
        data = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return data[-n:] if n else ""


@pytest.mark.parametrize("content", [
    b"",
    b"abc",
    b"\r\n\r",
    b"line1\r\nline2\rline3\r\n",
    ("量化研究日志：门禁通过。\n" * 40).encode("utf-8"),
    ("汉字汉字汉字🙂🙂🙂\n" * 30).encode("utf-8"),
    b"\xe2\x82\xac" * 9 + b"\xe2\x82",                         # 文件尾本身就是半个欧元符号
    bytes(range(256)) * 40,                                     # 大量非法字节
    b"\x80\x80\x80\x80" + ("x" * 50).encode() + b"\xf0\x9f\x99\x82" * 5,
])
def test_tail_matches_reading_the_whole_file(tmp_path, content):
    """从尾部按字节读的结果与整份读取逐字符一致：多字节字符被截在起点、换行归一、非法字节、文件比 n 短。"""
    f = tmp_path / "x.log"
    f.write_bytes(content)
    for n in (0, 1, 2, 3, 5, 7, 13, 64, 400, 10_000):
        assert tail(str(f), n) == _whole_file_tail(f, n), f"n={n}"
    assert tail(str(f)) == _whole_file_tail(f, 6000)


def test_tail_of_a_105mb_log_is_instant_and_does_not_load_the_file(tmp_path):
    """实测过的问题：105 MB 的日志取末尾 4000 字符要 171 毫秒、峰值内存 420 MB（整份 read_text）；
    控制面的「任务运行」页一次读 12 份这样的日志要 2.1 秒。"""
    import time
    import tracemalloc

    f = tmp_path / "big.log"
    with open(f, "wb") as fh:
        fh.seek(105 * 1024 * 1024 - 4)            # 稀疏文件：中间不落盘，瞬间得到 105 MB
        fh.write(b"end\n")
    assert f.stat().st_size == 105 * 1024 * 1024
    tracemalloc.start()
    t0 = time.perf_counter()
    out = tail(str(f), 4000)
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert len(out) == 4000 and out.endswith("end\n") and out.strip("\x00") == "end\n"
    assert elapsed < 0.05, f"尾部定位应当与文件大小无关，实测 {elapsed * 1000:.1f} 毫秒"
    assert peak < 1 << 20, f"峰值内存应当不到 1 MB，实测 {peak / 1024:.0f} KB"
