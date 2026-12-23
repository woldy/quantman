"""数据与文件的 HTTP 路由（挂进 quantman.api 的 router）：数据集总目录、数据下载任务、全局文件。

与 quantman.api 同一条纪律：本模块在控制面装配期被 import，必须轻——不读数据根、不连数据库；真正的逻辑在
quantman.datasets / datajobs / fileindex 里，这里只做参数校验、调用与错误码。

错误码：定义或状态不对（任务字段、数据集 id、路径不在白名单）→ 400，附带说人话的原因；同一个任务已在跑 → 409；
文件或数据集找不到 → 404。下载任务的「立即运行」不在请求里等它跑完（可能几分钟到几小时）：起一个后台线程就返回，
界面轮询运行记录。
"""
from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(prefix="/api/qm", tags=["quantman"])

MAX_BODY_BYTES = 512 * 1024


class JobBody(BaseModel):
    """新建或修改一个下载任务（修改时只带要改的字段）。多出来的字段直接拒（422）：令牌这类东西没有位置放。"""
    model_config = ConfigDict(extra="forbid")
    id: str | None = None
    title: str | None = None
    source: str | None = None
    market: str | None = None
    codes: list[str] | str | None = None
    exchanges: list[str] | str | None = None
    start: str | None = None
    end: str | None = None
    adjust: str | None = None
    cadence: str | None = None
    at: str | None = None
    enabled: bool | None = None
    notes: str | None = None


class JobRunBody(BaseModel):
    full: bool = False


class IdBody(BaseModel):
    id: str = Field(min_length=1, max_length=400)


class ItemsBody(BaseModel):
    items: list[dict[str, str]] = Field(max_length=200)


def register(parent: Any) -> int:
    """把这些路由并进 quantman.api 的 router（逐条追加，保持「一条路由一个对象」：接口参考生成器与接线用例都按这个读）。

    不用 include_router：它会把整组路由包成一个对象挂进去，生成器与用例就看不到里面每一条的路径了。"""
    before = len(parent.routes)
    for route in router.routes:
        parent.routes.append(route)
    return len(parent.routes) - before


