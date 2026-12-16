"""从 dashboard 下发任务库里的任务：受控地拉起 ``quantman task run``（独立进程组），可查进度、可取消。

- 一次只允许同一个任务有一份下发在跑（同一个 finhack 项目与工作区命名经不起并发写）；
- 进程用独立会话（``start_new_session``）拉起，控制面重启不连带杀掉它；stdout/stderr 落
  ``<root>/var/task-runs/<token>.log``（``PYTHONUNBUFFERED=1``，日志实时可见）；
- 下发记录 ``<token>.json``：pid、任务、参数、起止时间；进程不在了就算结束；
- 取消 = 给整个进程组发 SIGTERM，超时未退再 SIGKILL（引擎可能带着回测或分析子进程）。

只能下发**任务库里的**任务（id 必须在库里）：不接受任意提示词——网页端不给「任意指令 + 跳过权限」的入口。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ._proc import HAS_PROCESS_GROUP, spawn_kwargs, terminate_group
from .paths import data_root

LAUNCH_DIR = "var/task-runs"
KILL_GRACE_S = 8.0


class LaunchError(RuntimeError):
    """下发被拒（任务不在库里、同一任务已在跑、取消不了）。"""


@dataclass
class Launch:
    token: str
    task_id: str
    pid: int
    started_at: str
    finished_at: str = ""
    cancel_requested: bool = False
    log: str = ""
    args: list[str] | None = None
    exit_code: int | None = None
    running: bool = field(default=False, compare=False, metadata={"transient": True})   # 读时判定，不落盘


# 本进程拉起的子进程：poll() 会顺手收尸。不持有的话，子进程退出后在控制面这边变成僵尸，
# os.kill(pid, 0) 恒成功——网页上就会永远显示「进行中」（实测：2026-12-12 浏览器冒烟）。
_procs: dict[str, subprocess.Popen] = {}


def _alive(pid: int) -> bool:
    from ._proc import alive
    return alive(pid) and not _zombie(pid)


def _zombie(pid: int) -> bool:
    """Linux：/proc/<pid>/stat 第 3 列是 Z 即僵尸（已退出、等父进程收尸）。"""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[-1].strip().startswith("Z")


def _is_running(rec: Launch) -> bool:
    proc = _procs.get(rec.token)
    if proc is not None:
        return proc.poll() is None
    return _alive(rec.pid)


def launch_dir(root: Path | None = None) -> Path:
    return (Path(root) if root is not None else data_root()) / LAUNCH_DIR


def _record(rec: Launch, root: Path) -> None:
    d = launch_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{rec.token}.json.tmp"
    data = {k: v for k, v in asdict(rec).items() if k != "running"}
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, d / f"{rec.token}.json")


def launches(root: Path | None = None) -> list[Launch]:
    """全部下发记录（新的在前）。进程已不在而记录没写结束时间的，补写结束时间（读时整理）。"""
    root = Path(root) if root is not None else data_root()
    d = launch_dir(root)
    out: list[Launch] = []
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.json"), reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        try:
            rec0 = Launch(**{k: v for k, v in data.items() if k in Launch.__dataclass_fields__})
        except TypeError:
            continue
        rec0.running = _is_running(rec0)
        proc = _procs.get(rec0.token)
        if proc is not None and rec0.exit_code is None:
            rc = proc.poll()  # 本进程拉起的子进程：顺手收尸并拿退出码（原来只记结束时间、不记退出码）
            if rc is not None:
                rec0.exit_code = rc
                rec0.running = False
        if not rec0.finished_at and not rec0.running:
            rec0.finished_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            try:
                _record(rec0, root)
            except OSError:
                pass
        out.append(rec0)
    return out


def launch(task_id: str, *, yolo: bool, root: Path | None = None, max_turns: int | None = None,
           attempts: int | None = None, provider: str | None = None, allowed_ids: list[str] | None = None,
           timeout_s: float | None = None, runner=subprocess.Popen, resume: bool = False,
           note: str | None = None) -> Launch:
    """下发任务库里的一个任务。``allowed_ids`` 给了就核对（网页端只许下发库内任务）。

    ``resume=True``：接着这个任务最近一次的工作区与会话继续（``task run --resume``）；
    ``note``：用户给研究员的补充要求——续跑时就是这一轮的任务，首次下发时追加在任务书后面（``--note``）。
    """
    root = Path(root) if root is not None else data_root()
    if allowed_ids is not None and task_id not in allowed_ids:
        raise LaunchError(f"任务库里有：{'、'.join(allowed_ids)}——没有 {task_id!r}")
    running = [x for x in launches(root) if x.task_id == task_id and x.running]
    if running:
        raise LaunchError(f"任务 {task_id!r} 已有一份下发在跑（pid {running[0].pid}），等它结束或先取消")
    token = f"{time.strftime('%Y%m%d-%H%M%S')}-{task_id}-{uuid.uuid4().hex[:6]}"
    log = launch_dir(root) / f"{token}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    extra: list[str] = []
    if yolo:
        extra.append("--yolo")
    if max_turns:
        extra += ["--max-turns", str(int(max_turns))]
    if attempts:
        extra += ["--attempts", str(int(attempts))]
    if provider:
        extra += ["--provider", provider]
    if timeout_s:
        extra += ["--timeout", str(float(timeout_s))]
    if resume:
        extra.append("--resume")
    note = (note or "").strip()
    if note:
        extra += ["--note", note[:4000]]
    cmd = [sys.executable, "-m", "quantman.cli", "task", "run", task_id, "--home", str(root), *extra]
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    with open(log, "ab") as fh:
        try:
            p = runner(cmd, cwd=str(root), stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
                       env=env, **spawn_kwargs())
        except OSError as e:
            raise LaunchError(f"无法启动 quantman task run：{e}") from e
    rec = Launch(token=token, task_id=task_id, pid=p.pid, started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                 log=str(log), args=extra, running=True)
    _procs[token] = p
    _record(rec, root)
    return rec


def cancel(token: str, *, root: Path | None = None) -> Launch:
    """给整个进程组发 SIGTERM；KILL_GRACE_S 秒后还没退再 SIGKILL。返回更新后的记录。"""
    root = Path(root) if root is not None else data_root()
    rec = next((x for x in launches(root) if x.token == token), None)
    if rec is None:
        raise LaunchError(f"没有这次下发：{token}")
    if not _is_running(rec):
        rec.finished_at = rec.finished_at or time.strftime("%Y-%m-%dT%H:%M:%S%z")
        _record(rec, root)
        return rec
    rec.cancel_requested = True
    _record(rec, root)
    pgid = rec.pid          # start_new_session=True → pgid == pid
    proc0 = _procs.get(rec.token)
    if not HAS_PROCESS_GROUP:
        # Windows：没有进程组，退回 terminate → kill（引擎拉起的子进程带不走，如实记录）
        if proc0 is not None:
            terminate_group(proc0, KILL_GRACE_S)
    else:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            deadline = time.monotonic() + KILL_GRACE_S
            while _is_running(rec) and time.monotonic() < deadline:
                time.sleep(0.2)
            if not _is_running(rec):
                break
    proc = _procs.get(rec.token)
    if proc is not None:
        try:
            proc.wait(timeout=2)          # 收尸；拿得到退出码就记下
            rec.exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            pass
    rec.running = False
    rec.finished_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    _record(rec, root)
    return rec


def _skip_partial_char(data: bytes) -> bytes:
    """从文件中间截起的一段字节：丢掉开头那半个多字节字符的后续字节——剩下的部分解码出来才是整份文件的尾巴。"""
    i = 0
    while i < len(data) and 0x80 <= data[i] < 0xC0:
        i += 1
    return data[i:]


def tail(path: str, n: int = 6000) -> str:
    """日志尾部（最多 n 字符）。从文件尾部按字节读，不把整份日志读进内存。

    实测过的问题：105 MB 的日志取末尾 4000 字符要 171 毫秒、峰值内存 420 MB（整份 read_text），
    控制面的「任务运行」页一次读 12 份这样的日志要 2.1 秒；尾部定位后不到 0.1 毫秒、不占内存。
    结果与整份读取逐字符一致：换行按文本模式归一（``\\r\\n``、``\\r`` → ``\\n``），截断处那半个多字节字符丢掉，
    读到的完整字符不够 n 个就往前多读（最多读到文件头）。
    """
    n = max(int(n), 0)
    if n == 0:
        return ""
    try:
        size = Path(path).stat().st_size
    except OSError:
        return ""
    want = min(size, 4 * n + 4)      # UTF-8 一个字符最多 4 字节：这一点字节里至少有 n 个完整字符
    while True:
        try:
            with open(path, "rb") as fh:
                fh.seek(size - want)
                data = fh.read(want)
        except OSError:
            return ""
        if want < size and data.endswith(b"\r"):
            want += 1                # 结尾的 \r 可能是 \r\n 的前半：多读一个字节才判断得了
            continue
        text = (data if want >= size else _skip_partial_char(data)).decode("utf-8", errors="replace")
        if len(text) >= n or want >= size:
            return text.replace("\r\n", "\n").replace("\r", "\n")[-n:]
        want = min(size, want * 8)   # 非法字节多的文件：解码出的字符数不够，往前多读
