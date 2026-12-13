"""开源数据（akshare）：拉取的归一化、落盘格式与数据中枢一致、kline 的来源选择（auto / hub / open）。"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("pyarrow")

from quantman.lab import marketdata as M  # noqa: E402
from quantman.lab import opendata as O  # noqa: E402


def _hub(tmp_path: Path, monkeypatch) -> Path:
    market = tmp_path / "hub" / "market"
    fut = market / "kline" / "codebased" / "cn_future" / "1d"
    fut.mkdir(parents=True)
    pd.DataFrame({"time": pd.bdate_range("2024-01-01", periods=3, tz="Asia/Shanghai"), "code": "RB.SHF",
                  "open": 1.0, "high": 1.0, "low": 1.0, "close": [1.0, 2.0, 3.0], "volume": 1, "amount": 1.0}
                 ).to_parquet(fut / "2024.parquet", index=False)
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("QUANTMAN_MARKET", str(market))
    monkeypatch.setenv("QUANTMAN_DB", str(tmp_path / "none.sqlite"))
    return tmp_path


def _open(tmp_path: Path, market: str, year: str, closes: list[float], dates=None, code: str = "000300.SH") -> Path:
    p = tmp_path / "home" / "data" / "open" / market / "1d" / f"{year}.parquet"
    p.parent.mkdir(parents=True, exist_ok=True)
    dates = dates if dates is not None else pd.bdate_range(f"{year}-01-01", periods=len(closes), tz="Asia/Shanghai")
    pd.DataFrame({"time": dates, "code": code, "open": 1.0, "high": 1.0, "low": 1.0, "close": closes,
                  "volume": 1, "amount": 1.0}).to_parquet(p, index=False)
    return p


def test_kline_auto_falls_back_to_open_store_when_hub_lacks_the_market(tmp_path, monkeypatch):
    _hub(tmp_path, monkeypatch)
    _open(tmp_path, "cn_index", "2024", [10.0, 11.0, 12.0])
    rec = M.run({"action": "kline", "market": "cn_index", "codes": ["000300.SH"], "start": "2024-01-01",
                 "end": "2024-12-31"}, tmp_path)
    assert rec["source"] == "open" and rec["rows"] == 3 and "开源数据" in rec["source_note"]
    assert rec["head"][0]["date"].startswith("2024-01-0") and rec["head"][-1]["close"] == 12.0


def test_kline_hub_wins_for_markets_the_hub_has_and_open_fills_the_gap(tmp_path, monkeypatch):
    _hub(tmp_path, monkeypatch)
    _open(tmp_path, "cn_future", "2025", [4.0, 5.0], dates=pd.bdate_range("2025-01-01", periods=2, tz="Asia/Shanghai"), code="RB.SHF")
    rec = M.run({"action": "kline", "market": "cn_future", "codes": ["RB.SHF"], "start": "2024-01-01", "end": "2025-12-31"}, tmp_path)
    assert rec["source"] == "hub+open" and rec["rows"] == 5 and rec["time_range"][1].startswith("2025-01-02")
    only = M.run({"action": "kline", "market": "cn_future", "codes": ["RB.SHF"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert only["source"] == "hub"
    forced = M.run({"action": "kline", "market": "cn_future", "codes": ["RB.SHF"], "source": "open", "start": "2024-01-01",
                    "end": "2025-12-31"}, tmp_path)
    assert forced["source"] == "open" and forced["rows"] == 2
    with pytest.raises(O.LabError, match="fetch-open"):
        M.run({"action": "kline", "market": "cn_index", "codes": ["000300.SH"], "source": "open"}, tmp_path)
    with pytest.raises(O.LabError, match="source 须是"):
        M.run({"action": "kline", "market": "cn_index", "source": "wind"}, tmp_path)


def _fake_akshare(monkeypatch, calls: list):
    """假的 akshare：新浪路返回东财式的中文列（东财被限流时的真实形态），并记录调用；东财路一律报限流。"""
    mod = types.ModuleType("akshare")

    def hist(**kw):
        calls.append(("stock_zh_a_hist_sina", kw))
        return pd.DataFrame({"date": ["2023-12-29", "2024-01-02", "2024-01-03"], "open": [9.0, 10.0, 10.2], "close": [9.1, 10.1, 10.3],
                            "high": [9.5, 10.5, 10.4], "low": [8.9, 9.9, 10.0], "volume": [900, 1000, 1100], "amount": [9e5, 1e6, 1.1e6]})
    mod.stock_zh_a_hist_sina = hist
    mod.stock_zh_a_daily = hist
    mod.index_zh_daily_sina = lambda **kw: (calls.append(("index_zh_daily_sina", kw)),
                                            pd.DataFrame({"date": ["2024-01-02"], "open": [3000.0], "close": [3010.0], "high": [3020.0],
                                                          "low": [2990.0], "volume": [1]}))[1]
    mod.futures_main_sina = lambda **kw: (calls.append(("futures_main_sina", kw)),
                                          pd.DataFrame({"日期": ["2023-12-29", "2024-01-02", "2024-01-03"], "开盘价": [1, 1, 1],
                                                        "最高价": [1, 1, 1], "最低价": [1, 1, 1], "收盘价": [9, 10, 11],
                                                        "成交量": [1, 1, 1], "持仓量": [1, 1, 1], "动态结算价": [1, 1, 1]}))[1]

    def limited(**kw):
        raise RuntimeError("Push2RateLimitError: 东方财富 push2 行情服务器断开了连接")
    for n in ("stock_zh_a_hist_em", "index_zh_hist_em", "fund_etf_hist_em", "fund_etf_hist_sina", "stock_hk_hist_em", "stock_us_hist", "stock_us_hist_sina"):
        setattr(mod, n, limited)
    monkeypatch.setitem(sys.modules, "akshare", mod)


def test_fetch_normalizes_chinese_columns_and_writes_hub_compatible_shards(tmp_path, monkeypatch):
    _hub(tmp_path, monkeypatch)
    calls: list = []
    _fake_akshare(monkeypatch, calls)
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert rec["rows"] == 2 and rec["adjust"] == "qfq" and rec["source"].startswith("stock_zh_a_hist_sina")
    assert calls[0] == ("stock_zh_a_hist_sina", {"symbol": "sh600036", "adjust": "qfq"}), "新浪路整段历史拉回再按区间筛（2023-12-29 被筛掉）"
    df = pd.read_parquet(tmp_path / "home" / "data" / "open" / "cn_stock" / "1d" / "2024.parquet")
    assert list(df.columns) == ["time", "code", "open", "high", "low", "close", "volume", "amount"]
    assert str(df["time"].dt.tz) == "Asia/Shanghai" and df["time"].iloc[0].strftime("%H:%M") == "00:00"
    assert df["close"].tolist() == [10.1, 10.3] and df["amount"].iloc[0] == 1e6
    # 期货：主力连续 RB0，整段历史拉回后按日期筛；指数与期货缺省不复权
    rec = O.run({"action": "fetch", "market": "cn_future", "codes": ["RB.SHF"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert rec["rows"] == 2 and rec["adjust"] == "none" and calls[-1] == ("futures_main_sina", {"symbol": "RB0"})
    rec = O.run({"action": "fetch", "market": "cn_index", "codes": ["000300.SH"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert rec["rows"] == 1 and rec["adjust"] == "none"
    assert rec["per_code"][0]["source"] == "sina·none", "指数走新浪、不复权；ETF 走新浪时也是 none（请求的 qfq 不生效）"
    cat = O.run({"action": "catalog"}, tmp_path)
    assert {m["name"] for m in cat["markets"]} == {"cn_stock", "cn_future", "cn_index"} and cat["markets"][0]["codes"] == 1


def test_fetch_reports_upstream_errors_per_code_and_merges_on_refetch(tmp_path, monkeypatch):
    _hub(tmp_path, monkeypatch)
    calls: list = []
    _fake_akshare(monkeypatch, calls)
    rec = O.run({"action": "fetch", "market": "cn_fund", "codes": ["510300.SH"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert rec["rows"] == 0 and "全部失败" in rec["error"] and rec["errors"][0]["code"] == "510300.SH"
    assert "两条路都失败" in rec["errors"][0]["error"] and "sina" in rec["errors"][0]["error"] and "em" in rec["errors"][0]["error"]
    O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    df = pd.read_parquet(tmp_path / "home" / "data" / "open" / "cn_stock" / "1d" / "2024.parquet")
    assert len(df) == 2, "重复拉取按 (time, code) 去重"
    with pytest.raises(O.LabError, match="外汇"):
        O.run({"action": "fetch", "market": "global_fx", "codes": ["USDCNH.FXCM"]}, tmp_path)
    with pytest.raises(O.LabError, match="adjust 须是"):
        O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "adjust": "xx"}, tmp_path)
    src = O.run({"action": "sources"}, tmp_path)
    assert src["akshare_installed"] is True and {s["market"] for s in src["sources"]} == set(O.SOURCES)
    assert "global_fx" in src["not_available"]


def test_cli_open_status_runs_in_the_lab_interpreter(tmp_path):
    from quantman import cli

    rc = cli.main(["data", "open-status", "--home", str(tmp_path)])
    assert rc == 0


def test_catalog_and_capabilities_expose_open_data_without_local_paths(tmp_path, monkeypatch):
    _hub(tmp_path, monkeypatch)
    _open(tmp_path, "cn_index", "2024", [10.0, 11.0])
    monkeypatch.setenv("QUANTMAN_OPTIONS_DIR", str(tmp_path / "options"))
    cat = M.run({"action": "catalog"}, tmp_path)
    assert cat["open_data"]["markets"][0]["name"] == "cn_index" and cat["open_data"]["markets"][0]["rows"] == 2
    assert str(tmp_path) in cat["open_data"]["root"]  # 命令行输出里给全路径无妨；dashboard 只显示相对说法
    assert "/tmp/" not in json.dumps(cat["options"]) and "/home/" not in json.dumps(cat["options"]), "期权库不把本机绝对路径带给页面"
