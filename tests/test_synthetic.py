"""示例行情（demo seed、研究基准的合成数据）必须与真实行情分得清、碰不坏。

2026-12-22 净室审查时发现的三层问题：
① 数据集总目录把它列成「开源日线（akshare / yfinance 抓取时落盘）」；
② 之后拉真实行情时「增量」只接尾巴，真实的尾巴接在合成数据后面，两段口径不同的数据拼成一条序列；
③ ``demo seed --force`` 会把同名年份的真实分片整个覆盖掉。
另有一条同处查出的：「增量」不看库里最早一天，先拉过一小段再建更早起点的任务，那个代码永远缺历史、运行记录却报成功。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("pyarrow")

from quantman import datasets as DS  # noqa: E402
from quantman import demo  # noqa: E402
from quantman import synthetic as SY  # noqa: E402
from quantman.cli import main  # noqa: E402
from quantman.lab import marketdata as M  # noqa: E402
from quantman.lab import opendata as O  # noqa: E402


def _home(tmp_path: Path, monkeypatch) -> Path:
    """临时数据根；行情目录指到不存在的位置（没有数据中枢），开源数据库就在数据根里。"""
    home = tmp_path / "home"
    monkeypatch.setenv("QUANTMAN_HOME", str(home))
    monkeypatch.setenv("QUANTMAN_MARKET", str(tmp_path / "nohub"))
    monkeypatch.setenv("QUANTMAN_DB", str(tmp_path / "none.sqlite"))
    return home


def _fake_akshare(monkeypatch, calls: list) -> None:
    """假的 akshare：新浪路回三天数据（2023-12-29、2024-01-02、2024-01-03），东财路一律限流。"""
    mod = types.ModuleType("akshare")

    def hist(**kw):
        calls.append(("stock_zh_a_hist_sina", kw))
        return pd.DataFrame({"date": ["2023-12-29", "2024-01-02", "2024-01-03"], "open": [9.0, 10.0, 10.2], "close": [9.1, 10.1, 10.3],
                             "high": [9.5, 10.5, 10.4], "low": [8.9, 9.9, 10.0], "volume": [900, 1000, 1100], "amount": [9e5, 1e6, 1.1e6]})
    mod.stock_zh_a_hist_sina = hist
    mod.stock_zh_a_daily = hist

    def limited(**kw):
        raise RuntimeError("Push2RateLimitError: 东方财富 push2 行情服务器断开了连接")
    for n in ("stock_zh_a_hist_em", "index_zh_hist_em", "fund_etf_hist_em", "fund_etf_hist_sina", "stock_hk_hist_em", "stock_us_hist",
              "stock_us_hist_sina", "index_zh_daily_sina", "futures_main_sina"):
        setattr(mod, n, limited)
    monkeypatch.setitem(sys.modules, "akshare", mod)


def _real(tmp_path: Path, code: str = "600036.SH", year: str = "2024", n: int = 2) -> Path:
    """库里已有的真实行情（一小段）。"""
    p = tmp_path / "home" / "data" / "open" / "cn_stock" / "1d" / f"{year}.parquet"
    p.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"time": pd.bdate_range(f"{year}-01-01", periods=n, tz="Asia/Shanghai"), "code": code, "open": 1.0, "high": 1.0,
                  "low": 1.0, "close": [10.0, 11.0][:n], "volume": 1, "amount": 1.0}).to_parquet(p, index=False)
    return p


def _entry(root: Path, id_: str = "open:cn_stock") -> dict:
    return next(d for d in DS.catalog(root)["datasets"] if d["id"] == id_)


def test_demo_seed_marks_the_store_and_every_reader_says_so(tmp_path, monkeypatch, capsys):
    home = _home(tmp_path, monkeypatch)
    demo.seed(home)
    info = SY.read(home, "cn_stock")
    assert info and info["synthetic"] and info["codes"] == 300 and info["range"] == ["2019-01-02", "2023-10-31"]
    entry = _entry(home)
    assert entry["kind"] == "open" and entry["synthetic"] is True and "合成" in entry["note"] and "不是真实行情" in entry["note"]
    assert "按形状认出" not in entry["note"] and "demo seed" in entry["note"], "有标记就按标记说是谁生成的，不说是「v0.1.4 及更早的」"
    assert main(["data", "catalog", "--home", str(home)]) == 0
    assert "open:cn_stock  示例行情（合成数据）" in capsys.readouterr().out
    status = O.run({"action": "catalog"}, tmp_path)
    m = next(x for x in status["markets"] if x["name"] == "cn_stock")
    assert m["synthetic"] is True and "合成" in m["note"]
    rec = M.run({"action": "kline", "market": "cn_stock", "codes": ["600000.SH"], "start": "2020-01-01", "end": "2020-03-31"}, tmp_path)
    assert rec["synthetic"] is True and rec["source_note"] == rec["note"] and "合成" in rec["note"], "行情工具读到合成行情要带说明"


def test_marker_is_read_from_the_data_root_whatever_the_shape(tmp_path, monkeypatch, capsys):
    """带标记的合成库按标记认，不看形状：形状不同于 v0.1.4 示例（一片、50 只）也必须标成示例行情。

    2026-12-22 净室复验抓到：目录那一页数 parent 的层数多数了一层，标记永远读不到——默认示例数据只是碰巧被「按形状认」兜住，
    还被说成「v0.1.4 及更早的 demo seed 生成」；形状不同的合成库在目录里仍被标成「开源日线」。
    """
    home = _home(tmp_path, monkeypatch)
    p = tmp_path / "home" / "data" / "open" / "cn_stock" / "1d" / "2019.parquet"
    p.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"time": pd.bdate_range("2019-01-02", periods=50, tz="Asia/Shanghai"),
                  "code": [f"{600000 + i:06d}.SH" for i in range(50)], "open": 1.0, "high": 1.0, "low": 1.0,
                  "close": 10.0, "volume": 1, "amount": 1.0}).to_parquet(p, index=False)
    SY.mark(home, "cn_stock", codes=50, first="2019-01-02", last="2019-03-22")
    entry = _entry(home)
    assert entry["synthetic"] is True and "合成" in entry["note"] and "synthetic_legacy" not in entry
    assert "按形状认出" not in entry["note"] and "研究基准" in entry["note"], entry["note"]
    assert main(["data", "catalog", "--home", str(home)]) == 0
    assert "open:cn_stock  示例行情（合成数据）" in capsys.readouterr().out
    assert main(["data", "inspect", "open:cn_stock", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "示例行情（合成数据）" in out and "开源日线（akshare" not in out and "按形状认出" not in out
    # 标记没了、形状也不是旧示例：就是一份普通的开源日线
    (home / "data" / "open" / "cn_stock" / SY.NAME).unlink()
    entry = _entry(home)
    assert "synthetic" not in entry and "开源日线" in entry["note"]
    status = O.run({"action": "catalog"}, tmp_path)
    assert next(x for x in status["markets"] if x["name"] == "cn_stock").get("synthetic") is None


def test_real_fetch_replaces_the_synthetic_store_instead_of_appending_to_it(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    demo.seed(home)
    calls: list = []
    _fake_akshare(monkeypatch, calls)
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600000.SH"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert rec["rows"] == 2 and rec["replaced_synthetic"]["files"] == 5, rec
    assert SY.read(home, "cn_stock") is None and SY.store(home, "cn_stock") is None
    files = sorted((home / "data" / "open" / "cn_stock" / "1d").glob("*.parquet"))
    assert [f.stem for f in files] == ["2024"], "合成数据的五年分片被移走，库里只剩真实行情"
    assert "synthetic" not in _entry(home)
    # 增量也不认合成数据是「已有的」：任务起点是 2015 就从 2015 拉，而不是接着 2023-10-31 的合成尾巴
    home2 = tmp_path / "home2"
    demo.seed(home2)
    monkeypatch.setenv("QUANTMAN_HOME", str(home2))
    calls.clear()
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600000.SH"], "start": "2015-01-01", "end": "2024-12-31",
                 "incremental": True}, tmp_path)
    assert rec["up_to_date"] == 0 and rec["rows"] == 3 and rec["replaced_synthetic"]["files"] == 5, rec
    assert calls[0][1].get("symbol") == "sh600000", "从任务起点整段拉，没有因为合成数据的最后一天而跳过"
    assert sorted(p.stem for p in (home2 / "data" / "open" / "cn_stock" / "1d").glob("*.parquet")) == ["2023", "2024"], "从任务起点 2015 拉：假源给的三天里有一天在 2023"


def test_incremental_backfills_history_before_the_first_stored_day(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    _real(tmp_path)
    calls: list = []
    _fake_akshare(monkeypatch, calls)
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2023-01-01", "end": "2024-12-31",
                 "incremental": True}, tmp_path)
    assert rec["per_code"][0]["backfill"] is True and rec["rows"] == 3, "库里最早一天（2024-01-01）晚于任务起点（2023）：整段重拉，补上 2023-12-29"
    df = pd.read_parquet(home / "data" / "open" / "cn_stock" / "1d" / "2023.parquet")
    assert df["code"].tolist() == ["600036.SH"] and str(df["time"].iloc[0].date()) == "2023-12-29"
    # 起点不早于库里最早一天：照旧只看尾巴，已是最新就不碰上游
    calls.clear()
    again = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2024-01-01", "end": "2024-01-03",
                   "incremental": True}, tmp_path)
    hit = next(p for p in again["per_code"] if p["code"] == "600036.SH")
    assert hit["up_to_date"] is True and hit.get("backfill") is None and calls == [], "已是最新：不碰上游"
    # 数据源没有 2023-12-29 之前的数据（假源只有这三天）：补过一次就记下来，之后只看尾巴、不再为「缺历史」请求上游
    calls.clear()
    O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2023-01-01", "end": "2024-01-03",
           "incremental": True}, tmp_path)
    assert calls == [] and (home / "data" / "open" / "cn_stock" / O.BACKFILL_MEM).is_file()
    # 任务起点比上次试过的还早：再补一次
    calls.clear()
    O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2022-01-01", "end": "2024-01-03",
           "incremental": True}, tmp_path)
    assert len(calls) == 1
    # 只晚几天不算缺历史：起点那天没数据 / 新券上市，照旧只拉尾巴
    _real(tmp_path, code="301999.SZ", year="2024", n=1)
    calls.clear()
    late = O.run({"action": "fetch", "market": "cn_stock", "codes": ["301999.SZ"], "start": "2023-12-25", "end": "2024-01-03",
                  "incremental": True}, tmp_path)
    one = next(p for p in late["per_code"] if p["code"] == "301999.SZ")
    assert one.get("backfill") is None and one["from"] == "2024-01-02", "起点只比库里最早一天早几天：不算缺历史，只拉尾巴"


def test_legacy_demo_without_marker_is_recognised_by_shape(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    demo.seed(home)
    (home / "data" / "open" / "cn_stock" / SY.NAME).unlink()          # v0.1.4 的示例行情没有标记
    assert SY.read(home, "cn_stock") is None
    assert SY.store(home, "cn_stock")["legacy"] is True
    entry = _entry(home)
    assert entry["synthetic"] is True and entry["synthetic_legacy"] is True and "按形状认出" in entry["note"]
    _fake_akshare(monkeypatch, [])
    rec = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600000.SH"], "start": "2024-01-01", "end": "2024-12-31"}, tmp_path)
    assert rec["replaced_synthetic"]["files"] == 5


def test_demo_seed_force_never_overwrites_real_data(tmp_path, monkeypatch, capsys):
    home = _home(tmp_path, monkeypatch)
    _real(tmp_path)
    before = (home / "data" / "open" / "cn_stock" / "1d" / "2024.parquet").read_bytes()
    with pytest.raises(demo.DemoRefused, match="已经是真实行情"):
        demo.seed(home, force=True)
    assert (home / "data" / "open" / "cn_stock" / "1d" / "2024.parquet").read_bytes() == before, "真实分片一个字节不动"
    assert sorted((home / "data" / "open" / "cn_stock" / "1d").glob("*.parquet")) == [home / "data" / "open" / "cn_stock" / "1d" / "2024.parquet"]
    capsys.readouterr()
    assert main(["demo", "seed", "--force", "--home", str(home)]) == 2
    assert "不会覆盖" in capsys.readouterr().err and not (home / "research").exists()
    # 库里仍是示例行情时 --force 照旧重建
    demo.seed(tmp_path / "fresh")
    assert main(["demo", "seed", "--force", "--home", str(tmp_path / "fresh")]) == 0
