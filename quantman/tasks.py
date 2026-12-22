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

# 「有开源行情就能跑」：任务书的「需要」只有行情目录与分析解释器——行情目录用 quantman data fetch-open
# 拉到数据根即可满足。面板 / 期权行情库 / 账户网关 / finhack 要用户自己另备。净室实测：只说「27 个不依赖 finhack」
# 对只有开源数据的机器是过度承诺（内置 30 个里真正开源数据可跑的是 21 个，其余 6 个还要面板 / 期权库 / 账户网关）——按数据依赖分级说清楚。
# 「market」指日线就能满足的行情（开源数据有六个市场的日线）；要数据中枢独有东西的任务必须再点一个标记，否则又成了过度承诺
# （2026-12-22 净室复验：写成 24 个，其中 10 个要退市股 / 基础表 / 外汇·加密·可转债——开源数据没有，实跑时第一步就断）。
OPEN_DATA_NEEDS = frozenset({"market", "analysis-python"})
# needs 的词表：上面两个 + 下面 NEED_DESC 的键。写了词表外的值（多半是 analysis-python 这类笔误）点名拒绝加载——
# 此前任务照常加载，只是悄悄掉出「有开源行情就能跑」的清单，没有任何提示（2026-12-22 文档验证 D10-06）
NEED_DESC = {
    "panel": "A 股面板（私有数据中枢，需自备）",
    "options-data": "期权行情库（需 tushare 令牌采集）",
    "unitrader": "账户网关（本机需有）",
    "finhack": "finhack 环境（自建，或用自带 finhack 的镜像）",
    "delisted": "含退市股的行情与上市 / 退市日期表（数据中枢；开源日线只有拉取时还在上市的股票）",
    "hub-tables": "数据中枢的基础表（基金、期货逐合约、宏观利率等；开源数据没有）",
    "global-market": "外汇 / 加密 / 可转债等开源数据没有接入的行情（数据中枢）",
}
NEEDS = OPEN_DATA_NEEDS | NEED_DESC.keys()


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
    task_timeout_s: int = 0     # 研究员派出的单个子代理的上限（秒）→ --task-timeout；0 = 不给（走引擎缺省）
    beginner: bool = False    # 新手路径（G8）：五个任务的精选，从「数据体检」到「一次完整回测」

    @property
    def needs_finhack(self) -> bool:
        """这个任务是否依赖外部 finhack 环境（G1：没装 finhack 的机器上，这类任务跑不动）。"""
        return "finhack" in self.needs

    @property
    def open_data_ready(self) -> bool:
        """只要有开源行情（``quantman data fetch-open`` 拉到数据根）就能跑：不需要面板 / 期权库 / 账户网关 / finhack。"""
        return set(self.needs) <= OPEN_DATA_NEEDS


    def summary(self) -> str:
        needs = "、".join(self.needs) or "—"
        budget = ""
        parts = []
        if (self.max_turns or self.max_backtests or self.max_tokens or self.max_resumes
                or self.task_timeout_s):
            parts.append(f"{self.max_turns or '—'} 轮")
            if self.max_tokens:
                parts.append(f"{self.max_tokens:,} token")
            parts.append(f"{self.max_backtests or '—'} 次回测")
            if self.max_resumes:
                parts.append(f"续跑 ≤{self.max_resumes}")
            if self.task_timeout_s:
                parts.append(f"子代理 ≤{self.task_timeout_s}s")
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
    except ImportError:  # pragma: no cover — helmopc[webui] 依赖 pyyaml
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
    needs_raw = meta.get("needs") or []
    if not isinstance(needs_raw, (list, tuple)):
        raise TaskError(f"{source}：needs 须是列表（收到 {type(needs_raw).__name__}）")
    needs = [str(x).strip() for x in needs_raw if str(x).strip()]
    domain = str(meta.get("domain") or "").strip()
    budget = meta.get("budget") if isinstance(meta.get("budget"), dict) else {}
    try:
        max_turns = int(budget.get("max_turns") or 0)
        max_backtests = int(budget.get("max_backtests") or 0)
        max_tokens = int(budget.get("max_tokens") or 0)
        max_resumes = int(budget.get("max_resumes") or 0)
        task_timeout_s = int(budget.get("task_timeout_s") or 0)
    except (TypeError, ValueError, OverflowError) as e:
        # 用户手改任务书：``max_turns: x`` / ``1e999`` / 列表——此前 int() 的 ValueError 直接冒出去，
        # 而 scan_tasks 只接 TaskError，一份坏文件让整个任务库读不出来（2026-12-20 全面测试班实测）
        raise TaskError(f"{source}：budget.max_turns / max_backtests / max_tokens / max_resumes / task_timeout_s "
                        f"须是整数（{e}）") from e
    if min(max_turns, max_backtests, max_tokens, max_resumes, task_timeout_s) < 0:
        raise TaskError(f"{source}：budget.max_turns / max_backtests / max_tokens / max_resumes / "
                        "task_timeout_s 不能为负")
    # 子代理上限：0 = 不给（引擎缺省）；给了就得在取值域内（与 agent.research 同一把尺）
    from .agent import TASK_TIMEOUT_MAX_S, TASK_TIMEOUT_MIN_S
    if task_timeout_s and not TASK_TIMEOUT_MIN_S <= task_timeout_s <= TASK_TIMEOUT_MAX_S:
        raise TaskError(f"{source}：budget.task_timeout_s 需在 {TASK_TIMEOUT_MIN_S}-{TASK_TIMEOUT_MAX_S} 秒"
                        "（单个子代理的上限；不给则走引擎缺省）")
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
    outside = sorted(set(needs) - NEEDS)
    if outside:
        # 与 gate / writes 写错同一口径：点名拒绝。悄悄放过会让这个任务无声地从 --data open 清单里消失
        problems.append(f"needs 里有词表外的值：{'、'.join(outside)}（词表：{' / '.join(sorted(NEEDS))}）")
    if problems:
        raise TaskError(f"{source}：" + "；".join(problems))
    return Task(id=tid, title=title, needs=needs, gate=gate, writes=writes, body=body, source=source,
                domain=domain, max_turns=max_turns, max_backtests=max_backtests, max_tokens=max_tokens,
                max_resumes=max_resumes, task_timeout_s=task_timeout_s, beginner=beginner)


