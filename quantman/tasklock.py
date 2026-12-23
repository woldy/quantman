"""同一任务同时只许一份：按任务加一把运行期文件锁。

三条下发路——命令行 ``quantman task run``、网页、MCP——最后都经 ``quantman.cli`` 的 task run 起引擎，锁就加在那里；
下发器（:mod:`quantman.launcher`）起子进程之前先探一下这把锁，好当场说清「已有一份在跑」。
此前下发器只看得到自己起的记录（``var/launches``）：命令行在跑时，网页 / MCP 照样能再起一份
（2026-12-22 净室实测——同一任务两份并发写，白烧一份 token，自建 finhack 项目与工作区命名也经不起并发）。

锁是 ``flock``：进程退出（哪怕被杀）内核自动释放，不会留下「死了还占着」的锁；文件本身留在 ``var/task_locks/``
不要紧。文件内容写上持有者的 pid / 起始时间 / 来源，拒绝时好说清是谁在跑——来源是命令行、网页还是 MCP：
网页 / MCP 下发时子进程也是 ``quantman task run``，光看进程分不出来，所以由下发器经环境变量
``QUANTMAN_LAUNCH_SOURCE`` 告诉它（此前缺省一律写成命令行：网页下发的在跑，命令行这条的拒绝文案却说
「命令行下发的一份」，2026-12-22 文档验证 D10-09）。没有 ``fcntl`` 的平台（Windows）
退化为只做提示、不互斥——如实记在文件里，下发器按 pid 的那份检查照旧。
"""
from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl  # type: ignore[import-not-found]
except ImportError:                                   # Windows
    fcntl = None                                      # type: ignore[assignment]

_TASK_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
# 下发器（launcher.launch）经这个环境变量告诉子进程它是哪条路下发的；取值只在 SOURCES 里，别的（没设、写坏）都按命令行算
LAUNCH_SOURCE_ENV = "QUANTMAN_LAUNCH_SOURCE"
SOURCES = ("web", "mcp")
_SOURCE_LABELS = {"cli": "命令行", "web": "网页", "mcp": "MCP"}


class Busy(RuntimeError):
    """这个任务已有一份在跑。"""


def _path(root: Path, task_id: str) -> Path:
    if not _TASK_ID.fullmatch(task_id or ""):
        raise Busy(f"任务 id 只能是小写字母、数字与连字符：{task_id!r}")
    # 上面的白名单已经排除了路径分隔符与「..」；这里再只取基名——纵深防御，也让代码扫描看得见路径是干净的
    return Path(root).joinpath("var", "task_locks", os.path.basename(f"{task_id}.lock"))


def _try(fh) -> bool:
    if fcntl is None:
        return True
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _describe(path: Path) -> str:
    try:
        info = dict(ln.split("=", 1) for ln in path.read_text(encoding="utf-8").splitlines() if "=" in ln)
    except OSError:
        info = {}
    who = _SOURCE_LABELS.get(info.get("source", ""), info.get("source", "")) or "另一个进程"
    pid = info.get("pid", "?")
    started = info.get("started", "?")
    return f"{who}下发的一份，pid {pid}，{started} 起"


def source_from_env() -> str:
    """这份 task run 是哪条路下发的：下发器给的环境变量说了算（web / mcp），没给就是命令行。"""
    raw = (os.environ.get(LAUNCH_SOURCE_ENV) or "").strip()
    return raw if raw in SOURCES else "cli"


@contextmanager
def hold(root: Path, task_id: str, *, source: str | None = None) -> Iterator[None]:
    """持有这个任务的运行锁；拿不到就抛 :class:`Busy`（带着谁在跑）。

    ``source`` 不给时按 :func:`source_from_env` 标注——命令行入口不传，网页 / MCP 下发的子进程从环境里认。
    """
    source = source or source_from_env()
    path = _path(root, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+", encoding="utf-8")            # noqa: SIM115  要一直开到 with 结束
    try:
        if not _try(fh):
            raise Busy(f"任务 {task_id!r} 已有一份在跑（{_describe(path)}）")
        fh.seek(0)
        fh.truncate()
        fh.write(f"pid={os.getpid()}\nstarted={time.strftime('%Y-%m-%d %H:%M:%S')}\nsource={source}\n")
        fh.flush()
        yield
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def holder(root: Path, task_id: str) -> str | None:
    """有没有人在跑这个任务：有就回「谁、pid、何时起」，没有回 None。只探不占（探到空锁立刻放手）。"""
    path = _path(root, task_id)
    if not path.exists() and fcntl is not None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+", encoding="utf-8")            # noqa: SIM115
    try:
        if _try(fh):
            return None
        return _describe(path)
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()
