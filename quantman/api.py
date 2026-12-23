"""QuantMan 自有 HTTP 路由（经 entry point 组 ``loadn.webui.routers`` 挂进 loadn-web 控制面）。

挂载位置契约（loadn commit 2b585c8 起）：晚于全部内建路由、早于 SPA 通配兜底；
中间件栈同样生效——挂在 /api 下即受 token 门与 Host 白名单管辖。

本模块在 loadn-web 装配期被 import，必须轻：不读数据根、不连数据库、不 import 引擎内核。
"""
from __future__ import annotations

import json
import os
import re
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from . import __version__
from .engine import ENGINE

router = APIRouter(prefix="/api/qm", tags=["quantman"])

_FINHACK_ENV = "QUANTMAN_FINHACK_SERVER"
_FINHACK_DEFAULT = "http://127.0.0.1:5000"
# 预览响应头：HTML 只许同页样式与内联图片（导出器已消毒，这里再收紧一层）
_PREVIEW_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'",
}
_RAW_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _pkg_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


@router.get("/health")
def health() -> dict[str, Any]:
    """QuantMan 面探活：身份、版本、依赖的 loadn 版本。无副作用。"""
    return {
        "name": "QuantMan",
        "version": __version__,
        # ``engine`` / ``engine_version`` 是正式字段；``loadn`` 给旧界面留一版（值同 engine_version）
        "engine": ENGINE,
        "engine_version": _pkg_version(ENGINE),
        "loadn": _pkg_version(ENGINE),
    }


@router.get("/config")
def runtime_config() -> dict[str, Any]:
    """运行期非敏感配置（给 dashboard 用；不含任何密钥）。"""
    from .paths import data_root

    return {
        "data_root": str(data_root()),
        "finhack_server": os.environ.get(_FINHACK_ENV, _FINHACK_DEFAULT),
        "trading": "read-only",
    }