def scan_tasks(root: Path | None = None) -> tuple[list[Task], list[str]]:
    """读出任务库里的全部任务（按 id 排序）+ 写错的文件的原因列表。

    一个坏文件**不拖垮整个任务库**（与声明式工具的「坏一个不影响其余」同一口径）：读不出来的那份跳过并点名，
    其余照常返回。实测过的问题：一份标题里带半角冒号的任务书（由「存为任务」手拼 YAML 写出）让 ``load_tasks``
    整体抛错，任务列表、下发接口、研究列表全部 500，直到有人手工删文件。文件名与 id 不一致同样按坏文件处理。
    """
    d = tasks_dir(root)
    if d is None:
        return [], []
    tasks: list[Task] = []
    problems: list[str] = []
    for f in sorted(d.glob("*.md")):
        try:
            t = parse_task(f.read_text(encoding="utf-8"), source=str(f))
            if t.id != f.stem:
                raise TaskError(f"{f}：文件名与 id 不一致（{t.id}）")
        except TaskError as e:
            problems.append(str(e))
            continue
        except (ValueError, TypeError, OverflowError, AttributeError) as e:
            # 兜底：parse_task 漏接的字段类型错误也不许拖垮整个任务库（契约见上）
            problems.append(f"{f}：解析出错（{type(e).__name__}: {e}）")
            continue
        except (OSError, UnicodeDecodeError) as e:
            problems.append(f"{f}：读不出（{e}）")
            continue
        tasks.append(t)
    return sorted(tasks, key=lambda t: t.id), problems


def load_tasks(root: Path | None = None) -> list[Task]:
    """任务库里的全部任务（按 id 排序）。写错的文件不加载——原因看 :func:`task_problems`。"""
    return scan_tasks(root)[0]


def task_problems(root: Path | None = None) -> list[str]:
    """任务库里写错的文件与原因（空列表 = 全部可读）。"""
    return scan_tasks(root)[1]


TITLE_MAX = 80


def normalize_title(title: object, *, fallback: str = "") -> str:
    """标题单行化并截断：换行、制表符、连续空白压成一个空格，最多 TITLE_MAX 个字符。"""
    text = " ".join(str(title or "").split())[:TITLE_MAX].rstrip()
    return text or fallback


def render_task_file(*, task_id: str, title: str, gate: str, writes: str, domain: str = "",
                     needs: list[str] | None = None, budget: dict[str, int] | None = None,
                     body: str) -> str:
    """把一份任务书渲染成文件文本：front-matter 走结构化序列化（不手拼），写出去之前先按任务库的读法回读一遍。

    手拼 front-matter 的实证：标题「收益: 年化 20%」写出的文件不是合法 YAML；标题以 ``#`` 开头会丢标题；
    换行可以覆盖前面的 ``id`` 键。这里回读不回来的直接抛 TaskError——坏文件不出厂。
    """
    try:
        import yaml
    except ImportError:  # pragma: no cover — helmopc[webui] 依赖 pyyaml
        raise TaskError("任务库需要 pyyaml") from None
    meta: dict[str, object] = {"id": task_id, "title": normalize_title(title), "gate": gate, "writes": writes}
    if needs:
        meta["needs"] = list(needs)
    if domain:
        meta["domain"] = domain
    if budget:
        meta["budget"] = {k: int(v) for k, v in budget.items() if v}
    head = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=1000).rstrip("\n")
    text = f"---\n{head}\n---\n\n{body.strip()}\n"
    t = parse_task(text, source=f"{task_id}.md")
    if t.title != meta["title"] or t.id != task_id or t.gate != gate or t.writes != writes:
        raise TaskError(f"{task_id}.md：回读结果与要写的内容不一致（title={t.title!r} id={t.id!r}）")
    return text


def get_task(task_id: str, root: Path | None = None) -> Task | None:
    return next((t for t in load_tasks(root) if t.id == task_id), None)


def data_summary(tasks: list[Task]) -> list[str]:
    """给 ``quantman task list`` 收尾：几个有开源行情就能跑，其余的还卡在什么上。"""
    ready = sum(1 for t in tasks if t.open_data_ready)
    lines = [f"其中 {ready} 个只要有开源行情就能跑（quantman task list --data open；先 quantman data fetch-open 拉日线）"]
    counts: dict[str, int] = {}
    for t in tasks:
        if t.open_data_ready:
            continue
        for dep in t.needs:
            if dep not in OPEN_DATA_NEEDS:
                counts[dep] = counts.get(dep, 0) + 1
    if counts:
        order = sorted(counts, key=lambda d: -counts[d])
        lines.append("其余的需要你自备：" + "、".join(f"{NEED_DESC.get(d, d)} ×{counts[d]}" for d in order))
    return lines
