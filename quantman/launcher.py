"""从 dashboard 下发任务库里的任务：受控地拉起 ``quantman task run``（独立进程组），可查进度、可取消。

- 一次只允许同一个任务有一份下发在跑（同一个 finhack 项目与工作区命名经不起并发写）；
- 进程用独立会话（``start_new_session``）拉起，控制面重启不连带杀掉它；stdout/stderr 落
  ``<root>/var/task-runs/<token>.log``（``PYTHONUNBUFFERED=1``，日志实时可见）；
- 下发记录 ``<token>.json``：pid、任务、参数、起止时间；进程不在了就算结束。退出码与结束时间由**子进程自己在退出时写回**
  （起子进程时套一层 :func:`run_wrapped`）——此前只有下发器自己的进程收尸才记退出码，记录被别的读取先补了结束时间的
  就一直没有，MCP 会话里下发的多半如此，``started_at → finished_at`` 也因此不能当运行时长用（2026-12-22 文档验证 D14-04）；
- 取消 = 给整个进程组发 SIGTERM，超时未退再 SIGKILL（引擎可能带着回测或分析子进程）。

只能下发**任务库里的**任务（id 必须在库里）：不接受任意提示词——网页端不给「任意指令 + 跳过权限」的入口。
"""
from __future__ import annotations

import difflib
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ._proc import HAS_PROCESS_GROUP, spawn_kwargs, terminate_group
from .paths import data_root

# 下发来源（web / mcp）：经环境变量交给子进程，它拿运行锁时据此标注「谁下发的一份」——拒绝文案才说得对
from .tasklock import LAUNCH_SOURCE_ENV, SOURCES

try:
    import fcntl  # type: ignore[import-not-found]
except ImportError:                                   # Windows
    fcntl = None                                      # type: ignore[assignment]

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
    """下发被拒（同一任务已在跑、取消不了、参数不合规）。"""


class UnknownTask(LaunchError):
    """任务库里没有这个任务：调用方按「没有这个对象」回 404，不是「状态不允许」的 409（2026-12-22 文档验证 D14-05）。"""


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


def _settled(path: Path) -> dict[str, Any]:
    """盘上已经记下的退出码 / 结束时间（没有就是空）。"""
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(old, dict):
        return {}
    return {k: old[k] for k in ("exit_code", "finished_at") if old.get(k) not in (None, "")}


@contextmanager
def _locked(d: Path) -> Iterator[None]:
    """下发记录读—改—写的互斥：控制面的读时补写、取消、子进程自己的收尾可能同时改同一份记录。"""
    fh = open(d / ".lock", "a+", encoding="utf-8")       # noqa: SIM115  要一直开到 with 结束
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def _record(rec: Launch, root: Path, *, keep_settled: bool = True) -> None:
    """原子写下发记录。盘上已有的退出码 / 结束时间默认**不被冲掉**：几方各拿一份旧内存里的记录先后写回时，
    后写的不能把自己那份里的空值（或事后补的时间）盖到子进程刚写回的真实值上。
    ``keep_settled=False`` 只给子进程自己的收尾用（:func:`finalize`）——它手里的就是真实值，以它为准。"""
    d = launch_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{rec.token}.json.tmp"
    data = {k: v for k, v in asdict(rec).items() if k != "running"}
    with _locked(d):
        if keep_settled:
            data.update(_settled(d / f"{rec.token}.json"))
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
           note: str | None = None, source: str = "web") -> Launch:
    """下发任务库里的一个任务。``allowed_ids`` 给了就核对（网页端只许下发库内任务）——库里没有抛 :class:`UnknownTask`。

    ``source``：下发来源（``web`` / ``mcp``），经环境变量交给子进程，运行锁据此标注是谁下发的一份。

    ``resume=True``：接着这个任务最近一次的工作区与会话继续（``task run --resume``）；
    ``note``：用户给研究员的补充要求——续跑时就是这一轮的任务，首次下发时追加在任务书后面（``--note``）。
    """
    root = Path(root) if root is not None else data_root()
    if not _TASK_ID.fullmatch(task_id or ""):
        raise UnknownTask(f"任务库里没有 {task_id!r}：任务 id 只能是小写字母、数字与连字符（首位是字母或数字，最长 41 个）")
    if provider and not _PROVIDER.fullmatch(provider):
        raise LaunchError(f"provider 只能是字母、数字、下划线、点与连字符：{provider!r}")
    if source not in SOURCES:
        raise LaunchError(f"source 只能是 {' / '.join(SOURCES)}：{source!r}")
    if allowed_ids is not None and task_id not in allowed_ids:
        raise UnknownTask(_unknown_task(task_id, allowed_ids))
    running = [x for x in launches(root) if x.task_id == task_id and x.running]
    if running:
        # 点名占着的那一份是哪条路下发的：锁文件里记着来源（见 tasklock._describe）——文档说「拒绝文案点名来源」，
        # 此前这条路先被下发器自己的记录检查拦下，文案里只有 pid（2026-12-24 终验复验 F6d-N3）
        from . import tasklock

        who = tasklock.holder(root, task_id) or f"pid {running[0].pid}"
        raise LaunchError(f"任务 {task_id!r} 已有一份下发在跑（{who}），等它结束或先取消")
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
    # 子进程外面套一层收尾包装：跑完把退出码与真实结束时间写回这份记录（见 run_wrapped）。进程组不变——
    # 包装是组长，整组取消照样连着真正的 task run 与它拉起的一切
    cmd = [sys.executable, "-m", "quantman.launcher", "--record", str(ldir / f"{token}.json"), "--",
           sys.executable, "-m", "quantman.cli", "task", "run", "--request", "--home", str(root)]
    env = {**os.environ, "PYTHONUNBUFFERED": "1", LAUNCH_REQUEST_ENV: str(request), LAUNCH_SOURCE_ENV: source}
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