# ---------------------------------------------------------------- 模型端点：查看 / 写入 / 验证
class LLMRequest(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None      # 不传 = 保留原值；只有空白的拒掉（400），与命令行同口径


@router.get("/llm")
def llm_config() -> dict[str, Any]:
    """当前生效的模型端点（密钥只给指纹）。dashboard「设置」页与命令行 `quantman model show` 同一份。"""
    from .llm import PRESETS, resolve

    cfg = resolve()
    return {**cfg.to_dict(), "presets": [p.__dict__ for p in PRESETS.values()]}


@router.post("/llm")
def llm_set(body: LLMRequest) -> dict[str, Any]:
    """写入模型端点（落 config.yaml，0600）。没传的字段保留原值；只有空白的 api_key 回 400（要保留原密钥就不要传这个字段，
    文件没有改动），provider 只认 openai_compat / anthropic（表外取值回 400）。写完要重启控制面才生效于已存在的会话。"""
    from .bootstrap import ConfigLockBusy
    from .llm import set_config

    if body.api_key is not None and not body.api_key.strip():
        # 与命令行（退出码 2）、端点池接口（400）同口径。此前 200 + saved: true 并把原密钥清空（2026-12-22 文档验证 D3-3）。
        raise HTTPException(status_code=400, detail="api_key 只有空白：要保留原密钥就不要传这个字段；文件没有改动")
    try:
        cfg = set_config(provider=body.provider, base_url=body.base_url,
                         api_key=body.api_key, model=body.model)
    except FileNotFoundError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ConfigLockBusy as e:
        raise HTTPException(status_code=503, detail=str(e)) from None
    except ValueError as e:      # provider 是表外取值、config.yaml 语法坏了——文件没有改动
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {**cfg.to_dict(), "saved": True,
            "note": "已写入 config.yaml；新起的研究会立即生效，正在跑的会话沿用旧值"}


@router.post("/llm/test")
def llm_test() -> dict[str, Any]:
    """真打一次端点（列模型 + 一条极短对话）。失败时带可操作提示。"""
    from .llm import resolve, test_endpoint

    cfg = resolve()
    res = test_endpoint(cfg)
    return {"ok": res.ok, "detail": res.detail, "latency_ms": res.latency_ms,
            "models": res.models[:20], "hint": res.hint, "endpoint": cfg.to_dict()}


# ---------------------------------------------------------------- 端点池：多个端点按优先级故障切换
class EndpointRequest(BaseModel):
    name: str
    provider: str
    base_url: str = ""
    model: str
    api_key: str | None = None      # 不传 = 已有同名端点保留原密钥；新端点则为空
    priority: int | None = None     # 不传 = 已有同名端点保留原优先级；新端点则 100


def _pool_view() -> dict[str, Any]:
    from . import pool as pool_mod

    eps = pool_mod.endpoints()
    hot = pool_mod.cooldowns()
    active = pool_mod.pick()
    events: list[dict] = []
    try:
        lines = (pool_mod.cooldown_path().parent / "endpoint_events.jsonl").read_text(encoding="utf-8").splitlines()
        events = [json.loads(x) for x in lines[-20:] if x.strip().startswith("{")]
    except (OSError, ValueError):
        events = []
    return {"endpoints": pool_mod.state(), "active": active.name if active else None,
            "empty": not eps, "cooling": sorted(hot), "wait_s": round(pool_mod.wait_seconds()), "events": events}


@router.get("/llm/pool")
def llm_pool() -> dict[str, Any]:
    """端点池现状：每个端点是否可用、还要冷却多久、最近二十条冷却事件。密钥只给指纹。"""
    return _pool_view()


@router.post("/llm/endpoints")
def llm_endpoint_put(body: EndpointRequest) -> dict[str, Any]:
    """新增或更新池里的一个端点（按 name）。没传 api_key / priority 时，已有同名端点保留原密钥与原优先级（新端点的优先级是 100）；
    只有空白的密钥拒掉（与命令行同口径）。
    「读出整池 → 换这一个 → 整池写回」在 pool.upsert_endpoint 里整段上锁：并发新增不丢端点、不写坏 config.yaml。"""
    from . import pool as pool_mod
    from .bootstrap import ConfigLockBusy

    if body.api_key is not None and not body.api_key.strip():
        raise HTTPException(status_code=400, detail="api_key 只有空白：要保留原密钥就不要传这个字段；文件没有改动")
    item = {"name": body.name, "provider": body.provider, "base_url": body.base_url, "model": body.model,
            "api_key": body.api_key if body.api_key is not None else "", "priority": body.priority}
    try:
        pool_mod.upsert_endpoint(None, item, keep_key=body.api_key is None)
    except (pool_mod.PoolError, FileNotFoundError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except ConfigLockBusy as e:
        raise HTTPException(status_code=503, detail=str(e)) from None
    return {"ok": True, "saved": next((e.masked() for e in pool_mod.endpoints() if e.name == body.name), None),
            **_pool_view()}


@router.delete("/llm/endpoints/{name}")
def llm_endpoint_delete(name: str) -> dict[str, Any]:
    """从池里删掉一个端点（池里没有这个名字时 removed 为空，文件不动）。删了之后至少还会剩下缺省端点（engines.loadn）
    或环境变量那个。"""
    from . import pool as pool_mod
    from .bootstrap import ConfigLockBusy

    try:
        _rest, removed = pool_mod.remove_endpoint(None, name)
    except (pool_mod.PoolError, FileNotFoundError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except ConfigLockBusy as e:
        raise HTTPException(status_code=503, detail=str(e)) from None
    return {"ok": True, "removed": name if removed else None, **_pool_view()}


@router.post("/llm/endpoints/{name}/test")
def llm_endpoint_test(name: str) -> dict[str, Any]:
    """只测池里的某一个端点（真打一次：列模型 + 一条极短对话）。"""
    from . import pool as pool_mod
    from .llm import LLMConfig, test_endpoint

    ep = next((x for x in pool_mod.endpoints() if x.name == name), None)
    if ep is None:
        raise HTTPException(status_code=404, detail=f"池里没有端点 {name!r}")
    res = test_endpoint(LLMConfig(provider=ep.provider, base_url=ep.base_url, api_key=ep.api_key, model=ep.model,
                                  fallback=False, sources={}))
    return {"ok": res.ok, "detail": res.detail, "latency_ms": res.latency_ms, "models": res.models[:20],
            "hint": res.hint, "endpoint": ep.masked()}


def _engine_not_configured() -> dict[str, Any]:
    """没配内置回测引擎时反代接口的答复（200，不是 503）。"""
    return {"unavailable": True,
            "reason": "这台机器没有配置内置回测引擎（没找到 finhack 可执行文件）——没有可查的原始记录",
            "hint": "pip 安装不带引擎，属预期：不影响研究记录与数据地图。要回测类任务见 docs/finhack-environment.md，或用带引擎的 Docker 镜像"}


@router.get("/finhack/{path:path}")
def finhack_proxy(path: str) -> Any:
    """只读反代 finhack 自带 HTTP 服务：/api/qm/finhack/vendors → finhack /api/vendors。只放行只读前缀（/api/markets、
    /api/factors、/api/backtests、/api/vendors 等，与 FinhackAPI 工具同一套白名单），触发类与删除类一律 400；配了引擎而服务
    不可达才 503。没配内置引擎（pip 安装的常态：找不到 finhack 可执行文件）回 200 与 ``unavailable: true`` 的说明，不是 503。

    为什么不是 503：这台机器上找不到 finhack 可执行文件时，每次打开「原始记录」控制台都多一条 503（2026-12-22 净室实测）；
    pip 安装本就不带引擎，页面拿到说明就好，不去打必然失败的服务请求。
    """
    from . import finhack as fh
    from .doctor import resolve_finhack_bin

    try:
        target = fh.check_read_path("/api/" + path.lstrip("/"))
    except fh.FinhackError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if resolve_finhack_bin() is None:
        return _engine_not_configured()
    try:
        return fh.api_get(target, base_url=os.environ.get(_FINHACK_ENV, _FINHACK_DEFAULT))
    except fh.FinhackError as e:
        raise HTTPException(status_code=503, detail=str(e)) from None


# ---------------------------------------------------------------- 研究任务：任务库 / 下发 / 运行记录
class RunRequest(BaseModel):
    yolo: bool = False                 # 跳过引擎权限确认：无人值守的研究必须勾，否则引擎写不了文件
    max_turns: int | None = None
    attempts: int | None = None
    timeout_s: float = 14400      # 每轮墙钟上限（秒）：缺省 4 小时，防网关挂死后进程不退
    resume: bool = False          # 接着这个任务最近一次的工作区与会话继续
    note: str | None = None       # 给研究员的补充要求（续跑时是这一轮的任务；首次下发时追加在任务书后面）


def _task_ids() -> list[str]:
    from . import tasks as tk

    return [t.id for t in tk.load_tasks()]      # 写错的任务书不加载（原因见 /tasks 的 problems），不会整体抛错


def _launch(**kw) -> Any:
    """下发，把下发器的拒绝转成接口的回法：库里没有这个任务是「没有这个对象」的 404，其余（同一任务已有一份在跑、
    参数不合规）才是 409。返回下发记录本身，怎么回由调用方定。

    此前一律 409，`detail` 还把整库三十多个 id 列出来（2026-12-22 文档验证 D14-05）；现在下发器只点名最接近的几个。
    """
    from . import launcher

    try:
        return launcher.launch(**kw, source="web")
    except launcher.UnknownTask as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except launcher.LaunchError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


def _declared(ws) -> bool:
    return (ws / "attestations.json").is_file() or (ws / "notes" / "attestations.json").is_file()


def _gate_of(ws) -> dict[str, Any]:
    """工作区的门禁结论（没写声明的不是门禁类研究，标「—」）。读不出回测结果时如实带出细节。"""
    from .cli import _gate_verdict

    if not _declared(ws):
        return {"verdict": "—", "failing": []}
    code, text = _gate_verdict(ws)
    failing = [line.split()[1] for line in text.splitlines() if line.startswith("[✗]")]
    return {"verdict": "通过" if code == 0 else "不通过", "failing": failing, "detail": text}


@router.get("/tasks")
def list_tasks() -> dict[str, Any]:
    """任务库 + 哪些任务此刻有下发在跑。"""
    from . import tasks as tk
    from .launcher import launches

    ts = tk.load_tasks()
    running = sorted({x.task_id for x in launches() if x.running})
    # 这里带回的是「任务库里哪份任务书写错了、为什么」：任务书解析错误的文本，不含堆栈；
    # 只有登进控制面的用户看得到，而且就是要给他看——不点名文件与原因，写错的任务书没法改。
    # codeql[py/stack-trace-exposure]
    return {"tasks": [
        {"id": t.id, "title": t.title, "needs": t.needs, "gate": t.gate, "writes": t.writes, "body": t.body,
         "domain": t.domain, "running": t.id in running, "open_data_ready": t.open_data_ready} for t in ts],
        "problems": tk.task_problems()}      # 写错的任务书：点名文件与原因（不加载，也不拖垮列表）


@router.post("/tasks/{task_id}/run", status_code=202)
def run_task(task_id: str, body: RunRequest) -> dict[str, Any]:
    """下发任务库里的一个任务（独立进程组；日志落盘；同一任务同时只许一份）。任务库里没有这个任务回 404
    （`detail` 只点名最接近的两三个）；同一任务已有一份在跑才是 409。"""
    from dataclasses import asdict

    rec = _launch(task_id=task_id, yolo=body.yolo, max_turns=body.max_turns, attempts=body.attempts,
                  allowed_ids=_task_ids(),
                  timeout_s=min(float(body.timeout_s), 86400) if body.timeout_s else None,
                  resume=bool(body.resume), note=(body.note or "").strip()[:4000] or None)
    return asdict(rec) | {"running": rec.running}


@router.get("/task-runs")
def list_task_runs() -> dict[str, Any]:
    """下发记录：在跑的（带日志尾部）与最近结束的。"""
    from dataclasses import asdict

    from .launcher import launches, tail

    ls = launches()
    out = []
    for rec in ls[:12]:
        d = asdict(rec)
        d["running"] = rec.running
        d["log_tail"] = tail(rec.log, 4000) if (rec.running or not rec.finished_at) else tail(rec.log, 1500)
        out.append(d)
    return {"runs": out}


@router.post("/task-runs/{token}/cancel")
def cancel_task_run(token: str) -> dict[str, Any]:
    """取消一次在跑的下发：给整个进程组发终止信号，宽限期后还没退再强杀；返回这条下发的最新记录。没有这次下发返回 404。"""
    from dataclasses import asdict

    from . import launcher

    if not 6 <= len(token) <= 80 or not all(c.isalnum() or c in "-_" for c in token):
        raise HTTPException(status_code=404, detail="没有这次下发")
    try:
        rec = launcher.cancel(token)
    except launcher.LaunchError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    return asdict(rec) | {"running": rec.running}


@router.get("/research")
def research_runs(limit: int = 8, gate: int = 0) -> dict[str, Any]:
    """研究运行（命令行与网页下发的都在内）：结果、轮次、token；``gate=1`` 时带门禁结论。
    ``when`` 是这次研究开始的时间，带时区的 ISO 8601（此前是 ``MM-DD HH:MM`` 这种不带年份与时区的短格式，与约定不符；dashboard 不读这个字段）。

    门禁核对要读回测结果文件（每个一两秒），页面轮询不带，需要时单独请求。
    """
    from .sessions import load_runs, recorded_verdict

    limit = max(1, min(int(limit), 50))
    runs = load_runs(limit=limit)
    # 现算门禁时读不到文件的原因（文件路径，不含堆栈）会随裁决文本带回；
    # 面向登进控制面的本机用户——不告诉他缺哪个文件，这道门就没法修。
    # codeql[py/stack-trace-exposure]
    return {
        "total": len(load_runs()),
        "runs": [{
            # when 给带时区的完整时间：RunInfo.when 是给命令行列表对齐列用的短格式（不带年份与时区），不符合接口约定
            "name": r.name, "when": r.started_at, "finished_at": r.finished_at, "result": r.subtype or "-",
            "rounds": r.rounds, "turns": r.turns, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
            "cache_read_tokens": r.cache_read_tokens, "duration_s": r.duration_s,
            "workspace": str(r.workspace), "slug": r.slug,
            # 落盘的门禁裁决（task run）随带；gate=1 时另给现算结论
            "gate": _gate_of(r.workspace) if int(gate) else {
                "verdict": recorded_verdict(r.workspace)[0] or "?", "failing": [],
                "recorded": True},
            "verdict_at": recorded_verdict(r.workspace)[1],
        } for r in runs],
    }


@router.get("/runs")
def list_runs(limit: int = 40) -> dict[str, Any]:
    """研究运行（给 dashboard 的「研究任务 / 案例」视图）：任务标题、领域、头条结论、门禁结论、是否在跑。

    与 ``/research`` 的区别：那边是原始的会话记账（给 CLI 与核对用），这边是拼好的展示对象。全部只读。
    """
    from . import runs as rw

    return rw.runs(limit=limit)


@router.get("/runs/compare")
def compare_runs(slugs: str) -> dict[str, Any]:
    """实验对比：2–6 次研究并排（基本信息 / 结论 / 门禁逐关 / 同名 CSV）。``slugs`` 逗号分隔。
    条数不对（少于 2 次或多于 6 次）回 422 而 ``detail`` 是一句话字符串——这是「422 的 detail 是对象数组」约定的例外，按字符串读
    （2026-12-22 文档验证 D14-02）。"""
    from .runs import compare

    try:
        return compare([x.strip() for x in slugs.split(",") if x.strip()])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


@router.get("/runs/{slug}")
def run_detail(slug: str) -> dict[str, Any]:
    """一次研究的过程时间线、声明与证据、各道门的结果、产物清单。slug 不合法或不存在返回 404。
    ``running`` / ``steer_pending`` 与 ``/runs/{slug}/steer`` 同一判据：在跑只认一处（控制面下发、此刻在跑的才算在跑）；
    ``steer_pending`` 是写了还没被引擎消费的插话条数，与 ``/steer`` 的 ``pending`` 同一个算法——研究停了以后没消费的照样计（续跑时才消费）。"""
    from . import runs as rw

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}", slug):
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    d = rw.run_detail(slug)
    if d is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    return d


@router.get("/capabilities")
def capabilities() -> dict[str, Any]:
    """QuantMan 会什么：工具矩阵、工作流与门禁、技能、数字员工、数据地图、运行环境。慢的两块（数据地图、运行环境）在后台算：
    就绪前回 ``status: loading``，超过 60 秒算不出来回 ``status: error`` 与原因，不会永久「加载中」。"""
    from . import capabilities as cap

    return cap.capabilities()


@router.post("/runs/{slug}/save-task")
def save_run_as_task(slug: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """把一次研究沉淀成任务书模板（G5）：聊出一个好问题，应该能一键变成可复用的东西。

    写进数据根 ``tasks/<id>.md``（用户可改可删）；front-matter 从这次研究里推：
    id 由 slug 派生、gate 沿用这次是否有门禁、budget 缺省给 120 轮 / 20 次回测。
    正文 = 这次的任务书 + 结论先行（让下一个人知道「做到什么程度算做完」）。
    """
    from . import tasks as tk
    from .paths import data_root
    from .runs import run_detail

    base = data_root()
    d = run_detail(slug, root=base)
    if d is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    body_in = body or {}
    tid = str(body_in.get("id") or "").strip() or re.sub(r"[^a-z0-9-]", "-", slug.lower()).strip("-")[:40]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", tid):
        raise HTTPException(status_code=422, detail=f"id 不合法：{tid!r}（小写字母/数字/连字符）")
    title = str(body_in.get("title") or "").strip() or str(d.get("title") or slug)
    budget = body_in.get("budget") if isinstance(body_in.get("budget"), dict) else {}
    try:
        max_turns = int(budget.get("max_turns") or 120)
        max_backtests = int(budget.get("max_backtests") or 20)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="budget.max_turns / max_backtests 须是整数") from None
    if not (0 <= max_turns <= 100_000 and 0 <= max_backtests <= 100_000):
        raise HTTPException(status_code=422, detail="budget.max_turns / max_backtests 须在 0–100000 之间")
    dest_dir = base / tk.TASKS_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{tid}.md"
    if dest.exists() and not body_in.get("overwrite"):
        raise HTTPException(status_code=409, detail=f"任务书 {tk.TASKS_DIR}/{dest.name} 已存在；要覆盖请带 overwrite=true")
    points = "\n".join(f"{i + 1}. {p}" for i, p in enumerate((d.get("points") or [])[:3]))
    brief = str(d.get("brief") or "").strip()
    body_md = (brief or "（这次研究没有留任务书，下面是它跑出来的结论，照着复现一遍）")
    if points:
        body_md += "\n\n## 上次做到什么程度\n\n" + points + "\n\n复现时至少要达到同样的可核查程度；"
    # 有研报的就是「要做研究」的任务，应该带门禁；纯查询类的（没有研报）不强制。
    # 调用方可以用 body.gate 显式覆盖。
    gate = str(body_in.get("gate") or "").strip() or ("required" if d.get("has_report") else "none")
    if gate not in ("required", "none"):
        raise HTTPException(status_code=422, detail="gate 只能是 required / none")
    domain = str(d.get("domain") or "ops")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", domain):
        domain = "ops"
    # front-matter 不手拼：标题里的冒号、井号、换行、超长文本由结构化序列化兜住，写出去之前先按任务库的读法回读一遍。
    # 实测过的事故：标题「收益: 年化 20%」写出的文件不是合法 YAML，一份坏文件让整个任务库读不出来。
    try:
        text = tk.render_task_file(task_id=tid, title=title, gate=gate, writes="workspace", domain=domain,
                                   budget={"max_turns": max_turns, "max_backtests": max_backtests}, body=body_md)
    except tk.TaskError as e:
        raise HTTPException(status_code=422, detail=f"这份任务书写不成合法的任务书：{e}") from None
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, dest)
    saved = tk.parse_task(dest.read_text(encoding="utf-8"), source=str(dest))
    return {"ok": True, "path": str(dest), "id": saved.id, "title": saved.title, "gate": saved.gate,
            "note": "已写进数据根 tasks/，quantman task list 立刻能看到；要改就直接编辑这个文件"}


@router.delete("/runs/{slug}")
def delete_run(slug: str) -> dict[str, Any]:
    """删一次研究：**移进 ``research/.trash/`` 而不是真删**（可手工捞回）；控制面下发的任务还在跑时拒绝（409，先到「任务运行」里取消）。

    「任务多了怎么管」的第一条就是能删——但量化研究的产物是证据链，真删不可逆；
    进回收站既让列表干净，又留一条反悔的路。
    """
    import time as _time

    from . import research_files as rf
    from .paths import data_root

    base = data_root() / "research"
    ws = rf.workspace(base, slug)
    if ws is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    # 在跑的判据与插话接口同一处（_ws_running）。此前这里还多了一个「下发日志落在研究目录下」的条件：日志在 var/task-runs/ 下，
    # 恒不相等——守卫恒为假，在跑的研究照样被挪进回收站，引擎还在往被挪走的目录里写（2026-12-22 净室实测）
    if _ws_running(slug):
        raise HTTPException(status_code=409, detail="这个研究还在跑，先取消再删（控制面「任务运行」里取消，或等它结束）")
    trash = base / ".trash"
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / f"{slug}-{_time.strftime('%Y%m%d-%H%M%S')}"
    os.replace(ws, dest)
    return {"ok": True, "slug": slug, "moved_to": str(dest), "note": "已移进回收站，可手工恢复"}


def _ws_running(slug: str) -> bool:
    """这次研究是否正由控制面下发着在跑：判据只有一处（``runs.live_launch``），插话、删除、列表、详情共用——
    下发令牌 ``<YYYYMMDD-HHMMSS>-<任务id>-<随机>`` 与工作区目录名 ``<YYYYMMDD-HHMMSS>-<任务 slug>`` 同戳。

    认不出的情形如实返回 False：命令行手起的研究、用 ``--workspace`` 指定了自定义目录的下发、续跑（沿用旧工作区，令牌是新戳）。
    （此前这里读的是下发记录上并不存在的 ``workspace`` 字段，恒为 False——在跑的研究其实拦不住删除。2026-12-14 修。）
    """
    from .launcher import launches as list_launches
    from .runs import live_launch

    return live_launch(slug, "", list_launches()) is not None


# ---------------------------------------------------------------- 运行中干预：插话
class SteerRequest(BaseModel):
    text: str


def _ws_of(slug: str) -> Path:
    from . import research_files as rf
    from .paths import data_root

    ws = rf.workspace(data_root() / "research", slug)
    if ws is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    return ws


@router.post("/runs/{slug}/steer")
def steer_run(slug: str, body: SteerRequest) -> dict[str, Any]:
    """给正在跑的研究插一句话：引擎在下一轮调用模型前消费。只对控制面下发、此刻在跑的研究有效。"""
    from . import steer as steer_mod

    ws = _ws_of(slug)
    if not _ws_running(slug):
        raise HTTPException(status_code=409, detail="这次研究不在跑——已结束的研究用「续跑」带补充要求")
    try:
        item = steer_mod.append(ws, body.text)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"ok": True, "n": item["n"], "text": item["text"], "pending": len(steer_mod.pending(ws)),
            "note": "引擎在下一轮调用模型前消费；消费后会从「待消费」里消失"}


