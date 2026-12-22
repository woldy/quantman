"""全局文件索引：该看得到的都看得到，不该看、不该删的一样都动不了。

读取面是白名单（与 dashboard 原有的文件读取面同一口径）。这里对赌的是：
  研究运行里的会话记账、事件流、日志、根目录的配置、隐藏文件、符号链接（文件的与目录的）都不索引、不提供下载；
  会话只开放 artifacts/ 与 inputs/；数据区的下载任务目录与密钥文件不开放；任务书只读；
  开源日线与期权按数据集整体删（不拆分片）；在跑的研究不删；删了一律进回收站且能恢复；导入不覆盖同名文件。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from quantman import datasets as DS
from quantman import fileindex as F

WS = "20260101-010101-demo"


def _home(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("QUANTMAN_HOME", str(home))
    monkeypatch.delenv("QUANTMAN_MARKET", raising=False)
    monkeypatch.delenv("QUANTMAN_OPTIONS_DIR", raising=False)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.csv").write_text("a\n", encoding="utf-8")
    ws = home / "research" / WS
    for d in ("artifacts", "notes", "work", "logs", ".hidden"):
        (ws / d).mkdir(parents=True)
    (ws / "artifacts" / "report.md").write_text("# 研报", encoding="utf-8")
    (ws / "artifacts" / "chart.png").write_bytes(b"\x89PNG")
    (ws / "notes" / "n.md").write_text("笔记", encoding="utf-8")
    (ws / "work" / "result.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (ws / "work" / "session.json").write_text("{}", encoding="utf-8")
    (ws / "work" / "stream.jsonl").write_text("{}\n", encoding="utf-8")
    (ws / "work" / "run.log").write_text("log", encoding="utf-8")
    (ws / "work" / ".secret.csv").write_text("x", encoding="utf-8")
    (ws / "work" / "key.pem").write_text("x", encoding="utf-8")
    (ws / "work" / "link.csv").symlink_to(outside / "secret.csv")
    (ws / "work" / "dirlink").symlink_to(outside, target_is_directory=True)
    (ws / "config.yaml").write_text("quantman: {}", encoding="utf-8")
    (ws / "CLAUDE.md").write_text("x", encoding="utf-8")
    (ws / "attestations.json").write_text("{}", encoding="utf-8")
    (ws / "logs" / "l.log").write_text("x", encoding="utf-8")
    (ws / ".hidden" / "x.csv").write_text("x", encoding="utf-8")
    s1 = home / "workspace" / "s1"
    for d in ("artifacts", "inputs", "notes"):
        (s1 / d).mkdir(parents=True)
    (s1 / "artifacts" / "out.md").write_text("交付", encoding="utf-8")
    (s1 / "inputs" / "up.csv").write_text("a\n1\n", encoding="utf-8")
    (s1 / "notes" / "x.md").write_text("x", encoding="utf-8")
    (s1 / "state.json").write_text("{}", encoding="utf-8")
    (home / "workspace" / "s2").mkdir()
    data = home / "data"
    (data / "open" / "cn_index" / "1d").mkdir(parents=True)
    (data / "options").mkdir()
    (data / "jobs").mkdir()
    (data / "uploads").mkdir()
    (data / "open" / "cn_index" / "1d" / "2024.parquet").write_bytes(b"PAR1")
    (data / "options" / "opt_daily.parquet").write_bytes(b"PAR1")
    (data / "jobs" / "a.yaml").write_text("id: a\n", encoding="utf-8")
    (data / "uploads" / "u.csv").write_text("a\n1\n", encoding="utf-8")
    (data / "config.yaml").write_text("quantman: {}", encoding="utf-8")
    (data / ".env").write_text("X=1", encoding="utf-8")
    (data / "server.key").write_text("x", encoding="utf-8")
    (home / "tasks").mkdir()
    (home / "tasks" / "t.md").write_text("任务书", encoding="utf-8")
    return home


def _paths(home: Path, area: str) -> set[str]:
    return {e["path"] for e in F.index(home, area)["items"]}


def test_index_shows_exactly_the_whitelisted_locations(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    assert _paths(home, "research") == {f"{WS}/artifacts/report.md", f"{WS}/artifacts/chart.png", f"{WS}/notes/n.md",
                                         f"{WS}/work/result.csv", f"{WS}/attestations.json"}
    assert _paths(home, "sessions") == {"s1/artifacts/out.md", "s1/inputs/up.csv"}, "会话只开放 artifacts 与 inputs"
    assert _paths(home, "data") == {"open/cn_index/1d/2024.parquet", "options/opt_daily.parquet", "uploads/u.csv"}
    assert _paths(home, "tasks") == {"t.md"}
    why = {e["path"]: (e["deletable"], e["why"]) for e in F.index(home, "data")["items"]}
    assert why["open/cn_index/1d/2024.parquet"] == (False, "开源日线与期权按数据集整体删（quantman data remove），不拆分片")
    assert why["options/opt_daily.parquet"][0] is True and why["uploads/u.csv"][0] is True
    assert F.index(home, "tasks")["items"][0]["deletable"] is False and "只读" in F.index(home, "tasks")["items"][0]["why"]
    entry = next(e for e in F.index(home, "research")["items"] if e["path"].endswith("result.csv"))
    assert entry["ws"] == WS and entry["group"] == "work" and entry["ext"] == "csv" and entry["size"] == 8 and entry["mtime"]
    with pytest.raises(F.FileError, match="没有这个区域"):
        F.index(home, "etc")


def test_list_filters_sorts_and_pages(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    every = F.list_files(home, limit=1000)
    assert every["total"] == 11 and every["truncated"] == [] and every["indexed_bytes"] > 0
    assert {e["path"] for e in F.list_files(home, q="CSV", limit=50)["items"]} == {
        e["path"] for e in every["items"] if "csv" in e["path"].lower()}, "关键字不分大小写"
    by_ext = F.list_files(home, ext=".md", limit=50)
    assert by_ext["total"] == 4 and {e["ext"] for e in by_ext["items"]} == {"md"}, "扩展名带不带点都认"
    assert {e["area"] for e in F.list_files(home, area="sessions", limit=50)["items"]} == {"sessions"}
    assert {e["group"] for e in F.list_files(home, ws=WS, group="artifacts", limit=50)["items"]} == {"artifacts"}
    biggest = F.list_files(home, sort="size", limit=3)["items"]
    assert [e["size"] for e in biggest] == sorted((e["size"] for e in every["items"]), reverse=True)[:3]
    by_name = [e["path"] for e in sorted(every["items"], key=lambda e: (e["name"], e["path"]))]
    assert [e["path"] for e in F.list_files(home, sort="name", limit=1000)["items"]] == by_name, "按文件名排（不是整条路径）"
    page = F.list_files(home, limit=4, offset=4, sort="name")
    assert page["total"] == 11 and len(page["items"]) == 4 and page["offset"] == 4
    assert page["items"][0]["path"] == by_name[4]
    assert F.list_files(home, q="不存在的关键字")["total"] == 0
    with pytest.raises(F.FileError, match="sort"):
        F.list_files(home, sort="color")


def test_usage_sums_each_area_and_names_the_biggest(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    (home / "research" / WS / "artifacts" / "big.bin").write_bytes(b"x" * 5000)
    got = F.usage(home, top=2)
    assert got["areas"]["tasks"] == {"label": "任务书", "files": 1, "bytes": len("任务书".encode()), "truncated": False}
    assert got["areas"]["research"]["files"] == 6 and got["areas"]["research"]["bytes"] > 5000
    assert got["areas"]["sessions"]["bytes"] == len("交付".encode()) + len(b"a\n1\n")
    assert [w["ws"] for w in got["biggest_workspaces"]] == [WS, "s1"] and got["biggest_workspaces"][0]["bytes"] > 5000
    assert got["biggest_files"][0]["path"] == f"{WS}/artifacts/big.bin" and len(got["biggest_files"]) == 2


def test_truncation_is_reported_not_hidden(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    monkeypatch.setattr(F, "MAX_PER_AREA", 3)
    block = F.index(home, "research")
    assert block["count"] == 3 and block["truncated"] is True
    assert F.list_files(home, area="research")["truncated"] == ["research"]


@pytest.mark.parametrize("area", ["research", "sessions", "data", "tasks"])
def test_resolve_accepts_whitelisted_files(tmp_path, monkeypatch, area):
    home = _home(tmp_path, monkeypatch)
    for e in F.index(home, area)["items"]:
        got = F.resolve(home, area, e["path"])
        assert got.is_file() and got.is_relative_to(home)


@pytest.mark.parametrize(("area", "rel", "needle"), [
    ("research", "../config.yaml", "路径不对"), ("research", "", "路径不对"), ("research", WS, "只开放"),
    ("research", f"{WS}/config.yaml", "只开放"), ("research", f"{WS}/CLAUDE.md", "只开放"),
    ("research", f"{WS}/work/session.json", "数据文件"), ("research", f"{WS}/work/stream.jsonl", "数据文件"),
    ("research", f"{WS}/work/run.log", "数据文件"), ("research", f"{WS}/work/.secret.csv", "路径不对"),
    ("research", f"{WS}/work/key.pem", "数据文件"), ("research", f"{WS}/logs/l.log", "只开放"),
    ("research", f"{WS}/.hidden/x.csv", "路径不对"), ("research", f"{WS}/work/link.csv", "符号链接"),
    ("research", f"{WS}/work/dirlink/secret.csv", "符号链接"), ("research", f"{WS}/work/nope.csv", "没有这个文件"),
    ("research", "other/artifacts/x.md", "没有这个文件"), ("research", "research/../config.yaml", "路径不对"),
    ("sessions", "s1/state.json", "只开放"), ("sessions", "s1/notes/x.md", "只开放"), ("sessions", "s1/inputs/../../config.yaml", "路径不对"),
    ("data", "jobs/a.yaml", "不开放"), ("data", ".env", "路径不对"), ("data", "config.yaml", "不开放"),
    ("data", "server.key", "不开放"), ("tasks", "../config.yaml", "路径不对"), ("etc", "x", "没有这个区域"),
    ("data", "open/cn_index/1d/2024.parquet/../../x", "路径不对"), ("data", "uploads\\u.csv", "路径不对"),
])
def test_resolve_refuses_everything_else(tmp_path, monkeypatch, area, rel, needle):
    home = _home(tmp_path, monkeypatch)
    with pytest.raises(F.FileError, match=needle):
        F.resolve(home, area, rel)


def test_delete_goes_through_the_trash_and_refuses_what_it_must(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    rec = F.delete(home, [{"area": "research", "path": f"{WS}/work/result.csv"},
                          {"area": "sessions", "path": "s1/inputs/up.csv"},
                          {"area": "data", "path": "uploads/u.csv"},
                          {"area": "data", "path": "options/opt_daily.parquet"},
                          {"area": "tasks", "path": "t.md"},
                          {"area": "data", "path": "open/cn_index/1d/2024.parquet"},
                          {"area": "research", "path": f"{WS}/config.yaml"},
                          {"area": "research", "path": f"{WS}/work/link.csv"},
                          {"area": "nope", "path": "x"}])
    moved = {(m["area"], m["path"]): m["trash"] for m in rec["moved"]}
    assert set(moved) == {("research", f"{WS}/work/result.csv"), ("sessions", "s1/inputs/up.csv"),
                          ("data", "uploads/u.csv"), ("data", "options/opt_daily.parquet")}
    assert moved[("data", "uploads/u.csv")].startswith("data/") and moved[("research", f"{WS}/work/result.csv")].startswith("research/")
    refused = {(r["area"], r["path"]): r["reason"] for r in rec["refused"]}
    assert "只读" in refused[("tasks", "t.md")] and "整体删" in refused[("data", "open/cn_index/1d/2024.parquet")]
    assert "只开放" in refused[("research", f"{WS}/config.yaml")] and "符号链接" in refused[("research", f"{WS}/work/link.csv")]
    assert "没有这个区域" in refused[("nope", "x")]
    assert not (home / "research" / WS / "work" / "result.csv").exists() and (home / "research" / WS / "attestations.json").exists()
    items = {m["id"]: m for m in F.trash_list(home)}
    assert set(items) == set(moved.values())
    back = F.restore(home, moved[("research", f"{WS}/work/result.csv")])
    assert back == home / "research" / WS / "work" / "result.csv" and back.read_text(encoding="utf-8") == "a,b\n1,2\n"
    assert F.trash_list(home) and moved[("research", f"{WS}/work/result.csv")] not in {m["id"] for m in F.trash_list(home)}
    (home / "research" / WS / "work" / "again.csv").write_text("x", encoding="utf-8")
    entry = F.delete(home, [{"area": "research", "path": f"{WS}/work/again.csv"}])["moved"][0]["trash"]
    (home / "research" / WS / "work" / "again.csv").write_text("原处被别的文件占了", encoding="utf-8")
    with pytest.raises(F.FileError, match="已经有东西"):                  # 恢复不覆盖原处的东西
        F.restore(home, entry)
    assert (home / "research" / WS / "work" / "again.csv").read_text(encoding="utf-8") == "原处被别的文件占了"


def test_a_running_research_is_never_deleted_from(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    monkeypatch.setattr(F, "_research_running", lambda slug: slug == WS)
    rec = F.delete(home, [{"area": "research", "path": f"{WS}/work/result.csv"}])
    assert rec["moved"] == [] and "还在跑" in rec["refused"][0]["reason"]
    assert (home / "research" / WS / "work" / "result.csv").exists()


def test_upload_lands_in_the_data_area_and_refuses_bad_names_and_overwrites(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    got = F.upload(home, "../../etc/evil.csv", b"time,code\n2024-01-01,A\n")
    assert got["path"] == "uploads/evil.csv" and got["deletable"] is True and got["ext"] == "csv"
    assert (home / "data" / "uploads" / "evil.csv").read_bytes() == b"time,code\n2024-01-01,A\n"
    assert "uploads/evil.csv" in _paths(home, "data") and DS.locate(home, "file:uploads/evil.csv").is_file()
    for name, needle in (("evil.csv", "不覆盖"), (".hidden.csv", "文件名不行"), ("x.exe", "只收这些格式"),
                         ("config.yaml", "文件名不行"), ("", "文件名不行")):
        with pytest.raises(F.FileError, match=needle):
            F.upload(home, name, b"a\n")
    with pytest.raises(F.FileError, match="空的"):
        F.upload(home, "empty.csv", b"")
    monkeypatch.setattr(F, "MAX_UPLOAD_BYTES", 4)
    with pytest.raises(F.FileError, match="太大"):
        F.upload(home, "big.csv", b"12345")
    assert not list((home / "data" / "uploads").glob("*.part"))


def test_trash_list_shows_the_legacy_research_trash_but_cannot_restore_it(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    (home / "research" / ".trash" / "20260101-000000-old-run").mkdir(parents=True)
    (home / "research" / ".trash" / "20260101-000000-old-run" / "x.md").write_text("x", encoding="utf-8")
    rows = F.trash_list(home)
    assert [(r["id"], r["legacy"]) for r in rows] == [("research-legacy/20260101-000000-old-run", True)]
    with pytest.raises(F.FileError, match="旧式回收站"):
        F.restore(home, "research-legacy/20260101-000000-old-run")
    with pytest.raises(F.FileError, match="旧式回收站"):
        F.purge(home, "research-legacy/20260101-000000-old-run")
    (home / "research" / WS / "work" / "gone.csv").write_text("x", encoding="utf-8")
    entry = F.delete(home, [{"area": "research", "path": f"{WS}/work/gone.csv"}])["moved"][0]["trash"]
    assert cli_purge_preview(home, entry) == 0 and entry in {m["id"] for m in F.trash_list(home)}, "不带 --yes 只预演"
    assert cli_purge(home, entry) == 0
    assert entry not in {m["id"] for m in F.trash_list(home)}, "--yes 之后真的删掉"
    with pytest.raises(F.FileError, match="没有"):
        F.purge(home, entry)
    with pytest.raises(F.FileError, match="没有"):
        F.restore(home, "data/20260101-000000-nope")


def cli_purge(home: Path, entry: str) -> int:
    from quantman import cli

    return cli.main(["files", "purge", entry, "--yes", "--home", str(home)])


def cli_purge_preview(home: Path, entry: str) -> int:
    from quantman import cli

    return cli.main(["files", "purge", entry, "--home", str(home)])


def test_cli_files_commands(tmp_path, monkeypatch, capsys):
    from quantman import cli

    home = _home(tmp_path, monkeypatch)
    h = ["--home", str(home)]
    rc = cli.main(["files", "list", "--area", "research", "--json", *h])
    listed = json.loads(capsys.readouterr().out)
    assert rc == 0 and listed["total"] == 5 and {e["ws"] for e in listed["items"]} == {WS}
    rc = cli.main(["files", "list", "--q", "csv", *h])
    out = capsys.readouterr().out
    assert rc == 0 and "[研究产物]" in out and "session.json" not in out and "共 3 条" in out
    rc = cli.main(["files", "usage", *h])
    out = capsys.readouterr().out
    assert rc == 0 and "研究产物" in out and "最大的工作区" in out
    rc = cli.main(["files", "delete", "--item", "research", f"{WS}/work/result.csv", "--item", "tasks", "t.md", *h])
    out = capsys.readouterr().out
    assert rc == 1 and "已移进回收站：[research]" in out and "没删：[tasks] t.md" in out
    trash_id = next(m["id"] for m in F.trash_list(home))
    rc = cli.main(["files", "restore", trash_id, *h])
    assert rc == 0 and "已恢复到" in capsys.readouterr().out
    rc = cli.main(["files", "trash", *h])
    assert rc == 0 and "回收站是空的" in capsys.readouterr().out
    src = tmp_path / "in.csv"
    src.write_text("a\n1\n", encoding="utf-8")
    rc = cli.main(["files", "import", str(src), "--name", "mine.csv", *h])
    assert rc == 0 and "data/uploads/mine.csv" in capsys.readouterr().out
    assert cli.main(["files", "import", str(tmp_path / "nope.csv"), *h]) == 2
    rc = cli.main(["files", "delete", "--item", "research", f"{WS}/config.yaml", *h])
    assert rc == 1 and "只开放" in capsys.readouterr().out


def test_catalog_formats_match_the_dataset_catalog():
    """fileindex 不 import 数值栈：CATALOG_FORMATS 必须与 lab.datasets.FILE_SUFFIXES 同值（import 的成功提示靠它）。"""
    pytest.importorskip("pyarrow")
    from quantman.lab import datasets as LD

    assert F.CATALOG_FORMATS == frozenset(LD.FILE_SUFFIXES)


def test_delete_of_a_missing_file_says_so_before_the_whitelist(tmp_path, monkeypatch):
    """2026-12-22 净室实测（D1-11）：不存在的路径此前报的是白名单理由（「研究产物只开放 artifacts、notes、work…」）；
    文件在、只是不开放的，理由照旧。"""
    home = _home(tmp_path, monkeypatch)
    rec = F.delete(home, [{"area": "research", "path": "nope/x.csv"},
                          {"area": "research", "path": f"{WS}/work/gone.csv"},
                          {"area": "sessions", "path": "s9/artifacts/x.md"},
                          {"area": "research", "path": f"{WS}/config.yaml"},
                          {"area": "research", "path": f"{WS}/work/link.csv"}])
    why = {(r["area"], r["path"]): r["reason"] for r in rec["refused"]}
    assert rec["moved"] == []
    for key in (("research", "nope/x.csv"), ("research", f"{WS}/work/gone.csv"), ("sessions", "s9/artifacts/x.md")):
        assert "没有这个文件" in why[key], key
    assert "只开放" in why[("research", f"{WS}/config.yaml")], "文件在、只是不开放：理由不变"
    assert "符号链接" in why[("research", f"{WS}/work/link.csv")], "符号链接照旧由 resolve 点名"


def test_cli_files_import_is_honest_about_the_catalog_and_purge_names_a_missing_entry(tmp_path, monkeypatch, capsys):
    """2026-12-22 净室实测（D1-9 / D1-12）：import 非 CSV / parquet 也说「会出现在总目录」（实际不出现）；
    purge 不存在的条目也说「预演会真的删掉」。"""
    from quantman import cli

    home = _home(tmp_path, monkeypatch)
    h = ["--home", str(home)]
    txt = tmp_path / "notes.txt"
    txt.write_text("hello", encoding="utf-8")
    assert cli.main(["files", "import", str(txt), *h]) == 0
    out = capsys.readouterr().out
    assert "data/uploads/notes.txt" in out and "不会出现在数据集总目录" in out and "file:uploads/notes.txt" not in out
    csv = tmp_path / "ok.csv"
    csv.write_text("time,code,close", encoding="utf-8")
    assert cli.main(["files", "import", str(csv), *h]) == 0
    assert "file:uploads/ok.csv" in capsys.readouterr().out, "CSV 照旧说明会进总目录"
    assert cli.main(["files", "purge", "research/nope", *h]) == 2
    assert "回收站里没有这个条目：research/nope" in capsys.readouterr().err
    assert cli.main(["files", "list", "--limit", "0", *h]) == 2 and "正整数" in capsys.readouterr().err
