"""回收站与数据集目录：删了能恢复、目录说实话、不该动的动不了。

对赌的是：删除一律先经回收站且留得下「从哪删的」；原处有东西时不覆盖；顶梁柱目录不整个删、数据根外的东西删不了；
数据集 id 只按白名单规则定位（路径穿越、任务目录、数据中枢、符号链接一律拒绝）；正被下载任务写着的数据集不删；
一个坏文件不拖垮整张目录；目录里不出现任何一台机器的绝对路径。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("pyarrow")

from quantman import datajobs as J  # noqa: E402
from quantman import datasets as DS  # noqa: E402
from quantman import trash as T  # noqa: E402
from quantman.lab import datasets as LD  # noqa: E402


def _home(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("QUANTMAN_HOME", str(home))
    monkeypatch.delenv("QUANTMAN_MARKET", raising=False)
    monkeypatch.delenv("QUANTMAN_OPTIONS_DIR", raising=False)
    return home


def _data(home: Path) -> None:
    d = home / "data"
    (d / "open" / "cn_index" / "1d").mkdir(parents=True)
    (d / "open" / "cn_stock" / "1d").mkdir(parents=True)
    (d / "options").mkdir(parents=True)
    (d / "sub" / "deeper").mkdir(parents=True)
    (d / "jobs").mkdir(parents=True)
    (d / ".hidden").mkdir()
    fresh = pd.bdate_range("2024-01-22", periods=8, tz="Asia/Shanghai")            # 000300.SH：01-22 ~ 01-31
    lagging = pd.bdate_range("2024-01-01", periods=3, tz="Asia/Shanghai")           # 000905.SH：只到 01-03（掉队）
    frame = pd.DataFrame({"time": list(fresh) + list(lagging), "code": ["000300.SH"] * 8 + ["000905.SH"] * 3,
                          "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1, "amount": 1.0})
    frame.to_parquet(d / "open" / "cn_index" / "1d" / "2024.parquet", index=False)
    frame.to_parquet(d / "open" / "cn_index" / "1d" / "2023.parquet", index=False)      # 另一年分片（内容重复，只为看 years）
    (d / "open" / "cn_stock" / "1d" / "x.txt").write_text("不是 parquet", encoding="utf-8")
    pd.DataFrame({"trade_date": ["20240101", "20240102"], "ts_code": ["10000001.SH", "10000002.SH"],
                  "exchange": ["SSE", "SZSE"], "close": [1.0, 2.0]}).to_parquet(d / "options" / "opt_daily.parquet", index=False)
    (d / "sub" / "my.csv").write_text("time,code,close\n2024-01-01,A,1\n2024-01-02,B,\n", encoding="utf-8")
    (d / "sub" / "deeper" / "notes.md").write_text("不列的扩展名", encoding="utf-8")
    (d / "panel.parquet").write_bytes(frame.to_parquet(index=False))                     # 缓存
    (d / "broken.parquet").write_bytes(b"not a parquet file at all")                     # 坏文件
    (d / "jobs" / "x.yaml").write_text("id: x\n", encoding="utf-8")
    (d / "jobs" / "note.csv").write_text("a,b\n1,2\n", encoding="utf-8")          # 在任务目录里：即便扩展名对也不是用户文件
    (d / ".hidden" / "secret.csv").write_text("a,b\n1,2\n", encoding="utf-8")


# ───────── 回收站 ─────────
def test_trash_roundtrip_keeps_where_it_came_from(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    _data(home)
    target = home / "data" / "sub" / "my.csv"
    item = T.put(home, "data", target, rel="data/sub/my.csv")
    assert not target.exists() and item["original"] == "data/sub/my.csv" and item["kind"] == "file" and item["size"] > 0
    assert T.list_items(home, "data") == [item] and T.list_items(home, "files") == []
    back = T.restore(home, item["id"])
    assert back == target and target.read_text(encoding="utf-8").startswith("time,code")
    assert T.list_items(home) == [] and not (home / ".trash" / "data" / item["id"].split("/")[1]).exists()
    # 原处已经有东西：不覆盖
    T.put(home, "data", target, rel="data/sub/my.csv")
    target.write_text("新的", encoding="utf-8")
    with pytest.raises(T.TrashError, match="已经有东西"):
        T.restore(home, T.list_items(home, "data")[0]["id"])
    assert target.read_text(encoding="utf-8") == "新的" and len(T.list_items(home, "data")) == 1
    assert T.purge(home, T.list_items(home, "data")[0]["id"]) > 0 and T.list_items(home) == []


def test_trash_refuses_what_it_must_not_touch(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    _data(home)
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    (home / "research").mkdir()
    for target, needle in ((home / "data", "顶梁柱"), (home / "research", "顶梁柱"), (outside, "不在数据根里"),
                           (home / "data" / "nope.csv", "不存在")):
        with pytest.raises(T.TrashError, match=needle):
            T.put(home, "data", target, rel=str(target))
    link = home / "data" / "sub" / "link.csv"
    os.symlink(outside, link)
    with pytest.raises(T.TrashError, match="符号链接"):
        T.put(home, "data", link, rel="data/sub/link.csv")
    assert outside.exists() and link.is_symlink()
    with pytest.raises(T.TrashError, match="区域名"):
        T.put(home, "../x", home / "data" / "sub" / "my.csv", rel="data/sub/my.csv")
    with pytest.raises(T.TrashError, match="编号不对"):
        T.restore(home, "data/../../escape")
    with pytest.raises(T.TrashError, match="没有"):
        T.restore(home, "data/20260101-000000-nope")


# ───────── 目录（数值侧） ─────────
def test_catalog_lists_three_kinds_of_data_without_machine_paths(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    _data(home)
    rec = LD.catalog({}, tmp_path)
    by_id = {d["id"]: d for d in rec["datasets"]}
    assert set(by_id) == {"open:cn_index", "options:opt_daily", "file:sub/my.csv", "file:panel.parquet"}, by_id.keys()
    assert rec["counts"] == {"open": 1, "options": 1, "file": 1, "cache": 1}
    idx = by_id["open:cn_index"]
    assert idx["rows"] == 22 and idx["codes"] == 2 and idx["range"] == ["2024-01-01", "2024-01-31"]
    assert idx["years"] == ["2023", "2024"] and idx["columns"][:2] == ["time", "code"] and idx["deletable"] is True
    assert idx["stale_codes"] == 1 and idx["stale_examples"] == ["000905.SH"], "000905.SH 只到 01-03：是掉队的那个"
    opt = by_id["options:opt_daily"]
    assert opt["rows"] == 2 and opt["range"] == ["2024-01-01", "2024-01-02"] and opt["codes"] == 2 and opt["by_exchange"] == {"SSE": 1, "SZSE": 1}
    csv = by_id["file:sub/my.csv"]
    assert csv["rows"] == 2 and csv["codes"] == 2 and csv["columns"] == ["time", "code", "close"] and csv["kind"] == "file"
    assert by_id["file:panel.parquet"]["kind"] == "cache" and "缓存" in by_id["file:panel.parquet"]["note"]
    assert [e["path"] for e in rec["errors"]] == ["data/broken.parquet"], "坏文件点名，不拖垮整张表"
    dumped = json.dumps(rec, ensure_ascii=False, default=str)
    assert str(tmp_path) not in dumped and str(home) not in dumped, "目录里不出现任何一台机器的绝对路径"
    assert not any("jobs" in d["id"] or "jobs" in d["path"] for d in rec["datasets"]), "下载任务目录不是数据，不列"
    assert ".hidden" not in dumped and "secret.csv" not in dumped and "notes.md" not in dumped and "x.txt" not in dumped


def test_detail_head_types_and_per_code_and_audit(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    _data(home)
    rec = LD.detail({"id": "open:cn_index", "rows": 2}, tmp_path)
    assert [r["code"] for r in rec["head"]] == ["000300.SH", "000300.SH"] and len(rec["head"]) == 2
    assert rec["types"]["close"].startswith("float") or "double" in rec["types"]["close"]
    assert [r["code"] for r in rec["per_code"]] == ["000905.SH", "000300.SH"], "掉队的排在前面"
    assert rec["per_code"][0] == {"code": "000905.SH", "first": "2024-01-01", "last": "2024-01-03", "rows": 6}
    assert rec["per_code"][1] == {"code": "000300.SH", "first": "2024-01-22", "last": "2024-01-31", "rows": 16}
    csv = LD.detail({"id": "file:sub/my.csv", "rows": 10}, tmp_path)
    assert csv["head"][1]["close"] is None and csv["nulls"] == {"close": 0.5}
    assert [(r["code"], r["rows"]) for r in csv["per_code"]] == [("A", 1), ("B", 1)], "有时间和代码列的文件也给出逐代码覆盖"
    got = LD.audit({"id": "open:cn_index"}, tmp_path)
    assert got["dataset"] == "open:cn_index" and got["rows"] == 22 and got["codes"] == 2
    assert got["summary"]["duplicate_rows"] == 22, "两年分片内容相同：重复入库要被点名"
    with pytest.raises(LD.LabError, match="没有数据集"):
        LD.detail({"id": "open:nope"}, tmp_path)
    monkeypatch.setattr(LD, "_hub_entry", lambda: {"id": "hub:market", "kind": "hub", "deletable": False, "note": "只读"})
    assert [d["id"] for d in LD.catalog({}, tmp_path)["datasets"]][-1] == "hub:market"
    with pytest.raises(LD.LabError, match="不能对它做这个操作"):
        LD.audit({"id": "hub:market"}, tmp_path)
    for bad in ("file:../config.yaml", "file:jobs/x.yaml", "open:../../etc", "", "hub:market", "file:.hidden/secret.csv"):
        with pytest.raises(LD.LabError):
            LD.detail({"id": bad}, tmp_path)


# ───────── 目录（主包这一侧） ─────────
def test_main_side_catalog_merges_jobs_and_trash_and_survives_a_missing_lab(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    _data(home)
    J.add(home, {"id": "a", "source": "open", "market": "cn_index", "codes": ["000300.SH"], "start": "2024-01-01"})
    rec = DS.catalog(home)
    assert rec["available"] is True and [d["id"] for d in rec["datasets"]][:1] == ["open:cn_index"]
    assert [j["id"] for j in rec["jobs"]] == ["a", "x"] and rec["trash"] == [], "任务文件 x.yaml 是夹具放的坏文件，如实列为坏了"

    class Down(Exception):
        pass

    def no_lab(*_a, **_k):
        from quantman.lab import LabUnavailable

        raise LabUnavailable("没有带 numpy / pandas 的解释器")

    from quantman import lab

    monkeypatch.setattr(lab.runtime, "run", no_lab)
    rec = DS.catalog(home)
    assert rec["available"] is False and rec["datasets"] == [] and "数值解释器" in rec["reason"]
    assert [j["id"] for j in rec["jobs"]] == ["a", "x"], "没有数值栈，下载任务与回收站照常看得见"
    with pytest.raises(DS.DatasetError, match="没有数值解释器"):
        DS.detail(home, "open:cn_index")


def test_locate_follows_whitelists_only(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    _data(home)
    assert DS.locate(home, "open:cn_index") == home / "data" / "open" / "cn_index"
    assert DS.locate(home, "options:opt_daily") == home / "data" / "options" / "opt_daily.parquet"
    assert DS.locate(home, "file:sub/my.csv") == home / "data" / "sub" / "my.csv"
    for bad in ("hub:market", "file:../config.yaml", "file:/etc/passwd", "file:jobs/x.yaml", "file:open/cn_index",
                "file:sub/../../config.yaml", "file:.hidden/secret.csv", "file:sub\\my.csv", "open:../x", "open:cn_index/../x",
                "file:jobs/note.csv", "file:open/cn_index/1d/2024.parquet", "file:options/opt_daily.parquet",
                "options:../opt_daily", "options:opt_daily.parquet", "file:sub/notes.md", "file:", "file:sub/my.csv\x00",
                "open:", "file:nope.csv"):
        with pytest.raises(DS.DatasetError):
            DS.locate(home, bad)
    link = home / "data" / "sub" / "outside.parquet"
    link.symlink_to(tmp_path / "outside.parquet")
    (tmp_path / "outside.parquet").write_bytes(b"x")
    with pytest.raises(DS.DatasetError, match="找不到"):                  # 符号链接不算数据集
        DS.locate(home, "file:sub/outside.parquet")
    (tmp_path / "outside_dir").mkdir()
    (tmp_path / "outside_dir" / "x.csv").write_text("a\n1\n", encoding="utf-8")
    (home / "data" / "escape").symlink_to(tmp_path / "outside_dir", target_is_directory=True)
    with pytest.raises(DS.DatasetError, match="不在数据根的 data/ 下"):   # 经符号链接目录逃出去的也不算
        DS.locate(home, "file:escape/x.csv")


def test_remove_goes_through_the_trash_and_refuses_a_dataset_a_job_is_writing(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    _data(home)
    J.add(home, {"id": "w", "source": "open", "market": "cn_index", "codes": ["000300.SH"], "start": "2024-01-01"})
    J._HELD.add("w")                                             # 假装这个任务正在跑（本进程里）
    try:
        with pytest.raises(DS.DatasetError, match="正在写"):
            DS.remove(home, "open:cn_index")
    finally:
        J._HELD.discard("w")
    item = DS.remove(home, "open:cn_index")
    assert item["kind"] == "dir" and item["original"] == "data/open/cn_index" and not (home / "data" / "open" / "cn_index").exists()
    assert (home / "data" / "open" / "cn_stock").exists(), "只动点名的那个数据集"
    assert DS.trash_items(home) == [item]
    back = DS.restore(home, item["id"])
    assert back == home / "data" / "open" / "cn_index" and (back / "1d" / "2024.parquet").is_file()
    with pytest.raises(DS.DatasetError, match="只读"):
        DS.remove(home, "hub:market")
    (home / "data" / "sub" / "my.csv").write_text("x", encoding="utf-8")
    DS.remove(home, "file:sub/my.csv")
    (home / "data" / "sub" / "my.csv").write_text("新的", encoding="utf-8")
    with pytest.raises(DS.DatasetError, match="已经有东西"):
        DS.restore(home, DS.trash_items(home)[0]["id"])
