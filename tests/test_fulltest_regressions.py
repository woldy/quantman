"""全面测试班（2026-12-20）打出的四处回归：坏任务书的 budget 字段、教训状态筛选、基准复现的未知用例、超长教训 id。

对赌：未修前四条全红（ValueError / TypeError / OSError 冒出，或 500），修后全绿。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantman import api
from quantman import tasks as tk
from quantman.cli import main


# ------------------------------------------------------------------ 1. 任务书 budget / needs 字段写坏不得拖垮任务库
@pytest.mark.parametrize("text", [
    "---\nid: bad\ntitle: t\ngate: none\nwrites: read-only\nbudget: {max_turns: x}\n---\n正文\n",
    "---\nid: bad\ntitle: t\ngate: none\nwrites: read-only\nbudget: {max_backtests: 1e999}\n---\n正文\n",
    "---\nid: bad\ntitle: t\ngate: none\nwrites: read-only\nbudget: {max_resumes: null, max_tokens: [1]}\n---\n正文\n",
    "---\nid: bad\ntitle: t\ngate: none\nwrites: read-only\nneeds: 5\n---\n正文\n",
    "---\nid: bad\ntitle: t\ngate: none\nwrites: read-only\nneeds: {a: b}\n---\n正文\n",
])
def test_bad_budget_or_needs_field_is_a_task_error(text):
    with pytest.raises(tk.TaskError):
        tk.parse_task(text, source="bad.md")


def test_bad_budget_files_do_not_take_the_library_down(tmp_path, capsys):
    """实测：一份 ``budget: {max_turns: x}`` 的任务书让 ``quantman task list`` 直接 Traceback——
    ``scan_tasks`` 只接 TaskError，而 ``int('x')`` 抛的是 ValueError。契约是「一份坏文件不拖垮整个任务库」。"""
    d = tmp_path / "tasks"
    d.mkdir()
    for i in range(2):
        (d / f"good-{i}.md").write_text(
            f"---\nid: good-{i}\ntitle: 任务 {i}\ngate: none\nwrites: read-only\n---\n正文 {i}\n", encoding="utf-8")
    (d / "budget.md").write_text("---\nid: budget\ntitle: t\ngate: none\nwrites: read-only\nbudget: {max_turns: x}\n---\n正文\n",
                                 encoding="utf-8")
    (d / "needs.md").write_text("---\nid: needs\ntitle: t\ngate: none\nwrites: read-only\nneeds: 5\n---\n正文\n", encoding="utf-8")
    ts, problems = tk.scan_tasks(tmp_path)
    assert [t.id for t in ts] == ["good-0", "good-1"]
    assert len(problems) == 2 and any("budget.md" in p for p in problems) and any("needs.md" in p for p in problems)
    capsys.readouterr()
    assert main(["task", "list", "--home", str(tmp_path)]) == 1, "有写错的：退出码 1，列表照常给出，不得 Traceback"
    out, err = capsys.readouterr()
    assert "good-0" in out and "2 份任务书写错了" in err


# ------------------------------------------------------------------ 2–4. HTTP 面
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text(
        'engines:\n  helmopc:\n    provider: ""\n    base_url: ""\n    api_key: ""\n    model: ""\n', encoding="utf-8")
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app, base_url="http://127.0.0.1:8793") as c:
        yield c


def test_lessons_status_filter_with_unknown_status_is_400_not_500(client):
    """实测：GET /api/qm/lessons?status=weird → LessonError 没人接 → 500。"""
    r = client.get("/api/qm/lessons", params={"status": "weird"})
    assert r.status_code == 400 and "status 须是" in r.json()["detail"]
    assert client.get("/api/qm/lessons", params={"status": "adopted"}).status_code == 200


def test_reproduce_of_a_bench_run_whose_case_is_gone_is_409_not_500(client, tmp_path):
    """实测：工作区 ``*-bench-<已不存在的用例>`` 点「复现」→ ``runner.C.get`` 的 KeyError 没人接 → 500。"""
    (tmp_path / "research" / "20260101-000000-bench-nope").mkdir(parents=True)
    r = client.post("/api/qm/runs/20260101-000000-bench-nope/reproduce")
    assert r.status_code == 409 and "nope" in r.json()["detail"]
    assert client.post("/api/qm/runs/20260101-000000-bench-nope/reproduce", json={"max_turns": 5}).status_code == 409


def test_lesson_status_with_overlong_id_is_400_not_500(client):
    """实测：教训 id 300 字符 → 拼成文件名后 OSError(File name too long) → 500（CLI ``lesson show`` 同样 Traceback）。"""
    r = client.post(f"/api/qm/lessons/{'a' * 300}/status", json={"status": "adopted"})
    assert r.status_code == 400 and "不合法" in r.json()["detail"]


def test_lesson_cli_overlong_id_is_usage_error_not_traceback(tmp_path, capsys):
    from quantman import lessons as L
    assert main(["lesson", "show", "a" * 300, "--home", str(tmp_path)]) == 1, "LessonError 走命令行既有的「报错退出 1」"
    err = capsys.readouterr().err
    assert "不合法" in err and "Traceback" not in err
    with pytest.raises(L.LessonError):
        L.get_lesson("a" * 300, tmp_path)