@router.get("/runs/{slug}/steer")
def steer_items(slug: str) -> dict[str, Any]:
    """这次研究的插话：全部、已消费、待消费（``pending`` 与 ``/runs/{slug}`` 详情的 ``steer_pending`` 同一个算法）。"""
    from . import steer as steer_mod

    ws = _ws_of(slug)
    its = steer_mod.items(ws)
    n = steer_mod.consumed(ws)
    return {"items": its, "consumed": n, "pending": max(0, len(its) - n), "running": _ws_running(slug)}


@router.get("/runs/{slug}/context")
def run_context(slug: str) -> dict[str, Any]:
    """这次研究的上下文构成：按轮次、按引擎轮统计工具结果 / 助手输出 / 思考的字节数与 token 用量。只有长度，没有内容。"""
    from .ctxstats import summarize

    return summarize(_ws_of(slug))


# ---------------------------------------------------------------- 教训库（影子模式：人采纳后才进任务书）
class LessonRequest(BaseModel):
    lesson: str
    domain: str
    trigger: str = ""
    evidence: list[str] | None = None
    source_run: str = ""
    body: str = ""


class LessonStatusRequest(BaseModel):
    status: str


def _lesson_dict(it: Any) -> dict[str, Any]:
    from dataclasses import asdict

    return asdict(it)


