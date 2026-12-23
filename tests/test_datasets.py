"""回收站与数据集目录：删了能恢复、目录说实话、不该动的动不了。

对赌的是：删除一律先经回收站且留得下「从哪删的」；原处有东西时不覆盖；顶梁柱目录不整个删、数据根外的东西删不了；
数据集 id 只按白名单规则定位（路径穿越、任务目录、数据中枢、符号链接一律拒绝）；正被下载任务写着的数据集不删；
一个坏文件不拖垮整张目录；目录里不出现任何一台机器的绝对路径。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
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
    for name in ("QUANTMAN_MARKET", "QUANTMAN_OPTIONS_DIR", "QUANTMAN_MARKET_READONLY", "QUANTMAN_DB"):
        monkeypatch.delenv(name, raising=False)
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
    # 没有回收站目录的区域：建目录只用白名单里的常量，不拿调用方传来的区域名拼路径
    with pytest.raises(T.TrashError, match="没有回收站目录"):
        T.put(home, "tasks", home / "data" / "sub" / "my.csv", rel="data/sub/my.csv")
    with pytest.raises(T.TrashError, match="编号不对"):
        T.restore(home, "data/../../escape")
    with pytest.raises(T.TrashError, match="没有"):
        T.restore(home, "data/20260101-000000-nope")
    # 数据根本身带着符号链接：两边都按真实位置比，照常能删能恢复
    link_home = tmp_path / "home-link"
    link_home.symlink_to(home, target_is_directory=True)
    victim = home / "data" / "sub" / "my.csv"
    item = T.put(link_home, "data", link_home / "data" / "sub" / "my.csv", rel="data/sub/my.csv")
    assert item["original"] == "data/sub/my.csv" and not victim.exists() and (link_home / ".trash" / "data").is_dir()
    assert T.restore(link_home, item["id"]) == link_home / "data" / "sub" / "my.csv" and victim.is_file()
    # 数据根里面的目录是符号链接（哪怕指到数据根里面）：隔着一层链接的东西不收——真实位置与按字面拼出来的对不上账
    (home / "data" / "realdir").mkdir()
    (home / "data" / "realdir" / "a.csv").write_text("a\n1\n", encoding="utf-8")
    (home / "data" / "linkdir").symlink_to(home / "data" / "realdir", target_is_directory=True)
    with pytest.raises(T.TrashError, match="符号链接"):
        T.put(home, "data", home / "data" / "linkdir" / "a.csv", rel="data/linkdir/a.csv")
    assert (home / "data" / "realdir" / "a.csv").is_file()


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
    panel = by_id["file:panel.parquet"]
    assert panel["kind"] == "cache" and "缓存" in panel["note"] and "不做全表统计" in panel["note"]
    assert panel["rows"] == 11 and panel["columns"][:2] == ["time", "code"], "缓存文件只给 parquet 元数据里的行数与列"
    assert "range" not in panel and "codes" not in panel, "不数代码、不算时间范围：线上数据区里 34 MB 的复权因子缓存曾让总目录每次多花 4 秒"
    # 普通文件超过阈值也一样只给行数与列（数代码、算时间范围要读整表，而目录每次都被界面轮询）
    with monkeypatch.context() as m:
        m.setattr(LD, "FILE_STATS_MAX_BYTES", 10)
        big = {d["id"]: d for d in LD.catalog({}, tmp_path)["datasets"]}["file:sub/my.csv"]
    assert big["rows"] == 2 and "range" not in big and "codes" not in big and "只给行数与列" in big["note"]
    assert [e["path"] for e in rec["errors"]] == ["data/broken.parquet"], "坏文件点名，不拖垮整张表"
    assert LD._scrub(f"读不了 {home}/data/x.csv（{home.resolve()}/data/x.csv）", home, "（数据根）") == "读不了 （数据根）/data/x.csv（（数据根）/data/x.csv）", \
        "报错原文里的数据根路径一律抹掉"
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
    stub = {"id": "hub:market", "kind": "hub", "deletable": False, "note": "只读"}
    monkeypatch.setattr(LD, "_hub_entries", lambda errors: [stub])
    assert [d["id"] for d in LD.catalog({}, tmp_path)["datasets"]][-1] == "hub:market"
    with pytest.raises(LD.LabError, match="体检是给行情长表的"):
        LD.audit({"id": "hub:market"}, tmp_path)
    for bad in ("file:../config.yaml", "file:jobs/x.yaml", "open:../../etc", "", "hub:market", "file:.hidden/secret.csv"):
        with pytest.raises(LD.LabError):
            LD.detail({"id": bad}, tmp_path)


# ───────── finhack 数据中枢：配置项穿透，只读 ─────────
def _hub(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """临时的数据中枢（按真实布局）：指数两年日线分片、一个只有分钟线的市场、一个空目录、一个 sqlite。

    000300.SH 到 2024-01-09；000905.SH 在最新一年里只到 2024-01-01——是掉队的那个。
    """
    home = _home(tmp_path, monkeypatch)
    home.mkdir(parents=True)                     # 配置文件写在数据根里
    market = tmp_path / "hub" / "data" / "market"
    idx = market / "kline" / "codebased" / "cn_index" / "1d"
    idx.mkdir(parents=True)
    cols = {"open": 1.0, "high": 1.0, "low": 1.0, "volume": 1, "amount": 1.0}
    fresh = pd.bdate_range("2024-01-02", periods=6, tz="Asia/Shanghai")
    pd.DataFrame({"time": [*fresh, pd.Timestamp("2024-01-01", tz="Asia/Shanghai")],
                  "code": ["000300.SH"] * 6 + ["000905.SH"], "close": [1.0] * 6 + [None], **cols}
                 ).to_parquet(idx / "2024.parquet", index=False)
    pd.DataFrame({"time": pd.bdate_range("2023-12-27", periods=3, tz="Asia/Shanghai"), "code": "000300.SH", "close": 1.0,
                  **cols}).to_parquet(idx / "2023.parquet", index=False)
    minute = market / "kline" / "codebased" / "cn_future" / "1m"
    minute.mkdir(parents=True)
    (minute / "2025.parquet").write_bytes((idx / "2023.parquet").read_bytes())
    (market / "kline" / "codebased" / "cn_option").mkdir()                       # 空目录：不上目录
    broken = market / "kline" / "codebased" / "cn_stock" / "1d"
    broken.mkdir(parents=True)
    (broken / "2025.parquet").write_bytes(b"not a parquet file at all")          # 坏分片：点名，不拖垮
    older = market / "kline" / "codebased" / "cn_fund" / "1d"
    older.mkdir(parents=True)
    (older / "2024.parquet").write_bytes(b"an older shard gone bad")             # 最新一年好的、往年有坏片：能看不能体检
    (older / "2025.parquet").write_bytes((idx / "2023.parquet").read_bytes())
    db = tmp_path / "hub" / "data" / "db" / "tushare.sqlite"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("create table futures_basic (ts_code text, multiplier real)")
    con.executemany("insert into futures_basic values (?, ?)", [("AU2506.SHF", 1000.0), ("AU2512.SHF", 1000.0)])
    con.execute("create table cb_basic (ts_code text, issue_size real, list_date text, par text)")
    con.execute("insert into cb_basic values ('113001.SH', 1, '20240101', '100')")
    con.commit()
    con.close()
    return market, db


def test_market_root_goes_through_the_config_item_when_there_is_no_mount_point(tmp_path, monkeypatch):
    """配置里写着行情目录（init --finhack-market 写的 finhack_market_readonly）：没有挂接点时目录与行情工具就按它找。

    此前这个配置项只写不读——配置里写着行情目录，工具却一律说「本机没有数据中枢」。
    """
    from quantman.lab.paths import db_path, market_root

    market, db = _hub(tmp_path, monkeypatch)
    home = tmp_path / "home"
    assert market_root() is None and db_path() is None, "什么都没配：没有数据中枢"
    (home / "config.yaml").write_text(
        f"quantman:\n  finhack_bin: /opt/fh/bin/finhack\n  finhack_market_readonly: {market}\n", encoding="utf-8")
    assert market_root() == market and db_path() == db, "配置项穿透：目录与 sqlite 都按配置里的行情目录找到"
    # 配置指向不存在的目录＝没配；配置文件坏了＝没配（都不该让一次目录查询失败）
    (home / "config.yaml").write_text(f"quantman:\n  finhack_market_readonly: {tmp_path / 'nowhere'}\n", encoding="utf-8")
    assert market_root() is None
    (home / "config.yaml").write_text("quantman: [不是映射", encoding="utf-8")
    assert market_root() is None
    # 引擎子进程里没有 QUANTMAN_HOME 可读配置：同一个值由 QUANTMAN_MARKET_READONLY 带进来
    monkeypatch.setenv("QUANTMAN_MARKET_READONLY", str(market))
    assert market_root() == market
    # 有挂接点时挂接点说了算（finhack 自己回测读的就是它）；QUANTMAN_MARKET 比两者都大
    other = tmp_path / "other" / "market"
    other.mkdir(parents=True)
    monkeypatch.delenv("QUANTMAN_MARKET_READONLY")
    (home / "config.yaml").write_text(f"quantman:\n  finhack_market_readonly: {market}\n", encoding="utf-8")
    link = home / "finhack_project" / "data" / "market"
    link.parent.mkdir(parents=True)
    link.symlink_to(other, target_is_directory=True)
    assert market_root() == link and market_root().resolve() == other, "挂接点指向别处时目录看到的就是挂接点，不拿配置顶替"
    monkeypatch.setenv("QUANTMAN_MARKET", str(market))
    assert market_root() == market


def test_catalog_lists_the_hub_per_market_read_only_with_real_details(tmp_path, monkeypatch):
    market, db = _hub(tmp_path, monkeypatch)
    monkeypatch.setenv("QUANTMAN_MARKET", str(market))
    rec = LD.catalog({}, tmp_path)
    by_id = {d["id"]: d for d in rec["datasets"]}
    assert {k for k in by_id if k.startswith("hub:")} == {"hub:cn_index", "hub:cn_future", "hub:cn_stock", "hub:cn_fund", "hub:tables"}, by_id.keys()
    assert rec["counts"]["hub"] == 5 and "hub:market" not in by_id, "逐市场一行 + 基础表一行，不再是一行存根"
    idx = by_id["hub:cn_index"]
    assert idx["kind"] == "hub" and idx["deletable"] is False and idx["readonly"] is True and "path" not in idx
    assert idx["rows"] == 10 and idx["years"] == ["2023", "2024"] and idx["range"] == ["2023-12-27", "2024-01-09"]
    assert idx["codes"] == 2 and idx["stale_codes"] == 1 and idx["stale_examples"] == ["000905.SH"]
    assert idx["columns"][:2] == ["time", "code"] and idx["sampled"] is True and idx["auditable"] is True
    assert idx["name"] == "境内股指" and idx["desc"].startswith("境内股指") and set(idx["freqs"]) == {"1d"}
    d1 = idx["freqs"]["1d"]
    assert d1["files"] == 2 and d1["rows"] == 10
    assert d1["size"] == (market / "kline/codebased/cn_index/1d/2024.parquet").stat().st_size + (market / "kline/codebased/cn_index/1d/2023.parquet").stat().st_size
    assert idx["size"] == d1["size"] and idx["updated"] == d1["updated"] and idx["updated"].startswith("20")
    minute = by_id["hub:cn_future"]
    assert minute["rows"] is None and minute["sampled"] is False and minute["auditable"] is False
    assert set(minute["freqs"]) == {"1m"} and minute["freqs"]["1m"]["rows"] == 3 and "没有按年分片的日线" in minute["note"], \
        "分钟线只给元数据（一年上亿行，不在目录里读）"
    bad = by_id["hub:cn_stock"]
    assert bad["sampled"] is False and bad["auditable"] is False and "读不了" in bad["sample_note"] and bad["freqs"]["1d"]["broken"] == ["2025.parquet"]
    assert [e["path"] for e in rec["errors"]] == ["（数据中枢）kline/codebased/cn_stock/1d/2025.parquet"]
    fund = by_id["hub:cn_fund"]
    assert fund["sampled"] is True and fund["codes"] == 1 and fund["auditable"] is False, "最新一年读得到、往年有坏片：能看，不能体检"
    assert "坏分片（2024.parquet）" in fund["audit_note"] and fund["freqs"]["1d"]["broken"] == ["2024.parquet"]
    tables = by_id["hub:tables"]
    assert tables["tables"] == 2 and tables["size"] == db.stat().st_size and tables["deletable"] is False
    dumped = json.dumps(rec, ensure_ascii=False, default=str)
    assert str(tmp_path) not in dumped and str(market) not in dumped, "目录里不出现任何一台机器的绝对路径（报错原文里也不）"


def test_hub_samples_are_cached_by_shard_signature_and_refreshed_when_data_changes(tmp_path, monkeypatch):
    """界面十几秒轮询一次目录：分片没变就不重读最新一年；数据中枢写了新分片（行数 / 大小 / 写入时间变了）就重读。"""
    market, _ = _hub(tmp_path, monkeypatch)
    monkeypatch.setenv("QUANTMAN_MARKET", str(market))
    first = {d["id"]: d for d in LD.catalog({}, tmp_path)["datasets"]}["hub:cn_index"]
    assert first["sampled"] is True
    cache = tmp_path / "home" / "var" / "cache" / "datasets-hub.json"
    assert cache.is_file() and str(market) not in cache.read_text(encoding="utf-8"), "缓存文件在数据根 var/ 下，不记行情目录的路径"
    calls: list[str] = []
    orig = LD._sample_market

    def counted(d: Path, years: list[str], name: str) -> dict:
        calls.append(name)
        return orig(d, years, name)

    monkeypatch.setattr(LD, "_sample_market", counted)
    os.utime(cache, (1000000, 1000000))                       # 记下缓存文件的修改时间：命中时不该被重写
    again = {d["id"]: d for d in LD.catalog({}, tmp_path)["datasets"]}["hub:cn_index"]
    assert again["range"] == first["range"] and calls == [], "分片签名没变：不重读"
    assert cache.stat().st_mtime == 1000000, "缓存命中时不碰缓存文件（线上每次轮询都重写一遍是白耗）"
    latest = market / "kline" / "codebased" / "cn_index" / "1d" / "2024.parquet"
    df = pd.read_parquet(latest)
    extra = df.tail(1).assign(time=pd.Timestamp("2024-01-10", tz="Asia/Shanghai"))
    pd.concat([df, extra], ignore_index=True).to_parquet(latest, index=False)
    os.utime(latest, (latest.stat().st_atime, latest.stat().st_mtime + 5))
    changed = {d["id"]: d for d in LD.catalog({}, tmp_path)["datasets"]}["hub:cn_index"]
    assert calls == ["cn_fund", "cn_index", "cn_stock"], "数据变了：重读；坏分片在签名变化后重试一次，又被记住"
    assert changed["rows"] == 11 and changed["range"][1] == "2024-01-10"
    # 换一个数据中枢（同名市场、分片一个样）：缓存按数据中枢的身份分开，不读上一个的
    copy = tmp_path / "copy-hub"
    shutil.copytree(market, copy / "market")
    monkeypatch.setenv("QUANTMAN_MARKET", str(copy / "market"))
    calls.clear()
    moved = {d["id"]: d for d in LD.catalog({}, tmp_path)["datasets"]}["hub:cn_index"]
    assert calls == ["cn_fund", "cn_index", "cn_stock"] and moved["range"][1] == "2024-01-10"


def test_hub_detail_and_audit_work_read_only_and_removal_is_refused(tmp_path, monkeypatch):
    market, db = _hub(tmp_path, monkeypatch)
    home = tmp_path / "home"
    (home / "config.yaml").write_text(f"quantman:\n  finhack_market_readonly: {market}\n", encoding="utf-8")
    rec = LD.detail({"id": "hub:cn_index", "rows": 3}, tmp_path)
    assert [r["code"] for r in rec["head"]] == ["000300.SH"] * 3 and rec["rows"] == 7
    assert rec["nulls"] == {"close": round(1 / 7, 4)} and "只读" in rec["note"] and "2024 年" in rec["note"]
    assert [r["code"] for r in rec["per_code"]] == ["000905.SH", "000300.SH"] and "path" not in rec["dataset"]
    got = LD.audit({"id": "hub:cn_index"}, tmp_path)
    assert got["dataset"] == "hub:cn_index" and got["rows"] == 7 and got["codes"] == 2 and "不是全历史" in got["note"]
    tables = LD.detail({"id": "hub:tables"}, tmp_path)
    assert [(t["name"], t["rows"], t["cols"]) for t in tables["tables"]] == [("cb_basic", 1, 4), ("futures_basic", 2, 2)]
    assert tables["tables"][1]["desc"].startswith("期货合约") and tables["head"] == []
    for dataset_id, needle in (("hub:tables", "行情长表"), ("hub:cn_future", "没有按年分片的日线"), ("hub:cn_stock", "读不了"),
                              ("hub:cn_fund", "坏分片")):
        with pytest.raises(LD.LabError, match=needle):
            LD.audit({"id": dataset_id}, tmp_path)
    with pytest.raises(LD.LabError, match="没有按年分片的日线"):
        LD.detail({"id": "hub:cn_future"}, tmp_path)
    # 最新一年太大：如实说体检不了，不硬读
    with monkeypatch.context() as m:
        m.setattr(LD, "HUB_AUDIT_MAX_ROWS", 6)
        entry = {d["id"]: d for d in LD.catalog({}, tmp_path)["datasets"]}["hub:cn_index"]
        assert entry["auditable"] is False and "超过体检上限" in entry["audit_note"]
        with pytest.raises(LD.LabError, match="体检不了"):
            LD.audit({"id": "hub:cn_index"}, tmp_path)
        # 目录说是可体检的、实际那一片却超限：体检这一层自己也要拦
        m.setattr(LD, "_find", lambda dataset_id: ({**entry, "auditable": True}, None))
        with pytest.raises(LD.LabError, match="超过体检上限"):
            LD.audit({"id": "hub:cn_index"}, tmp_path)
    # 主包这一侧：看得到、动不了
    rec = DS.catalog(home)
    assert {k for k in {d["id"] for d in rec["datasets"]} if k.startswith("hub:")} == {"hub:cn_index", "hub:cn_future", "hub:cn_stock", "hub:cn_fund", "hub:tables"}
    assert len(DS.detail(home, "hub:cn_index")["head"]) == 7 and DS.audit(home, "hub:cn_index")["rows"] == 7
    for dataset_id in ("hub:cn_index", "hub:tables", "hub:market"):
        with pytest.raises(DS.DatasetError, match="只读"):
            DS.remove(home, dataset_id)
    assert market.is_dir() and db.is_file() and not (home / ".trash").exists()


def test_cli_catalog_and_inspect_show_the_hub_read_only(tmp_path, monkeypatch, capsys):
    market, _ = _hub(tmp_path, monkeypatch)
    home = tmp_path / "home"
    monkeypatch.setenv("QUANTMAN_MARKET", str(market))
    from quantman import cli

    assert cli.main(["data", "catalog", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "hub:cn_index  数据中枢（只读）" in out and "日线 2023–2024（2 片）" in out and "掉队 1 个代码" in out
    assert "hub:tables" in out and "2 张基础表" in out and "数据中枢里没有按年分片的日线" in out
    assert str(market) not in out and "hub:cn_option" not in out
    assert cli.main(["data", "inspect", "hub:cn_index", "--rows", "2", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "只读：样例与空值比例取自 2024 年分片的开头" in out and "前 2 行" in out and "000905.SH  2024-01-01 ~ 2024-01-01" in out
    assert cli.main(["data", "inspect", "hub:tables", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "futures_basic  2 行  2 列  期货合约" in out and "cb_basic  1 行  4 列" in out
    assert cli.main(["data", "audit", "--dataset", "hub:cn_index", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert '"dataset": "hub:cn_index"' in out and "不是全历史" in out
    assert cli.main(["data", "remove", "hub:cn_index", "--home", str(home)]) == 2 and "只读" in capsys.readouterr().err


def test_cli_fetch_open_declares_akshare_so_finhacks_env_can_be_borrowed(tmp_path, monkeypatch):
    """命令行的 fetch-open 与下载任务走同一条路：把「要 akshare」交给数值运行时（自己的环境没有、finhack 的环境有就借用）。"""
    from quantman import cli

    seen: list[tuple] = []

    def fake(recipe, params, home, *, needs=()):
        seen.append((recipe, needs))
        return 0

    monkeypatch.setattr(cli, "_lab_via_cli", fake)
    assert cli.main(["data", "fetch-open", "--market", "cn_index", "--codes", "000300.SH", "--home", str(tmp_path)]) == 0
    assert seen == [("open-data", ("akshare",))]
    assert cli.main(["data", "open-status", "--home", str(tmp_path)]) == 0 and seen[-1] == ("open-data", ()), "不碰数据源库的配方不带"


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
    (home / "data" / "inner").mkdir()
    (home / "data" / "inner" / "y.csv").write_text("a\n1\n", encoding="utf-8")
    (home / "data" / "alias").symlink_to(home / "data" / "inner", target_is_directory=True)
    with pytest.raises(DS.DatasetError, match="找不到"):                 # 链接指向数据根里面也一样：隔着符号链接的不算
        DS.locate(home, "file:alias/y.csv")
    # 数据根本身带着符号链接：按真实位置对账，照常找得到
    link_home = tmp_path / "home-link"
    link_home.symlink_to(home, target_is_directory=True)
    assert DS.locate(link_home, "file:sub/my.csv") == link_home / "data" / "sub" / "my.csv"
    with pytest.raises(DS.DatasetError, match="找不到"):
        DS.locate(link_home, "file:sub/outside.parquet")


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


def test_head_samples_show_dates_for_daily_bars_and_full_time_for_intraday(tmp_path, monkeypatch, capsys):
    """前几行：日线的时间戳都是零点，只留日期——2026-12-22 净室实测 ``2015-01-05 00:00:00`` 被命令行的列宽截成
    ``2015-01-05 00:00:0``，像是数据有问题；带时分秒的（分钟线）原样显示，不少一位。列的类型照旧给全。"""
    home = _home(tmp_path, monkeypatch)
    _data(home)
    (home / "data" / "sub" / "minutes.csv").write_text(
        "time,code,close\n2024-01-02 09:31:00,A,1\n2024-01-02 09:32:00,A,1.5\n", encoding="utf-8")
    rec = DS.detail(home, "open:cn_index")
    assert [r["time"] for r in rec["head"][:2]] == ["2024-01-22", "2024-01-23"] and "datetime64" in rec["types"]["time"]
    from quantman import cli

    assert cli.main(["data", "inspect", "open:cn_index", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "  2024-01-22 | 000300.SH | 1.0 | 1.0 | 1.0 | 1.0 | 1 | 1.0" in out and "00:00:0" not in out
    assert cli.main(["data", "inspect", "file:sub/minutes.csv", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "2024-01-02 09:31:00 | A | 1" in out, out


def test_cli_audit_of_a_missing_dataset_is_a_sentence_with_exit_2(tmp_path, monkeypatch, capsys):
    """空库上 ``data audit --dataset``：与 inspect 同一个口径——一句人话 + 退出码 2，不甩一段 {"error": …, "type": "LabError"}。"""
    home = _home(tmp_path, monkeypatch)
    _data(home)
    from quantman import cli

    assert cli.main(["data", "audit", "--dataset", "open:nope", "--home", str(home)]) == 2
    err = capsys.readouterr().err
    assert "quantman data：没有数据集 open:nope" in err and "quantman data catalog" in err and "LabError" not in err
    # 真能体检的照旧出 JSON
    assert cli.main(["data", "audit", "--dataset", "open:cn_index", "--home", str(home)]) == 0
    assert '"dataset": "open:cn_index"' in capsys.readouterr().out


def test_hub_market_dir_without_the_hub_layout_is_no_data_not_an_error(tmp_path, monkeypatch):
    """init --finhack-market 指了一个普通目录（finhack 没装、挂接点没建）：总目录把「没有 kline/codebased」当成没有数据，
    不再多一行内部路径的 FileNotFoundError；权限不够这类真读不了的照旧点名。"""
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("QUANTMAN_MARKET_READONLY", str(plain))
    errors: list = []
    assert LD._hub_entries(errors) == [] and errors == []
    locked = tmp_path / "locked" / "kline" / "codebased"
    locked.mkdir(parents=True)
    monkeypatch.setenv("QUANTMAN_MARKET_READONLY", str(locked.parent.parent))
    locked.chmod(0o000)
    try:
        errors = []
        LD._hub_entries(errors)
        if os.geteuid() != 0:               # root 不受权限位约束
            assert errors and "PermissionError" in errors[0]["error"], errors
    finally:
        locked.chmod(0o755)


def test_inspect_of_a_header_only_csv_has_no_null_ratio(tmp_path, monkeypatch):
    """2026-12-22 净室实测（D1-10）：只有表头的 CSV，inspect 此前显示「空值比例：time nan%、code nan%、close nan%」
    ——0 行时 isna().mean() 给的是 nan，不是 0。"""
    home = _home(tmp_path, monkeypatch)
    (home / "data").mkdir(parents=True)
    (home / "data" / "only_header.csv").write_text("time,code,close\n", encoding="utf-8")
    rec = LD.detail({"id": "file:only_header.csv"}, tmp_path)
    assert rec["rows"] == 0 and rec["nulls"] == {} and "0 行" in rec["note"]
    assert rec["head"] == []
