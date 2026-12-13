"""多资产数据读取：年度分片 + 去重 + 时区归一 + sqlite 只读查询的输入校验 + 合约速查。

用临时的「数据中枢」：按真实布局造年度 parquet（含重复行、含两种时区写法）与一个 sqlite。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("pyarrow")


def _frame(year: int, codes: list[str], *, tz: str, dup: bool = False, n: int = 3) -> pd.DataFrame:
    times = pd.date_range(f"{year}-01-01", periods=n, tz=tz)
    rows = [(t, c, float(100 + i), 1.0 + i) for i, t in enumerate(times) for c in codes]
    df = pd.DataFrame(rows, columns=["time", "code", "volume", "close"])
    return pd.concat([df, df[df["code"] == codes[0]].tail(1).assign(close=99.0)], ignore_index=True) if dup else df


@pytest.fixture
def hub(tmp_path, monkeypatch) -> Path:
    market = tmp_path / "hub" / "market"
    fut = market / "kline" / "codebased" / "cn_future" / "1d"
    fut.mkdir(parents=True)
    _frame(2024, ["AU.SHF", "RB.SHF"], tz="Asia/Shanghai", dup=True).to_parquet(fut / "2024.parquet", index=False)
    _frame(2025, ["AU.SHF"], tz="Asia/Shanghai").to_parquet(fut / "2025.parquet", index=False)
    hk = market / "kline" / "codebased" / "hk_stock" / "1d"
    hk.mkdir(parents=True)
    _frame(2024, ["00700.HK"], tz="Asia/Hong_Kong").to_parquet(hk / "2024.parquet", index=False)  # 港股分片的两种写法
    _frame(2025, ["00700.HK"], tz="+08:00").to_parquet(hk / "2025.parquet", index=False)
    db = tmp_path / "hub" / "db" / "tushare.sqlite"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("create table futures_basic (ts_code text, name text, fut_code text, multiplier real, per_unit real,"
                " list_date text, delist_date text)")
    con.executemany("insert into futures_basic values (?,?,?,?,?,?,?)", [
        ("AU2506.SHF", "沪金2506", "AU", None, 1000.0, "20241201", "20250616"),
        ("AU2512.SHF", "沪金2512", "AU", None, 1000.0, "20241118", "20251215")])
    con.commit()
    con.close()
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("QUANTMAN_MARKET", str(market))
    monkeypatch.setenv("QUANTMAN_DB", str(db))
    monkeypatch.delenv("QUANTMAN_OPTIONS_DIR", raising=False)
    return tmp_path


def test_catalog_lists_markets_tables_and_option_store(hub):
    from quantman.lab import marketdata as M

    rec = M.run({"action": "catalog"}, hub)
    names = {m["name"]: m for m in rec["markets"]}
    assert names["cn_future"]["freqs"]["1d"]["yearly_parquet"] == ["2024", "2025"] and names["cn_future"]["freqs"]["1d"]["rows"] == 10
    assert "cn_option" not in names  # 没有分片的市场不上地图
    tables = {t["name"]: t for t in rec["tables"]}
    assert tables["futures_basic"]["rows"] == 2 and "乘数" in tables["futures_basic"]["desc"]
    assert rec["options"]["daily_quotes"] is None and rec["market_root"].endswith("market")


def test_kline_dedupes_normalizes_time_and_reports_by_code(hub):
    from quantman.lab import marketdata as M

    rec = M.run({"action": "kline", "market": "cn_future", "codes": ["AU.SHF"], "start": "2024-01-01",
                 "end": "2025-12-31", "out": "work/au.parquet"}, hub)
    assert rec["rows"] == 6 and rec["duplicates_removed"] == 1 and rec["codes"] == 1
    df = pd.read_parquet(hub / "work" / "au.parquet")
    assert list(df["date"]) == sorted(df["date"]) and str(df["date"].dtype).startswith(("str", "obj"))
    assert df["time"].dt.tz is None  # 归一成交易所本地时间（去时区）
    assert float(df.loc[df["date"] == "2024-01-03", "close"].iloc[0]) == 99.0  # 重复行保留后写的那条
    assert rec["written"] == "work/au.parquet"


def test_kline_reads_files_with_different_timezone_spellings(hub):
    from quantman.lab import marketdata as M

    rec = M.run({"action": "kline", "market": "hk_stock", "codes": ["00700.HK"], "start": "2024-01-01",
                 "end": "2025-12-31"}, hub)
    assert rec["rows"] == 6 and rec["time_range"][0].startswith("2024-01-01 00:00:00")
    assert all(row["date"].startswith("202") for row in rec["head"])


def test_kline_rejects_unknown_market_and_escaping_output(hub):
    from quantman.lab import LabError
    from quantman.lab import marketdata as M

    with pytest.raises(LabError, match="market 须是"):
        M.run({"action": "kline", "market": "cn_property"}, hub)
    with pytest.raises(LabError, match="越出研究工作区"):
        M.run({"action": "kline", "market": "cn_future", "codes": ["AU.SHF"], "start": "2024-01-01", "out": "../x.csv"}, hub)
    rec = M.run({"action": "kline", "market": "cn_future", "codes": ["NOPE.SHF"], "start": "2024-01-01"}, hub)
    assert rec["rows"] == 0 and "没有数据" in rec["note"]


def test_table_validates_input_and_queries_readonly(hub):
    from quantman.lab import LabError
    from quantman.lab import marketdata as M

    with pytest.raises(LabError, match="只接受"):
        M.run({"action": "table", "table": "futures_basic", "where": ["ts_code='AU'; drop table futures_basic"]}, hub)
    with pytest.raises(LabError, match="没有表"):
        M.run({"action": "table", "table": "nope"}, hub)
    with pytest.raises(LabError, match="没有列"):
        M.run({"action": "table", "table": "futures_basic", "columns": ["nope"]}, hub)
    rec = M.run({"action": "table", "table": "futures_basic", "where": ["fut_code='AU'", "list_date>='20241201'"],
                 "order_by": "list_date", "limit": 1}, hub)
    assert rec["rows"] == 1 and rec["records"][0]["ts_code"] == "AU2506.SHF" and "limit_hit" in rec
    rec = M.run({"action": "table", "table": "futures_basic", "where": ["ts_code IN ('AU2506.SHF','AU2512.SHF')"]}, hub)
    assert rec["rows"] == 2


def test_contracts_lookup(hub):
    from quantman.lab import marketdata as M

    rec = M.run({"action": "contracts", "kind": "futures", "code": "AU"}, hub)
    assert rec["rows"] == 2 and rec["summary"]["multipliers"] == [] and rec["recent"][0]["per_unit"] == 1000.0
    rec = M.run({"action": "contracts", "code": "AU2512.SHF"}, hub)
    assert rec["rows"] == 1 and rec["records"][0]["name"] == "沪金2512"


def test_missing_market_root_is_reported(tmp_path, monkeypatch):
    from quantman.lab import LabError
    from quantman.lab import marketdata as M

    monkeypatch.setenv("QUANTMAN_MARKET", str(tmp_path / "nowhere"))
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    with pytest.raises(LabError, match="没有这个市场"):
        M.run({"action": "kline", "market": "cn_future", "codes": ["AU.SHF"]}, tmp_path)
    with pytest.raises(LabError, match="sqlite"):
        M.run({"action": "table", "table": "futures_basic"}, tmp_path)