@router.get("/lessons")
def lessons(status: str | None = None, domain: str | None = None) -> dict[str, Any]:
    """教训库：按状态 / 领域筛，附带各状态的条数。status 给了不认识的值返回 400。"""
    from . import lessons as L

    # status 不在 STATUSES 里时 list_lessons 抛 LessonError——此前没人接，一个查询参数就是 500
    try:
        items = L.list_lessons(status=status, domain=domain)
    except L.LessonError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"lessons": [_lesson_dict(x) for x in items],
            "counts": {s: len(L.list_lessons(status=s)) for s in L.STATUSES}}


@router.post("/lessons", status_code=201)
def lesson_add(body: LessonRequest) -> dict[str, Any]:
    """往教训库加一条（一句话、触发条件、证据）；写不进去返回 400 并说明原因。带 ``evidence`` 时每一项都要是 ``source_run``
    工作区里真实存在的相对路径（如 ``artifacts/report.md``），那次研究也要存在，否则 400。"""
    from . import lessons as L

    try:
        return _lesson_dict(L.add_lesson(None, lesson=body.lesson, domain=body.domain, trigger=body.trigger,
                                         evidence=body.evidence, source_run=body.source_run, body=body.body))
    except L.LessonError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


# ---------------------------------------------------------------- 证据校验与一键复现
@router.post("/runs/{slug}/verify")
def run_verify(slug: str) -> dict[str, Any]:
    """对照裁决时封存的哈希复核证据（改了 / 缺了 / 数据变过逐个点名）。"""
    from . import evidence

    return evidence.verify(_ws_of(slug))


