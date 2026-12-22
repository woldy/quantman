"""示例行情（demo seed、研究基准的合成数据）必须与真实行情分得清、碰不坏。

2026-12-22 净室审查时发现的三层问题：
① 数据集总目录把它列成「开源日线（akshare / yfinance 抓取时落盘）」；
② 之后拉真实行情时「增量」只接尾巴，真实的尾巴接在合成数据后面，两段口径不同的数据拼成一条序列；
③ ``demo seed --force`` 会把同名年份的真实分片整个覆盖掉。
另有一条同处查出的：「增量」不看库里最早一天，先拉过一小段再建更早起点的任务，那个代码永远缺历史、运行记录却报成功。
"""
from __future__ import annotations

import json
import sys
import time
import types
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("pyarrow")

from quantman import datajobs as J  # noqa: E402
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


def _in_process(cwd: Path):
    """下载任务的数值栈那一步换成进程内直接跑配方：运行记录的口径（新增行数、补历史、替换示例行情）要对着真实落盘来验。"""
    def runner(home, spec, *, full, timeout):
        return types.SimpleNamespace(ok=True, output_tail="", borrowed=False, data=O.run(J.lab_params(spec, full=full)[1], cwd))
    return runner


def _stored(home: Path, market: str = "cn_stock") -> int:
    files = sorted((home / "data" / "open" / market / "1d").glob("*.parquet"))
    return sum(len(pd.read_parquet(f, columns=["code"])) for f in files)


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
    assert (rec["new_rows"], rec["per_code"][0]["new_rows"], rec["refetch"]) == (2, 2, True), "拉回 3 行，库里只多出 2 行（2024-01-02 已有）"
    df = pd.read_parquet(home / "data" / "open" / "cn_stock" / "1d" / "2023.parquet")
    assert df["code"].tolist() == ["600036.SH"] and str(df["time"].iloc[0].date()) == "2023-12-29"
    # 起点不早于库里最早一天：照旧只看尾巴，已是最新就不碰上游
    calls.clear()
    again = O.run({"action": "fetch", "market": "cn_stock", "codes": ["600036.SH"], "start": "2024-01-01", "end": "2024-01-03",
                   "incremental": True}, tmp_path)
    hit = next(p for p in again["per_code"] if p["code"] == "600036.SH")
    assert hit["up_to_date"] is True and hit.get("backfill") is None and calls == [], "已是最新：不碰上游"
    assert again["new_rows"] == 0 and again["rows"] == 0 and "refetch" not in again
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


def test_a_code_missing_from_the_store_is_noted_on_the_first_pull(tmp_path, monkeypatch):
    """库里没有的代码：第一次就从任务起点整段拉；数据源最早一天比起点晚一个多月，这一次就把结论记进 .backfill.json。
    此前备忘录要等第二次运行才写——第二次把整段重拉一遍（库里一行没多），却报「新增 3626 行」。"""
    home = _home(tmp_path, monkeypatch)
    calls: list = []
    _fake_akshare(monkeypatch, calls)           # 假源最早一天 2023-12-29：比任务起点 2016-01-01 晚得多
    J.add(home, {"id": "new", "source": "open", "market": "cn_stock", "codes": ["688981.SH", "601318.SH"], "start": "2016-01-01",
                 "end": "2024-01-03"})
    first = J.run(home, "new", runner=_in_process(tmp_path))
    assert first["status"] == "ok" and (first["rows"], first["fetched"]) == (6, 6) and "refetch" not in first, first
    assert all(p.get("backfill") is None for p in first["per_code"]), "头一回拉不是「补历史」：不标"
    mem = json.loads((home / "data" / "open" / "cn_stock" / O.BACKFILL_MEM).read_text(encoding="utf-8"))
    assert mem == {"688981.SH": {"attempted_from": "2016-01-01", "first": "2023-12-29", "at": time.strftime("%Y-%m-%d")},
                   "601318.SH": {"attempted_from": "2016-01-01", "first": "2023-12-29", "at": time.strftime("%Y-%m-%d")}}, mem
    calls.clear()
    second = J.run(home, "new", runner=_in_process(tmp_path))
    assert calls == [] and (second["rows"], second["fetched"], second["up_to_date"]) == (0, 0, 2), "第二次只看尾巴：不整段重拉、不虚报新增"
    assert _stored(home) == 6 and "refetch" not in second
    # 数据源有起点附近的数据（只晚几天）：不算缺历史，也不写备忘录
    J.add(home, {"id": "near", "source": "open", "market": "cn_stock", "codes": ["000001.SZ"], "start": "2023-12-20", "end": "2024-01-03"})
    rec = J.run(home, "near", runner=_in_process(tmp_path))
    assert rec["status"] == "ok" and rec["rows"] == 3
    noted = json.loads((home / "data" / "open" / "cn_stock" / O.BACKFILL_MEM).read_text(encoding="utf-8"))
    assert "000001.SZ" not in noted, "只晚几天不算缺历史：不写备忘录"


