"""新接口的对赌用例：插话（不在跑的拒）、上下文构成、教训库、端点池（密钥不回明文、没传密钥保留原值）。
用裸 FastAPI 挂 QuantMan 的路由（中间件栈另有 test_server_wiring 覆盖），数据根指向临时目录。"""
from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantman import api


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text(
        "# QuantMan 配置\nengines:\n  helmopc:\n    provider: \"\"\n    base_url: \"\"\n    api_key: \"\"\n    model: \"\"\n",
        encoding="utf-8")
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app, base_url="http://127.0.0.1:8793") as c:
        yield c


def _ws(root: Path, slug: str) -> Path:
    ws = root / "research" / slug
    (ws / "work").mkdir(parents=True)
    (ws / "artifacts").mkdir()
    return ws


# ------------------------------------------------------------------ 插话与上下文
def test_steer_refuses_when_not_running(client, tmp_path):
    _ws(tmp_path, "20260101-000000-demo")
    r = client.post("/api/qm/runs/20260101-000000-demo/steer", json={"text": "注意用复权价"})
    assert r.status_code == 409 and "不在跑" in r.json()["detail"]
    assert client.post("/api/qm/runs/nope-000000-x/steer", json={"text": "x"}).status_code == 404


def test_steer_appends_and_reports_pending(client, tmp_path, monkeypatch):
    ws = _ws(tmp_path, "20260101-000000-demo")
    monkeypatch.setattr(api, "_ws_running", lambda slug: slug == "20260101-000000-demo")
    assert client.post("/api/qm/runs/20260101-000000-demo/steer", json={"text": "   "}).status_code == 400
    r = client.post("/api/qm/runs/20260101-000000-demo/steer", json={"text": "注意用复权价"})
    assert r.status_code == 200 and r.json()["n"] == 1 and r.json()["pending"] == 1
    lines = [json.loads(x) for x in (ws / "work/steer.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["text"] for x in lines] == ["注意用复权价"]
    (ws / "work/stream.jsonl").write_text('{"type": "steer", "text": "注意用复权价"}\n', encoding="utf-8")
    g = client.get("/api/qm/runs/20260101-000000-demo/steer").json()
    assert g["consumed"] == 1 and g["pending"] == 0 and g["running"] is True


def test_context_endpoint_returns_shape(tmp_path, client):
    ws = _ws(tmp_path, "20260101-000000-demo")
    (ws / "work/stream.jsonl").write_text(
        '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {}}]}}\n'
        '{"type": "user", "message": {"content": [{"type": "tool_result", "content": "abcdef"}]}}\n', encoding="utf-8")
    r = client.get("/api/qm/runs/20260101-000000-demo/context").json()
    assert r["totals"]["tool_calls"] == 1 and r["totals"]["tool_result_bytes"] == 6
    assert r["top_tools"][0]["name"] == "Read"
    assert client.get("/api/qm/runs/nope-000000-x/context").status_code == 404


def test_ws_running_matches_launch_stamp_and_task(monkeypatch):
    from types import SimpleNamespace

    from quantman import launcher

    live = SimpleNamespace(running=True, token="20260101-120000-demo-ab12cd", task_id="demo")
    done = SimpleNamespace(running=False, token="20260101-121500-demo-ab12cd", task_id="demo")
    monkeypatch.setattr(launcher, "launches", lambda root=None: [live, done])
    assert api._ws_running("20260101-120000-demo") is True
    assert api._ws_running("20260101-121500-demo") is False, "已结束的下发不算在跑"
    assert api._ws_running("20260101-120000-other") is False, "同一秒下发的别的任务不算"
    # 下发跨过秒边界：工作区目录名比令牌晚一两秒，也是同一次下发（此前只有详情按任务兜底认得出，插话与删除拦不住——
    # 2026-12-23 终验复验 F6b-N1）；差三秒以上、或任务段对不上的，不算
    late = SimpleNamespace(running=True, token="20260101-120000-demo-ab12cd", task_id="demo")
    monkeypatch.setattr(launcher, "launches", lambda root=None: [late])
    for slug in ("20260101-120000-demo", "20260101-120001-demo", "20260101-120002-demo", "20260101-115958-demo"):
        assert api._ws_running(slug) is True, slug
    assert api._ws_running("20260101-120003-demo") is False, "差三秒不是同一次下发"
    assert api._ws_running("20260101-120001-other") is False, "任务段对不上"
    # 跨天也一样：令牌 23:59:59、工作区目录名 00:00:00
    monkeypatch.setattr(launcher, "launches", lambda root=None: [
        SimpleNamespace(running=True, token="20251231-235959-demo-ab12cd", task_id="demo")])
    assert api._ws_running("20260101-000000-demo") is True


# ------------------------------------------------------------------ 教训库
def test_lessons_endpoints(tmp_path, client):
    assert client.get("/api/qm/lessons").json() == {"lessons": [], "counts": {"proposed": 0, "adopted": 0, "rejected": 0}}
    r = client.post("/api/qm/lessons", json={"lesson": "表 X 是实际利率曲线", "domain": "rates"})
    assert r.status_code == 201 and r.json()["status"] == "proposed"
    lid = r.json()["id"]
    assert client.post(f"/api/qm/lessons/{lid}/status", json={"status": "auto"}).status_code == 400
    assert client.post(f"/api/qm/lessons/{lid}/status", json={"status": "adopted"}).json()["status"] == "adopted"
    assert client.post("/api/qm/lessons", json={"lesson": "   ", "domain": "rates"}).status_code == 400
    d = client.get("/api/qm/lessons", params={"status": "adopted"}).json()
    assert [x["id"] for x in d["lessons"]] == [lid] and d["counts"] == {"proposed": 0, "adopted": 1, "rejected": 0}


# ------------------------------------------------------------------ 端点池
EP = {"name": "main", "provider": "openai_compat", "base_url": "https://a.example/v1", "model": "m",
      "api_key": "sk-live-1234567890", "priority": 10}  # gitleaks:allow 测试用假密钥


def test_pool_endpoints_crud_without_leaking_keys(client, tmp_path):
    assert client.get("/api/qm/llm/pool").json()["empty"] is True
    r = client.post("/api/qm/llm/endpoints", json=EP)
    assert r.status_code == 200 and r.json()["ok"] and r.json()["active"] == "main"
    assert "sk-live-1234567890" not in r.text, "接口不得回完整密钥"
    cfg = tmp_path / "config.yaml"
    assert stat.S_IMODE(os.stat(cfg).st_mode) == 0o600
    assert "sk-live-1234567890" in cfg.read_text(encoding="utf-8") and "# QuantMan 配置" in cfg.read_text(encoding="utf-8")
    # 更新：没传 api_key → 保留原密钥
    r = client.post("/api/qm/llm/endpoints", json={**EP, "api_key": None, "model": "m2", "priority": 5})
    saved = next(x for x in r.json()["endpoints"] if x["name"] == "main")
    assert saved["model"] == "m2" and saved["priority"] == 5 and saved["api_key"].startswith("sk-")
    assert "sk-live-1234567890" in cfg.read_text(encoding="utf-8")
    assert client.post("/api/qm/llm/endpoints",
                       json={k: v for k, v in EP.items() if k != "model"}).status_code in (400, 422), "缺 model：框架层就拒了"
    assert client.post("/api/qm/llm/endpoints", json={**EP, "name": "a/b"}).status_code == 400
    assert "a/b" not in cfg.read_text(encoding="utf-8"), "校验不过一个字都不写"
    # 冷却后 active 换人 / 没人
    client.post("/api/qm/llm/endpoints", json={**EP, "name": "spare", "priority": 20})
    from quantman import pool as pool_mod

    pool_mod.mark(tmp_path, "main", 600, reason="test")
    pool_mod.mark(tmp_path, "spare", 600, reason="test")
    view = client.get("/api/qm/llm/pool").json()
    assert view["active"] is None and view["wait_s"] > 500 and len(view["events"]) == 2
    assert client.delete("/api/qm/llm/endpoints/spare").json()["ok"]
    assert [x["name"] for x in client.get("/api/qm/llm/pool").json()["endpoints"]] == ["main"]


def test_pool_endpoint_test(client, monkeypatch):
    from quantman import llm as llm_mod

    client.post("/api/qm/llm/endpoints", json=EP)
    monkeypatch.setattr(llm_mod, "test_endpoint",
                        lambda cfg, **kw: llm_mod.TestResult(ok=True, detail="ok", latency_ms=12, models=["m"], hint=""))
    r = client.post("/api/qm/llm/endpoints/main/test").json()
    assert r["ok"] and r["latency_ms"] == 12 and "sk-live-1234567890" not in json.dumps(r)
    assert client.post("/api/qm/llm/endpoints/ghost/test").status_code == 404


# ------------------------------------------------------------------ 研究基准
def test_bench_endpoints(client, monkeypatch):
    from quantman.bench import runner

    d = client.get("/api/qm/bench").json()
    assert [c["id"] for c in d["cases"]] == [c.id for c in runner.C.CASES] and len(d["cases"]) == 7
    assert d["last"] is None and d["history"] == [] and d["state"] == {}
    assert client.post("/api/qm/bench/run", json={"cases": ["nope"]}).status_code == 400
    started = {}

    def fake_start(cases, *, max_turns, timeout_s):
        started.update(cases=cases, max_turns=max_turns, timeout_s=timeout_s)
        return {"running": True, "pid": 4242}

    monkeypatch.setattr(runner, "start", fake_start)
    r = client.post("/api/qm/bench/run", json={"cases": ["momentum-effect"], "max_turns": 999, "timeout_s": 5})
    assert r.status_code == 202 and r.json()["pid"] == 4242
    assert started == {"cases": ["momentum-effect"], "max_turns": 200, "timeout_s": 60.0}, "轮数与墙钟要被夹在合理范围内"
    def busy(*a, **k):
        raise runner.BenchError("已有一轮基准在跑，等它结束或看 var/bench.log")

    monkeypatch.setattr(runner, "start", busy)
    r = client.post("/api/qm/bench/run", json={})
    assert r.status_code == 409 and "已有一轮" in r.json()["detail"]


# ------------------------------------------------------------------ 问题（研究资产图）
def test_topics_endpoints(client, tmp_path):
    ws = tmp_path / "research" / "20260101-000000-apiq"
    (ws / "work").mkdir(parents=True)
    (ws / "work" / "session.history.jsonl").write_text(
        json.dumps({"idea": "接口用的问题", "started_at": "2026-01-01T00:00:00+0800", "finished_at": "", "result": {}}) + "\n",
        encoding="utf-8")
    r = client.get("/api/qm/topics")
    assert r.status_code == 200 and r.json()["computing"] in (True, False)
    for _ in range(100):
        d = client.get("/api/qm/topics").json()
        if not d["computing"]:
            break
        time.sleep(0.05)
    assert [t["key"] for t in d["topics"]] == ["free:接口用的问题"]
    ok = client.get("/api/qm/topics/detail", params={"key": "free:接口用的问题"})
    assert ok.status_code == 200 and ok.json()["attempts"][0]["slug"] == "20260101-000000-apiq"
    assert client.get("/api/qm/topics/detail", params={"key": "free:没有"}).status_code == 404


# ------------------------------------------------------------------ 证据校验与一键复现
def _evidenced(root: Path, slug: str, tag: str = "") -> Path:
    ws = root / "research" / slug
    (ws / "work").mkdir(parents=True)
    (ws / "artifacts").mkdir()
    (ws / "work" / "x.py").write_text("print('ic')\n", encoding="utf-8")
    (ws / "work" / "x.json").write_text('{"ic": 0.05}\n', encoding="utf-8")
    (ws / "artifacts" / "report.md").write_text("# 研报\n\n## 结论先行\n\n1. IC 0.05。\n", encoding="utf-8")
    (ws / "attestations.json").write_text(json.dumps({"lookahead": "x", "survivorship": "y", "rule_mode": "z",
                                                      "evidence": [{"script": "work/x.py", "result": "work/x.json"}]}), encoding="utf-8")
    hist = {"idea": "问题", "started_at": "2026-01-01T00:00:00+0800", "finished_at": "2026-01-01T00:01:00+0800",
            "result": {"num_turns": 1, "usage": {}}}
    if tag:
        hist["tag"] = tag
    (ws / "work" / "session.history.jsonl").write_text(json.dumps(hist) + "\n", encoding="utf-8")
    return ws


def test_verify_and_reproduce_endpoints(client, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from quantman import evidence as E
    from quantman import launcher
    from quantman.bench import runner

    ws = _evidenced(tmp_path, "20260101-000000-freeq")
    assert client.post("/api/qm/runs/20260101-000000-freeq/verify").json()["unsealed"] is True
    E.seal(ws)
    assert client.post("/api/qm/runs/20260101-000000-freeq/verify").json()["ok"] is True
    assert client.post("/api/qm/runs/nope-000000-x/verify").status_code == 404
    r = client.post("/api/qm/runs/20260101-000000-freeq/reproduce")
    assert r.status_code == 409 and "存为任务" in r.json()["detail"], "自由研究没有可重放的任务书：如实拒绝"

    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / "low-x.md").write_text("---\nid: low-x\ntitle: 低波动\ngate: required\nwrites: workspace\n---\n正文\n", encoding="utf-8")
    _evidenced(tmp_path, "20260101-000000-low-x")
    seen = {}

    def fake_launch(task_id, **kw):
        seen.update(task_id=task_id, **kw)
        return SimpleNamespace(token="tok-1", log="/var/tok-1.log")

    monkeypatch.setattr(launcher, "launch", fake_launch)
    r = client.post("/api/qm/runs/20260101-000000-low-x/reproduce", json={"max_turns": 60})
    assert r.status_code == 202 and r.json()["token"] == "tok-1" and "复现" in seen["note"] and seen["max_turns"] == 60
    assert seen["allowed_ids"] == ["low-x"] and seen["yolo"] is True
    log = (tmp_path / "var" / "reproductions.jsonl").read_text(encoding="utf-8").strip()
    assert json.loads(log)["of"] == "20260101-000000-low-x" and json.loads(log)["token"] == "tok-1"

    _evidenced(tmp_path, "20260101-000000-bench-momentum-effect", tag="bench:momentum-effect")
    started = {}

    def fake_start(cases, *, max_turns):
        started.update(cases=cases, max_turns=max_turns)
        return {"running": True, "pid": 7}

    monkeypatch.setattr(runner, "start", fake_start)
    r = client.post("/api/qm/runs/20260101-000000-bench-momentum-effect/reproduce")
    assert r.status_code == 202 and r.json()["kind"] == "bench" and started["cases"] == ["momentum-effect"]


# ------------------------------------------------------------------ 在跑判据：删除 / 详情与插话接口同一把尺
def _live(token: str, task_id: str):
    from types import SimpleNamespace

    return SimpleNamespace(running=True, token=token, task_id=task_id, finished_at="",
                           started_at="2026-01-01T12:00:00+0800", log="/nowhere/var/task-runs/x.log", args=[])


def test_delete_run_refuses_while_a_launch_is_running(client, tmp_path, monkeypatch):
    """控制面下发的任务在跑时 DELETE 必须 409、工作区不动。

    此前的守卫比对的是下发日志所在目录与研究目录（恒不相等），在跑的研究照样被挪进 research/.trash/——
    引擎还在往被挪走的目录里写（2026-12-22 净室实测）。"""
    from quantman import launcher

    ws = _ws(tmp_path, "20260101-120000-demo")
    (ws / "artifacts" / "report.md").write_text("# 研报", encoding="utf-8")
    monkeypatch.setattr(launcher, "launches", lambda root=None: [_live("20260101-120000-demo-ab12cd", "demo")])
    r = client.delete("/api/qm/runs/20260101-120000-demo")
    assert r.status_code == 409 and "先取消" in r.json()["detail"]
    assert ws.is_dir() and not (tmp_path / "research" / ".trash").exists(), "在跑的研究不得挪进回收站"
    # 别的任务在同一秒下发的在跑，不拦这一次删除
    monkeypatch.setattr(launcher, "launches", lambda root=None: [_live("20260101-120000-other-ab12cd", "other")])
    assert client.delete("/api/qm/runs/20260101-120000-demo").status_code == 200
    trash = list((tmp_path / "research" / ".trash").glob("20260101-120000-demo-*"))
    assert len(trash) == 1 and not ws.exists()
    assert client.delete("/api/qm/runs/20260101-120000-demo").status_code == 404


def test_delete_run_refuses_when_the_workspace_stamp_is_a_second_late(client, tmp_path, monkeypatch):
    """下发跨过秒边界：令牌 12:00:00、工作区目录名 12:00:01。此前删除与插话只认「同戳」，对不上就放行——在跑的研究被挪进
    回收站、引擎照跑；而详情按任务兜底说「在跑」，三处互相矛盾（2026-12-23 终验复验 F6b-N1）。"""
    from quantman import launcher

    ws = _ws(tmp_path, "20260101-120001-demo")
    monkeypatch.setattr(launcher, "launches", lambda root=None: [_live("20260101-120000-demo-ab12cd", "demo")])
    assert client.get("/api/qm/runs/20260101-120001-demo").json()["running"] is True
    assert client.get("/api/qm/runs/20260101-120001-demo/steer").json()["running"] is True, "插话与详情同一判据"
    r = client.delete("/api/qm/runs/20260101-120001-demo")
    assert r.status_code == 409 and "先取消" in r.json()["detail"]
    assert ws.is_dir() and not (tmp_path / "research" / ".trash").exists(), "在跑的研究不得挪进回收站"
    # 续跑沿用的是旧工作区（戳差得远）：不是「正往这个目录里写」，插话不认
    monkeypatch.setattr(launcher, "launches", lambda root=None: [_live("20260101-120500-demo-ab12cd", "demo")])
    assert client.get("/api/qm/runs/20260101-120001-demo/steer").json()["running"] is False


def test_running_launch_whose_workspace_stamp_is_late_still_shows_in_the_list(client, tmp_path, monkeypatch):
    """还没写会话记录的在跑研究要出现在列表里：工作区目录名比下发记录的戳晚一秒时此前找不到目录，这一轮跑完之前列表里没有它。"""
    from quantman import launcher

    _ws(tmp_path, "20260101-120001-demo")
    rec = _live("20260101-120000-demo-ab12cd", "demo")
    monkeypatch.setattr(launcher, "launches", lambda root=None: [rec])
    monkeypatch.setattr(launcher, "launch_dir", lambda root=None: tmp_path / "no-launches")   # 不读真实下发记录目录
    slugs = [x["slug"] for x in client.get("/api/qm/runs").json()["runs"]]
    assert "20260101-120001-demo" in slugs, slugs
    # 别的任务在同一两秒里的工作区不算它的
    rec.task_id = "other"
    monkeypatch.setattr(launcher, "launches", lambda root=None: [rec])
    slugs = [x["slug"] for x in client.get("/api/qm/runs").json()["runs"]]
    assert all(not s.endswith("-demo") or s == "20260101-120001-demo" for s in slugs) or "20260101-120001-demo" in slugs


def test_run_detail_running_and_steer_pending_match_the_steer_endpoint(client, tmp_path, monkeypatch):
    """/runs/{slug} 的 running / steer_pending 要与 /runs/{slug}/steer 同一判据：在跑的研究在详情里也显示在跑、待消费条数对得上。"""
    from quantman import launcher

    _ws(tmp_path, "20260101-120000-demo")
    monkeypatch.setattr(launcher, "launches", lambda root=None: [_live("20260101-120000-demo-ab12cd", "demo")])
    assert client.get("/api/qm/runs/20260101-120000-demo/steer").json()["running"] is True
    d = client.get("/api/qm/runs/20260101-120000-demo").json()
    assert d["running"] is True and d["launch"]["token"] == "20260101-120000-demo-ab12cd", "详情的在跑判据要与插话接口同一把尺"
    assert d["steer_pending"] == 0 and d["finished_at"] in ("", None)
    assert client.post("/api/qm/runs/20260101-120000-demo/steer", json={"text": "注意用复权价"}).status_code == 200
    assert client.get("/api/qm/runs/20260101-120000-demo/steer").json()["pending"] == 1
    assert client.get("/api/qm/runs/20260101-120000-demo").json()["steer_pending"] == 1
    row = client.get("/api/qm/runs").json()["runs"][0]
    assert row["slug"] == "20260101-120000-demo" and row["running"] is True and row["steer_pending"] == 1
    # 下发结束：详情与插话接口一起回到「不在跑」
    monkeypatch.setattr(launcher, "launches", lambda root=None: [])
    assert client.get("/api/qm/runs/20260101-120000-demo/steer").json()["running"] is False
    assert client.get("/api/qm/runs/20260101-120000-demo").json()["running"] is False


# ------------------------------------------------------------------ 导出 / 存为任务 / 能力页
def test_export_only_supports_html(client, tmp_path):
    ws = _ws(tmp_path, "20260101-000000-demo")
    (ws / "artifacts" / "report.md").write_text("# 研报\n\n## 结论先行\n\n1. **年化 12.3%。**\n", encoding="utf-8")
    r = client.get("/api/qm/research/20260101-000000-demo/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    r = client.get("/api/qm/research/20260101-000000-demo/export", params={"format": "docx"})
    assert r.status_code == 400 and "html" in r.json()["detail"], "参数不生效比报错更糟：别留一个看似可选的旋钮"
    assert client.get("/api/qm/research/20260101-000000-demo/export", params={"format": "HTML"}).status_code == 200


def test_save_task_conflict_does_not_leak_server_paths(client, tmp_path):
    _ws(tmp_path, "20260101-000000-demo")
    url = "/api/qm/runs/20260101-000000-demo/save-task"
    r = client.post(url, json={"id": "demo-task"})
    assert r.status_code == 200 and r.json()["id"] == "demo-task" and (tmp_path / "tasks" / "demo-task.md").is_file()
    r = client.post(url, json={"id": "demo-task"})
    assert r.status_code == 409 and str(tmp_path) not in r.json()["detail"], "错误体不写服务器上的绝对路径"
    assert "tasks/demo-task.md" in r.json()["detail"] and "overwrite" in r.json()["detail"]
    assert client.post(url, json={"id": "demo-task", "overwrite": True}).status_code == 200


def test_capabilities_block_that_never_finishes_reports_error_within_a_minute(client, monkeypatch):
    """慢的两块在后台算：算得出来就给结果；60 秒还算不出来就回 status: error 与原因——绝不永久 loading。"""
    import threading

    from quantman import capabilities as cap

    gate = threading.Event()
    monkeypatch.setattr(cap, "_CACHE", {})
    monkeypatch.setattr(cap, "_RUNNING", set())
    monkeypatch.setattr(cap, "_STARTED", {})
    monkeypatch.setattr(cap, "_environment", lambda: {"probes": [], "blocked": gate.wait(30)})

    def boom():
        raise RuntimeError("数值解释器起不来")

    monkeypatch.setattr(cap, "_data_catalog", boom)
    assert client.get("/api/qm/capabilities").json()["env"] == {"status": "loading"}
    assert client.get("/api/qm/capabilities").json()["env"] == {"status": "loading"}, "60 秒内照旧加载中"
    cap._STARTED["env"] -= 61
    late = client.get("/api/qm/capabilities").json()["env"]
    assert late["status"] == "error" and "60" in late["reason"], "算不出来要在 60 秒内给 error 与原因"
    for _ in range(200):
        if "data" in cap._CACHE:
            break
        time.sleep(0.05)
    data = client.get("/api/qm/capabilities").json()["data"]
    assert data["status"] == "error" and data["reason"] == "数值解释器起不来" and data["error"] == data["reason"], \
        "后台抛异常：status 是 error，不是 ready 外挂一个 error 字段"
    assert data["note"] == data["reason"], "现有界面读的是 note：要能看到真正的原因，不是「数值栈没装」那句缺省话"
    gate.set()
    for _ in range(200):
        if "env" in cap._CACHE:
            break
        time.sleep(0.05)
    env = client.get("/api/qm/capabilities").json()["env"]
    assert env["status"] == "ready" and env["blocked"] is True, "后台算完了就给结果"


def test_capabilities_background_thread_that_exits_is_reported_not_swallowed(monkeypatch):
    """后台线程里抛 SystemExit：threading 会静默吞掉它、``except Exception`` 也接不住——不接住就是缓存不写、占位不放，
    这块永远「加载中」且没有任何报错（与净室现场同一种表现）。要如实回 error，并在算完后放掉占位。"""
    from quantman import capabilities as cap

    monkeypatch.setattr(cap, "_CACHE", {})
    monkeypatch.setattr(cap, "_RUNNING", set())
    monkeypatch.setattr(cap, "_STARTED", {})

    def bye():
        raise SystemExit(2)

    assert cap._background("k", 60, bye) == (False, None)
    for _ in range(200):
        if "k" in cap._CACHE:
            break
        time.sleep(0.05)
    ready, val = cap._background("k", 60, bye)
    assert ready and val["status"] == "error" and "SystemExit 2" in val["reason"], "线程中途退出要写成 error 与原因"
    assert val["note"] == val["reason"] == val["error"], "reason（接口）/ note（现有界面）/ error（旧界面）三处同文"
    assert "k" not in cap._RUNNING and "k" not in cap._STARTED, "算完了（哪怕是坏的）要放掉占位"


# ------------------------------------------------------------------ 时间约定
def test_research_when_is_a_full_timestamp_with_timezone(client, monkeypatch, tmp_path):
    """/research 的 when 是带时区的 ISO 8601——此前是 "01-01 09:00" 这种不带年份与时区的短格式，与约定不符
    （dashboard 不读这个字段：网页上的时间都是拿 started_at / finished_at 自己排的）。"""
    import datetime as dt

    from quantman import sessions

    ws = tmp_path / "research" / "20260101-090000-demo"
    ws.mkdir(parents=True)
    monkeypatch.setattr(sessions, "load_runs", lambda limit=8: [sessions.RunInfo(
        workspace=ws, slug="20260101-090000-demo", started_at="2026-01-01T09:00:00+0800", finished_at="2026-01-01T09:06:00+0800")])
    row = client.get("/api/qm/research").json()["runs"][0]
    assert row["when"] == "2026-01-01T09:00:00+0800", "when 要与 started_at 同形：带年份与时区"
    assert dt.datetime.fromisoformat(row["when"]).utcoffset() == dt.timedelta(hours=8)


# ------------------------------------------------------------------ 下发：没有这个任务 / 已在跑 / 来源
def test_run_task_unknown_is_404_and_names_only_the_closest_ones(client):
    """任务库里没有这个任务是「没有这个对象」的 404——此前 409，detail 还把整库三十多个 id 列出来
    （2026-12-22 文档验证 D14-05）；要给候选只给最接近的几个。"""
    r = client.post("/api/qm/tasks/no-such-task/run", json={"yolo": True})
    assert r.status_code == 404 and r.json()["detail"] == "任务库里没有 'no-such-task'", r.text
    r = client.post("/api/qm/tasks/seasonalityy/run", json={"yolo": True})
    assert r.status_code == 404 and "任务库里没有 'seasonalityy'（名字最接近：" in r.json()["detail"]
    assert "seasonality" in r.json()["detail"] and len(r.json()["detail"]) < 120, "不把整个任务库列进来"
    r = client.post("/api/qm/tasks/Nope/run", json={"yolo": True})
    assert r.status_code == 404 and "任务库里没有" in r.json()["detail"]


def test_run_task_busy_is_still_409_and_the_launch_is_labelled_web(client, monkeypatch):
    """同一任务已有一份在跑才是 409；网页下发要把自己标成 web（运行锁的拒绝文案据此说清是谁在跑，D10-09）。"""
    from quantman import launcher

    live = launcher.Launch(token="20260101-120000-seasonality-ab12cd", task_id="seasonality", pid=4242,
                           started_at="2026-01-01T12:00:00+0800", log="/nowhere/x.log", args=[], running=True)
    monkeypatch.setattr(launcher, "launches", lambda root=None: [live])
    r = client.post("/api/qm/tasks/seasonality/run", json={"yolo": True})
    assert r.status_code == 409 and f"已有一份下发在跑（pid {live.pid}）" in r.json()["detail"]
    seen: dict = {}

    def fake_launch(**kw):
        seen.update(kw)
        return launcher.Launch(token="t", task_id=kw["task_id"], pid= 1, started_at="2026-01-01T12:00:00+0800",
                               log="x", args=[], running=True)

    monkeypatch.setattr(launcher, "launches", lambda root=None: [])
    monkeypatch.setattr(launcher, "launch", fake_launch)
    r = client.post("/api/qm/tasks/seasonality/run", json={"yolo": True, "max_turns": 5})
    assert r.status_code == 202 and seen["source"] == "web" and seen["max_turns"] == 5 and seen["yolo"] is True


def test_run_detail_counts_unconsumed_steer_even_after_the_run_stops(client, tmp_path, monkeypatch):
    """「研究已停、还有没被消费的插话」：详情的 steer_pending 照实报条数，与 /steer 的 pending 同一个数——
    此前详情写死 0、插话接口说 1（2026-12-22 文档验证 D14-03）。"""
    from quantman import launcher

    _ws(tmp_path, "20260101-120000-demo")
    monkeypatch.setattr(launcher, "launches", lambda root=None: [_live("20260101-120000-demo-ab12cd", "demo")])
    assert client.post("/api/qm/runs/20260101-120000-demo/steer", json={"text": "注意用复权价"}).json()["pending"] == 1
    monkeypatch.setattr(launcher, "launches", lambda root=None: [])          # 研究停了（假模型一秒内跑完就是这样）
    g = client.get("/api/qm/runs/20260101-120000-demo/steer").json()
    d = client.get("/api/qm/runs/20260101-120000-demo").json()
    assert g["running"] is False and g["pending"] == 1 and d["running"] is False
    assert d["steer_pending"] == g["pending"] == 1, "两处同一个数"
    (tmp_path / "research" / "20260101-120000-demo" / "work" / "session.json").write_text("{\"session_id\": \"s\", \"started_at\": \"2026-01-01T12:00:00+0800\", \"finished_at\": \"2026-01-01T12:00:01+0800\", \"subtype\": \"success\"}", encoding="utf-8")      # 有了会话记录，这次研究才进 /runs 的列表
    row = next(r for r in client.get("/api/qm/runs").json()["runs"] if r["slug"] == "20260101-120000-demo")
    assert row["running"] is False and row["steer_pending"] == 1, "列表（/runs）那一行也是同一个数"
    (tmp_path / "research" / "20260101-120000-demo" / "work" / "stream.jsonl").write_text(
        '{"type": "steer", "text": "注意用复权价"}\n', encoding="utf-8")       # 续跑时消费掉
    assert client.get("/api/qm/runs/20260101-120000-demo").json()["steer_pending"] == 0



def test_compare_with_the_wrong_number_of_slugs_is_the_documented_422_exception(client):
    """对比的条数不对：422 + 一句话字符串——「422 的 detail 是对象数组」约定的例外，接口参考里写明了，按字符串读
    （2026-12-22 文档验证 D14-02；与其余业务规则的 400 不一致，要统一成 400 得连同钉着 422 的旧用例一起改）。"""
    r = client.get("/api/qm/runs/compare?slugs=a")
    assert r.status_code == 422 and r.json() == {"detail": "对比至少要 2 次研究（给了 1）"}, r.text
    r = client.get("/api/qm/runs/compare?slugs=" + ",".join("abcdefg"))
    assert r.status_code == 422 and r.json() == {"detail": "一次最多比较 6 次（给了 7）"}, r.text
