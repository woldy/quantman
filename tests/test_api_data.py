"""数据与文件的接口：数据集总目录、数据下载任务、全局文件。用裸 FastAPI 挂 QuantMan 的路由，数据根指向临时目录；
数值栈换成桩（这里看的是接口的参数校验、错误码与前后一致，不是拉数据）。"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantman import api

JOB = {"id": "idx", "source": "open", "market": "cn_index", "codes": ["000300.SH"], "start": "2024-01-01",
       "cadence": "daily", "at": "18:30"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    monkeypatch.delenv("QUANTMAN_MARKET", raising=False)
    (tmp_path / "config.yaml").write_text("quantman: {}\n", encoding="utf-8")
    ws = tmp_path / "research" / "20260101-000000-demo"
    (ws / "artifacts").mkdir(parents=True)
    (ws / "work").mkdir()
    (ws / "artifacts" / "report.md").write_text("# 研报", encoding="utf-8")
    (ws / "work" / "session.json").write_text("{}", encoding="utf-8")
    (ws / "work" / "r.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (tmp_path / "data" / "uploads").mkdir(parents=True)
    (tmp_path / "data" / "uploads" / "u.csv").write_text("a\n1\n", encoding="utf-8")
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app, base_url="http://127.0.0.1:8793") as c:
        yield c


def _fake_lab(monkeypatch, datasets: list | None = None) -> list:
    calls: list = []

    def fake(home, params):
        calls.append(params)
        if params["action"] == "catalog":
            return {"datasets": datasets or [], "counts": {}, "errors": [], "generated_at": "x"}
        if params["action"] == "detail":
            return {"dataset": {"id": params["id"]}, "head": [{"a": "1"}], "per_code": [], "nulls": {}}
        return {"dataset": params["id"], "issues": [], "summary": {"duplicate_rows": 0}}

    monkeypatch.setattr("quantman.datasets._lab", fake)
    return calls


# ───────── 数据集 ─────────
def test_datasets_catalog_is_honest_without_a_lab_and_full_with_one(client, monkeypatch):
    from quantman.datasets import DatasetError

    def down(home, params):
        raise DatasetError("这台机器上没有数值解释器，看不了数据集的内容")

    monkeypatch.setattr("quantman.datasets._lab", down)
    got = client.get("/api/qm/datasets").json()
    assert got["available"] is False and got["datasets"] == [] and "数值解释器" in got["reason"]
    assert got["jobs"] == [] and got["trash"] == []
    calls = _fake_lab(monkeypatch, [{"id": "open:cn_index", "rows": 5, "stale_codes": 1}])
    got = client.get("/api/qm/datasets").json()
    assert got["available"] is True and got["datasets"][0]["id"] == "open:cn_index" and calls[0]["action"] == "catalog"
    assert client.get("/api/qm/datasets/detail", params={"id": "open:cn_index", "rows": 3}).json()["head"] == [{"a": "1"}]
    assert calls[-1] == {"action": "detail", "id": "open:cn_index", "rows": 3}
    assert client.post("/api/qm/datasets/audit", json={"id": "open:cn_index"}).json()["dataset"] == "open:cn_index"
    assert client.post("/api/qm/datasets/audit", json={"id": ""}).status_code == 422


def test_dataset_remove_goes_to_the_trash_and_the_catalog_sees_it(client):
    moved = client.post("/api/qm/datasets/remove", json={"id": "file:uploads/u.csv"}).json()["trash"]
    assert moved["id"].startswith("data/") and moved["original"] == "data/uploads/u.csv"
    assert client.get("/api/qm/datasets").json()["trash"][0]["original"] == "data/uploads/u.csv"
    assert not (Path(os.environ["QUANTMAN_HOME"]) / "data" / "uploads" / "u.csv").exists(), "原文件已经不在原处"
    r = client.post("/api/qm/datasets/remove", json={"id": "hub:market"})
    assert r.status_code == 400 and "只读" in r.json()["detail"]
    r = client.post("/api/qm/datasets/remove", json={"id": "file:../config.yaml"})
    assert r.status_code == 400


def test_hub_datasets_can_be_viewed_and_audited_but_never_removed(client, monkeypatch):
    """finhack 数据中枢经配置项直达：接口上能看、能体检，删除一律 400（只读）。"""
    hub = {"id": "hub:cn_stock", "kind": "hub", "deletable": False, "readonly": True, "auditable": True}
    calls = _fake_lab(monkeypatch, [hub])
    got = client.get("/api/qm/datasets").json()
    assert got["datasets"] == [hub] and got["jobs"] == []
    got = client.get("/api/qm/datasets/detail", params={"id": "hub:cn_stock", "rows": 5}).json()
    assert got["dataset"]["id"] == "hub:cn_stock" and got["head"] == [{"a": "1"}]
    assert calls[-1] == {"action": "detail", "id": "hub:cn_stock", "rows": 5}
    assert client.post("/api/qm/datasets/audit", json={"id": "hub:tables"}).json()["dataset"] == "hub:tables"
    for bad in ("hub:cn_stock", "hub:tables", "hub:market"):
        r = client.post("/api/qm/datasets/remove", json={"id": bad})
        assert r.status_code == 400 and "只读" in r.json()["detail"], "数据中枢的东西接口上删不了"


# ───────── 下载任务 ─────────
def test_job_lifecycle_over_http(client, monkeypatch):
    seen: list = []

    def fake_run(home, spec, *, full, timeout):
        seen.append((spec["id"], full))
        return type("R", (), {"ok": True, "data": {"rows": 3, "errors": [], "per_code": [{"code": "000300.SH", "rows": 3}],
                                                   "written": [], "up_to_date": 0}, "output_tail": ""})()

    monkeypatch.setattr("quantman.datajobs._lab_run", fake_run)
    r = client.post("/api/qm/data-jobs", json=JOB)
    assert r.status_code == 200 and r.json()["job"]["id"] == "idx" and r.json()["job"]["at"] == "18:30"
    assert client.post("/api/qm/data-jobs", json=JOB).status_code == 400, "重名"
    assert client.post("/api/qm/data-jobs", json={**JOB, "tushare_token": "x"}).status_code == 422, "令牌没有位置放"
    assert client.post("/api/qm/data-jobs", json={**JOB, "cadence": "daily"}).status_code == 400, "缺 at"
    assert client.post("/api/qm/data-jobs", json={"source": "open"}).status_code == 400, "缺 id"
    listed = client.get("/api/qm/data-jobs").json()["jobs"]
    # 新建的定时任务到它的第一个应跑时刻才算到期（创建之前的那个应跑时刻不算它欠的）：due 为 False，也还没跑过
    assert listed[0]["id"] == "idx" and listed[0]["due"] is False and listed[0]["last"] is None
    r = client.patch("/api/qm/data-jobs/idx", json={"codes": ["000300.SH", "000905.SH"], "title": "指数"})
    assert r.status_code == 200 and r.json()["job"]["codes"] == ["000300.SH", "000905.SH"]
    assert client.patch("/api/qm/data-jobs/idx", json={"id": "other", "title": "x"}).json()["job"]["id"] == "idx", "id 不动"
    assert client.patch("/api/qm/data-jobs/idx", json={}).status_code == 400
    assert client.patch("/api/qm/data-jobs/nope", json={"title": "x"}).status_code == 400
    assert client.patch("/api/qm/data-jobs/idx", json={"enabled": False}).json()["job"]["enabled"] is False
    assert client.get("/api/qm/data-jobs").json()["jobs"][0]["due"] is False
    monkeypatch.setattr("quantman.datajobs.is_running", lambda home, job_id: True)
    assert client.post("/api/qm/data-jobs/idx/run", json={}).status_code == 409
    monkeypatch.setattr("quantman.datajobs.is_running", lambda home, job_id: False)
    assert client.post("/api/qm/data-jobs/nope/run", json={}).status_code == 400
    assert client.post("/api/qm/data-jobs/idx/run", json={"full": True}).json() == {"ok": True, "started": "idx"}
    for _ in range(50):                       # 后台线程：等它把记录写下来
        hist = client.get("/api/qm/data-jobs/idx/history").json()["history"]
        if hist:
            break
        time.sleep(0.1)
    assert hist and hist[0]["status"] == "ok" and hist[0]["rows"] == 3 and seen == [("idx", True)]
    last = client.get("/api/qm/data-jobs").json()["jobs"][0]["last"]
    assert last["status"] == "ok" and last["trigger"] == "manual"
    assert client.delete("/api/qm/data-jobs/idx").json() == {"ok": True}
    assert client.get("/api/qm/data-jobs").json()["jobs"] == []
    assert client.delete("/api/qm/data-jobs/idx").status_code == 400


# ───────── 文件 ─────────
def test_files_over_http(client):
    got = client.get("/api/qm/files", params={"q": "csv"}).json()
    assert got["total"] == 2 and {e["area"] for e in got["items"]} == {"research", "data"}
    assert client.get("/api/qm/files", params={"area": "nope"}).status_code == 400
    assert client.get("/api/qm/files", params={"sort": "color"}).status_code == 400
    r = client.get("/api/qm/file", params={"area": "research", "path": "20260101-000000-demo/work/r.csv"})
    assert r.status_code == 200 and r.text == "a,b\n1,2\n" and r.headers["content-type"].startswith("text/csv")
    assert "attachment" not in r.headers.get("content-disposition", "")
    r = client.get("/api/qm/file", params={"area": "research", "path": "20260101-000000-demo/artifacts/report.md", "download": 1})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and "nosniff" in r.headers["x-content-type-options"]
    for area, path in (("research", "20260101-000000-demo/work/session.json"), ("research", "20260101-000000-demo/config.yaml"),
                       ("research", "../config.yaml"), ("data", "jobs/a.yaml"), ("data", ".env"), ("etc", "x")):
        assert client.get("/api/qm/file", params={"area": area, "path": path}).status_code == 404, (area, path)
    usage = client.get("/api/qm/files/usage").json()
    assert set(usage["areas"]) == {"research", "sessions", "data", "tasks"} and usage["areas"]["data"]["files"] == 1
    r = client.post("/api/qm/files/delete", json={"items": [{"area": "research", "path": "20260101-000000-demo/work/r.csv"},
                                                            {"area": "tasks", "path": "t.md"}]})
    assert r.status_code == 200 and len(r.json()["moved"]) == 1 and "只读" in r.json()["refused"][0]["reason"]
    item = r.json()["moved"][0]["trash"]
    assert [x["id"] for x in client.get("/api/qm/files/trash").json()["items"]] == [item]
    assert client.post("/api/qm/files/restore", json={"id": item}).status_code == 200
    assert client.get("/api/qm/files/trash").json()["items"] == []
    assert client.post("/api/qm/files/restore", json={"id": item}).status_code == 400
    assert client.post("/api/qm/files/delete", json={"items": []}).json() == {"moved": [], "refused": []}
    r = client.post("/api/qm/files/upload", files={"file": ("mine.csv", b"a\n1\n", "text/csv")})
    assert r.status_code == 200 and r.json()["file"]["path"] == "uploads/mine.csv"
    r = client.post("/api/qm/files/upload", files={"file": ("mine.csv", b"a\n1\n", "text/csv")})
    assert r.status_code == 400 and "不覆盖" in r.json()["detail"]
    r = client.post("/api/qm/files/upload", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 400 and "只收这些格式" in r.json()["detail"]


def test_file_over_half_a_megabyte_says_512_kb_not_0_mb(client):
    (Path(os.environ["QUANTMAN_HOME"]) / "data" / "uploads" / "big.csv").write_bytes(b"a,b\n" * 140_000)   # 560 KB
    r = client.get("/api/qm/file", params={"area": "data", "path": "uploads/big.csv"})
    assert r.status_code == 413 and "512 KB" in r.json()["detail"] and "0 MB" not in r.json()["detail"]


def test_job_body_is_required_and_id_is_mandatory(client):
    """写接口的请求体必带（可以是 {}）：不带就 422，连处理函数都进不去；POST /data-jobs 的 id 在处理函数里必填。"""
    r = client.post("/api/qm/data-jobs")
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body"], "不带请求体：框架层 422，detail 是对象数组"
    assert client.post("/api/qm/tasks/no-such-task/run").status_code == 422
    r = client.post("/api/qm/data-jobs", json={"source": "open", "market": "cn_index", "codes": ["000688.SH"]})
    assert r.status_code == 400 and "id 必填" in r.json()["detail"]
    r = client.post("/api/qm/data-jobs", json={**JOB, "id": "min"})
    assert r.status_code == 200, "文档里给的最小可用示例要真能用（start 与 at 都是必给的）"


def test_history_of_an_unknown_data_job_is_404_not_an_empty_list(client):
    """没有这个下载任务 → 404；有这个任务但没跑过 → 200 + 空列表。此前两者都是 200 + 空列表，客户端分不出任务在不在
    （2026-12-22 文档验证 D14-06）。"""
    assert client.post("/api/qm/data-jobs", json=JOB).status_code == 200
    assert client.get("/api/qm/data-jobs/idx/history").json() == {"history": []}, "有这个任务、没跑过：空列表"
    r = client.get("/api/qm/data-jobs/no-such-job/history")
    assert r.status_code == 404 and "没有" in r.json()["detail"], r.text
    # 任务文件在、但写坏了：运行记录照给（这个任务还能不能跑是另一回事）——404 只说「没有这个任务」
    (Path(os.environ["QUANTMAN_HOME"]) / "data" / "jobs" / "idx.yaml").write_text("{not yaml", encoding="utf-8")
    assert client.get("/api/qm/data-jobs/idx/history").json() == {"history": []}