@router.post("/runs/{slug}/reproduce", status_code=202)
def run_reproduce(slug: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """同一任务书、同一口径再跑一次，结果进「对比」：任务库里的研究重新下发；基准用例重跑该题；
    其余的（命令行自由研究、``demo seed`` 的示例研究）没有可重放的任务书——回 409 如实拒绝，要复现先「存为任务」；
    同一任务已有一份下发在跑、或这一题已从基准里下线，也是 409。原研究用到的数据文件变过时带 ``data_changed`` 提示。"""
    from . import evidence
    from .bench import runner
    from .paths import data_root

    body = body or {}
    ws = _ws_of(slug)
    from . import runs as runs_mod
    from . import tasks as tk

    d = runs_mod.run_detail(slug)
    task_id = str((d or {}).get("task_id") or "")
    data_changed = []
    seal = evidence.sealed(ws)
    if seal:
        data_changed = [x["path"] for x in evidence.verify(ws).get("data_changed") or []]
    hint = ("注意：原研究用到的数据文件在这之后变过（" + "、".join(data_changed[:3]) + "），两次结果的差异可能来自数据更新。"
            if data_changed else "")
    if task_id.startswith(("bench-", "bench:")):        # tag 是 bench:<用例>；没有 tag 时是目录名里的 bench-<用例>
        case = task_id.split(":", 1)[1] if task_id.startswith("bench:") else task_id[6:]
        try:
            runner.C.get(case)
        except KeyError:
            # 用例改名 / 下线后再点「复现」：此前 KeyError 没人接，直接 500
            raise HTTPException(status_code=409, detail=f"这次研究是基准用例 {case!r}，但基准里已经没有这一题，复现不了") from None
        try:
            mt = int(body.get("max_turns") or 40)
        except (TypeError, ValueError, OverflowError):     # int(inf) 抛的是 OverflowError——不是 ValueError 的子类
            raise HTTPException(status_code=422, detail="max_turns 须是整数") from None
        try:
            st = runner.start([case], max_turns=mt)
        except runner.BenchError as e:
            raise HTTPException(status_code=409, detail=str(e)) from None
        return {"ok": True, "kind": "bench", "case": case, "state": st, "note": "已在后台重跑这一题；结果出现在「基准」页" + hint}
    if task_id in {t.id for t in tk.load_tasks()}:
        rec = _launch(task_id=task_id, yolo=True, max_turns=int(body.get("max_turns") or 100), allowed_ids=_task_ids(),
                      timeout_s=3600, note=f"这是对研究 {slug} 的复现：请按同样的任务书与口径独立再做一遍，"
                                           "不要去翻那次研究的产物；做完在研报里写明你的口径。")
        _log_reproduce(data_root(), slug, rec.token)
        return {"ok": True, "kind": "task", "token": rec.token, "log": rec.log, "note": "已下发复现：几十秒后出现在研究记录的「进行中」" + hint}
    raise HTTPException(status_code=409, detail="命令行自由研究没有可重放的任务书——要复现，请把那次研究「存为任务」后再下发")


def _log_reproduce(root: Path, of: str, token: str) -> None:
    try:
        import json as _json

        p = root / "var" / "reproductions.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "of": of, "token": token}, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- 问题（研究资产图）
@router.get("/topics")
def topics_list() -> dict[str, Any]:
    """按研究问题聚合：每个问题几次尝试、几次过门禁、最新结论。首回可能要算几秒（后台线程），``computing`` 为真时先回上一份。"""
    from . import topics as T

    return T.snapshot()


@router.get("/topics/detail")
def topic_detail(key: str) -> dict[str, Any]:
    """一个问题的全部尝试：每次的门禁 / 结论 / 花费、逐轮血缘（指令摘要）、用到的数据。"""
    from . import topics as T

    d = T.topic(key)
    if d is None:
        raise HTTPException(status_code=404, detail="没有这个问题（可能已被删除，或记录还没落盘）")
    return d


# ---------------------------------------------------------------- 研究基准
class BenchRunRequest(BaseModel):
    cases: list[str] | None = None     # 缺省全部
    max_turns: int = 40
    timeout_s: float = 1800


@router.get("/bench")
def bench_overview() -> dict[str, Any]:
    """研究基准：有哪些用例、最近一轮逐键结果、历史得分、这一轮的状态。"""
    from .bench import runner

    return runner.overview()


@router.post("/bench/run", status_code=202)
def bench_run(body: BenchRunRequest) -> dict[str, Any]:
    """后台起一轮基准（独立进程）。用的是你配的模型端点：七题 × 几十轮工具调用。"""
    from .bench import runner

    try:
        for i in body.cases or []:
            runner.C.get(i)
        return runner.start(body.cases or [], max_turns=max(1, min(int(body.max_turns), 200)),
                            timeout_s=max(60.0, min(float(body.timeout_s), 14400)))
    except KeyError as e:
        raise HTTPException(status_code=400, detail=f"没有这个用例：{e.args[0]!r}") from None
    except runner.BenchError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.post("/lessons/{lesson_id}/status")
def lesson_status(lesson_id: str, body: LessonStatusRequest) -> dict[str, Any]:
    """改一条教训的状态（采纳 / 驳回）；没有这条教训或状态值不认识时返回 4xx 并说明原因。"""
    from . import lessons as L

    try:
        return _lesson_dict(L.set_status(lesson_id, body.status))
    except L.LessonError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get("/research/{slug}/files")
def research_files(slug: str) -> dict[str, Any]:
    """研究工作区的产物清单（只读）：只看 ``artifacts/``、``notes/`` 与顶层 ``attestations.json``。

    研究工作区是命令行研究的落点，不在控制面的会话产物面内；读取边界见 ``research_files``。
    """
    from . import research_files as rf
    from .paths import data_root

    ws = rf.workspace(data_root() / "research", slug)
    if ws is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    files = rf.list_files(ws)
    return {"slug": slug, "files": files[:rf.MAX_FILES], "truncated": len(files) > rf.MAX_FILES}


@router.get("/research/{slug}/series")
def research_series(slug: str, path: str) -> dict[str, Any]:
    """把工作区里的一份 CSV 读成数值序列给 dashboard 画图（只读；只放行 artifacts/ notes/ work/ 下的 .csv）。"""
    from . import research_files as rf
    from .paths import data_root

    ws = rf.workspace(data_root() / "research", slug)
    if ws is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    try:
        return rf.read_series(ws, path)
    except rf.FileError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from None


@router.get("/research/{slug}/export")
def research_export(slug: str, format: str = "html") -> Response:
    """把研报导出成**自包含**的 HTML（图片内联、样式内嵌），发给同事直接双击就能看。``format`` 只认 ``html``（缺省，
    不分大小写：``HTML`` 照样导出），其它值回 400——不留一个看似可选、实际不生效的旋钮（此前 ``format=docx`` 照样回 HTML，
    2026-12-22 净室实测）。

    为什么不是「分享链接」：公开链接需要一个独立进程 + 反向代理（loadn 的 share server），
    那是部署决定；导出一个文件是任何部署形态都能用的。
    """
    from . import research_files as rf
    from .paths import data_root

    ws = rf.workspace(data_root() / "research", slug)
    if ws is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    if format.strip().lower() != "html":
        raise HTTPException(status_code=400, detail="format 只支持 html（如 ?format=html）")
    from .runs import _main_report
    rep = _main_report(ws)
    if rep is None:
        raise HTTPException(status_code=404, detail="这次研究没有产出研报（artifacts/ 下没有 markdown）")
    try:
        html = rf.render_html(ws, rep).encode("utf-8")
    except rf.FileError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from None
    # 导出是「下载后本地打开」，但仍沿用预览的 CSP：导出器已消毒，这里再收紧一层
    return Response(html, media_type="text/html; charset=utf-8",
                    headers={**_RAW_HEADERS, "Content-Security-Policy": _PREVIEW_HEADERS["Content-Security-Policy"],
                             "Content-Disposition": f'attachment; filename="{slug}.html"'})


@router.get("/research/{slug}/file")
def research_file(slug: str, path: str, render: str = "") -> Response:
    """读研究工作区白名单内的一个文件；``render=html`` 把 Markdown 转成消毒过的自包含 HTML。"""
    from . import research_files as rf
    from .paths import data_root

    ws = rf.workspace(data_root() / "research", slug)
    # work/ 下只放行 csv/json（研究员的中间结果），脚本与事件流仍不可读
    roots = rf.SERIES_ROOTS if path.lower().endswith((".csv", ".json")) else rf.ALLOWED_ROOTS
    target = rf.resolve(ws, path, roots=roots) if ws is not None else None
    if target is None:
        raise HTTPException(status_code=404, detail="文件不在可预览范围内（只放行 artifacts/、notes/、work/ 下的 csv/json 与 attestations.json）")
    try:
        if render == "html" and target.suffix.lower() in (".md", ".markdown"):
            html = rf.render_html(ws, target).encode("utf-8")
            return Response(html, media_type="text/html; charset=utf-8", headers=_PREVIEW_HEADERS)
        data = rf.read_bytes(target)
    except rf.FileError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from None
    return Response(data, media_type=rf.content_type(target.name), headers=_RAW_HEADERS)


# 数据与文件的路由放在单独的模块里（同样轻：不在导入期读数据根），这里并进同一个 router 一起挂进控制面
from . import api_data as _api_data  # noqa: E402

_api_data.register(router)
