"""QuantMan 自有 HTTP 路由（经 entry point 组 ``loadn.webui.routers`` 挂进 loadn-web 控制面）。

挂载位置契约（loadn commit 2b585c8 起）：晚于全部内建路由、早于 SPA 通配兜底；
中间件栈同样生效——挂在 /api 下即受 token 门与 Host 白名单管辖。

本模块在 loadn-web 装配期被 import，必须轻：不读数据根、不连数据库、不 import 引擎内核。
"""
from __future__ import annotations

import os
import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from . import __version__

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
        "loadn": _pkg_version("loadn"),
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
    api_key: str | None = None      # 不传 = 保留原值；传空串 = 清空


@router.get("/llm")
def llm_config() -> dict[str, Any]:
    """当前生效的模型端点（密钥只给指纹）。dashboard「设置」页与命令行 `quantman model show` 同一份。"""
    from .llm import PRESETS, resolve

    cfg = resolve()
    return {**cfg.to_dict(), "presets": [p.__dict__ for p in PRESETS.values()]}


@router.post("/llm")
def llm_set(body: LLMRequest) -> dict[str, Any]:
    """写入模型端点（落 config.yaml，0600）。写完要重启控制面才生效于已存在的会话。"""
    from .llm import set_config

    try:
        cfg = set_config(provider=body.provider, base_url=body.base_url,
                         api_key=body.api_key, model=body.model)
    except FileNotFoundError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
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


@router.get("/finhack/{path:path}")
def finhack_proxy(path: str) -> Any:
    """只读反代 finhack 自带 HTTP 服务：/api/qm/finhack/vendors → finhack /api/vendors。

    只放行 GET 与只读端点（与 FinhackAPI 工具同一套白名单）；触发类与删除类一律 400，
    服务不可达 503 并带修复提示。
    """
    from . import finhack as fh

    try:
        return fh.api_get("/api/" + path.lstrip("/"),
                          base_url=os.environ.get(_FINHACK_ENV, _FINHACK_DEFAULT))
    except fh.FinhackError as e:
        raise HTTPException(status_code=503 if "不可达" in str(e) else 400,
                            detail=str(e)) from None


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

    try:
        return [t.id for t in tk.load_tasks()]
    except tk.TaskError as e:
        raise HTTPException(status_code=500, detail=f"任务库有问题：{e}") from None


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
    return {"tasks": [
        {"id": t.id, "title": t.title, "needs": t.needs, "gate": t.gate, "writes": t.writes, "body": t.body,
         "domain": t.domain, "running": t.id in running} for t in ts]}


@router.post("/tasks/{task_id}/run", status_code=202)
def run_task(task_id: str, body: RunRequest) -> dict[str, Any]:
    """下发任务库里的一个任务（独立进程组；日志落盘；同一任务同时只许一份）。"""
    from dataclasses import asdict

    from . import launcher

    try:
        rec = launcher.launch(task_id, yolo=body.yolo, max_turns=body.max_turns, attempts=body.attempts,
                              allowed_ids=_task_ids(),
                              timeout_s=min(float(body.timeout_s), 86400) if body.timeout_s else None,
                              resume=bool(body.resume), note=(body.note or "").strip()[:4000] or None)
    except launcher.LaunchError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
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

    门禁核对要读回测结果文件（每个一两秒），页面轮询不带，需要时单独请求。
    """
    from .sessions import load_runs, recorded_verdict

    limit = max(1, min(int(limit), 50))
    runs = load_runs(limit=limit)
    return {
        "total": len(load_runs()),
        "runs": [{
            "name": r.name, "when": r.when, "finished_at": r.finished_at, "result": r.subtype or "-",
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
    """实验对比：2–6 次研究并排（基本信息 / 结论 / 门禁逐关 / 同名 CSV）。``slugs`` 逗号分隔。"""
    from .runs import compare

    try:
        return compare([x.strip() for x in slugs.split(",") if x.strip()])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


@router.get("/runs/{slug}")
def run_detail(slug: str) -> dict[str, Any]:
    """一次研究的过程时间线、声明与证据、各道门的结果、产物清单。slug 不合法或不存在返回 404。"""
    from . import runs as rw

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}", slug):
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    d = rw.run_detail(slug)
    if d is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    return d


@router.get("/capabilities")
def capabilities() -> dict[str, Any]:
    """QuantMan 会什么：工具矩阵、工作流与门禁、技能、数字员工、数据地图、运行环境（慢的两块首屏可能「加载中」）。"""
    from . import capabilities as cap

    return cap.capabilities()


@router.delete("/runs/{slug}")
def delete_run(slug: str) -> dict[str, Any]:
    """删一次研究：**移进 ``research/.trash/`` 而不是真删**（可手工捞回），在跑的拒。

    「任务多了怎么管」的第一条就是能删——但量化研究的产物是证据链，真删不可逆；
    进回收站既让列表干净，又留一条反悔的路。
    """
    import time as _time

    from . import research_files as rf
    from .launcher import launches as list_launches
    from .paths import data_root

    base = data_root() / "research"
    ws = rf.workspace(base, slug)
    if ws is None:
        raise HTTPException(status_code=404, detail="没有这个研究工作区")
    if any(x.running and Path(x.log).parent == base for x in list_launches()) and _ws_running(slug):
        raise HTTPException(status_code=409, detail="这个研究还在跑，先取消再删")
    trash = base / ".trash"
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / f"{slug}-{_time.strftime('%Y%m%d-%H%M%S')}"
    os.replace(ws, dest)
    return {"ok": True, "slug": slug, "moved_to": str(dest), "note": "已移进回收站，可手工恢复"}


def _ws_running(slug: str) -> bool:
    """按工作区目录名前缀找：下发记录里的工作区路径以 ``<数据根>/research/<slug>`` 结尾即在跑。"""
    from .launcher import launches as list_launches
    from .paths import data_root

    base = str((data_root() / "research").resolve())
    return any(x.running and str(getattr(x, "workspace", "")).startswith(f"{base}/{slug}")
               for x in list_launches())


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