def _unknown_task(task_id: str, ids: list[str]) -> str:
    """「没有这个任务」的一句话：只点名最接近的两三个，不把整库列出来（三十多个任务灌进一条报错里，读的人找不到重点）。"""
    near = difflib.get_close_matches(task_id, ids, n=3, cutoff=0.6)
    return f"任务库里没有 {task_id!r}" + (f"（名字最接近：{'、'.join(near)}）" if near else "")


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


def finalize(record: Path, rc: int) -> None:
    """子进程自己收尾：把退出码与**真实的**结束时间写回下发记录。

    此前只有下发器自己的进程收尸（``launches`` 里的 ``poll``）才记退出码；记录只要被别的读取先补了结束时间，
    退出码就一直没人写，结束时间也是「下一次有人读」的时刻而不是进程退出的时刻。
    盘上已经记了结束信息的也以这里为准——这是这个进程退出的第一手值，先到的只能是别的读取事后补的估计。
    读不出 / 记录已不在（数据根被清）就放弃——没有可写回的东西，也不该挡住子进程退出。
    """
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    try:
        rec = Launch(**{k: v for k, v in data.items() if k in Launch.__dataclass_fields__})
    except TypeError:
        return
    root = record.parents[2] if len(record.parents) > 2 else None      # <数据根>/var/task-runs/<token>.json
    if root is None or launch_dir(root) != record.parent:
        return
    rec.exit_code, rec.finished_at, rec.running = rc, time.strftime("%Y-%m-%dT%H:%M:%S%z"), False
    try:
        _record(rec, root, keep_settled=False)
    except OSError:
        pass


def run_wrapped(argv: list[str]) -> int:
    """``python -m quantman.launcher --record <下发记录.json> -- <命令…>``：下发子进程的收尾包装。

    命令原样跑（标准输入输出、进程组都沿用），退出后把退出码与真实结束时间写回记录再退——谁都不必来收尸。
    被信号终止（取消时整组 SIGTERM / SIGKILL）就原样转达：下发器那边看到的仍是「死于哪个信号」。
    """
    if len(argv) < 4 or argv[0] != "--record" or argv[2] != "--":
        print("用法：python -m quantman.launcher --record <下发记录.json> -- <命令…>", file=sys.stderr)
        return 2
    p = subprocess.Popen(argv[3:])
    rc = p.wait()
    finalize(Path(argv[1]), rc)
    if rc < 0:
        signal.signal(-rc, signal.SIG_DFL)
        os.kill(os.getpid(), -rc)
    return rc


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


if __name__ == "__main__":     # python -m quantman.launcher --record <记录> -- <命令…>（下发子进程的收尾包装）
    sys.exit(run_wrapped(sys.argv[1:]))
