"""任务库的对赌用例：内置任务可解析且元数据自洽；task list / show / run 的退出码契约。"""
from __future__ import annotations

import json

import pytest

from quantman import tasks as tk
from quantman.bootstrap import init
from quantman.cli import main

BUILTIN = {"data-health", "buyhold-benchmark", "low-vol-factor", "independent-review", "account-snapshot"}


def test_builtin_tasks_are_well_formed(tmp_path):
    ts = tk.load_tasks(tmp_path / "no-data-root")   # 不存在的数据根 → 读仓库 packs/ 里的内置任务
    ids = [t.id for t in ts]
    assert BUILTIN <= set(ids), ids
    assert ids == sorted(set(ids))
    for t in ts:
        assert t.title and len(t.body) > 80, t.id
        assert t.gate in tk.GATES and t.writes in tk.WRITES, t.id
        assert "{{" not in t.body and "/data/ssd2" not in t.body and "/root/anaconda3" not in t.body
    by = {t.id: t for t in ts}
    assert by["data-health"].gate == "none" and by["data-health"].writes == "read-only"
    assert by["account-snapshot"].gate == "none" and by["account-snapshot"].writes == "read-only"
    assert by["buyhold-benchmark"].gate == "required" and by["buyhold-benchmark"].writes == "finhack-project"
    assert by["low-vol-factor"].gate == "required" and by["low-vol-factor"].writes == "workspace"
    assert "evidence" in by["low-vol-factor"].body, "因子任务必须要求登记证据，否则门禁过不了"
    assert "000300.SH" in by["buyhold-benchmark"].body


def test_init_installs_the_task_library(tmp_path):
    init(tmp_path, skip_finhack=True)
    assert (tmp_path / "tasks" / "data-health.md").is_file()
    assert [t.id for t in tk.load_tasks(tmp_path)] == [t.id for t in tk.load_tasks(tmp_path / "elsewhere")]


def test_data_root_tasks_take_precedence_over_the_pack(tmp_path):
    """用户在数据根 tasks/ 下增删改：以数据根为准（整目录覆盖，不做合并——避免同名任务两份正文）。"""
    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / "mine.md").write_text(
        "---\nid: mine\ntitle: 我的任务\nneeds: []\ngate: none\nwrites: read-only\n---\n只回复 ok\n",
        encoding="utf-8")
    assert [t.id for t in tk.load_tasks(tmp_path)] == ["mine"]


@pytest.mark.parametrize("text, why", [
    ("没有 front-matter 的正文", "front-matter"),
    ("---\nid: Bad_ID\ntitle: x\ngate: none\nwrites: read-only\n---\n正文", "id"),
    ("---\ntitle: x\ngate: none\nwrites: read-only\n---\n正文", "id"),
    ("---\nid: ok\ngate: none\nwrites: read-only\n---\n正文", "title"),
    ("---\nid: ok\ntitle: x\ngate: maybe\nwrites: read-only\n---\n正文", "gate"),
    ("---\nid: ok\ntitle: x\ngate: none\nwrites: anywhere\n---\n正文", "writes"),
    ("---\nid: ok\ntitle: x\ngate: none\nwrites: read-only\n---\n   \n", "正文"),
    ("---\n- a\n- b\n---\n正文", "映射"),
    ("---\nid: [unclosed\n---\n正文", "YAML"),
])
def test_bad_task_files_are_rejected(text, why):
    with pytest.raises(tk.TaskError, match=why):
        tk.parse_task(text, source="x.md")


def test_filename_must_match_id(tmp_path):
    d = tmp_path / "tasks"
    d.mkdir()
    (d / "a.md").write_text(
        "---\nid: b\ntitle: t\nneeds: []\ngate: none\nwrites: read-only\n---\n正文\n", encoding="utf-8")
    with pytest.raises(tk.TaskError, match="文件名与 id 不一致"):
        tk.load_tasks(tmp_path)


def test_cli_task_list_and_show(capsys, tmp_path):
    empty = str(tmp_path / "no-data-root")
    assert main(["task", "list", "--home", empty]) == 0
    out = capsys.readouterr().out
    assert "data-health" in out and "low-vol-factor" in out and "门禁：required" in out
    assert main(["task", "show", "data-health", "--home", empty]) == 0
    assert "数据体检" in capsys.readouterr().out
    assert main(["task", "show", "nope", "--home", empty]) == 2
    assert "没有任务" in capsys.readouterr().err
    assert main(["task"]) == 2
    (tmp_path / "empty" / "tasks").mkdir(parents=True)      # 用户把任务库清空了：不是成功，也不是回落到内置
    assert main(["task", "list", "--home", str(tmp_path / "empty")]) == 1, "空任务库不是成功"
    assert "任务库为空" in capsys.readouterr().err


def test_cli_task_run_read_only_task_with_fake_provider(tmp_path, capsys):
    rc = main(["task", "run", "independent-review", "--home", str(tmp_path), "--provider", "fake"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[任务] independent-review" in out and "提示：这个任务要写文件" in out
    ws = next((tmp_path / "research").iterdir())
    assert ws.name.endswith("-independent-review")
    assert "独立审稿人" in (ws / "CLAUDE.md").read_text(encoding="utf-8")


def test_cli_task_run_required_gate_fails_closed_when_nothing_was_produced(tmp_path, capsys):
    """fake 引擎不会真做研究：gate=required 的任务必须以门禁不通过收口，不能因为引擎成功就报成功。

    缺省两轮：第一轮门禁不过 → 把逐门结果回灌给同一个会话续跑 → 仍不过才判失败；事件流追加、审计链不断。"""
    rc = main(["task", "run", "buyhold-benchmark", "--home", str(tmp_path), "--provider", "fake"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "[续跑 2/2]" in out and "门禁结论：不通过" in out
    ws = next((tmp_path / "research").iterdir())
    events = [json.loads(x) for x in (ws / "work/stream.jsonl").read_text(encoding="utf-8").splitlines()
              if x.startswith("{")]
    assert sum(1 for e in events if e.get("type") == "result") == 2, "两轮各一条 result"
    fed = [e for e in events if "研究门禁未通过" in json.dumps(e, ensure_ascii=False)]
    assert fed, "门禁结果必须作为新一轮指令回灌"
    meta = json.loads((ws / "work/session.json").read_text(encoding="utf-8"))
    prev = json.loads((ws / "work/session.prev.json").read_text(encoding="utf-8"))
    assert meta["resumed"] is True and prev["resumed"] is False
    assert meta["session_id"] == prev["session_id"], "续跑必须是同一个会话"


def test_cli_task_run_attempts_one_does_not_resume(tmp_path, capsys):
    rc = main(["task", "run", "low-vol-factor", "--home", str(tmp_path), "--provider", "fake",
               "--attempts", "1"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "门禁结论：不通过" in out and "续跑" not in out
    ws = next((tmp_path / "research").iterdir())
    assert not (ws / "work/session.prev.json").exists()
