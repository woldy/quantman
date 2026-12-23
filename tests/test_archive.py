"""研究工作区归档：只按可判定的规则动手，默认预演，绝不真删。"""
from __future__ import annotations

import json
import os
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


def test_list_gate_column_reads_the_recorded_verdict(tmp_path):
    """archive list 的门禁列与 gate check / sessions 读同一份裁决（verdict.json 的键是 verdict: pass | fail）。

    此前读的是文件里并不存在的 passed 键：所有研究都显示「不通过」，而同一时刻 gate check 与 sessions 都是「通过」
    （2026-12-24 终验复验 F2-cli-N1）。没落盘裁决的研究照实留空。"""
    _mk(tmp_path, "2026-12-01-pass", "2026-12-01T00:00:00+0800")
    (tmp_path / "research" / "2026-12-01-pass" / "work" / "verdict.json").write_text(
        json.dumps({"verdict": "pass", "at": "2026-12-01T00:01:00+0800", "gates": [{"gate": "g", "passed": True}]}), encoding="utf-8")
    _mk(tmp_path, "2026-12-02-fail", "2026-12-02T00:00:00+0800")
    (tmp_path / "research" / "2026-12-02-fail" / "work" / "verdict.json").write_text(
        json.dumps({"verdict": "fail", "at": "2026-12-02T00:01:00+0800", "gates": [{"gate": "numbers", "passed": False}]}), encoding="utf-8")
    _mk(tmp_path, "2026-12-03-none", "2026-12-03T00:00:00+0800")
    got = {x.slug: x.verdict for x in arch.items(tmp_path / "research")}
    assert got == {"2026-12-01-pass": "通过", "2026-12-02-fail": "不通过", "2026-12-03-none": ""}, got


def test_workspace_without_started_at_is_never_archived(tmp_path):
    """手工建的工作区没有开始时间——不知道多老，就不动它。"""
    ws = tmp_path / "research" / "handmade"
    (ws / "work").mkdir(parents=True)
    _mk(tmp_path, "2026-01-01-old", "2026-01-01T00:00:00+0800")
    planned = arch.plan(tmp_path / "research", keep=0, older_than_days=0, now=_ts("2026-12-14T00:00:00+0800"))
    acts = {x.slug: x.action for x in planned}  # noqa: F841 — 调试时看分布
    assert acts["handmade"] == "keep" and acts["2026-01-01-old"] == "archive"


# ------------------------------------------------------------------ 导出与释放：归档只搬不删，磁盘靠 export → purge
def _archived_ws(research: Path, slug: str, files: dict[str, str]) -> Path:
    d = research / ".archive" / "20260101-000000" / slug
    for rel, body in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return d


def test_export_then_purge_only_deletes_what_matches_an_export(tmp_path, capsys):
    from quantman import archive as arch
    from quantman.cli import main

    research = tmp_path / "research"
    a = _archived_ws(research, "20260101-000000-a", {"artifacts/report.md": "# A\n", "work/x.json": "{}"})
    b = _archived_ws(research, "20260101-000000-b", {"artifacts/report.md": "# B\n"})
    _archived_ws(research, "20260101-000000-c", {"artifacts/report.md": "# C\n"})
    out = tmp_path / "cold"
    res = arch.export_all(research, out)
    assert len(res) == 3 and all(Path(x["archive"]).is_file() and Path(x["manifest"]).is_file() for x in res)
    assert Path(res[0]["archive"] + ".sha256").is_file()
    # 导出之后 b 被改过：它的清单对不上，不许删
    (b / "artifacts" / "report.md").write_text("# B 改过\n", encoding="utf-8")
    # c 的导出包被拿走了
    c_pkg = next(x for x in res if "000000-c" in x["archive"])
    Path(c_pkg["archive"]).unlink()
    plan = arch.purge_plan(research, out)
    by = {x["slug"]: x for x in plan}
    assert by[a.name]["ok"] and not by[b.name]["ok"] and "变过" in by[b.name]["why"] and "不在了" in by["20260101-000000-c"]["why"]
    dry = arch.purge(research, out, plan)
    assert dry["dry_run"] and dry["would_delete"] == [a.name] and a.is_dir() and b.is_dir(), "不带 apply 一律只预演"
    done = arch.purge(research, out, plan, apply=True)
    assert done["deleted"] == [a.name] and not a.exists() and b.is_dir(), "只删导出核对得上的那一个"
    assert (out / Path(res[0]["archive"]).name).is_file(), "导出包保留"
    # 命令行：--apply 不带 --yes 只预演
    capsys.readouterr()
    rc = main(["archive", "purge", "--home", str(tmp_path), "--out", str(out), "--apply"])
    assert rc == 0 and "必须与 --yes" in capsys.readouterr().err
    rc = main(["archive", "export", "--home", str(tmp_path), "--out", str(out)])
    assert rc == 0 and "共 2 个" in capsys.readouterr().out


