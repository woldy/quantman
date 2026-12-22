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


def _fake_yfinance(monkeypatch, calls: list, frame=None):
    """假的 yfinance：Ticker(t).history(...) 返回带时区的英文列表；记录请求的代码与复权口径。不打真网。"""
    mod = types.ModuleType("yfinance")

    class Ticker:
        def __init__(self, t):
            self.t = t

        def history(self, start, end, interval, auto_adjust, timeout):
            calls.append({"ticker": self.t, "start": start, "end": end, "auto_adjust": auto_adjust})
            if frame is None:
                raise ConnectionError("Cookie/crumb fetch failed")
            return frame

    mod.Ticker = Ticker
    monkeypatch.setitem(sys.modules, "yfinance", mod)


def _yf_frame() -> pd.DataFrame:
    idx = pd.DatetimeIndex(["2024-01-02", "2024-01-03"], tz="America/New_York")
    return pd.DataFrame({"Open": [180.0, 181.0], "High": [182.0, 183.0], "Low": [179.0, 180.0],
                         "Close": [181.5, 182.5], "Volume": [1000, 1100]}, index=idx)


def test_yfinance_is_the_third_lane_for_us_and_hk_shares(tmp_path, monkeypatch):
    _hub(tmp_path, monkeypatch)
    calls: list = []
    _fake_akshare(monkeypatch, calls)  # 东财与新浪两条路都被限流
    ycalls: list = []
    _fake_yfinance(monkeypatch, ycalls, _yf_frame())
    rec = O.run({"action": "fetch", "market": "us_stock", "codes": ["105.MSFT"], "start": "2024-01-01", "end": "2024-01-05"}, tmp_path)
    assert rec["rows"] == 2 and rec["per_code"][0]["source"].startswith("yfinance·qfq") and "非官方" in rec["per_code"][0]["source"]
    assert ycalls[0] == {"ticker": "MSFT", "start": "2024-01-01", "end": "2024-01-06", "auto_adjust": True}, \
        "去掉东财的市场前缀；end 含当天（yfinance 的 end 不含，多要一天）；qfq → auto_adjust"
    df = pd.read_parquet(tmp_path / "home" / "data" / "open" / "us_stock" / "1d" / "2024.parquet")
    assert list(df.columns) == ["time", "code", "open", "high", "low", "close", "volume", "amount"]
    assert df["close"].tolist() == [181.5, 182.5] and df["volume"].tolist() == [1000, 1100] and df["amount"].isna().all()
    assert str(df["time"].dt.tz) == "America/New_York" and df["time"].dt.hour.eq(0).all(), "yfinance 自带时区：转换而不是重复本地化"
    rec = O.run({"action": "fetch", "market": "hk_stock", "codes": ["00700.HK"], "start": "2024-01-01", "end": "2024-01-05", "adjust": "none"}, tmp_path)
    assert rec["rows"] == 2 and ycalls[-1]["ticker"] == "0700.HK" and ycalls[-1]["auto_adjust"] is False
    df = pd.read_parquet(tmp_path / "home" / "data" / "open" / "hk_stock" / "1d" / "2024.parquet")
    assert str(df["time"].dt.tz) == "Asia/Hong_Kong" and df["close"].tolist() == [181.5, 182.5]
    assert O._yf_code("us_stock", "AAPL") == "AAPL" and O._yf_code("us_stock", "105.BRK.B") == "BRK.B"


