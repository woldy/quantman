"""多资产数据读取：年度分片 + 去重 + 时区归一 + sqlite 只读查询的输入校验 + 合约速查。

用临时的「数据中枢」：按真实布局造年度 parquet（含重复行、含两种时区写法）与一个 sqlite。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("pyarrow")

from quantman.lab import LabError  # noqa: E402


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


def _stock_hub(tmp_path, monkeypatch) -> Path:
    """A 股小样本：一只股票 10 天——第 3 天 10 送 10（价格减半、因子翻倍），第 6~8 天因子表有坏点（掉到 0.63 倍、价格没动），
    第 9 天恢复；因子表里第 2 天整日重复入库（数据中枢出过这种事故）。"""
    market = tmp_path / "hub" / "market"
    st = market / "kline" / "codebased" / "cn_stock" / "1d"
    st.mkdir(parents=True)
    closes = [10.0, 10.1, 5.05, 5.1, 5.2, 5.15, 5.3, 5.25, 5.4, 5.5]
    dates = pd.bdate_range("2024-01-01", periods=10)
    pd.DataFrame({"time": dates.tz_localize("Asia/Shanghai"), "code": "000001.SZ", "open": closes, "high": closes,
                  "low": closes, "close": closes, "volume": 1, "amount": 1.0}).to_parquet(st / "2024.parquet", index=False)
    db = tmp_path / "hub" / "db" / "tushare.sqlite"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("create table astock_price_adj_factor (ts_code text, trade_date text, adj_factor real)")
    fac = [1.0, 1.0, 2.0, 2.0, 2.0, 1.26, 1.26, 1.26, 2.0, 2.0]
    rows = [("000001.SZ", d.strftime("%Y%m%d"), f) for d, f in zip(dates, fac, strict=True)]
    rows.append(rows[1])  # 第 2 天重复
    con.executemany("insert into astock_price_adj_factor values (?,?,?)", rows)
    con.commit()
    con.close()
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("QUANTMAN_MARKET", str(market))
    monkeypatch.setenv("QUANTMAN_DB", str(db))
    return tmp_path


def test_kline_adjusted_returns_split_glitches_and_duplicate_factor_rows(tmp_path, monkeypatch):
    from quantman.lab import marketdata as M

    _stock_hub(tmp_path, monkeypatch)
    rec = M.run({"action": "kline", "market": "cn_stock", "codes": ["000001.SZ"], "start": "2024-01-01", "end": "2024-01-31",
                 "columns": ["time", "code", "close"], "adjusted": True, "out": "work/adj.parquet"}, tmp_path)
    df = pd.read_parquet(tmp_path / "work/adj.parquet").reset_index(drop=True)
    assert rec["rows"] == 10 == len(df), "因子表有重复日期也不能让行数翻倍"
    assert rec["adjusted"]["factor_glitches_neutralized"] == 3 and rec["adjusted"]["rows_missing_adj_factor"] == 0
    # 第 3 天 10 送 10：原始价腰斩，复权收益是正常的一天；坏点那三天不再出现 ±38% / +59% 的假收益
    assert df.loc[2, "close"] == 5.05 and df.loc[2, "ret"] == pytest.approx(5.05 * 2.0 / (10.1 * 1.0) - 1, abs=1e-12)
    assert df["ret"].abs().max() < 0.10 and df.loc[5:7, "adj_factor"].round(6).eq(2.0).all()
    caches = list((tmp_path / "home" / "data").glob("adj_factor-*.parquet"))
    assert len(caches) == 1, "因子缓存落在 QuantMan 数据根，文件名带数据中枢路径的哈希"
    raw = M.run({"action": "kline", "market": "cn_stock", "codes": ["000001.SZ"], "start": "2024-01-01", "end": "2024-01-31"}, tmp_path)
    assert raw["head"][2]["close"] == 5.05 and "ret" not in raw["columns"], "不传 adjusted 就还是原始价"
    with pytest.raises(LabError, match="只支持 cn_stock"):
        M.run({"action": "kline", "market": "cn_index", "codes": ["000300.SH"], "start": "2024-01-01", "adjusted": True}, tmp_path)


def test_adjust_factors_keeps_confirmed_ex_dates_and_neutralizes_glitches():
    from quantman.lab.marketdata import adjust_factors

    close = np.array([10, 10, 5, 5, 5, 5, 5, 5, 5], dtype=float)       # 第 3 行 10 送 10
    factor = np.array([1, 1, 2, 2, 2, 1.26, 1.26, 1.26, 2], dtype=float)  # 第 6~8 行坏点
    fixed, n = adjust_factors(np.array(["a"] * 9), close, factor)
    assert n == 3 and np.allclose(fixed, [1, 1, 2, 2, 2, 2, 2, 2, 2])
    fixed, n = adjust_factors(np.array(["a"] * 9), close, np.array([1, 1, 2, 2, 2, 2, 2, 2, 2], dtype=float))
    assert n == 0 and np.allclose(fixed[2:], 2), "真除权不动"
    fixed, n = adjust_factors(np.array(["a", "a", "b", "b"]), np.array([1.0, 1.0, 1.0, 1.0]), np.array([1.0, 1.0, 3.0, 3.0]))
    assert n == 0, "跨代码不串：b 的开头水平当锚点"


def test_missing_market_root_is_reported(tmp_path, monkeypatch):
    from quantman.lab import LabError
    from quantman.lab import marketdata as M

    monkeypatch.setenv("QUANTMAN_MARKET", str(tmp_path / "nowhere"))
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    with pytest.raises(LabError, match="没有这个市场"):
        M.run({"action": "kline", "market": "cn_future", "codes": ["AU.SHF"]}, tmp_path)
    with pytest.raises(LabError, match="sqlite"):
        M.run({"action": "table", "table": "futures_basic"}, tmp_path)


# ------------------------------------------------------------------ 数据体检（G2）
def _mk(rows):
    import pandas as pd
    return pd.DataFrame(rows, columns=["time", "code", "close", "adj_factor"])


def test_audit_clean_table_has_no_issues():
    from quantman.lab.marketdata import audit_frame
    o = audit_frame(_mk([("2024-01-01", "A", 10.0, 1.0), ("2024-01-02", "A", 10.1, 1.0),
                         ("2024-01-01", "B", 20.0, 1.0), ("2024-01-02", "B", 20.1, 1.0)]))
    assert o["verdict"] == "clean" and o["issues"] == []
    assert o["summary"] == {"duplicate_rows": 0, "gap_codes": 0, "stale_ratio": 0.0,
                           "stale_codes": 0, "gap_days_threshold": 20, "jump_rows": 0, "jump_threshold": 0.5}


def test_audit_flags_duplicates_gaps_factor_jumps_and_survivorship():
    from quantman.lab.marketdata import audit_frame
    o = audit_frame(_mk([("2024-01-01", "A", 10.0, 1.0), ("2024-01-01", "A", 10.0, 1.0)]))
    assert o["verdict"] == "high" and [i["kind"] for i in o["issues"]] == ["duplicate"]
    assert o["issues"][0]["rows"] == 2, "整日重复是入库重跑的典型现场，必须点名是哪天"
    assert list(o["issues"][0]["worst_days"]) == ["2024-01-01"]

    o = audit_frame(_mk([("2024-01-01", "A", 10.0, 1.0), ("2024-03-01", "A", 10.1, 1.0)]))
    assert o["verdict"] == "medium" and o["issues"][0]["kind"] == "gap"
    assert "60 天" in o["issues"][0]["detail"], "缺口要点名最长的是哪个标的、多少天"
    assert o["issues"][0]["worst"][0]["gap_days"] == 60

    o = audit_frame(_mk([("2024-01-01", "A", 10.0, 1.0), ("2024-01-02", "A", 10.0, 0.9)]))
    assert o["issues"][0]["kind"] == "adj_factor_jump" and "抹平" in o["issues"][0]["hint"]

    o = audit_frame(_mk([("2024-01-01", "A", 10.0, 1.0), ("2026-01-02", "A", 10.0, 1.0),
                         ("2024-01-01", "B", 20.0, 1.0), ("2024-06-01", "B", 20.0, 1.0)]))
    kinds = [i["kind"] for i in o["issues"]]
    assert "survivorship" in kinds and o["summary"]["stale_ratio"] == 0.5


def test_audit_refuses_table_without_time_or_code():
    import pandas as pd
    import pytest

    from quantman.lab import LabError
    from quantman.lab.marketdata import audit_frame
    with pytest.raises(LabError, match="缺列 'time'"):
        audit_frame(pd.DataFrame({"x": [1]}))
    with pytest.raises(LabError, match="没有可用行"):
        audit_frame(pd.DataFrame({"time": ["not-a-date"], "code": ["A"]}))


# ------------------------------------------------------------------ 新部署：没有数据中枢
def test_kline_reads_open_data_on_a_machine_without_hub(tmp_path, monkeypatch):
    """新部署的机器上没有数据中枢、没有挂接点，只拉开了源数据：行情工具必须读得到。

    净室实测（把本机私有数据目录遮掉）卡在这里——之前行情目录解析的最后候选是一个写死的示例位置，
    在开发机上恰好存在，所以「没有数据中枢」这种情形在自己的机器上从来没被走到过。
    """
    from quantman.lab import marketdata as M
    from quantman.lab.paths import market_root

    home = tmp_path / "home"
    open_dir = home / "data" / "open" / "cn_index" / "1d"
    open_dir.mkdir(parents=True)
    _frame(2024, ["000300.SH"], tz="Asia/Shanghai").to_parquet(open_dir / "2024.parquet", index=False)
    monkeypatch.setenv("QUANTMAN_HOME", str(home))
    monkeypatch.delenv("QUANTMAN_MARKET", raising=False)
    assert market_root() is None, "没有挂接点就不该找到行情目录（不许回落到写死的示例位置）"

    rec = M.run({"action": "kline", "market": "cn_index", "codes": ["000300.SH"], "start": "2024-01-01"}, tmp_path)
    assert rec["rows"] == 3 and rec["source"] == "open" and rec["source_note"].startswith("开源数据")
    rec = M.run({"action": "kline", "market": "cn_index", "codes": ["000300.SH"], "source": "open"}, tmp_path)
    assert rec["rows"] == 3 and rec["source"] == "open"
    # 数据地图：没有中枢也要把开源数据列出来
    rec = M.run({"action": "catalog"}, tmp_path)
    assert rec["market_root"] is None and rec["open_data"]["markets"][0]["name"] == "cn_index"
    # 没拉开源数据的市场：说清下一步
    with pytest.raises(LabError, match="fetch-open"):
        M.run({"action": "kline", "market": "cn_future", "codes": ["AU.SHF"]}, tmp_path)
    # 明确要数据中枢而没有：如实说没有，不拿开源数据冒充
    with pytest.raises(LabError, match="没有数据中枢"):
        M.run({"action": "kline", "market": "cn_index", "codes": ["000300.SH"], "source": "hub"}, tmp_path)


def test_audit_accepts_a_market_long_table_file(tmp_path):
    """体检 --file 给的是行情长表（开源日线分片就是这样：time、code、开高低收量）：要能直接体检。

    净室实测：对 fetch-open 落下的分片跑 `quantman data audit --file` 报「缺列 time」——
    体检借用了收益表的读取器，它把日期列设成了索引、只留收益列。
    """
    from quantman.lab import marketdata as M

    f = tmp_path / "2024.parquet"
    _frame(2024, ["000300.SH", "000001.SH"], tz="Asia/Shanghai", dup=True).to_parquet(f, index=False)
    rec = M.run({"action": "audit", "file": str(f)}, tmp_path)
    assert rec["rows"] == 7 and rec["codes"] == 2
    assert "duplicate" in [i["kind"] for i in rec["issues"]], rec["issues"]
    # 只有 date 列、没有 time 列的长表也认
    f2 = tmp_path / "2025.parquet"
    pd.read_parquet(f).rename(columns={"time": "date"}).to_parquet(f2, index=False)
    rec = M.run({"action": "audit", "file": str(f2)}, tmp_path)
    assert rec["rows"] == 7 and rec["codes"] == 2


def test_audit_flags_a_one_day_price_jump_that_the_other_checks_miss(tmp_path):
    """开源行情 510500.SH 2015-04-15 一行坏点：按前一日收盘算 +248.6%（次日 −71%），重复 / 缺口 / 因子三项都查不出，
    audit 判 clean（2026-12-22 净室复查）。"""
    rows = [("2015-04-13", "510500.SH", 2.240, 1.0), ("2015-04-14", "510500.SH", 2.260, 1.0),
            ("2015-04-15", "510500.SH", 7.818, 1.0), ("2015-04-16", "510500.SH", 2.300, 1.0),
            ("2015-04-13", "510300.SH", 4.000, 1.0), ("2015-04-14", "510300.SH", 4.040, 1.0),
            ("2015-04-15", "510300.SH", 4.080, 1.0), ("2015-04-16", "510300.SH", 4.120, 1.0)]
    o = audit_frame_for(rows)
    kinds = [i["kind"] for i in o["issues"]]
    assert kinds == ["price_jump"] and o["verdict"] == "high", "命中就降级结论，不再判 clean"
    jump = o["issues"][0]
    # 独立计算：7.818 / 2.26 − 1 = +245.9%，2.30 / 7.818 − 1 = −70.6%
    assert jump["rows"] == 2 and jump["threshold"] == 0.5
    assert [(w["code"], w["time"], w["ret"]) for w in jump["worst"]] == [
        ("510500.SH", "2015-04-15", 2.4593), ("510500.SH", "2015-04-16", -0.7058)]
    assert o["summary"]["jump_rows"] == 2 and o["summary"]["jump_threshold"] == 0.5
    assert "剔掉" in jump["hint"] and "除权日" in jump["hint"]
    # 阈值写明、可调：放宽到 200% 只剩坏点当天那一行（+245.9%），300% 以上不再命中；给成不是正数的值要说人话
    assert audit_frame_for(rows, jump=2.0)["summary"]["jump_rows"] == 1
    assert audit_frame_for(rows, jump=3.0)["verdict"] == "clean"
    with pytest.raises(LabError, match="jump 须是正数"):
        audit_frame_for(rows, jump=0)
    with pytest.raises(LabError, match="jump 须是正数"):
        audit_frame_for(rows, jump="x")
    # 未复权价的除权日（10 送 10：价格腰斩）是真的，不是坏点——有复权因子时按复权后的价格算，不该报警
    split = [("2024-01-02", "A", 10.0, 1.0), ("2024-01-03", "A", 5.0, 2.0)]
    o = audit_frame_for(split)
    assert o["verdict"] == "clean" and o["summary"]["jump_rows"] == 0
    # 没有复权因子的表只能按原始价算：−50% 不超过 50% 的阈值；−60% 会命中，提示里写明可能是除权日
    raw = audit_frame_for([("2024-01-02", "A", 10.0, 1.0), ("2024-01-03", "A", 4.0, 1.0)])
    assert raw["summary"]["jump_rows"] == 1 and "未复权行情的除权日" in raw["issues"][0]["hint"]


def audit_frame_for(rows, **kw):
    from quantman.lab.marketdata import audit_frame

    return audit_frame(_mk(rows), **kw)


def test_audit_file_route_reports_the_jump(tmp_path):
    from quantman.lab import marketdata as M

    _mk([("2015-01-01", "510500.SH", 100.0, 1.0), ("2015-01-02", "510500.SH", 100.5, 1.0), ("2015-01-03", "510500.SH", 101.0, 1.0)]
        ).to_parquet(tmp_path / "2015.parquet", index=False)  # 每天涨 0.5%
    o = M.run({"action": "audit", "file": str(tmp_path / "2015.parquet"), "jump": 0.05}, tmp_path)
    assert o["summary"]["jump_rows"] == 0 and o["summary"]["jump_threshold"] == 0.05, "阈值原样写回"
    assert M.run({"action": "audit", "file": str(tmp_path / "2015.parquet"), "jump": 0.002}, tmp_path)["summary"]["jump_rows"] == 2
    with pytest.raises(LabError, match="jump 须是正数"):
        M.run({"action": "audit", "file": str(tmp_path / "2015.parquet"), "jump": -1}, tmp_path)
