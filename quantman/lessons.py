"""跨任务的「教训库」：把已结题研究里踩过的坑存成一文件一条的 Markdown，只有被人采纳的才进后续任务书。

为什么是「影子模式」：教训是从某一次研究的产物里提炼出来的，提炼者（agent 或人）当时觉得对不代表真的对——
直接把刚提出的教训注入任务书，等于让一次未经复核的经验悄悄污染之后所有研究。所以：

- ``add_lesson`` 落盘的教训缺省是 ``proposed``，只在清单里展示；
- ``set_status`` 是唯一改状态的入口，必须由人触发——模块里没有任何自动采纳路径；
- ``brief_block`` / ``render_for_brief`` 只认 ``adopted``，其余状态即使被传进来也直接跳过。

存储：``<数据根>/lessons/<id>.md``，front-matter（id / domain / status / created / updated / source_run /
trigger / lesson / evidence）+ 自由正文。``id`` = 教训内容的 slug（中文保留）+ 6 位内容哈希：同内容同 id，
二次添加报错不覆盖——教训库是追加式的账本，静默改写一条旧教训比重复一条危险得多。

校验一律 fail-closed（``LessonError``）：读文件时 front-matter 不合法就指明文件抛出，不让一条坏记录
静默消失、更不能带病进任务书。``evidence`` 是来源工作区内的相对路径，``resolve`` 之后必须仍落在
``<数据根>/research/<source_run>/`` 之内（``../``、绝对路径、符号链接指向别处都算越出）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .paths import data_root

LESSONS_DIR = "lessons"
RESEARCH_DIR = "research"        # 研究工作区的落点：<数据根>/research/<slug>/（与 quantman.runs 同一约定）
STATUSES = ("proposed", "adopted", "rejected")
MAX_LESSON_CHARS = 2000
MAX_TRIGGER_CHARS = 500
SLUG_CHARS = 40
HASH_CHARS = 6
BRIEF_TITLE = "以往研究的教训（已采纳）"
BRIEF_TAIL = "以上来自已结题并被采纳的教训；与本任务无关的忽略。"

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)
_UNSAFE_NAME = ("/", "\\", "\x00")
_SCALARS = ("id", "domain", "status", "created", "updated", "source_run", "trigger", "lesson")


class LessonError(ValueError):
    """教训库或教训文件有问题（校验 fail-closed）。"""


@dataclass
class Lesson:
    id: str
    domain: str
    status: str
    created: str
    updated: str
    source_run: str          # 来源研究工作区的目录名；手工添加时为空
    trigger: str             # 什么情况下这条教训适用
    lesson: str              # 教训本身（一句话，进任务书的就是它）
    evidence: list[str]      # 来源工作区内的相对路径
    body: str                # 为什么、怎么发现的、复核命令（自由文本，可空）
    path: str                # 落盘位置


def lessons_dir(root: Path | None = None) -> Path:
    """教训库目录 ``<数据根>/lessons/``；``root`` 供测试注入（缺省按 quantman.paths 解析数据根）。"""
    base = Path(root) if root is not None else data_root()
    return base / LESSONS_DIR


def list_lessons(root: Path | None = None, *, status: str | None = None,
                 domain: str | None = None) -> list[Lesson]:
    """全部教训（按 created 降序）。目录不存在 = 空库；任何一个文件坏了都指名抛出，不静默跳过。"""
    if status is not None and status not in STATUSES:
        raise LessonError(f"status 须是 {' / '.join(STATUSES)}（现为 {status!r}）")
    d = lessons_dir(root)
    if not d.is_dir():
        return []
    research = (Path(root) if root is not None else data_root()) / RESEARCH_DIR
    out: list[Lesson] = []
    for f in sorted(d.glob("*.md")):
        if not f.is_file() or f.name.startswith("."):
            continue
        item = _parse(_read(f), f, research)
        if status is not None and item.status != status:
            continue
        if domain is not None and item.domain != domain:
            continue
        out.append(item)
    out.sort(key=lambda x: (_moment(x.created), x.id), reverse=True)
    return out


def get_lesson(lesson_id: str, root: Path | None = None) -> Lesson:
    """按 id 读一条教训；没有或文件坏了都抛 LessonError。"""
    path = _file_for(lesson_id, root)
    if not path.is_file():
        raise LessonError(f"没有这条教训：{lesson_id}")
    research = (Path(root) if root is not None else data_root()) / RESEARCH_DIR
    return _parse(_read(path), path, research)


def add_lesson(root: Path | None, *, lesson: str, domain: str, trigger: str = "",
               evidence: list[str] | None = None, source_run: str = "", body: str = "",
               status: str = "proposed") -> Lesson:
    """新增一条教训（缺省 proposed）。同 id 已存在——不论内容是否相同——一律报错不覆盖。"""
    research = (Path(root) if root is not None else data_root()) / RESEARCH_DIR
    lesson, domain, trigger = _text(lesson), _text(domain), _text(trigger)
    source_run, body, status = _text(source_run), _text(body), _text(status)
    evidence = _check(research, lesson=lesson, domain=domain, status=status, trigger=trigger,
                      evidence=evidence, source_run=source_run, source="教训", must_exist=True)
    now = _now()
    item = Lesson(id=_lesson_id(lesson=lesson, domain=domain, source_run=source_run, trigger=trigger,
                                evidence=evidence, body=body),
                  domain=domain, status=status, created=now, updated=now, source_run=source_run,
                  trigger=trigger, lesson=lesson, evidence=evidence, body=body, path="")
    path = lessons_dir(root) / f"{item.id}.md"
    if path.exists():
        raise LessonError(f"教训 {item.id} 已存在（{path.name}）；不覆盖——内容不同就是另一条教训，"
                          "只改状态请用 set_status")
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, _render(item))
    item.path = str(path)
    return item


def set_status(lesson_id: str, status: str, root: Path | None = None) -> Lesson:
    """采纳 / 驳回 / 退回 proposed：唯一的状态变更入口，由人触发；``updated`` 随之刷新。"""
    if status not in STATUSES:
        raise LessonError(f"status 须是 {' / '.join(STATUSES)}（现为 {status!r}）")
    item = get_lesson(lesson_id, root)
    item.status = status
    item.updated = _now()
    _write(Path(item.path), _render(item))
    return item


def render_for_brief(items: list[Lesson]) -> str:
    """附在任务书末尾的一段 Markdown。只接受 adopted：proposed / rejected 即使被传进来也跳过——
    这是影子模式的最后一道闸，不能指望调用方先过滤。没有可注入的条目返回空串。"""
    lines = []
    for it in items:
        if it.status != "adopted":
            continue
        line = f"- [{it.domain}｜来源：{it.source_run or '手工'}] {_one_line(it.lesson)}"
        if it.trigger:
            line += f"（触发：{_one_line(it.trigger)}）"
        lines.append(line)
    if not lines:
        return ""
    return "\n".join([f"## {BRIEF_TITLE}", "", *lines, "", BRIEF_TAIL, ""])


def brief_block(root: Path | None, domain: str | None) -> str:
    """adopted 且领域匹配的教训 → 任务书片段；domain 为空取全部 adopted；没有则空串。"""
    return render_for_brief(list_lessons(root, status="adopted", domain=domain or None))


# ------------------------------------------------------------------ 内部：解析与校验
def _now() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def _moment(text: str) -> datetime:
    """created / updated 文本 → 可比较时刻。坏字段按最早处理：手写文件的时间写得怪不该让整张列表读不出来。"""
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return dt if dt.tzinfo is not None else dt.astimezone()


def _text(value: object) -> str:
    """front-matter 标量 → 文本。YAML 会把 ``2026-12-14T10:00:00+08:00`` 认成 datetime，这里还原成字符串。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value).strip()


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _slug(text: str) -> str:
    """中文保留、转小写、其余一律折成 ``-``；全是符号的教训退回 ``lesson``，id 不能是空串。"""
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", text.lower()).strip("-")
    return s[:SLUG_CHARS].strip("-") or "lesson"


