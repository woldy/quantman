"""教训库的对赌用例：每个判定门至少一个「不该通过」的反向用例。影子模式的核心——proposed / rejected 永不进任务书。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from quantman import lessons as L

LESSON = "econo_us_trycr 是 TIPS 实际利率曲线，不是名义收益率；名义曲线是 econo_us_tycr。"


def _run(root: Path, slug: str = "20261213-141600-yield-curve-ns") -> Path:
    ws = root / "research" / slug
    (ws / "artifacts").mkdir(parents=True)
    (ws / "notes").mkdir(parents=True)
    (ws / "artifacts" / "report.md").write_text("# 研报\n", encoding="utf-8")
    (ws / "notes" / "INVALIDATED.md").write_text("作废\n", encoding="utf-8")
    return ws


def test_add_list_get_roundtrip(tmp_path):
    _run(tmp_path)
    item = L.add_lesson(tmp_path, lesson=LESSON, domain="固收", trigger="任务书要用美国国债收益率曲线时",
                        evidence=["artifacts/report.md", "notes/INVALIDATED.md"],
                        source_run="20261213-141600-yield-curve-ns", body="复核命令见 notes。")
    assert item.status == "proposed" and item.domain == "固收"
    assert Path(item.path).name == f"{item.id}.md"
    got = L.get_lesson(item.id, tmp_path)
    assert got.lesson == LESSON and got.evidence == ["artifacts/report.md", "notes/INVALIDATED.md"]
    assert got.body.strip() == "复核命令见 notes。"
    assert [x.id for x in L.list_lessons(tmp_path)] == [item.id]
    assert L.list_lessons(tmp_path, status="adopted") == [] and L.list_lessons(tmp_path, domain="股票") == []


def test_same_content_twice_and_id_stability(tmp_path):
    a = L.add_lesson(tmp_path, lesson=LESSON, domain="固收")
    with pytest.raises(L.LessonError, match="已存在"):
        L.add_lesson(tmp_path, lesson=LESSON, domain="固收")
    b = L.add_lesson(tmp_path, lesson=LESSON + "（另一条）", domain="固收")
    assert a.id != b.id and len(a.id.rsplit("-", 1)[-1]) == 6


@pytest.mark.parametrize("kw, needle", [
    ({"lesson": "   ", "domain": "固收"}, "教训"),
    ({"lesson": "x" * 2001, "domain": "固收"}, "2000"),
    ({"lesson": LESSON, "domain": ""}, "domain"),
    ({"lesson": LESSON, "domain": "固收", "status": "published"}, "status"),
    ({"lesson": LESSON, "domain": "固收", "trigger": "t" * 501}, "500"),
    ({"lesson": LESSON, "domain": "固收", "evidence": ["artifacts/report.md"]}, "source_run"),
])
def test_validation_fails_closed(tmp_path, kw, needle):
    with pytest.raises(L.LessonError) as e:
        L.add_lesson(tmp_path, **kw)
    assert needle in str(e.value)


def test_evidence_must_stay_inside_source_run(tmp_path):
    _run(tmp_path)
    _run(tmp_path, "20261213-150000-other")
    with pytest.raises(L.LessonError, match="越出|工作区"):
        L.add_lesson(tmp_path, lesson=LESSON, domain="固收", source_run="20261213-141600-yield-curve-ns",
                     evidence=["../20261213-150000-other/artifacts/report.md"])
    with pytest.raises(L.LessonError, match="不在来源工作区"):
        L.add_lesson(tmp_path, lesson=LESSON, domain="固收", source_run="20261213-141600-yield-curve-ns",
                     evidence=["notes/NOT-HERE.md"])       # 工作区里不存在的文件不算证据（新增时必须有据）
    # 但来源工作区之后被归档 / 删除，已存的教训仍要读得出来
    ok = L.add_lesson(tmp_path, lesson=LESSON + "（二）", domain="固收", source_run="20261213-141600-yield-curve-ns",
                      evidence=["artifacts/report.md"])
    assert ok.evidence == ["artifacts/report.md"]
    for p in sorted((tmp_path / "research" / "20261213-141600-yield-curve-ns").rglob("*"), reverse=True):
        p.unlink() if p.is_file() else p.rmdir()
    assert L.get_lesson(ok.id, tmp_path).evidence == ["artifacts/report.md"]


def test_corrupt_file_is_named(tmp_path):
    d = L.lessons_dir(tmp_path)
    d.mkdir(parents=True)
    (d / "broken.md").write_text("没有 front-matter 的正文\n", encoding="utf-8")
    with pytest.raises(L.LessonError, match="broken.md"):
        L.list_lessons(tmp_path)


def test_set_status_is_the_only_transition(tmp_path):
    item = L.add_lesson(tmp_path, lesson=LESSON, domain="固收")
    adopted = L.set_status(item.id, "adopted", tmp_path)
    assert adopted.status == "adopted" and adopted.updated >= adopted.created
    assert L.get_lesson(item.id, tmp_path).status == "adopted"        # 落盘了，不只是内存对象
    with pytest.raises(L.LessonError, match="status"):
        L.set_status(item.id, "auto-adopted", tmp_path)
    assert L.set_status(item.id, "rejected", tmp_path).status == "rejected"


def test_brief_block_injects_only_adopted_and_matching_domain(tmp_path):
    a = L.add_lesson(tmp_path, lesson=LESSON, domain="固收", trigger="要用收益率曲线时")
    b = L.add_lesson(tmp_path, lesson="个股收益一律用复权价，未复权会把送转当成亏损。", domain="回测")
    c = L.add_lesson(tmp_path, lesson="还没被采纳的教训不应出现在任务书里。", domain="固收")
    L.set_status(a.id, "adopted", tmp_path)
    L.set_status(b.id, "adopted", tmp_path)
    L.set_status(c.id, "rejected", tmp_path)
    block = L.brief_block(tmp_path, "固收")
    assert "TIPS" in block and "复权价" not in block and "还没被采纳" not in block
    assert block.startswith("## 以往研究的教训（已采纳）") and "与本任务无关的忽略" in block
    assert "触发：要用收益率曲线时" in block
    assert "复权价" in L.brief_block(tmp_path, None)
    assert L.brief_block(tmp_path, "期权") == ""
    # 最后一道闸：把 proposed / rejected 直接塞进渲染函数也不出
    assert "还没被采纳" not in L.render_for_brief([c])
    assert L.render_for_brief([c]) == ""


def test_failed_write_leaves_no_file(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(L.os, "replace", boom)
    with pytest.raises(OSError):
        L.add_lesson(tmp_path, lesson=LESSON, domain="固收")
    leftovers = [p.name for p in L.lessons_dir(tmp_path).iterdir()]
    assert leftovers == [], leftovers
    assert os is L.os