def test_job_records_the_rows_that_actually_landed_not_what_was_fetched(tmp_path, monkeypatch):
    """运行记录的「新增行数」是落盘按 (time, code) 去重后的真实增量；整段重拉（补历史 / --full）单独标「重拉 N 行，新增 M 行」。
    此前记的是拉到的行数：--full 重拉报「新增 4353 行」而库里一行没多。"""
    home = _home(tmp_path, monkeypatch)
    _real(tmp_path)                                         # 库里已有 600036.SH 的 2024-01-01、01-02 两天
    calls: list = []
    _fake_akshare(monkeypatch, calls)
    J.add(home, {"id": "bf", "source": "open", "market": "cn_stock", "codes": ["600036.SH"], "start": "2023-01-01", "end": "2024-01-03"})
    rec = J.run(home, "bf", runner=_in_process(tmp_path))
    assert rec["status"] == "ok" and rec["refetch"] is True and rec["per_code"][0]["backfill"] is True
    assert (rec["fetched"], rec["rows"]) == (3, 2) and rec["per_code"][0]["new_rows"] == 2, "拉回 3 行，库里只多出 2 行（01-02 已有）"
    assert _stored(home) == 4
    full = J.run(home, "bf", full=True, runner=_in_process(tmp_path))
    assert (full["status"], full["fetched"], full["rows"], full["refetch"]) == ("ok", 3, 0, True), "--full：重拉 3 行，新增 0 行"
    assert _stored(home) == 4
    # 同一行被另一个任务拉过不算又新增一次：第二个任务整段重拉，库里还是 4 行
    J.add(home, {"id": "again", "source": "open", "market": "cn_stock", "codes": ["600036.SH"], "start": "2023-01-01", "end": "2024-01-03"})
    other = J.run(home, "again", full=True, runner=_in_process(tmp_path))
    assert (other["fetched"], other["rows"]) == (3, 0) and _stored(home) == 4
    text = J.jobs_dir(home).joinpath("bf.runs.jsonl").read_text(encoding="utf-8")
    assert '"refetch": true' in text and '"backfill": true' in text and '"new_rows": 2' in text


def test_job_record_says_the_synthetic_store_was_replaced(tmp_path, monkeypatch):
    """下载任务整库替换示例行情：运行记录里写明（几个分片、一句说明）——此前只有手动 fetch-open 的标准输出里有，文件里没有一个字。"""
    home = _home(tmp_path, monkeypatch)
    demo.seed(home)
    _fake_akshare(monkeypatch, [])
    J.add(home, {"id": "rep", "source": "open", "market": "cn_stock", "codes": ["600036.SH"], "start": "2023-12-01", "end": "2024-01-03"})
    rec = J.run(home, "rep", runner=_in_process(tmp_path))
    assert rec["status"] == "ok" and rec["replaced_synthetic"]["files"] == 5 and "整库替换" in rec["replaced_synthetic"]["note"], rec
    assert (rec["rows"], rec["fetched"]) == (3, 3) and "refetch" not in rec, "合成库整个换掉：拉回的 3 行都是真实新增，不算整段重拉"
    assert SY.read(home, "cn_stock") is None and _stored(home) == 3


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