def _lesson_id(*, lesson: str, domain: str, source_run: str, trigger: str, evidence: list[str],
               body: str) -> str:
    """id = 教训内容 slug + 6 位内容哈希。

    哈希只盖「这条教训说了什么、从哪来」，不含 status 与时间：采纳不该让它换 id；而同一条教训
    换个状态再添加会撞到同一个 id → 报错不覆盖，正好把「同 id 内容不同」拦在门口。
    """
    canon = json.dumps({"lesson": lesson, "domain": domain, "source_run": source_run, "trigger": trigger,
                        "evidence": evidence, "body": body}, ensure_ascii=False, sort_keys=True)
    return f"{_slug(lesson)}-{hashlib.sha256(canon.encode('utf-8')).hexdigest()[:HASH_CHARS]}"


def _file_for(lesson_id: str, root: Path | None) -> Path:
    """id → 文件路径。id 会拼进路径，先当文件名守一道（接线到 HTTP 面时 ``../`` 不能变成读别处）。"""
    if not lesson_id or lesson_id in (".", "..") or any(c in lesson_id for c in _UNSAFE_NAME):
        raise LessonError(f"教训 id 不合法：{lesson_id!r}")
    # 文件名有上限（ext4 255 字节）：超长 id 拼成路径后 is_file()/open() 抛 OSError，HTTP 面 500、命令行 Traceback
    if len(lesson_id.encode("utf-8")) > 200:
        raise LessonError(f"教训 id 不合法（过长）：{lesson_id[:40]!r}…")
    # 解析后再核前缀：``..``、绝对路径、符号链接都现形；文件必须就在教训目录这一层
    base = os.path.realpath(lessons_dir(root))
    path = os.path.realpath(os.path.join(base, f"{lesson_id}.md"))
    if not path.startswith(_under(base)) or os.path.dirname(path) != base:
        raise LessonError(f"教训 id 不合法：{lesson_id!r}")
    return Path(path)


def _under(root: str) -> str:
    """``root`` 之下的路径共有的前缀：根目录本身加路径分隔符（根目录自己不算在其内）。"""
    return root if root.endswith(os.sep) else root + os.sep


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise LessonError(f"{path}：读不到（{e}）") from e