def _bad(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


# ───────── 数据集 ─────────
@router.get("/datasets")
def datasets_catalog() -> dict[str, Any]:
    """数据集总目录：开源日线、期权行情、数据根里的用户文件（行数、列、时间范围、代码数、大小、更新时间、哪个代码掉队），
    finhack 数据中枢逐市场一行（`hub:<市场>`，只读）外加基础表一行（`hub:tables`），还有下载任务与数据区回收站。
    没有数值解释器的机器上数据集那一段如实说明原因，后两段照常。"""
    from . import datasets

    # 这里带回的是「哪个数据集读不了、为什么」：我们自己的说明与读文件时的报错原文（数据根与数据中枢的路径已抹掉），
    # 不含堆栈；只有登进控制面的用户看得到，而且就是要给他看——不点名哪个文件读不了，这一页就没法修。
    # codeql[py/stack-trace-exposure]
    return datasets.catalog()


@router.get("/datasets/detail")
def datasets_detail(id: str, rows: int = 20) -> dict[str, Any]:
    """一个数据集：有哪些列、前几行、逐代码覆盖到哪一天、空值比例。`id` 取自总目录。
    数据中枢的 `hub:<市场>` 取最新一年分片（`note` 里写明），`hub:tables` 给基础表清单与现数的行数（`tables`）。"""
    from . import datasets

    try:
        return datasets.detail(None, id, rows=rows)
    except datasets.DatasetError as e:
        raise _bad(e) from None


@router.post("/datasets/audit")
def datasets_audit(body: IdBody) -> dict[str, Any]:
    """对一个数据集做体检（重复入库 / 缺口 / 复权因子坏点 / 幸存者偏差）：要有时间列与代码列。
    数据中枢的 `hub:<市场>` 只体检最新一年那一片日线（目录里 `auditable` 为真的才能体检）。"""
    from . import datasets

    try:
        return datasets.audit(None, body.id)
    except datasets.DatasetError as e:
        raise _bad(e) from None


@router.post("/datasets/remove")
def datasets_remove(body: IdBody) -> dict[str, Any]:
    """数据集移进回收站（能恢复，见 files/trash）。开源日线与期权只能整个数据集删；正被下载任务写着的不删；
    数据中枢的东西（`hub:…`）只读，一律 400。"""
    from . import datasets

    try:
        return {"ok": True, "trash": datasets.remove(None, body.id)}
    except datasets.DatasetError as e:
        raise _bad(e) from None


# ───────── 下载任务 ─────────
@router.get("/data-jobs")
def data_jobs_list() -> dict[str, Any]:
    """全部下载任务：定义、是否在跑、下次到期、最近一次运行。"""
    from . import datajobs

    # 这里带回的是「哪份任务文件坏了、为什么」：任务文件解析错误的文本，不含堆栈；只有登进控制面的用户看得到，
    # 而且就是要给他看——不点名文件与原因，写错的任务没法改。
    # codeql[py/stack-trace-exposure]
    return {"jobs": datajobs.list_jobs()}


@router.post("/data-jobs")
def data_jobs_add(body: JobBody) -> dict[str, Any]:
    """新建下载任务：`id` 必填（小写字母、数字、连字符），缺了 400；PATCH 里带了 `id` 也忽略（id 不动）。
    最小可用示例 `{"id":"idx","source":"open","market":"cn_index","codes":["000300.SH"],"start":"2024-01-01","cadence":"daily","at":"18:30"}`
    （开源日线要给 `market` 与 `start`；`cadence` 不是 manual 时要给 `at`）。字段白名单；令牌不进任务文件
    （tushare 的令牌放数据根 config.yaml 或环境变量）。"""
    from . import datajobs

    if not body.id:
        raise HTTPException(status_code=400, detail="id 必填（小写字母、数字、连字符）")
    try:
        return {"ok": True, "job": datajobs.add(None, body.model_dump(exclude_none=True))}
    except datajobs.JobError as e:
        raise _bad(e) from None


@router.patch("/data-jobs/{job_id}")
def data_jobs_edit(job_id: str, body: JobBody) -> dict[str, Any]:
    """修改下载任务（只改带了的字段；id 不动）。暂停 / 恢复就是改 enabled。"""
    from . import datajobs

    changes = body.model_dump(exclude_none=True)
    changes.pop("id", None)
    if not changes:
        raise HTTPException(status_code=400, detail="没有要改的字段")
    try:
        return {"ok": True, "job": datajobs.edit(None, job_id, changes)}
    except datajobs.JobError as e:
        raise _bad(e) from None


@router.delete("/data-jobs/{job_id}")
def data_jobs_remove(job_id: str) -> dict[str, Any]:
    """删掉下载任务与它的运行记录（不动已下载的数据）；正在跑的不删。"""
    from . import datajobs

    try:
        datajobs.remove(None, job_id)
    except datajobs.JobError as e:
        raise _bad(e) from None
    return {"ok": True}


@router.post("/data-jobs/{job_id}/run")
def data_jobs_run(job_id: str, body: JobRunBody) -> dict[str, Any]:
    """立即在后台跑一个下载任务（缺省增量）；同一个任务已在跑则 409。进度看 history。"""
    from . import datajobs

    if datajobs.is_running(None, job_id):
        raise HTTPException(status_code=409, detail=f"任务 {job_id} 已在跑：等它跑完")
    try:
        datajobs.load(None, job_id)
    except datajobs.JobError as e:
        raise _bad(e) from None

    def go() -> None:
        try:
            datajobs.run(None, job_id, trigger="manual", full=body.full)
        except Exception:  # noqa: BLE001 — 失败已记进运行记录；后台线程不能再往外抛
            pass

    threading.Thread(target=go, name=f"quantman-data-job-{job_id}", daemon=True).start()
    return {"ok": True, "started": job_id}


@router.get("/data-jobs/{job_id}/history")
def data_jobs_history(job_id: str, limit: int = 30) -> dict[str, Any]:
    """一个下载任务最近的运行记录（新的在前）：结论、行数、逐代码的错误、触发方式。没有这个下载任务回 404——
    与「有这个任务、还没跑过」的 200 + 空列表分开（此前两者都是 200 + 空列表，客户端分不出任务在不在，2026-12-22 文档验证 D14-06）。"""
    from . import datajobs

    if not datajobs._job_path(None, job_id).is_file():      # 只看任务文件在不在：文件写坏了照旧给它的运行记录
        raise HTTPException(status_code=404, detail=f"没有这个下载任务：{job_id}")
    return {"history": datajobs.history(None, job_id, limit=max(1, min(limit, 200)))}


# ───────── 文件 ─────────
@router.get("/files")
def files_list(area: str = "", q: str = "", ext: str = "", ws: str = "", group: str = "", limit: int = 100,
               offset: int = 0, sort: str = "mtime") -> dict[str, Any]:
    """全局文件检索：研究产物、会话文件、数据、任务书四个区域；按关键字、扩展名、工作区 / 会话、分组筛，
    按修改时间 / 大小 / 文件名排。只列白名单里的位置；每条带能不能删、不能删的原因。"""
    from . import fileindex

    try:
        return fileindex.list_files(None, area=area or None, q=q, ext=ext, ws=ws, group=group, limit=limit,
                                    offset=offset, sort=sort)
    except fileindex.FileError as e:
        raise _bad(e) from None


@router.get("/files/usage")
def files_usage(top: int = 10) -> dict[str, Any]:
    """各区域占多少磁盘、最大的几个工作区 / 会话、最大的几个文件。"""
    from . import fileindex

    return fileindex.usage(None, top=top)


@router.get("/files/trash")
def files_trash() -> dict[str, Any]:
    """回收站：从哪删的、什么时候、多大。旧式的研究回收站（整次研究）只列出来，不能在这里恢复。"""
    from . import fileindex

    return {"items": fileindex.trash_list()}


@router.get("/file")
def file_get(area: str, path: str, download: int = 0) -> Any:
    """下载（或内联打开）白名单里的一个文件：`area` 取 research / sessions / data / tasks，`path` 取自 files。
    `download=1` 强制按附件下载。配置与密钥、隐藏文件、符号链接、系统目录一律 404；超过 512 KB 的文件 413（请用命令行取）。"""
    from . import fileindex
    from .research_files import content_type

    try:
        target = fileindex.resolve(None, area, path)
    except fileindex.FileError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    if target.stat().st_size > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail=f"文件太大（超过 {MAX_BODY_BYTES // 1024} KB）：请用命令行取")   # 512 KB；此前整除成「0 MB」
    quoted = target.name.replace('"', "")
    headers = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{quoted}"'
    return Response(target.read_bytes(), media_type=content_type(target.name), headers=headers)


