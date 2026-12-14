"""研究工作区归档：只按可判定的规则动手，默认预演，绝不真删。"""
from __future__ import annotations

import json
from pathlib import Path

from quantman import archive as arch


def _ts(s: str) -> float:
    import time
    return time.mktime(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))


def _mk(root: Path, slug: str, started: str, report: bool = False) -> None:
    ws = root / "research" / slug
    (ws / "work").mkdir(parents=True)
    (ws / "work" / "session.json").write_text(json.dumps({"started_at": started}), encoding="utf-8")
    if report:
        (ws / "artifacts").mkdir()
        (ws / "artifacts" / "r.md").write_text("# x\n", encoding="utf-8")


def test_plan_keeps_newest_n_and_only_touches_old_ones(tmp_path):
    for i, day in enumerate(["2026-11-01", "2026-11-02", "2026-12-01", "2026-12-02"]):
        _mk(tmp_path, f"2026-{i:02d}-demo", f"{day}T00:00:00+0800")
    # 以 2026-12-14 为「今天」：cutoff = 2026-11-14
    now = _ts("2026-12-14T00:00:00+0800")
    planned = arch.plan(tmp_path / "research", keep=2, older_than_days=30, now=now)
    acts = {x.slug: x.action for x in planned}  # noqa: F841 — 调试时看分布
    # 最近两个保留；更老的两个里，只有早于 cutoff 的才归档
    assert sum(1 for x in planned if x.action == "archive") == 2
    assert all(x.action == "keep" for x in planned[:2]), "按开始时间倒序的前 keep 个必须保留"


def test_apply_is_dry_run_by_default_and_never_deletes(tmp_path):
    _mk(tmp_path, "2026-01-01-old", "2026-01-01T00:00:00+0800")
    _mk(tmp_path, "2026-12-02-new", "2026-12-02T00:00:00+0800")
    now = _ts("2026-12-14T00:00:00+0800")
    planned = arch.plan(tmp_path / "research", keep=1, older_than_days=30, now=now)
    dry = arch.apply(tmp_path / "research", planned, dry_run=True)
    assert dry["dry_run"] and dry["archived"], "预演要给出会动哪些"
    assert (tmp_path / "research" / "2026-01-01-old").is_dir(), "预演不许动文件"
    real = arch.apply(tmp_path / "research", planned, dry_run=False)
    assert real["archived"] == ["2026-01-01-old"]
    assert not (tmp_path / "research" / "2026-01-01-old").exists()
    assert (Path(real["archive_dir"]) / "2026-01-01-old").is_dir(), "归档是搬走，不是删"
    assert (tmp_path / "research" / "2026-12-02-new").is_dir(), "要保留的不能动"


def test_items_skip_hidden_dirs_and_render_mentions_size(tmp_path):
    _mk(tmp_path, "2026-12-01-a", "2026-12-01T00:00:00+0800", report=True)
    (tmp_path / "research" / ".trash").mkdir(parents=True)
    (tmp_path / "research" / ".trash" / "junk").mkdir()
    its = arch.items(tmp_path / "research")
    assert [x.slug for x in its] == ["2026-12-01-a"]
    text = arch.render([arch.Item(**{**arch.asdict(its[0]), "action": "keep"})])
    assert "研报" in text and "MB" in text


def test_workspace_without_started_at_is_never_archived(tmp_path):
    """手工建的工作区没有开始时间——不知道多老，就不动它。"""
    ws = tmp_path / "research" / "handmade"
    (ws / "work").mkdir(parents=True)
    _mk(tmp_path, "2026-01-01-old", "2026-01-01T00:00:00+0800")
    planned = arch.plan(tmp_path / "research", keep=0, older_than_days=0, now=_ts("2026-12-14T00:00:00+0800"))
    acts = {x.slug: x.action for x in planned}  # noqa: F841 — 调试时看分布
    assert acts["handmade"] == "keep" and acts["2026-01-01-old"] == "archive"