def test_yfinance_lane_failures_are_reported_not_invented(tmp_path, monkeypatch):
    _hub(tmp_path, monkeypatch)
    calls: list = []
    _fake_akshare(monkeypatch, calls)
    ycalls: list = []
    _fake_yfinance(monkeypatch, ycalls)  # yfinance 也不通（本机实测形态：Cookie/crumb 取不到）
    rec = O.run({"action": "fetch", "market": "us_stock", "codes": ["105.MSFT"], "start": "2024-01-01", "end": "2024-01-05"}, tmp_path)
    assert rec["rows"] == 0 and "三条路都失败" in rec["errors"][0]["error"]
    assert "em" in rec["errors"][0]["error"] and "sina" in rec["errors"][0]["error"] and "yfinance" in rec["errors"][0]["error"]
    assert not (tmp_path / "home" / "data" / "open" / "us_stock").exists(), "拿不到数据就不落盘"
    _fake_yfinance(monkeypatch, ycalls, _yf_frame())
    rec = O.run({"action": "fetch", "market": "us_stock", "codes": ["105.MSFT"], "start": "2024-01-01", "end": "2024-01-05",
                         "adjust": "hfq"}, tmp_path)
    assert rec["rows"] == 0 and "不支持后复权" in rec["errors"][0]["error"]
    src = O.run({"action": "sources"}, tmp_path)
    assert src["yfinance_installed"] is True
    assert "yfinance" in next(x for x in src["sources"] if x["market"] == "us_stock")["interface"]
    assert "yfinance" not in next(x for x in src["sources"] if x["market"] == "cn_stock")["interface"], "A 股不走 Yahoo"
    monkeypatch.setitem(sys.modules, "yfinance", None)
    src = O.run({"action": "sources"}, tmp_path)
    assert src["yfinance_installed"] is False


def test_fetch_incremental_only_pulls_what_the_store_lacks(tmp_path, monkeypatch):
    """下载任务走的是 incremental：库里已有的代码只拉它最后一天之后的日子，已经到期的代码不再碰上游；
    库里没有的代码照常从头的日期拉。"""
    _hub(tmp_path, monkeypatch)
    calls: list = []
    _fake_akshare(monkeypatch, calls)
    _open(tmp_path, "cn_stock", "2024", [9.9, 10.1], dates=pd.bdate_range("2024-01-01", periods=2, tz="Asia/Shanghai"), code="600036.SH")
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH", "000001.SZ"], "start": "2024-01-01", "end": "2024-01-03",
                 "incremental": True}, tmp_path)
    by_code = {p["code"]: p for p in rec["per_code"]}
    assert rec["incremental"] is True and rec["up_to_date"] == 0
    assert by_code["600036.SH"]["from"] == "2024-01-03" and by_code["600036.SH"]["rows"] == 1, "库里到 01-02：只拉 01-03"
    assert by_code["000001.SZ"]["from"] == "2024-01-01" and by_code["000001.SZ"]["rows"] == 2, "库里没有：从头拉"
    sina = [kw for name, kw in calls if name == "stock_zh_a_hist_sina"]
    assert {"symbol": "sz000001", "adjust": "qfq"} in sina and {"symbol": "sh600036", "adjust": "qfq"} in sina
    df = pd.read_parquet(tmp_path / "home" / "data" / "open" / "cn_stock" / "1d" / "2024.parquet")
    got = df[df["code"] == "600036.SH"].sort_values("time")
    assert len(got) == 3 and str(got["time"].iloc[-1].date()) == "2024-01-03" and got["close"].tolist()[-1] == 10.3, "新的一天接在原来两天之后"
    assert df["code"].nunique() == 2
    # 已经到期的代码：不再请求上游，记一条「已是最新」
    calls.clear()
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH", "000001.SZ"], "start": "2024-01-01", "end": "2024-01-03",
                 "incremental": True}, tmp_path)
    assert rec["up_to_date"] == 2 and rec["rows"] == 0 and not calls, "都到最新了：一次上游都不请求"
    assert all(p["up_to_date"] and p["range"] == ["2024-01-03", "2024-01-03"] for p in rec["per_code"])
    # 不给 incremental 就是原来的行为：整段重拉（落盘时按 (time, code) 去重）
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2024-01-01", "end": "2024-01-03"}, tmp_path)
    assert rec["incremental"] is False and calls and rec["up_to_date"] == 0
    df = pd.read_parquet(tmp_path / "home" / "data" / "open" / "cn_stock" / "1d" / "2024.parquet")
    assert len(df[df["code"] == "600036.SH"]) == 3, "重拉不产生重复行"


