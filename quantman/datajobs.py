"""数据下载任务：把「下什么、从哪下、下到哪、多久下一次」存成数据根里的任务文件，能改、能手动跑、能定时跑、能看每次的结果。

为什么要它：此前下载只有按次敲参数的命令（`quantman data fetch-open` / `fetch-options`），每次重敲一遍市场、代码、起止日期，
也没有记录——数据是哪天拉的、拉到哪一天、哪个代码失败了，过后没人说得清。

- 任务文件：`<数据根>/data/jobs/<id>.yaml`。字段白名单；**令牌不进任务文件**（tushare 的令牌只从 config.yaml 或环境变量现取），
  所以任务文件可以给人看、可以备份、可以贴进议题。
- 运行记录：`<数据根>/data/jobs/<id>.runs.jsonl`，一行一次：开始 / 结束 / 结论（ok / partial / failed / lost）/ 行数
  （`rows` 是落盘按 (time, code) 去重后库里**真实多出来**的行数，`fetched` 是这次拉到的行数；`--full` / 补历史这类整段重拉
  另标 `refetch`）/ 写了哪些文件 / 逐代码的结果（补历史的标 `backfill`）/ 替换了示例行情（`replaced_synthetic`）/
  逐代码的错误 / 触发方式（manual 手动、schedule 到期、cli）。
- 执行：经数值解释器（`quantman.lab.runtime`），与 `quantman data fetch-open` 是同一条路；开源日线按代码只拉库里没有的日子
  （`incremental`），已有的日子不重拉。开源日线要 akshare：QuantMan 自己的环境没装、而配置的 finhack 环境里装了，
  就直接借用 finhack 的解释器（配置项穿透，同一份配方代码）——运行记录里 `interpreter: finhack` 如实写着。
- 到期：`cadence` 是 `manual`（只在手动时跑）/ `daily`（每天 `at` 点之后）/ `weekly`（每周一 `at` 点之后）。
  「最近一个应跑时刻 ≤ 现在、不早于任务的创建时间，且那之后没跑过」才算到期——失败的那一次也算跑过，不会每分钟重试
  把上游打爆；新建的定时任务到它的第一个应跑时刻才跑（创建之前的那个应跑时刻不算它欠的）。
  `quantman serve` 运行时每分钟查一次到期任务（子进程里跑）；`quantman data job run --due` 给外部调度器用。
- 不并发：同一个任务同时只跑一个（锁文件里记进程号；进程不在了就当作上一次没留下结果，记一条 lost 再跑）。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .paths import data_root

JOB_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
CODE = re.compile(r"^[A-Za-z0-9._-]{1,24}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
SECRETISH = re.compile(r"token|secret|passw|api[_-]?key|credential", re.I)
SOURCES = ("open", "options")
MARKETS = ("cn_stock", "cn_index", "cn_fund", "cn_future", "hk_stock", "us_stock")
ADJUSTS = ("qfq", "hfq", "none")
EXCHANGES = ("SSE", "SZSE", "CFFEX", "SHFE", "DCE", "CZCE", "INE", "GFEX")
CADENCES = ("manual", "daily", "weekly")
STATUSES = ("ok", "partial", "failed", "lost")
FIELDS = ("id", "title", "source", "market", "codes", "exchanges", "start", "end", "adjust",
          "cadence", "at", "enabled", "created", "notes")
EDITABLE = ("title", "source", "market", "codes", "exchanges", "start", "end", "adjust", "cadence", "at", "enabled", "notes")
DEFAULT_TIMEOUT_S = 6 * 3600.0
KEPT_ERRORS = 5
KEPT_CODES = 60
KEPT_PER = ("code", "rows", "new_rows", "from", "range", "up_to_date", "backfill", "backfill_note")   # 逐代码的结果留哪些字段
TICK_SECONDS = 60.0
# 本进程里正在跑的任务（接口线程与调度线程可能同时触发同一个任务）；跨进程靠锁文件里的进程号
_HELD: set[str] = set()
_HELD_GUARD = threading.Lock()
_sleep = time.sleep          # 调度循环用的等待（用例里换成会停下来的东西）


class JobError(ValueError):
    """任务定义或状态有问题：说清原因，不动文件。"""


# ───────── 路径与文件 ─────────
def jobs_dir(home: Path | str | None = None) -> Path:
    return Path(home or data_root()).expanduser() / "data" / "jobs"


def _job_path(home: Path | str | None, job_id: str) -> Path:
    return jobs_dir(home) / f"{job_id}.yaml"


def _runs_path(home: Path | str | None, job_id: str) -> Path:
    return jobs_dir(home) / f"{job_id}.runs.jsonl"


def _lock_path(home: Path | str | None, job_id: str) -> Path:
    return jobs_dir(home) / f"{job_id}.lock"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _local(stamp: str | None) -> datetime | None:
    """记录里的时间（带时区的 ISO）→ datetime；没有时区的按本地时区算。"""
    if not stamp:
        return None
    try:
        dt = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.astimezone()


def _read_json(p: Path) -> dict[str, Any]:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _write_atomic(p: Path, text: str) -> None:
    """原子写；临时文件名带上进程号与线程号——两处同时改任务文件时不会写进同一个临时文件里把内容交织。"""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident():x}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


# ───────── 任务定义 ─────────
def _text(spec: dict[str, Any], key: str, limit: int) -> str | None:
    value = spec.get(key)
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise JobError(f"{key} 要是一段文字")
    value = value.strip()
    if len(value) > limit:
        raise JobError(f"{key} 太长了（最多 {limit} 字）")
    return value or None


def _codes(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.replace("，", ",").split(",")
    if not isinstance(value, (list, tuple)) or not value:
        raise JobError("codes 要是非空的代码列表（如 000300.SH、510300.SH、RB.SHF）")
    out: list[str] = []
    for c in value:
        if not isinstance(c, str) or not CODE.fullmatch(c.strip()):
            raise JobError(f"代码里有意外的字符或不是文字：{c!r}")
        if c.strip() not in out:
            out.append(c.strip())
    return out


def _exchanges(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.replace("，", ",").split(",")
    if not isinstance(value, (list, tuple)) or not value:
        raise JobError(f"exchanges 要是非空的交易所列表：{'、'.join(EXCHANGES)}")
    out: list[str] = []
    for x in value:
        name = str(x).strip().upper()
        if name not in EXCHANGES:
            raise JobError(f"交易所 {x!r} 不认识：{'、'.join(EXCHANGES)}")
        if name not in out:
            out.append(name)
    return out


def _date(value: Any, key: str, *, today: bool = False) -> str:
    """起止日期：YYYY-MM-DD 且是真实存在的日期。`2024-13-40`、`2024-02-30` 这类写法此前能「已建任务」，到运行时才在
    数值栈里炸（month must be in 1..12）——现在建 / 改任务时就拦住，说清是哪个参数、错在哪。`today` 只对 end 有意义。"""
    if today and value == "today":
        return "today"
    if not isinstance(value, str) or not DATE.fullmatch(value):
        raise JobError(f"{key} 要写成 YYYY-MM-DD{' 或 today（每次跑到当天）' if today else ''}")
    year, month, day = (int(x) for x in value.split("-"))
    if not 1 <= month <= 12:
        raise JobError(f"{key} 要写成 YYYY-MM-DD 的真实日期：{value} 的月份不在 1..12")
    try:
        datetime(year, month, day)
    except ValueError:
        why = "这个月没有这一天" if 1 <= year <= 9999 else "年份不在 1..9999"
        raise JobError(f"{key} 要写成 YYYY-MM-DD 的真实日期：{value} {why}") from None
    return value


def validate(spec: dict[str, Any]) -> dict[str, Any]:
    """把一份任务定义校验成规范形：字段白名单、取值范围、按数据源的必填项。任何一处不对就报错，不落盘。"""
    if not isinstance(spec, dict):
        raise JobError("任务定义要是一个映射")
    unknown = sorted(set(spec) - set(FIELDS))
    if unknown:
        secret = [k for k in unknown if SECRETISH.search(k)]
        if secret:
            raise JobError(f"令牌不进任务文件（{secret}）：tushare 的令牌放数据根 config.yaml 的 tushare_conf，"
                           "或环境变量 TUSHARE_TOKEN")
        raise JobError(f"任务定义里有不认识的字段：{unknown}（可用：{'、'.join(FIELDS)}）")
    out: dict[str, Any] = {}
    job_id = spec.get("id")
    if not isinstance(job_id, str) or not JOB_ID.match(job_id):
        raise JobError("id 要是小写字母、数字、连字符（字母或数字开头，最长 48 位），如 cn-index-daily")
    out["id"] = job_id
    source = spec.get("source")
    if source not in SOURCES:
        raise JobError(f"source 须是 {' / '.join(SOURCES)}（开源日线 / tushare 期权）")
    out["source"] = source
    title = _text(spec, "title", 80)
    if title:
        out["title"] = title
    start = spec.get("start")
    if not isinstance(start, str) or not DATE.match(start):
        raise JobError("start 要写成 YYYY-MM-DD")
    out["start"] = _date(start, "start")
    end = spec.get("end") or "today"
    if end != "today" and not (isinstance(end, str) and DATE.match(end)):
        raise JobError("end 要写成 YYYY-MM-DD 或 today（每次跑到当天）")
    if end != "today":
        end = _date(end, "end", today=True)
        if end < start:
            raise JobError("end 早于 start")
        out["end"] = end
    if source == "open":
        market = spec.get("market")
        if market not in MARKETS:
            raise JobError(f"开源日线要给 market：{'、'.join(MARKETS)}")
        out["market"] = market
        out["codes"] = _codes(spec.get("codes"))
        adjust = spec.get("adjust") or None
        if adjust is not None and adjust not in ADJUSTS:
            raise JobError(f"adjust 须是 {' / '.join(ADJUSTS)}（不给就按市场的缺省）")
        if adjust is not None:
            out["adjust"] = adjust
    else:
        out["exchanges"] = _exchanges(spec.get("exchanges"))
    cadence = spec.get("cadence") or "manual"
    if cadence not in CADENCES:
        raise JobError(f"cadence 须是 {' / '.join(CADENCES)}")
    out["cadence"] = cadence
    at = spec.get("at")
    if cadence == "manual":
        if at not in (None, ""):
            raise JobError("cadence 是 manual 时不用给 at（只在手动时跑）")
    else:
        if not isinstance(at, str) or not CLOCK.match(at):
            raise JobError(f"cadence 是 {cadence} 时要给 at（HH:MM，本地时区）")
        out["at"] = at
    enabled = spec.get("enabled", True)
    if not isinstance(enabled, bool):
        raise JobError("enabled 要是 true / false")
    out["enabled"] = enabled
    notes = _text(spec, "notes", 500)
    if notes:
        out["notes"] = notes
    created = spec.get("created")
    if created is not None and isinstance(created, str):
        out["created"] = created
    return {k: out[k] for k in FIELDS if k in out}


def _dump(spec: dict[str, Any]) -> str:
    import yaml

    return yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, default_flow_style=False)


def save(home: Path | str | None, spec: dict[str, Any]) -> dict[str, Any]:
    clean = validate(spec)
    _write_atomic(_job_path(home, clean["id"]), _dump(clean))
    return clean


def load(home: Path | str | None, job_id: str) -> dict[str, Any]:
    p = _job_path(home, job_id)
    if not p.is_file():
        raise JobError(f"没有任务 {job_id}（已有：{'、'.join(j['id'] for j in list_jobs(home)) or '无'}）")
    import yaml

    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise JobError(f"任务文件坏了（{p.name}）：{str(e)[:160]}") from e
    except ValueError as e:      # 不加引号的 2024-13-40 被 YAML 当时刻去解析，在它自己那一层就抛：点名，不甩一段回溯
        raise JobError(f"任务文件坏了（{p.name}）：{str(e)[:160]}——起止日期要是真实存在的日期（YYYY-MM-DD）") from e
    if isinstance(raw, dict) and "id" not in raw:
        raw = {**raw, "id": job_id}
    try:
        return validate(raw)
    except JobError as e:
        raise JobError(f"任务文件 {p.name} 不合规：{e}") from e


def add(home: Path | str | None, spec: dict[str, Any]) -> dict[str, Any]:
    clean = validate(spec)
    if _job_path(home, clean["id"]).exists():
        raise JobError(f"已经有同名任务 {clean['id']}：要改用它就 quantman data job edit")
    clean = validate({**clean, "created": _now()})
    return save(home, clean)


def edit(home: Path | str | None, job_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    bad = sorted(set(changes) - set(EDITABLE))
    if bad:
        raise JobError(f"这些不能改：{bad}（id 与创建时间不动；其余可改：{'、'.join(EDITABLE)}）")
    current = load(home, job_id)
    merged = {**current, **{k: v for k, v in changes.items() if v is not None}}
    for k, v in changes.items():
        if v is None and k in ("title", "notes", "adjust", "end"):
            merged.pop(k, None)          # 显式清空这几个可选项
    return save(home, validate(merged))


def list_jobs(home: Path | str | None = None, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """全部任务，各带最近一次运行、是否在跑、下次到期的时刻。"""
    now = now or datetime.now().astimezone()
    out: list[dict[str, Any]] = []
    root = jobs_dir(home)
    for p in sorted(root.glob("*.yaml")) if root.is_dir() else []:
        try:
            spec = load(home, p.stem)
        except JobError as e:
            out.append({"id": p.stem, "broken": str(e)})
            continue
        last = last_record(home, spec["id"])
        out.append({**spec, "last": last, "running": is_running(home, spec["id"]),
                    "due": is_due(spec, last_attempt(home, spec["id"]), now),
                    "next_due": next_scheduled(spec, now)})
    return out


def remove(home: Path | str | None, job_id: str) -> None:
    if job_id in _HELD or lock_holder(home, job_id) is not None:
        raise JobError(f"任务 {job_id} 正在跑：等它跑完再删")
    p = _job_path(home, job_id)
    if not p.is_file():
        raise JobError(f"没有任务 {job_id}")
    p.unlink()
    _runs_path(home, job_id).unlink(missing_ok=True)


# ───────── 运行记录与锁 ─────────
def history(home: Path | str | None, job_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """最近 limit 次运行，新的在前。最后一行写坏了（进程正写到一半）就跳过它。"""
    p = _runs_path(home, job_id)
    if not p.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in reversed(p.read_text(encoding="utf-8", errors="replace").splitlines()[-(limit + 1):]):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            rows.append(rec)
        if len(rows) >= limit:
            break
    return rows


def _append(home: Path | str | None, job_id: str, rec: dict[str, Any]) -> None:
    p = _runs_path(home, job_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def last_record(home: Path | str | None, job_id: str) -> dict[str, Any] | None:
    rows = history(home, job_id, limit=1)
    return rows[0] if rows else None


def last_attempt(home: Path | str | None, job_id: str) -> datetime | None:
    """最近一次真的跑过（任何结论）的时刻；lost 不算——上一次进程没了，这一轮可以再跑。"""
    for rec in history(home, job_id, limit=20):
        if rec.get("status") != "lost":
            return _local(rec.get("finished") or rec.get("started"))
    return None


def is_running(home: Path | str | None, job_id: str) -> bool:
    """这个任务此刻是否在跑：本进程里（_HELD）或别的进程里（锁文件里的进程号还活着）。"""
    return job_id in _HELD or lock_holder(home, job_id) is not None


def lock_holder(home: Path | str | None, job_id: str) -> dict[str, Any] | None:
    """任务是不是正在跑：锁文件在、里面的进程还活着才算。"""
    p = _lock_path(home, job_id)
    if not p.is_file():
        return None
    holder = _read_json(p)
    # 本进程自己的进程号不算数：本进程里在不在跑由 _HELD 说话，同号的锁是早先没来得及清的
    return holder if _alive(int(holder.get("pid") or 0)) and int(holder.get("pid") or 0) != os.getpid() else None


@contextmanager
def _locked(home: Path | str | None, job_id: str) -> Iterator[None]:
    """同一任务同时只跑一个。本进程里靠 _HELD；跨进程靠锁文件里的进程号——进程不在了就当上一次没留下结果
    （先记一条 lost），再跑。"""
    with _HELD_GUARD:
        if job_id in _HELD:
            raise JobError(f"任务 {job_id} 正在本进程里跑：同一个任务不并发")
        _HELD.add(job_id)
    p = _lock_path(home, job_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    held = False
    try:
        stale: dict[str, Any] | None = None
        for _attempt in range(2):
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                holder = _read_json(p)
                if lock_holder(home, job_id) is not None and int(holder.get("pid") or 0) != os.getpid():
                    raise JobError(f"任务 {job_id} 上一次（{holder.get('started', '未知时间')}，进程 {holder.get('pid')}）"
                                   "还没跑完：同一个任务不并发") from None
                stale = holder or {}          # 进程不在了，或是本进程早先没来得及清的锁
                p.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"pid": os.getpid(), "started": _now()}))
            held = True
            break
        else:  # pragma: no cover — 两次都撞上别的进程刚建的锁
            raise JobError(f"任务 {job_id} 拿不到锁")
        if stale:
            _append(home, job_id, {"id": job_id, "trigger": "stale-lock", "started": stale.get("started"), "finished": _now(),
                                   "status": "lost", "rows": 0, "seconds": 0,
                                   "error": "上一次运行的进程不在了，没有留下结果（被杀、超时被终止或机器重启）"})
        yield
    finally:
        if held:
            p.unlink(missing_ok=True)
        with _HELD_GUARD:
            _HELD.discard(job_id)


# ───────── 到期判定 ─────────
def _clock(at: str) -> tuple[int, int]:
    hour, minute = at.split(":")
    return int(hour), int(minute)


def last_scheduled(cadence: str, at: str, now: datetime) -> datetime:
    """最近一个应跑时刻（≤ now）。"""
    hour, minute = _clock(at)
    cand = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cadence == "weekly":
        cand -= timedelta(days=cand.weekday())          # 回到本周一
    while cand > now:
        cand -= timedelta(days=7 if cadence == "weekly" else 1)
    return cand


def next_scheduled(spec: dict[str, Any], now: datetime) -> str | None:
    if not spec.get("enabled", True) or spec.get("cadence", "manual") == "manual" or not spec.get("at"):
        return None
    return (last_scheduled(spec["cadence"], spec["at"], now) + timedelta(days=7 if spec["cadence"] == "weekly" else 1)).isoformat()


def is_due(spec: dict[str, Any], last: datetime | None, now: datetime) -> bool:
    """该不该自动跑：开着、不是手动任务，且「最近一个应跑时刻」不早于任务的创建时间、在那次运行之后（或从没跑过）。

    创建时间这一条是给新建的定时任务的：周二凌晨建的 daily 23:59，「最近一个应跑时刻」是昨晚 23:59——任务还不存在，不算它欠的
    一次，要到今晚 23:59 才第一次跑。此前只看「从没跑过」：`job show` 写着下次到期在今晚，`run --due` 与 serve 的调度当场就跑了。"""
    if not isinstance(spec, dict) or not spec.get("enabled", True) or spec.get("cadence", "manual") == "manual":
        return False
    if not spec.get("at"):
        return False
    sched = last_scheduled(spec["cadence"], spec["at"], now)
    born = _local(spec.get("created"))
    if born is not None and born >= (sched.astimezone() if sched.tzinfo is None else sched):
        return False                 # 那个应跑时刻在任务创建之前（或恰好同一秒）：不算它欠的
    return last is None or last < sched


# ───────── 执行 ─────────
def options_env(home: Path | str | None) -> dict[str, str]:
    """tushare 期权采集要的配置：令牌不进任务文件——这里从环境变量或数据根 config.yaml 现取，只交给子进程的环境。"""
    if os.environ.get("TUSHARE_TOKEN") or os.environ.get("QUANTMAN_TUSHARE_CONF"):
        return {}
    from .bootstrap import read_config

    whole = read_config(Path(home or data_root()), whole=True)
    conf = str(read_config(Path(home or data_root())).get("tushare_conf")
               or (whole.get("tushare_conf") if isinstance(whole, dict) else "") or "").strip()
    return {"QUANTMAN_TUSHARE_CONF": conf} if conf else {}


def end_of(spec: dict[str, Any]) -> str:
    return time.strftime("%Y-%m-%d") if spec.get("end", "today") == "today" else str(spec["end"])


def lab_params(spec: dict[str, Any], *, full: bool = False) -> tuple[str, dict[str, Any]]:
    """任务 → 数值解释器的配方与参数（与 quantman data fetch-open / fetch-options 同一条路）。"""
    if spec["source"] == "open":
        params: dict[str, Any] = {"action": "fetch", "market": spec["market"], "codes": list(spec["codes"]),
                                  "start": spec["start"], "end": end_of(spec), "incremental": not full}
        if spec.get("adjust"):
            params["adjust"] = spec["adjust"]
        return "open-data", params
    params = {"action": "fetch", "exchanges": list(spec["exchanges"]), "start": spec["start"]}
    if spec.get("end", "today") != "today":
        params["end"] = spec["end"]
    return "options", params


def lab_needs(spec: dict[str, Any]) -> tuple[str, ...]:
    """这个任务的数据源要的库（数值栈之外）：开源日线走 akshare；期权是裸 HTTP，不依赖 tushare 包。"""
    return ("akshare",) if spec["source"] == "open" else ()


def _lab_run(home: Path | str | None, spec: dict[str, Any], *, full: bool, timeout: float) -> Any:
    from .lab import runtime

    cwd = Path(home or data_root()).expanduser() / "var" / "data-jobs"     # 数值栈要在可写目录里落临时文件
    cwd.mkdir(parents=True, exist_ok=True)
    recipe, params = lab_params(spec, full=full)
    return runtime.run(recipe, params, cwd=cwd, home=home, timeout=timeout, env_extra=options_env(home),
                       needs=lab_needs(spec))


Runner = Callable[..., Any]


def run(home: Path | str | None, job_id: str, *, trigger: str = "manual", full: bool = False,
        timeout: float = DEFAULT_TIMEOUT_S, runner: Runner | None = None) -> dict[str, Any]:
    """跑一个任务并记一条运行记录。返回那条记录（status 是 ok / partial / failed）。"""
    spec = load(home, job_id)
    with _locked(home, job_id):
        started, t0 = _now(), time.monotonic()
        rec: dict[str, Any] = {"id": job_id, "trigger": trigger, "started": started, "source": spec["source"]}
        try:
            res = (runner or _lab_run)(home, spec, full=full, timeout=timeout)
            data = getattr(res, "data", None) or {}
            per = [p for p in (data.get("per_code") or []) if isinstance(p, dict)]
            errors = [e for e in (data.get("errors") or []) if isinstance(e, dict)]
            fetched = int(data.get("rows") or 0)             # 这次拉到的行数
            try:
                rows = int(data["new_rows"])                 # 落盘按 (time, code) 去重后库里真实多出来的行数
            except (KeyError, TypeError, ValueError):        # 数值栈没给（比如期权任务）：沿用原口径，拿拉到的行数当新增
                rows = fetched
            rec.update(rows=rows, fetched=fetched, up_to_date=int(data.get("up_to_date") or 0),
                       written=list(data.get("written") or [])[:20],
                       per_code=[{k: p.get(k) for k in KEPT_PER if p.get(k) is not None} for p in per][:KEPT_CODES],
                       errors=errors[:KEPT_ERRORS])
            if full or data.get("refetch") or fetched > rows:
                rec["refetch"] = True                        # 整段重拉（--full / 补历史 / 拉回来的有库里已有的日子）：新增 ≠ 拉到
            if isinstance(data.get("replaced_synthetic"), dict):
                rec["replaced_synthetic"] = data["replaced_synthetic"]     # 几个分片、一句说明
            if not getattr(res, "ok", True):
                rec["status"] = "failed"
                rec["error"] = str(data.get("error") or (getattr(res, "output_tail", "") or "")[-300:] or "数值栈返回了非零")
            elif errors:
                rec["status"] = "partial" if (fetched or rec["up_to_date"]) else "failed"
                if rec["status"] == "failed":
                    rec["error"] = f"全部失败：{errors[0].get('error', '')}"[:400]
            else:
                rec["status"] = "ok"
            if getattr(res, "borrowed", False):
                rec["interpreter"] = "finhack"          # 借的是 finhack 的解释器（数据源库随 finhack 的环境装）
        except Exception as e:  # noqa: BLE001 — 任何没预料到的错（含数值栈不可用）都如实记成失败，不编结果
            rec["status"] = "failed"
            rec["error"] = f"{type(e).__name__}: {e}"[:400]
        rec["finished"] = _now()
        rec["seconds"] = round(time.monotonic() - t0, 1)
        _append(home, job_id, rec)
        return rec


def run_due(home: Path | str | None = None, *, now: datetime | None = None, trigger: str = "schedule",
            timeout: float = DEFAULT_TIMEOUT_S, runner: Runner | None = None) -> list[dict[str, Any]]:
    """把到期的任务挨个跑一遍；返回这次跑了的任务记录（没到期的、手动的、停用的都不跑）。"""
    now = now or datetime.now().astimezone()
    done: list[dict[str, Any]] = []
    for job in list_jobs(home, now=now):
        if job.get("broken") or job.get("running") or not job.get("due"):
            continue
        done.append(run(home, job["id"], trigger=trigger, timeout=timeout, runner=runner))
    return done


def tick_once(home: Path | str | None = None, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """调度的一拍：数据根里有任务目录才去看有没有到期的（全新安装没有这个目录，什么都不做）。"""
    if not jobs_dir(home).is_dir():
        return []
    return run_due(home, now=now, trigger="schedule")


def start_scheduler(home: Path | str | None = None, *, tick: float = TICK_SECONDS) -> Any:
    """给常驻进程（quantman serve）挂一个到期检查：每 tick 秒一拍。下载本身在数值解释器的子进程里跑，
    这个线程只负责等和记账。线程是守护线程：进程退出它就没了；一拍里出任何异常都不让线程死掉
    （失败的原因在各任务的运行记录里）。"""
    def loop() -> None:
        while True:
            _sleep(tick)
            try:
                tick_once(home)
            except Exception:  # noqa: BLE001
                pass

    thread = threading.Thread(target=loop, name="quantman-data-jobs", daemon=True)
    thread.start()
    return thread
