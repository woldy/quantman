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
import re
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
# 下发请求文件的路径经这个环境变量交给子进程（不走命令行参数：命令行同机 ``ps`` 看得到，环境变量只有同一用户读得到）
LAUNCH_REQUEST_ENV = "QUANTMAN_LAUNCH_REQUEST"
# 任务 id 与任务库的解析同一口径（tasks.py）：首位小写字母或数字，其后小写字母 / 数字 / 连字符，最长 41。
# 下发时再核一次——id 会进命令行参数与日志文件名：带空格、斜杠或前导连字符的值到不了这里。
_TASK_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
_PROVIDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,40}")
NOTE_MAX = 4000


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
    request: str = ""      # 下发请求文件（任务 id 与参数在里面；命令行只带这个路径）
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
    if not _TASK_ID.fullmatch(task_id or ""):
        raise LaunchError(f"任务 id 只能是小写字母、数字与连字符（首位是字母或数字，最长 41 个）：{task_id!r}")
    if provider and not _PROVIDER.fullmatch(provider):
        raise LaunchError(f"provider 只能是字母、数字、下划线、点与连字符：{provider!r}")
    if allowed_ids is not None and task_id not in allowed_ids:
        raise LaunchError(f"任务库里有：{'、'.join(allowed_ids)}——没有 {task_id!r}")
    running = [x for x in launches(root) if x.task_id == task_id and x.running]
    if running:
        raise LaunchError(f"任务 {task_id!r} 已有一份下发在跑（pid {running[0].pid}），等它结束或先取消")
    # 命令行 task run 不经下发器、上面那条看不到它：再探一下按任务加的运行锁（三条下发路共用，见 quantman/tasklock.py）
    from . import tasklock

    busy = tasklock.holder(root, task_id)
    if busy:
        raise LaunchError(f"任务 {task_id!r} 已有一份在跑（{busy}），等它结束或先取消")
    token = f"{time.strftime('%Y%m%d-%H%M%S')}-{task_id}-{uuid.uuid4().hex[:6]}"
    ldir = launch_dir(root)
    ldir.mkdir(parents=True, exist_ok=True)
    # 日志与请求文件共用一个落点：解析后再核一次前缀（token 由任务 id 拼成），守的是「不会被写到别处」；
    # 后面的路径都从这一个核过的值派生，命令行里带的也只是它
    base = os.path.realpath(os.path.join(str(ldir), token))
    if not base.startswith(str(os.path.realpath(ldir)) + os.sep):
        raise LaunchError(f"下发文件落点不在下发目录里——任务 id 不合规：{task_id!r}")
    log, request = Path(f"{base}.log"), Path(f"{base}.request.json")
    extra: list[str] = []          # 记录里给人看的参数（与请求文件里的字段一一对应）
    spec: dict[str, object] = {"task_id": task_id}
    if yolo:
        extra.append("--yolo")
        spec["yolo"] = True
    if max_turns:
        extra += ["--max-turns", str(int(max_turns))]
        spec["max_turns"] = int(max_turns)
    if attempts:
        extra += ["--attempts", str(int(attempts))]
        spec["attempts"] = int(attempts)
    if provider:
        extra += ["--provider", provider]
        spec["provider"] = provider
    if timeout_s:
        extra += ["--timeout", str(float(timeout_s))]
        spec["timeout"] = float(timeout_s)
    if resume:
        extra.append("--resume")
        spec["resume"] = True
    note = (note or "").strip()
    if note:
        extra.append(f"--note={note[:NOTE_MAX]}")
        spec["note"] = note[:NOTE_MAX]
    # 用户给的参数（尤其补充要求）不进命令行：写进一份只对所有者可读的请求文件；子进程靠 ``--request``
    # 知道要读它，路径经环境变量给——命令行里只有我们自己认得的开关与数据根。同机其他人 ``ps`` 看不到研究文本，
    # 以连字符开头的值也到不了参数解析那一步。
    _write_request(request, spec)
    cmd = [sys.executable, "-m", "quantman.cli", "task", "run", "--request", "--home", str(root)]
    env = {**os.environ, "PYTHONUNBUFFERED": "1", LAUNCH_REQUEST_ENV: str(request)}
    with open(log, "ab") as fh:
        try:
            p = runner(cmd, cwd=str(root), stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
                       env=env, **spawn_kwargs())
        except OSError as e:
            raise LaunchError(f"无法启动 quantman task run：{e}") from e
    rec = Launch(token=token, task_id=task_id, pid=p.pid, started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                 log=str(log), request=str(request), args=extra, running=True)
    _procs[token] = p
    _record(rec, root)
    return rec


def _write_request(path: Path, spec: dict) -> None:
    """下发请求文件：0600，只给所有者读（里面有用户写的补充要求）。"""
    data = json.dumps(spec, ensure_ascii=False, indent=2).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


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