def _yaml():
    try:
        import yaml
    except ImportError:  # pragma: no cover — helmopc[webui] 依赖 pyyaml，正常不会缺
        raise LessonError("教训库需要 pyyaml") from None
    return yaml


def _check(research: Path, *, lesson: str, domain: str, status: str, trigger: str, evidence: object,
           source_run: str, source: str, must_exist: bool = False) -> list[str]:
    """一条教训的合法性（新增与读文件共用）。返回 evidence 列表；有问题抛 LessonError 并指明原因。

    ``must_exist``：新增时证据文件必须真的在来源工作区里（证据不在的教训不算有据）；读文件时不再要求——
    来源工作区之后可能被归档或删掉，那时整座教训库不该因此读不出来。
    """
    problems: list[str] = []
    ev: list[str] = []
    if not lesson:
        problems.append("lesson 不能为空")
    elif len(lesson) > MAX_LESSON_CHARS:
        problems.append(f"lesson 超长：{len(lesson)} > {MAX_LESSON_CHARS} 字")
    if not domain:
        problems.append("domain 不能为空")
    if status not in STATUSES:
        problems.append(f"status 须是 {' / '.join(STATUSES)}（现为 {status!r}）")
    if len(trigger) > MAX_TRIGGER_CHARS:
        problems.append(f"trigger 超长：{len(trigger)} > {MAX_TRIGGER_CHARS} 字")
    if evidence is None:
        pass
    elif isinstance(evidence, list) and all(isinstance(x, str) for x in evidence):
        ev = [x.strip() for x in evidence if x.strip()]
    else:
        problems.append("evidence 须是字符串列表（来源工作区内的相对路径）")
    if source_run and (source_run in (".", "..") or any(c in source_run for c in _UNSAFE_NAME)):
        problems.append(f"source_run 须是研究工作区的目录名（不含路径分隔符）：{source_run!r}")
    elif ev:
        if not source_run:
            problems.append(f"source_run 为空时不得给 evidence（{len(ev)} 项没有工作区可核对）")
        else:
            # 解析后再比较：``../``、绝对路径、符号链接把工作区内的路径指到别处，都算越出
            ws = os.path.realpath(os.path.join(str(research), source_run))
            for rel in ev:
                target = os.path.realpath(os.path.join(ws, rel))
                if not ws.startswith(_under(os.path.realpath(str(research)))) or not target.startswith(_under(ws)):
                    problems.append(f"evidence 越出来源工作区 {source_run}：{rel}")
                elif must_exist and not os.path.isfile(target):
                    problems.append(f"evidence 不在来源工作区 {source_run} 里：{rel}")
    if problems:
        raise LessonError(f"{source}：" + "；".join(problems))
    return ev


def _parse(text: str, path: Path, research: Path) -> Lesson:
    m = _FRONT_MATTER.match(text)
    if not m:
        raise LessonError(f"{path}：缺 front-matter（--- … ---）")
    try:
        meta = _yaml().safe_load(m.group(1)) or {}
    except Exception as e:  # noqa: BLE001 — yaml 的异常类型随版本变，统一收敛成 LessonError
        raise LessonError(f"{path}：front-matter 不是合法 YAML：{e}") from e
    if not isinstance(meta, dict):
        raise LessonError(f"{path}：front-matter 必须是映射")
    raw = {k: meta.get(k) for k in _SCALARS}
    bad = [k for k, v in raw.items() if isinstance(v, (list, dict, bool))]
    if bad:
        raise LessonError(f"{path}：{'、'.join(bad)} 须是文本（标量）")
    lid = _text(raw["id"])
    if lid != path.stem:
        raise LessonError(f"{path}：文件名与 id 不一致（{lid or '缺 id'}）")
    item = Lesson(id=lid, domain=_text(raw["domain"]), status=_text(raw["status"]),
                  created=_text(raw["created"]), updated=_text(raw["updated"]),
                  source_run=_text(raw["source_run"]), trigger=_text(raw["trigger"]),
                  lesson=_text(raw["lesson"]), evidence=[], body=m.group(2).strip(), path=str(path))
    item.evidence = _check(research, lesson=item.lesson, domain=item.domain, status=item.status,
                           trigger=item.trigger, evidence=meta.get("evidence"), source_run=item.source_run,
                           source=str(path))
    return item


def _render(item: Lesson) -> str:
    meta = {"id": item.id, "domain": item.domain, "status": item.status, "created": item.created,
            "updated": item.updated, "source_run": item.source_run, "trigger": item.trigger,
            "lesson": item.lesson, "evidence": list(item.evidence)}
    # width 放大：不让 PyYAML 为了行宽把一条长教训折成多行——这是人读的账本，一个字段一行
    head = _yaml().safe_dump(meta, allow_unicode=True, sort_keys=False, width=8192)
    body = f"{item.body}\n" if item.body else ""
    return f"---\n{head}---\n{body}"


def _write(path: Path, text: str) -> None:
    """原子写：先落 ``.tmp`` 再 ``os.replace``——读者永远看不到半截文件；中途失败就清掉临时文件再抛。"""
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
