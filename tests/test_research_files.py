"""研究工作区产物读取的边界用例：白名单子树、路径穿越、符号链接逃逸、大小上限、Markdown 预览消毒。

研究工作区的 Markdown 是 agent 写的——预览不得把它工作区外的文件带进浏览器，也不得让原始 HTML 直达。
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

from quantman import research_files as rf


@pytest.fixture()
def ws(tmp_path: Path) -> Path:
    """一个像样的研究工作区 + 隔壁「别人的目录」（预览不得读到）。"""
    home = tmp_path / "home"
    w = home / "research" / "20260101-000000-demo"
    for sub in ("artifacts", "notes", "work"):
        (w / sub).mkdir(parents=True)
    (w / "artifacts" / "report.md").write_text("# 研报\n\n正文。\n", encoding="utf-8")
    (w / "artifacts" / "equity.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (w / "artifacts" / ".hidden").write_text("x", encoding="utf-8")
    (w / "artifacts" / ".secret").mkdir()
    (w / "artifacts" / ".secret" / "key.txt").write_text("k", encoding="utf-8")
    (w / "notes" / "review.md").write_text("# 复核意见\n", encoding="utf-8")
    (w / "attestations.json").write_text("{}", encoding="utf-8")
    (w / "work" / "stream.jsonl").write_text('{"type":"result"}\n', encoding="utf-8")
    (w / "secrets.yaml").write_text("token: nope\n", encoding="utf-8")
    other = tmp_path / "other"
    other.mkdir()
    (other / "private.png").write_bytes(b"\x89PNG private")
    return w


def test_workspace_must_be_a_direct_real_child(tmp_path: Path, ws: Path):
    root = ws.parent
    assert rf.workspace(root, ws.name) == ws.resolve()
    assert rf.workspace(root, "nope") is None
    assert rf.workspace(root, "..") is None
    assert rf.workspace(root, "a/b") is None
    assert rf.workspace(root, "a\\b") is None
    assert rf.workspace(root, "") is None
    (root / "afile").write_text("x", encoding="utf-8")
    assert rf.workspace(root, "afile") is None, "不是目录"
    (root / "linked").symlink_to(tmp_path / "other", target_is_directory=True)
    assert rf.workspace(root, "linked") is None, "指向别处的目录不算研究工作区"


def test_resolve_only_whitelisted_subtrees(ws: Path):
    assert rf.resolve(ws, "artifacts/report.md") == (ws / "artifacts" / "report.md").resolve()
    assert rf.resolve(ws, "notes/review.md") is not None
    assert rf.resolve(ws, "attestations.json") is not None
    assert rf.resolve(ws, "./artifacts//report.md") is not None, "分隔符松一点没关系"
    for bad in ("work/stream.jsonl", "secrets.yaml", "artifacts", "notes", "artifacts/missing.md",
                "artifacts/.hidden", "../20260101-000000-demo/attestations.json", "/etc/passwd",
                "", "artifacts/../../etc/passwd", "artifacts/\x00x"):
        assert rf.resolve(ws, bad) is None, bad


def test_symlink_escapes_are_rejected(ws: Path, tmp_path: Path):
    (ws / "artifacts" / "evil.png").symlink_to(tmp_path / "other" / "private.png")
    (ws / "artifacts" / "peer.md").symlink_to(ws / "work" / "stream.jsonl")
    (ws / "attestations.json").unlink()
    (ws / "attestations.json").symlink_to(ws / "secrets.yaml")
    assert rf.resolve(ws, "artifacts/evil.png") is None, "符号链接指向工作区外"
    assert rf.resolve(ws, "artifacts/peer.md") is None, "符号链接指向白名单子树外（同一工作区也不行）"
    assert rf.resolve(ws, "attestations.json") is None, "顶层白名单文件是符号链接"


def test_whitelisted_root_itself_being_a_symlink_is_rejected(ws: Path, tmp_path: Path):
    (ws / "notes").rename(tmp_path / "notes_real")
    (ws / "notes").symlink_to(tmp_path / "notes_real", target_is_directory=True)
    assert rf.resolve(ws, "notes/review.md") is None, "子树根是符号链接 → 整棵拒"
    assert [f["path"] for f in rf.list_files(ws) if f["path"].startswith("notes/")] == []


def test_list_files_skips_hidden_symlinks_and_other_subtrees(ws: Path, tmp_path: Path):
    (ws / "artifacts" / "link.png").symlink_to(tmp_path / "other" / "private.png")
    (ws / "notes" / "deep").mkdir()
    (ws / "notes" / "deep" / "a.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    files = {f["path"]: f for f in rf.list_files(ws)}
    assert set(files) == {"artifacts/report.md", "artifacts/equity.png", "notes/review.md",
                          "notes/deep/a.csv"}
    assert files["artifacts/report.md"]["kind"] == "md" and files["artifacts/equity.png"]["kind"] == "image"
    assert files["notes/deep/a.csv"]["kind"] == "csv" and files["artifacts/equity.png"]["size"] == 12
    assert rf.workspace(ws.parent, "nope") is None and rf.list_files(tmp_path / "ghost") == []


def test_read_bytes_caps_size(ws: Path):
    assert rf.read_bytes(ws / "attestations.json") == b"{}"
    with pytest.raises(rf.FileError) as e:
        rf.read_bytes(ws / "attestations.json", cap=1)
    assert e.value.status == 413
    with pytest.raises(rf.FileError) as e2:
        rf.read_bytes(ws / "work" / "gone.bin")
    assert e2.value.status == 404


def test_content_type(ws: Path):
    assert rf.content_type("a.md") == "text/markdown"
    assert rf.content_type("a.PNG") == "image/png"
    assert rf.content_type("a.html") == "text/plain", "HTML 原样当文本给，不给浏览器渲染机会"
    assert rf.content_type("a.docx") == "application/octet-stream"
    assert rf.content_type("noext") == "application/octet-stream"


def test_render_html_sanitizes_and_inlines_only_whitelisted_images(ws: Path, tmp_path: Path):
    (ws / "work" / "chart.png").write_bytes(b"\x89PNG work-private")
    md = ws / "artifacts" / "full.md"
    md.write_text(
        "# 报告\n\n<script>alert(1)</script>\n\n![净值](equity.png)\n\n"
        "![越界](../work/chart.png)\n\n![别处](../../other/private.png)\n\n"
        "![外链](https://evil.example/x.png)\n\n![不是图片](report.md)\n\n```python\nprint(1)\n```\n",
        encoding="utf-8")
    inlined = base64.b64encode((ws / "artifacts" / "equity.png").read_bytes()).decode()
    html = rf.render_html(ws, md)
    assert "报告" in html and "print(1)" in html and "<script>alert(1)</script>" not in html
    assert f"data:image/png;base64,{inlined}" in html
    assert "private" not in html and base64.b64encode(b"\x89PNG work-private").decode() not in html
    assert base64.b64encode(b"{}").decode() not in html, "非图片文件不得借图片引用内联"
    assert "evil.example" in html and 'src="https://evil.example' not in html, "外链图片换成占位符"
    assert html.count("图片未内联") == 3, "越界 / 别处 / 不是图片 三类都要给出占位（外链由导出器另给占位）"


def test_render_html_reports_missing_renderer(ws: Path, monkeypatch):
    from quantman.engine import webui

    monkeypatch.setitem(sys.modules, f"{webui().__name__}.exporter", None)
    with pytest.raises(rf.FileError) as e:
        rf.render_html(ws, ws / "artifacts" / "report.md")
    assert e.value.status == 501


# ---------------------------------------------------------------- CSV 序列（dashboard 画图）
def test_read_series_parses_numeric_columns_and_keeps_text(tmp_path):
    from quantman import research_files as rf

    ws = tmp_path / "ws"
    (ws / "work").mkdir(parents=True)
    (ws / "work" / "nav.csv").write_text(
        "date,nav,drawdown,code\n2024-01-01,1.0,0.0,000001\n2024-01-02,1.01,-0.01,000001\n", encoding="utf-8")
    out = rf.read_series(ws, "work/nav.csv")
    assert out["columns"] == ["date", "nav", "drawdown", "code"]
    assert out["numeric"] == [False, True, True, True]
    assert out["rows"][1][1] == 1.01 and out["rows"][0][0] == "2024-01-01"
    assert out["truncated"] is False


def test_read_series_refuses_paths_outside_the_series_roots(tmp_path):
    from quantman import research_files as rf

    ws = tmp_path / "ws"
    (ws / "work").mkdir(parents=True)
    (ws / "secret.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (ws / "work" / "ok.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (ws / "work" / "x.txt").write_text("a,b\n1,2\n", encoding="utf-8")
    for bad in ("secret.csv", "work/../secret.csv", "work/x.txt", "notes/none.csv"):
        try:
            rf.read_series(ws, bad)
            raise AssertionError(f"{bad} 不该被读出来")
        except rf.FileError as e:
            assert e.status in (404, 422)
    assert rf.read_series(ws, "work/ok.csv")["rows"][0] == [1.0, 2.0]


def test_read_series_rejects_header_only_and_is_truncated_over_cap(tmp_path):
    from quantman import research_files as rf

    ws = tmp_path / "ws"
    (ws / "artifacts").mkdir(parents=True)
    (ws / "artifacts" / "empty.csv").write_text("a,b\n", encoding="utf-8")
    try:
        rf.read_series(ws, "artifacts/empty.csv")
        raise AssertionError("只有表头不该通过")
    except rf.FileError as e:
        assert e.status == 422
    body = "a,b\n" + "\n".join(f"{i},{i * 2}" for i in range(rf.MAX_SERIES_ROWS + 10))
    (ws / "artifacts" / "big.csv").write_text(body, encoding="utf-8")
    out = rf.read_series(ws, "artifacts/big.csv")
    assert len(out["rows"]) == rf.MAX_SERIES_ROWS and out["truncated"] is True


def test_export_endpoint_returns_self_contained_html(tmp_path, monkeypatch):
    from quantman import api

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    ws = tmp_path / "research" / "20261214-000000-demo"
    (ws / "artifacts").mkdir(parents=True)
    (ws / "artifacts" / "report.md").write_text("# 结论先行\n\n1. 年化 12.3%。\n", encoding="utf-8")
    r = api.research_export("20261214-000000-demo")
    body = r.body.decode("utf-8") if isinstance(r.body, bytes) else str(r.body)
    assert "年化 12.3%" in body
    assert "attachment" in r.headers.get("content-disposition", "")
    assert "default-src 'none'" in r.headers.get("content-security-policy", "")


def test_export_endpoint_404_when_no_report(tmp_path, monkeypatch):
    import pytest
    from fastapi import HTTPException

    from quantman import api

    monkeypatch.setattr("quantman.paths.data_root", lambda: tmp_path)
    (tmp_path / "research" / "20261214-000000-empty" / "artifacts").mkdir(parents=True)
    with pytest.raises(HTTPException) as e:
        api.research_export("20261214-000000-empty")
    assert e.value.status_code == 404 and "没有产出研报" in e.value.detail