# ------------------------------------------------------------------ 2026-12-22 净室复查：返回空表也是失败
def test_fetch_treats_an_empty_table_as_a_failed_lane(tmp_path, monkeypatch):
    """备用路返回空表（不抛异常）也是失败（D2b-28）：此前 rc=0、errors 为空，只在 per_code 里留一行 rows=0。"""
    _hub(tmp_path, monkeypatch)
    calls: list = []
    _fake_akshare(monkeypatch, calls)
    mod = sys.modules["akshare"]
    mod.stock_zh_a_hist_sina = lambda **kw: (calls.append(("sina", kw)), pd.DataFrame())[1]
    mod.stock_zh_a_hist_em = lambda **kw: (calls.append(("em", kw)), pd.DataFrame())[1]  # 东财这条路回空表、不抛异常
    mod.futures_main_sina = lambda **kw: (calls.append(("futures", kw)), pd.DataFrame())[1]
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert rec["rows"] == 0 and rec["errors"] and rec["error"].startswith("全部失败"), "全部代码 0 行：顶层带 error（命令行退出码 1）"
    assert "两条路都失败" in rec["errors"][0]["error"] and "sina: 返回空表（0 行）" in rec["errors"][0]["error"]
    assert "em: 返回空表（0 行）" in rec["errors"][0]["error"], "哪条路返回了 0 行要写清"
    assert [n for n, _ in calls] == ["sina", "em"] and rec["per_code"] == []
    rec = O.run({"action": "fetch", "market": "cn_future", "codes": ["RB.SHF"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert "sina: 返回空表（0 行）" in rec["errors"][0]["error"] and "error" in rec
    assert not (tmp_path / "home" / "data" / "open").exists(), "拿不到数据就不落盘"
    # 一个代码好、一个代码空：好的照常落盘，空的记进 errors（既有约定：部分失败不中止整次拉取）
    ok = pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "open": [10.0, 10.2], "close": [10.1, 10.3],
                       "high": [10.5, 10.4], "low": [9.9, 10.0], "volume": [1, 1], "amount": [1.0, 1.0]})
    mod.stock_zh_a_hist_sina = lambda **kw: (calls.append(("sina", kw)), ok if "600036" in str(kw.get("symbol")) else pd.DataFrame())[1]
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH", "000001.SZ"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert rec["rows"] == 2 and [e["code"] for e in rec["errors"]] == ["000001.SZ"] and "error" not in rec


def test_incremental_tail_with_no_new_rows_is_reported_not_failed(tmp_path, monkeypatch):
    """只拉尾巴（库里最后一天之后）时上游给 0 行是常态（非交易日 / 还没更新）：不记失败，但明写出来——
    此前 rows: 0、不置一词。整段拉取遇到同样的空表仍然按失败记（见上一条）。"""
    _hub(tmp_path, monkeypatch)
    calls: list = []
    _fake_akshare(monkeypatch, calls)  # 数据源到 2024-01-03 为止
    _open(tmp_path, "cn_stock", "2024", [10.1, 10.3, 10.4], dates=pd.bdate_range("2024-01-02", periods=3, tz="Asia/Shanghai"),
          code="600036.SH")
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2024-01-01", "end": "2024-01-06",
                 "incremental": True}, tmp_path)
    assert rec["errors"] == [] and "error" not in rec and rec["rows"] == 0 and rec["up_to_date"] == 0
    tail = rec["per_code"][0]
    assert tail["rows"] == 0 and tail["from"] == "2024-01-05" and "没有新数据" in tail["empty"]  # 库里最后一天（01-04）之后
    assert "sina: 返回空表（0 行）" in tail["empty"] and "em: RuntimeError" in tail["empty"], "新浪答了 0 行；东财限流那一条照抄，不藏"
