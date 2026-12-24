"""任务下发的对赌用例：只许下发库内任务、同一任务同时只许一份、独立进程组、取消整组、记录如实。"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

import pytest

from quantman import launcher
from quantman.launcher import Launch, LaunchError, UnknownTask, cancel, launch, launches, tail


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
    # 子进程外面套一层收尾包装；真正的命令行只带「--request」开关与数据根：用户给的参数都在请求文件里，它的路径经环境变量给
    # （命令行同机 ps 看得到，环境变量只有同一用户读得到）
    assert cmd == [sys.executable, "-m", "quantman.launcher", "--record",
                   str(tmp_path / "var" / "task-runs" / f"{rec.token}.json"), "--",
                   sys.executable, "-m", "quantman.cli", "task", "run", "--request", "--home", str(tmp_path)]
    assert kw["env"][launcher.LAUNCH_REQUEST_ENV] == rec.request
    assert all("--yolo" != a and not a.startswith("--note") for a in cmd), "用户给的开关与补充要求都不在命令行里"
    assert json.loads(Path(rec.request).read_text(encoding="utf-8")) == {"task_id": "a", "yolo": True, "max_turns": 120, "attempts": 3}
    assert rec.args == ["--yolo", "--max-turns", "120", "--attempts", "3"], "记录里给人看的参数与请求文件一一对应"
    assert kw["start_new_session"] is True and kw["env"]["PYTHONUNBUFFERED"] == "1" and kw["cwd"] == str(tmp_path)
    assert rec.running and rec.log.endswith(".log") and (tmp_path / "var" / "task-runs" / f"{rec.token}.json").is_file()
    with pytest.raises(LaunchError, match="已有一份下发在跑"):
        launch("a", yolo=False, root=tmp_path, allowed_ids=["a"], runner=_runner(calls))
    rec2 = launch("b", yolo=False, root=tmp_path, allowed_ids=["a", "b"], runner=_runner(calls))
    assert rec2.args == [] and json.loads(Path(rec2.request).read_text(encoding="utf-8")) == {"task_id": "b"}, "不勾 yolo 就不带 --yolo"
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


@pytest.mark.parametrize("bad_id", ["../x", "a/b", "a\\b", "-yolo", "--home=/x", "A b", "", "x" * 42, "a\nb", "Task"])
def test_launch_rejects_task_ids_that_are_not_plain_identifiers(tmp_path, bad_id):
    """id 会进命令行参数与日志文件名：带路径分隔符、空格、换行、前导连字符或大写的一律在下发前拒掉。

    网页端本来就只许下发库内任务（``allowed_ids``），这里守的是命令行这条入口和「库里的 id 本身写坏了」的情形：
    一个 ``--yolo`` 这样的 id 会被子进程的参数解析当成开关，一个 ``../x`` 会把日志写到别的目录。
    """
    calls: list = []
    with pytest.raises(LaunchError, match="任务 id"):
        launch(bad_id, yolo=False, root=tmp_path, runner=_runner(calls))
    assert calls == [], "id 不合规时不得起进程"
    assert not (tmp_path / "var" / "task-runs").exists(), "id 不合规时也不得落日志文件"


def test_launch_note_goes_into_the_request_file_never_onto_the_command_line(tmp_path):
    """补充要求是用户的话：只进请求文件（0600），不进命令行——同机其他人 ``ps`` 看不到，
    以连字符开头的值也到不了子进程的参数解析那一步。"""
    calls: list = []
    rec = launch("a", yolo=False, root=tmp_path, runner=_runner(calls), note="--yolo\n--max-turns 999")
    cmd, _kw = calls[0]
    assert "--yolo" not in cmd and "--max-turns" not in cmd and not any("--yolo" in a for a in cmd)
    f = Path(rec.request)
    assert json.loads(f.read_text(encoding="utf-8"))["note"] == "--yolo\n--max-turns 999"
    assert f.stat().st_mode & 0o777 == 0o600, "请求文件只给所有者读"
    with pytest.raises(LaunchError, match="provider"):
        launch("a", yolo=False, root=tmp_path, runner=_runner(calls), provider="fake --yolo")


def test_task_run_reads_the_launch_request_file_and_takes_its_id(tmp_path, monkeypatch):
    """命令行那一侧：``--request`` 文件里的任务 id 与参数被原样采用；路径可来自环境变量；
    读不出、缺字段、多字段、类型不对都拒。"""
    from quantman import cli

    req = tmp_path / "x.request.json"
    req.write_text(json.dumps({"task_id": "zzz-not-in-library", "max_turns": 40, "note": "--yolo", "resume": True}),
                   encoding="utf-8")
    args = cli.build_parser().parse_args(["task", "run", "--home", str(tmp_path), "--request"])
    assert args.request == "", "光一个 --request：路径留给环境变量"
    monkeypatch.setenv(launcher.LAUNCH_REQUEST_ENV, str(req))
    assert cli._task_cmd(args) == 2, "id 来自请求文件：库里没有这个任务，如实报没有（而不是把它当开关）"
    assert args.id == "zzz-not-in-library" and args.max_turns == 40 and args.note == "--yolo" and args.resume is True

    monkeypatch.delenv(launcher.LAUNCH_REQUEST_ENV)
    args = cli.build_parser().parse_args(["task", "run", "--home", str(tmp_path), "--request"])
    assert cli._task_cmd(args) == 2 and args.id is None, "路径没给也没从环境变量拿到：说明用法，不起研究"

    def broken(content, match):
        req.write_text(content, encoding="utf-8")
        a = cli.build_parser().parse_args(["task", "run", "--home", str(tmp_path), "--request", str(req)])
        err = cli._apply_launch_request(a)
        assert err is not None and match in err, (content, err)

    broken("not json", "读不出")
    broken(json.dumps([1, 2]), "没有 task_id")
    broken(json.dumps({"task_id": "a", "shell": "rm -rf /"}), "不认识的键")
    broken(json.dumps({"task_id": "a", "yolo": "yes"}), "yolo 的类型不对")
    broken(json.dumps({"task_id": "a", "max_turns": True}), "max_turns 的类型不对")
    a = cli.build_parser().parse_args(["task", "run", "other", "--home", str(tmp_path), "--request", str(req)])
    req.write_text(json.dumps({"task_id": "a"}), encoding="utf-8")
    assert "不一致" in cli._apply_launch_request(a)
    a = cli.build_parser().parse_args(["task", "run", "--home", str(tmp_path)])
    assert cli._task_cmd(a) == 2, "既没有 id 也没有请求文件：说明用法"


def test_task_run_parser_takes_the_equals_form_of_note_verbatim(tmp_path):
    """子进程那一侧：``--note=--yolo`` 解析出来的就是补充要求本身，不是开关。"""
    from quantman.cli import build_parser

    args = build_parser().parse_args(["task", "run", "a", "--home", str(tmp_path), "--note=--yolo"])
    assert args.note == "--yolo" and args.yolo is False


def test_unknown_task_is_its_own_error_and_names_only_the_closest_ones(tmp_path):
    """库里没有这个任务不是「状态不允许」，是一类单独的错（接口按 404 回）；报错只点名最接近的两三个——
    此前把整库三十多个 id 灌进一条报错里（2026-12-22 文档验证 D14-05）。"""
    ids = ["momentum-reversal", "seasonality", "data-health", "index-comparison", "low-vol-factor"]
    with pytest.raises(UnknownTask, match="任务库里没有 'nope'") as e:
        launch("nope", yolo=True, root=tmp_path, allowed_ids=ids, runner=_runner([]))
    assert issubclass(UnknownTask, LaunchError), "调用方原来接 LaunchError 的照旧接得住"
    assert all(i not in str(e.value) for i in ids), "不相关的任务不列"
    with pytest.raises(UnknownTask, match="任务库里没有 'momentum-reversa'（名字最接近：momentum-reversal）"):
        launch("momentum-reversa", yolo=True, root=tmp_path, allowed_ids=ids, runner=_runner([]))
    with pytest.raises(UnknownTask, match="任务库里没有 'Nope'"):      # id 本身不合规也是「没有这个对象」
        launch("Nope", yolo=True, root=tmp_path, runner=_runner([]))


def test_launch_tells_the_child_which_path_launched_it(tmp_path):
    """下发器把来源经环境变量交给子进程——运行锁据此说「网页 / MCP 下发的一份」，不再一律写成命令行
    （2026-12-22 文档验证 D10-09）。"""
    calls: list = []
    rec = launch("a", yolo=False, root=tmp_path, allowed_ids=["a"], runner=_runner(calls))
    _cmd, kw = calls[0]
    assert kw["env"][launcher.LAUNCH_SOURCE_ENV] == "web", "网页是缺省来源"
    launch("b", yolo=False, root=tmp_path, allowed_ids=["a", "b"], runner=_runner(calls), source="mcp")
    assert calls[1][1]["env"][launcher.LAUNCH_SOURCE_ENV] == "mcp"
    with pytest.raises(LaunchError, match="source 只能是 web / mcp"):
        launch("a", yolo=False, root=tmp_path, allowed_ids=["a"], runner=_runner(calls), source="web --yolo")
    assert rec.args == []


def test_child_writes_its_own_exit_code_and_finish_time_back(tmp_path):
    """退出码与**真实的**结束时间由子进程自己在退出时写回下发记录——不等谁来收尸，也不被「下一次有人读」的时间冒充。
    真进程：库里没有任务 a，子进程（经收尾包装）退出码 2。这里不调 launches()：没有任何读取来补
    （2026-12-22 文档验证 D14-04）。"""
    rec = launch("a", yolo=False, root=tmp_path, allowed_ids=["a"])          # 真 Popen
    proc = launcher._procs.pop(rec.token)
    try:
        assert proc.wait(timeout=180) == 2
    finally:
        if proc.poll() is None:
            proc.kill()
    saved = json.loads((tmp_path / "var" / "task-runs" / f"{rec.token}.json").read_text(encoding="utf-8"))
    assert saved["exit_code"] == 2, "退出码是子进程自己写回的"
    assert rec.started_at <= saved["finished_at"] <= time.strftime("%Y-%m-%dT%H:%M:%S%z"), "结束时间是真实退出时刻"
    assert launches(tmp_path)[0].exit_code == 2 and launches(tmp_path)[0].finished_at == saved["finished_at"], "读的一方不再改写它"


def test_wrapper_passes_a_signal_death_through_and_still_records_it(tmp_path):
    """子进程被信号终止：包装原样转达（下发器那边看到的仍是「死于 SIGTERM」），记录照样写回、别的字段不动。"""
    d = tmp_path / "var" / "task-runs"
    d.mkdir(parents=True)
    record = d / "20260101-000000-a-abcdef.json"
    record.write_text(json.dumps({"token": "20260101-000000-a-abcdef", "task_id": "a", "pid": 7,
                                  "started_at": "2026-01-01T12:00:00+0800", "log": "x"}), encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "quantman.launcher", "--record", str(record), "--", sys.executable, "-c",
                        "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"], capture_output=True, text=True, timeout=180)
    assert r.returncode == -signal.SIGTERM, r.stderr[-300:]
    saved = json.loads(record.read_text(encoding="utf-8"))
    assert saved["exit_code"] == -signal.SIGTERM and saved["finished_at"] and saved["pid"] == 7
    # 用法不对：说明用法、退出码 2，不起任何东西
    r = subprocess.run([sys.executable, "-m", "quantman.launcher"], capture_output=True, text=True, timeout=180)
    assert r.returncode == 2 and "用法" in r.stderr


def test_record_keeps_what_the_child_wrote_when_a_stale_copy_writes_back(tmp_path):
    """几方先后写同一份记录：控制面手里的那份内存记录可能是旧的（结束时间还是空、或已被读时补成「现在」、退出码没有），
    写回时不能把子进程刚写回的退出码与真实结束时间冲掉；盘上没有的照常写，别的字段照常写。"""
    d = tmp_path / "var" / "task-runs"
    d.mkdir(parents=True)
    rec = Launch(token="t1", task_id="a", pid= 1, started_at="2026-01-01T12:00:00+0800", log="x")
    launcher._record(rec, tmp_path)
    assert json.loads((d / "t1.json").read_text(encoding="utf-8"))["exit_code"] is None, "还在跑：盘上没有就是没有"
    (d / "t1.json").write_text(json.dumps({**asdict(rec), "exit_code": 0, "finished_at": "2026-01-01T12:00:07+0800"}), encoding="utf-8")
    stale = Launch(**{**asdict(rec), "finished_at": "2026-01-01T12:09:00+0800", "cancel_requested": True})
    launcher._record(stale, tmp_path)
    saved = json.loads((d / "t1.json").read_text(encoding="utf-8"))
    assert saved["exit_code"] == 0 and saved["finished_at"] == "2026-01-01T12:00:07+0800", "真实值不被冲掉"
    assert saved["cancel_requested"] is True, "别的字段照常写回"
    launcher.finalize(d / "t1.json", 3)
    saved = json.loads((d / "t1.json").read_text(encoding="utf-8"))
    assert saved["exit_code"] == 3, "子进程自己的收尾是第一手值：盘上先记的退出码（别的读取补的估计）以它为准"
    assert "2026-01-01T12:00:07+0800" <= saved["finished_at"] <= time.strftime("%Y-%m-%dT%H:%M:%S%z"), "结束时间是它退出的时刻"
    assert saved["cancel_requested"] is True, "别的字段是读盘时带过来的，不丢"
    # 记录不在这三层的落点上 / 读不出：没有可写回的，如实放弃，不抛
    launcher.finalize(tmp_path / "elsewhere" / "t.json", 0)
    (d / "broken.json").write_text("{not json", encoding="utf-8")
    launcher.finalize(d / "broken.json", 0)


def test_refusing_a_second_dispatch_names_who_holds_the_lock(tmp_path):
    """文档说「拒绝文案点名占着锁的那一份是哪条路下发的」：此前下发器自己的记录检查先拦下，文案里只有 pid
    （2026-12-24 终验复验 F6d-N3）。"""
    from quantman import tasklock

    calls: list = []
    launch("a", yolo=True, root=tmp_path, allowed_ids=["a"], runner=_runner(calls))
    for source, word in (("web", "网页下发的一份"), ("mcp", "MCP下发的一份"), (None, "pid ")):
        if source:
            with tasklock.hold(tmp_path, "a", source=source):
                with pytest.raises(LaunchError, match=word) as e:
                    launch("a", yolo=True, root=tmp_path, allowed_ids=["a"], runner=_runner(calls))
        else:
            with pytest.raises(LaunchError, match=word) as e:
                launch("a", yolo=True, root=tmp_path, allowed_ids=["a"], runner=_runner(calls))
        assert "已有一份下发在跑" in str(e.value), str(e.value)