def _members(tgz: Path) -> list[str]:
    import tarfile

    with tarfile.open(tgz) as tf:
        return [m.name for m in tf.getmembers() if m.isfile() or m.issym()]


def test_export_leaves_out_secrets_yaml_at_every_depth(tmp_path, capsys):
    """导出包缺省不带密钥文件——按文件名在整个工作区里认（此前只剔除顶层那一份，`work/secrets.yaml` 照常进包）。
    清单 ``excluded`` 记相对路径；释放前的核对同样跳过它们；``--include-secrets`` 才带。"""
    from quantman import archive as arch
    from quantman.cli import main

    research = tmp_path / "research"
    a = _archived_ws(research, "20260101-000000-a", {
        "artifacts/report.md": "# A\n", "secrets.yaml": "top: 1\n", "work/secrets.yaml": "nested: 1\n",
        "work/deep/x/secrets.yaml": "deeper: 1\n", "work/notes.md": "留下\n", "work/keep/secrets.yaml.bak": "名字相近，不是密钥文件\n"})
    (a / "work" / "link").mkdir()
    try:
        os.symlink("/etc/passwd", a / "work" / "link" / "secrets.yaml")
    except (OSError, NotImplementedError):      # 建不了符号链接的平台：这一项不测
        pass
    excluded = [str(Path(x)) for x in ("secrets.yaml", "work/deep/x/secrets.yaml", "work/secrets.yaml")]
    if (a / "work" / "link" / "secrets.yaml").is_symlink():
        excluded.append(str(Path("work/link/secrets.yaml")))
    out = tmp_path / "cold"
    (res,) = arch.export_all(research, out)
    names = _members(Path(res["archive"]))
    leaked = [n for n in names if n.rpartition("/")[2] == "secrets.yaml"]
    assert leaked == [], f"密钥文件不进包（任意层级、符号链接也一样）：{leaked}"
    kept = {str(Path(x)) for x in ("artifacts/report.md", "work/notes.md", "work/keep/secrets.yaml.bak")}
    assert {str(Path(n).relative_to(a.name)) for n in names} == kept, "别的文件照常带，名字相近的 secrets.yaml.bak 也带"
    assert res["excluded"] == sorted(excluded) and res["files"] == len(kept), "清单点名没带的每一个（相对路径），文件数只算带走的"
    manifest = json.loads(Path(res["manifest"]).read_text(encoding="utf-8"))
    assert manifest["excluded"] == sorted(excluded) and set(manifest["files"]) == kept
    assert arch.purge_plan(research, out)[0]["ok"], "核对时同样跳过它们：导出之后没改过就核对得上"
    capsys.readouterr()
    assert main(["archive", "export", "--home", str(tmp_path), "--out", str(out)]) == 0
    assert "没打包各工作区的 secrets.yaml" in capsys.readouterr().out
    with_secrets = arch.export(a, out, when="20990101-000000", include_secrets=True)
    names = _members(Path(with_secrets["archive"]))
    assert with_secrets["excluded"] == [] and len([n for n in names if n.endswith("secrets.yaml")]) == len(excluded), "要带才带"
