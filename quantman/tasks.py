"""quantman task：内置的量化投研任务库——QuantMan 是一个 agent，要给它具体的活干。

每个任务是一个 markdown 文件（``packs/tasks/<id>.md``，``quantman init`` 装进数据根 ``tasks/``）：
front-matter 写 id / title / needs / gate / writes，正文就是下发给研究员的任务书（研究想法）。

    quantman task list                    # 有哪些任务
    quantman task show <id>               # 看任务正文
    quantman task run <id> --yolo         # 下发：等价于 quantman research "<正文>"（其余旗标相同）

- ``gate: required``：任务以研究门禁收口——研究跑完后自动执行 ``quantman gate check <工作区>``，退出码即裁决；
- ``gate: none``：数据体检、账户查询这类没有回测与研报数字的任务；
- ``writes``：任务会写哪里（``workspace`` 只写研究工作区；``finhack-project`` 还会往自建 finhack 项目写策略；
  ``read-only`` 什么也不写）——给用户决定要不要 ``--yolo`` 看。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .paths import data_root, packs_dir

TASKS_DIR = "tasks"
GATES = ("required", "none")
WRITES = ("read-only", "workspace", "finhack-project")
_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)


class TaskError(ValueError):
    """任务库或任务文件有问题。"""


@dataclass
class Task:
    id: str
    title: str
    needs: list[str]
    gate: str
    writes: str
    body: str
    source: str = ""
    domain: str = ""          # 领域（dashboard 的分组与筛选；见 quantman.runs.DOMAINS）
    # 实验预算（G4）：参数扫描最容易滑向「把调参最优当结果」——预算写进任务书，
    # 下发时当缺省上限，超了要有人知道。缺省 0 = 不限（保持向后兼容）。
    max_turns: int = 0
    max_backtests: int = 0
    max_tokens: int = 0         # 累计 token 上限（含缓存读写）：到了就不再自动续跑，并记 work/budget.json
    max_resumes: int = 0        # 自动续跑次数上限（任务书没写时沿用命令行的 --attempts）
    beginner: bool = False    # 新手路径（G8）：五个任务的精选，从「数据体检」到「一次完整回测」

    @property
    def needs_finhack(self) -> bool:
        """这个任务是否依赖外部 finhack 环境（G1：没装 finhack 的机器上，这类任务跑不动）。"""
        return "finhack" in self.needs

    def summary(self) -> str:
        needs = "、".join(self.needs) or "—"
        budget = ""
        parts = []
        if self.max_turns or self.max_backtests or self.max_tokens or self.max_resumes:
            parts.append(f"{self.max_turns or '—'} 轮")
            if self.max_tokens:
                parts.append(f"{self.max_tokens:,} token")
            parts.append(f"{self.max_backtests or '—'} 次回测")
            if self.max_resumes:
                parts.append(f"续跑 ≤{self.max_resumes}")
            budget = "｜预算：" + " / ".join(parts)
        return f"{self.id:22s} {self.title}（需要：{needs}｜门禁：{self.gate}｜写入：{self.writes}{budget}）"


def tasks_dir(root: Path | None = None) -> Path | None:
    """任务库目录：数据根 tasks/ 优先（用户可在那里增删改），其次仓库的 packs/。"""
    candidates = [(Path(root) if root is not None else data_root()) / TASKS_DIR]
    packs = packs_dir()
    if packs is not None:
        candidates.append(packs / TASKS_DIR)
    return next((c for c in candidates if c.is_dir()), None)


def parse_task(text: str, source: str = "") -> Task:
    m = _FRONT_MATTER.match(text)
    if not m:
        raise TaskError(f"{source or '任务文件'}：缺 front-matter（--- … ---）")
    try:
        import yaml
    except ImportError:  # pragma: no cover — loadn[webui] 依赖 pyyaml
        raise TaskError("任务库需要 pyyaml") from None
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception as e:  # noqa: BLE001 — yaml 的异常类型随版本变，统一收敛成 TaskError
        raise TaskError(f"{source}：front-matter 不是合法 YAML：{e}") from e
    if not isinstance(meta, dict):
        raise TaskError(f"{source}：front-matter 必须是映射")
    tid = str(meta.get("id") or "").strip()
    title = str(meta.get("title") or "").strip()
    gate = str(meta.get("gate") or "").strip()
    writes = str(meta.get("writes") or "").strip()
    needs = [str(x).strip() for x in (meta.get("needs") or []) if str(x).strip()]
    domain = str(meta.get("domain") or "").strip()
    budget = meta.get("budget") if isinstance(meta.get("budget"), dict) else {}
    max_turns = int(budget.get("max_turns") or 0)
    max_backtests = int(budget.get("max_backtests") or 0)
    max_tokens = int(budget.get("max_tokens") or 0)
    max_resumes = int(budget.get("max_resumes") or 0)
    if min(max_turns, max_backtests, max_tokens, max_resumes) < 0:
        raise TaskError(f"{source}：budget.max_turns / max_backtests / max_tokens / max_resumes 不能为负")
    beginner = bool(meta.get("beginner"))
    body = m.group(2).strip()
    problems = []
    if domain and not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", domain):
        problems.append(f"domain 须是小写字母 / 数字 / 连字符：{domain!r}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", tid):
        problems.append("id 须是小写字母/数字/连字符")
    if not title:
        problems.append("缺 title")
    if gate not in GATES:
        problems.append(f"gate 须是 {' / '.join(GATES)}")
    if writes not in WRITES:
        problems.append(f"writes 须是 {' / '.join(WRITES)}")
    if not body:
        problems.append("正文（任务书）为空")
    if problems:
        raise TaskError(f"{source}：" + "；".join(problems))
    return Task(id=tid, title=title, needs=needs, gate=gate, writes=writes, body=body, source=source,
                domain=domain, max_turns=max_turns, max_backtests=max_backtests, max_tokens=max_tokens,
                max_resumes=max_resumes, beginner=beginner)


def load_tasks(root: Path | None = None) -> list[Task]:
    """读出任务库里的全部任务（按 id 排序）。文件名与 id 不一致报错——任务库是产品面。"""
    d = tasks_dir(root)
    if d is None:
        return []
    tasks: list[Task] = []
    for f in sorted(d.glob("*.md")):
        t = parse_task(f.read_text(encoding="utf-8"), source=str(f))
        if t.id != f.stem:
            raise TaskError(f"{f}：文件名与 id 不一致（{t.id}）")
        tasks.append(t)
    return sorted(tasks, key=lambda t: t.id)


def get_task(task_id: str, root: Path | None = None) -> Task | None:
    return next((t for t in load_tasks(root) if t.id == task_id), None)
