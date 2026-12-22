"""期权：合成一套「真值已知」的期权行情（BS、固定波动率）验证期权链的隐含波动率、希腊字母、策略回测的记账恒等式，
以及 tushare 采集的分页 / 增量逻辑（不发真实请求）。"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
pytest.importorskip("pyarrow")

from quantman.lab import LabError  # noqa: E402
from quantman.lab import options as O  # noqa: E402
from quantman.lab import pricing as P  # noqa: E402

SIGMA, RATE, PER_UNIT = 0.22, 0.02, 10000


def _build(tmp: Path, *, flat: bool = False) -> None:
    """造数：50ETF 期权 2025-01-02 ~ 2025-03-31，三个到期月 × 5 档行权价 × 认购认沽；标的走 BS 的几何布朗运动。"""
    rng = np.random.default_rng(5)
    dates = pd.bdate_range("2025-01-02", "2025-03-31")
    s0 = 2.6
    steps = np.zeros(len(dates)) if flat else SIGMA / math.sqrt(252) * rng.standard_normal(len(dates))
    close = s0 * np.exp(np.cumsum(steps))
    expiries = [pd.Timestamp("2025-01-22"), pd.Timestamp("2025-02-26"), pd.Timestamp("2025-03-26")]
    strikes = [round(s0 * m, 3) for m in (0.9, 0.95, 1.0, 1.05, 1.1)]
    basic, daily = [], []
    n = 0
    for e in expiries:
        for k in strikes:
            for cp in ("C", "P"):
                n += 1
                code = f"{10000000 + n}.SH"
                basic.append({"ts_code": code, "exchange": "SSE", "name": f"50ETF购{e:%y%m%d}M0{k * 10000:.0f}",
                              "per_unit": PER_UNIT, "opt_code": "OP510050C" if cp == "C" else "OP510050P",
                              "opt_type": "ETF期权", "call_put": cp, "exercise_type": "欧式", "exercise_price": k,
                              "maturity_date": e.strftime("%Y%m%d"), "list_date": "20241201", "delist_date": e.strftime("%Y%m%d"),
                              "min_price_chg": 0.0001})
                for d, s in zip(dates[dates < e], close[: len(dates[dates < e])], strict=True):
                    t = (e - d).days / 365.0
                    px = P.bs_price(float(s), k, t, RATE, 0.0, SIGMA, "call" if cp == "C" else "put")
                    daily.append({"ts_code": code, "trade_date": d.strftime("%Y%m%d"), "exchange": "SSE", "pre_settle": px,
                                  "pre_close": px, "open": px, "high": px, "low": px, "close": round(px, 4), "settle": px,
                                  "vol": 100, "amount": px * 100 * PER_UNIT, "oi": 1000})
    od = tmp / "data" / "options"
    od.mkdir(parents=True)
    pd.DataFrame(basic).to_parquet(od / "opt_basic_SSE.parquet", index=False)
    pd.DataFrame(daily).to_parquet(od / "opt_daily_SSE.parquet", index=False)
    fund = tmp / "market" / "kline" / "codebased" / "cn_fund" / "1d"
    fund.mkdir(parents=True)
    pd.DataFrame({"time": dates.tz_localize("Asia/Shanghai"), "code": "510050.SH", "open": close, "high": close, "low": close,
                  "close": close, "volume": 1, "amount": 1.0}).to_parquet(fund / "2025.parquet", index=False)


@pytest.fixture
def store(tmp_path, monkeypatch) -> Path:
    _build(tmp_path)
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    monkeypatch.setenv("QUANTMAN_MARKET", str(tmp_path / "market"))
    monkeypatch.delenv("QUANTMAN_OPTIONS_DIR", raising=False)
    monkeypatch.delenv("QUANTMAN_TUSHARE_CONF", raising=False)
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    return tmp_path


def test_chain_recovers_true_volatility_and_expiries(store):
    r = O.run({"action": "chain", "exchange": "SSE", "underlying": "510050", "start": "2025-01-02", "end": "2025-03-31"}, store)
    assert r["rows"] == 1120 and r["contracts"] == 30  # 14 + 39 + 59 个交易日 × 10 份合约 and r["expiries"] == ["2025-01-22", "2025-02-26", "2025-03-26"]
    # 只有 5 档行权价：深度实值 / 虚值的时间价值小于半个最小价位，隐含波动率贴边界取端点值——如实标状态
    assert r["iv_solved"] > 0.6 and "低于无套利下界" not in r["iv_unsolved"]
    assert r["iv_solved"] + r["iv_unsolved"].get("贴无套利边界（取端点值）", 0) / r["rows"] > 0.999
    assert all(0.1 < v < 0.3 for v in r["atm_iv_near_1m"].values()) and r["atm_iv_near_1m"]
    df = pd.read_parquet(store / r["written"])
    assert df.loc[df["iv_status"] == "ok", "iv"].median() == pytest.approx(SIGMA, abs=2e-3)  # 四舍五入到 0.0001 的价格
    assert (df["T"] > 0).all() and df["underlying"].notna().all() and "per_unit" in df.columns
    with pytest.raises(LabError, match="没有标的"):
        O.run({"action": "chain", "exchange": "SSE", "underlying": "510999", "start": "2025-01-02", "end": "2025-01-31"}, store)
    with pytest.raises(LabError, match="start 与 end"):
        O.run({"action": "chain", "exchange": "SSE", "underlying": "510050"}, store)


def test_greeks_signs_and_bounds(store):
    O.run({"action": "chain", "exchange": "SSE", "underlying": "510050", "start": "2025-01-02", "end": "2025-03-31",
           "out": "work/chain.parquet"}, store)
    r = O.run({"action": "greeks", "file": "work/chain.parquet"}, store)
    df = pd.read_parquet(store / r["written"])
    calls, puts = df[df["cp"] == "C"], df[df["cp"] == "P"]
    assert calls["delta"].dropna().between(0, 1).all() and puts["delta"].dropna().between(-1, 0).all()
    assert (df["gamma"].dropna() > 0).all() and (df["vega"].dropna() > 0).all()
    assert (calls["theta"].dropna() < 0).all()  # 无分红时认购的 theta 恒负；深度实值认沽的 theta 可以为正（持有到到期赚carry）
    by_strike = calls.groupby(["date", "strike"])["delta"].mean().reset_index()
    assert by_strike.loc[by_strike.groupby("date")["strike"].idxmin(), "delta"].mean() > \
        by_strike.loc[by_strike.groupby("date")["strike"].idxmax(), "delta"].mean()  # 行权价越高 delta 越低


def test_strategy_accounting_identity_and_signs(store):
    O.run({"action": "chain", "exchange": "SSE", "underlying": "510050", "start": "2025-01-02", "end": "2025-03-31",
           "out": "work/chain.parquet"}, store)
    capital = PER_UNIT * 2.6
    r = O.run({"action": "strategy", "file": "work/chain.parquet", "strategy": "covered_call", "target_dte": 20,
               "min_dte": 5, "capital": capital, "fee_per_contract": 1.3, "out": "work/eq.csv"}, store)
    eq = pd.read_csv(store / "work/eq.csv")
    trades = pd.read_csv(store / r["written_trades"])
    assert r["rolls"] >= 2 and r["days"] == len(eq) == 59 and eq["date"].is_monotonic_increasing  # 到期日当天没有行情
    # 记账恒等式：权益 = 资金基数 + 账户权益 − 首日账户权益；逐笔现金流 + 持仓市值 == 账户权益
    assert np.allclose(eq["equity"], capital + eq["account"] - eq["account"].iloc[0], atol=1e-6)
    cash = 0.0
    for _, t in trades.iterrows():  # 只回放交易日志就能重算现金（股票腿不计佣金）
        sign = -1 if t["action"] == "开仓" else 1
        cash += sign * t["qty"] * (1 if t["kind"] == "stock" else PER_UNIT) * t["price"]
        if t["kind"] != "stock":
            cash -= 1.3 * abs(t["qty"])
    open_legs = trades.groupby("code").qty.sum()
    last = eq.iloc[-1]
    assert cash == pytest.approx(last["cash"], abs=1e-6) and abs(open_legs.sum()) >= 0
    assert r["metrics"]["total_return"] == pytest.approx(last["equity"] / capital - 1, abs=1e-12)
    assert set(r["by_year"]) == {2025} and r["fees_paid"] == pytest.approx(1.3 * len(trades[trades["kind"] != "stock"]), abs=1e-9)


def test_covered_call_on_flat_underlying_earns_theta_and_long_call_loses(store):
    _build_flat = Path(store).parent / "flat"
    _build_flat.mkdir()
    _build(_build_flat, flat=True)
    import os

    old_home, old_market = os.environ["QUANTMAN_HOME"], os.environ["QUANTMAN_MARKET"]
    os.environ["QUANTMAN_HOME"], os.environ["QUANTMAN_MARKET"] = str(_build_flat), str(_build_flat / "market")
    try:
        O.run({"action": "chain", "exchange": "SSE", "underlying": "510050", "start": "2025-01-02", "end": "2025-03-31",
               "out": "work/chain.parquet"}, _build_flat)
        cc = O.run({"action": "strategy", "file": "work/chain.parquet", "strategy": "covered_call", "target_dte": 20,
                    "min_dte": 5, "capital": PER_UNIT * 2.6, "fee_per_contract": 0.0}, _build_flat)
        lc = O.run({"action": "strategy", "file": "work/chain.parquet", "strategy": "long_call", "target_dte": 20,
                    "min_dte": 5, "fee_per_contract": 0.0}, _build_flat)
        assert cc["total_pnl"] - PER_UNIT * 2.6 > 0  # 标的不动：卖出认购赚时间价值
        assert lc["total_pnl"] - lc["params"]["capital"] < 0  # 买入认购亏时间价值
        assert lc["capital_note"].startswith("纯买方") and lc["metrics"]["total_return"] < 0
    finally:
        os.environ["QUANTMAN_HOME"], os.environ["QUANTMAN_MARKET"] = old_home, old_market


def test_strategy_rejects_unknown_name_and_bad_chain(store):
    with pytest.raises(LabError, match="strategy 须是"):
        O.run({"action": "strategy", "file": "x.parquet", "strategy": "iron_condor"}, store)
    with pytest.raises(LabError, match="输入文件不存在"):
        O.run({"action": "strategy", "file": "x.parquet", "strategy": "collar"}, store)


def test_status_and_import_roundtrip(store):
    st = O.run({"action": "status"}, store)
    files = {f["file"]: f for f in st["files"]}
    assert files["opt_daily_SSE.parquet"]["contracts"] == 30 and files["opt_daily_SSE.parquet"]["range"][0] == "20250102"
    src = store / "extra.csv"
    src.write_text("ts_code,trade_date,exchange,close,settle,vol,amount,oi\n10000001.SH,20250401,SSE,0.01,0.01,1,1,1\n", encoding="utf-8")
    r = O.run({"action": "import", "file": "extra.csv", "kind": "daily", "exchange": "sse"}, store)
    assert r["imported"] == 1 and r["rows_total"] == files["opt_daily_SSE.parquet"]["rows"] + 1
    with pytest.raises(LabError, match="缺列"):
        O.run({"action": "import", "file": "extra.csv", "kind": "basic"}, store)
    with pytest.raises(LabError, match="kind 须是"):
        O.run({"action": "import", "file": "extra.csv", "kind": "nope"}, store)


def test_import_refuses_a_file_without_data_rows_and_leaves_no_empty_store(store):
    """只有表头的文件：以前 rc=0、imported=0，还在数据根落一个空的期权库（status 里多出 0 行的文件）。"""
    opts = store / "data" / "options"
    rows_before = {f["file"]: f["rows"] for f in O.run({"action": "status"}, store)["files"]}
    assert rows_before["opt_basic_SSE.parquet"] > 0
    empty = store / "header_only.csv"
    empty.write_text("ts_code,trade_date,exercise_price,close\n", encoding="utf-8")
    with pytest.raises(LabError, match="没有数据行") as e:
        O.run({"action": "import", "file": "header_only.csv", "kind": "daily", "exchange": "SZSE"}, store)
    assert "不写库" in str(e.value) and "ts_code" in str(e.value)
    pd.DataFrame(columns=["ts_code", "call_put", "exercise_price", "maturity_date"]).to_parquet(store / "empty.parquet")
    with pytest.raises(LabError, match="没有数据行"):
        O.run({"action": "import", "file": "empty.parquet", "kind": "basic", "exchange": "SSE"}, store)
    with pytest.raises(LabError, match="没有数据行"):  # 已有的库也不被空文件碰
        O.run({"action": "import", "file": "header_only.csv", "kind": "daily", "exchange": "SSE"}, store)
    assert {f["file"]: f["rows"] for f in O.run({"action": "status"}, store)["files"]} == rows_before, "既不落空库，也不改写已有的库"
    assert not (opts / "opt_daily_SZSE.parquet").exists()
    with pytest.raises(LabError, match="import 需要 file"):
        O.run({"action": "import", "kind": "daily"}, store)


def test_token_requires_configuration(store, monkeypatch):
    for k in ("TUSHARE_TOKEN", "QUANTMAN_TUSHARE_CONF"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(LabError, match="没有 tushare 令牌"):
        O.token()
    monkeypatch.setenv("TUSHARE_TOKEN", "tok")
    assert O.token() == "tok"


def test_fetch_pages_and_is_incremental(store, monkeypatch):
    calls: list[tuple[str, dict]] = []
    fields = ["ts_code", "trade_date", "exchange", "pre_settle", "pre_close", "open", "high", "low", "close", "settle", "vol",
              "amount", "oi"]

    def fake_call(api: str, params: dict):
        calls.append((api, params))
        if api == "opt_daily":
            d = params["trade_date"]
            return fields, [[f"1000000{int(d[-1])}.SH", d, "SSE", 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 1, 1.0, 1]]
        if params.get("offset", 0) == 0:  # 合约表：第一页顶格 12000 行，第二页 500 行
            bfields = ["ts_code", "exchange", "name", "per_unit", "opt_code", "opt_type", "call_put", "exercise_type",
                       "exercise_price", "maturity_date", "list_date", "delist_date", "min_price_chg"]
            return bfields, [[f"{10000000 + i}.SH", "SSE", "x", 10000, "OP510050C", "ETF期权", "C", "欧式", 2.6, "20250122",
                              "20241201", "20250122", 0.0001] for i in range(12000)]
        return ["ts_code"], [["10099999.SH"]]
    monkeypatch.setenv("QUANTMAN_TUSHARE_CONF", str(store / "nope.conf"))
    monkeypatch.setenv("QUANTMAN_OPTIONS_DIR", str(store / "opt2"))  # 空的数据根：从零采集
    monkeypatch.setattr(O, "trade_days", lambda s, e: ["20250102", "20250103"])
    monkeypatch.setattr(O, "_call", fake_call)
    monkeypatch.setattr(O, "token", lambda: "tok")
    r = O.run({"action": "fetch", "exchanges": ["SSE"], "start": "2025-01-02", "end": "2025-01-03", "pause_s": 0}, store)
    assert r["exchanges"]["SSE"]["days_fetched"] == 2 and r["exchanges"]["SSE"]["basic_rows"] == 12001 and r["errors"] == []
    offsets = [p.get("offset") for a, p in calls if a == "opt_basic"]
    assert offsets == [0, 12000]  # 按实际返回的行数推进 offset（接口单页上限是 12000，不是请求的 15000）
    calls.clear()
    r = O.run({"action": "fetch", "exchanges": ["SSE"], "start": "2025-01-02", "end": "2025-01-03", "pause_s": 0}, store)
    assert r["exchanges"]["SSE"]["days_requested"] == 0 and not [a for a, _ in calls if a == "opt_daily"]  # 已有的交易日不重取
    with pytest.raises(LabError, match="不认识的交易所"):
        O.run({"action": "fetch", "exchanges": ["ZCE"]}, store)
    with pytest.raises(LabError, match="start 晚于 end"):
        O.run({"action": "fetch", "exchanges": ["SSE"], "start": "2026-01-01", "end": "2025-01-01"}, store)


def test_call_reports_tushare_errors_and_retries(store, monkeypatch):
    import io
    import urllib.error

    n = {"k": 0}
    real_call = O._call

    def flaky_open(url, data=None, headers=None, timeout=None):
        n["k"] += 1
        if n["k"] < 3:
            raise urllib.error.URLError("boom")
        body = json.dumps({"code": 0, "msg": None, "data": {"fields": ["a"], "items": [[1]]}}).encode()
        return io.BytesIO(body)

    monkeypatch.setattr(O, "token", lambda: "tok")
    monkeypatch.setattr(O.time, "sleep", lambda s: None)
    monkeypatch.setattr(O.urllib.request, "urlopen", flaky_open)
    assert real_call("x", {}) == (["a"], [[1]]) and n["k"] == 3  # 网络抖两次，第三次成功

    def api_error(url, data=None, headers=None, timeout=None):
        return io.BytesIO(json.dumps({"code": 2002, "msg": "权限不足"}).encode())

    monkeypatch.setattr(O.urllib.request, "urlopen", api_error)
    with pytest.raises(LabError, match="权限"):
        real_call("x", {})