@router.post("/files/delete")
def files_delete(body: ItemsBody) -> dict[str, Any]:
    """把一批文件移进回收站（能恢复）：`items` 是 [{area, path}]。在跑的研究、只读区域、系统文件逐条说原因不动。"""
    from . import fileindex

    # 这里带回的是逐条的「这个文件为什么不能删」：我们自己的说明（在跑的研究、只读区域、系统文件），不含堆栈；
    # 只有登进控制面的用户看得到，而且就是要给他看。
    # codeql[py/stack-trace-exposure]
    return fileindex.delete(None, body.items)


@router.post("/files/restore")
def files_restore(body: IdBody) -> dict[str, Any]:
    """把回收站里的一个条目恢复到原处（原处已有东西时不覆盖）。"""
    from . import fileindex

    try:
        return {"ok": True, "restored": str(fileindex.restore(None, body.id))}
    except fileindex.FileError as e:
        raise _bad(e) from None


@router.post("/files/upload")
async def files_upload(file: UploadFile) -> dict[str, Any]:
    """把一个文件放进数据区（data/uploads/）：CSV / parquet 会出现在数据集总目录里。不覆盖同名文件，上限 500 MB。"""
    from . import fileindex

    data = await file.read(fileindex.MAX_UPLOAD_BYTES + 1)
    try:
        return {"ok": True, "file": fileindex.upload(None, file.filename or "", data)}
    except fileindex.FileError as e:
        raise _bad(e) from None
