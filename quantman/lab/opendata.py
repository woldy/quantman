"""开源数据：用 akshare（免费的公开数据接口）把行情拉到 QuantMan 自己的数据根，不依赖任何私有数据。

QuantMan 是开源项目，不能假设使用者手里有一座数据中枢。这里把公开数据源拉成和数据中枢**同一种分片格式**
（``<数据根>/data/open/<市场>/1d/<年>.parquet``，列 time / code / open / high / low / close / volume / amount），
于是同一套 ``market-data kline``、同一个研究员工具、同一批任务书，在有 / 没有数据中枢的机器上都能跑。

数据源与口径（写在输出里，研报照抄）：

- A 股个股 / ETF / 指数 / 港股 / 美股：东方财富的日线接口，``adjust`` 缺省 ``qfq``（前复权；指数与期货不复权）；
  时间戳记在交易日 00:00（本地时区），与数据中枢的 09:30 只是写法不同（读取时都归一成本地日期）。
- 国内期货：新浪的主力连续合约（``RB0`` 这类），**换月与复权规则由数据源决定、未公开**——研究换月规则要自己从逐合约构建。
- 港股 / 美股的第三条路：**yfinance**（Apache-2.0，可选依赖 ``[open-data-yf]``）——Yahoo Finance 的**非官方**接口，
  代码换算：美股去掉东财的市场前缀（105.MSFT → MSFT）、港股补足 4 位（00700.HK → 0700.HK）；``qfq`` 对应
  ``auto_adjust=True``（按拆分与分红调整的 OHLC，近似前复权），不支持 ``hfq``；可能被限流或整站不通，如实报。
- 加密 / 宏观 / 财务：暂无开源接入（需要 ccxt / FRED 等，网络与授权各不相同），如实列在 ``sources`` 里。

akshare 是可选依赖（``pip install -e ".[open-data]"``）；接口随上游网站变动，失败就如实报错，不编数据。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pandas as pd

from . import LabError
from .marketdata import MARKETS

EMPTY_LANE = "返回空表（0 行）"


class UpstreamError(LabError):
    """上游数据源每条路都失败（限流 / 改名 / 网络 / 返回空表）：按代码记进 errors，不让整次拉取作废。

    ``reasons`` 是每条路各为什么失败——此前一条路「返回空表」被当成成功：代码不存在时 rc=0、errors 为空，
    只在 per_code 里留一行 rows=0（2026-12-22 净室复查），脚本无从判断失败。
    """

    def __init__(self, message: str, reasons: tuple[str, ...] = ()):
        super().__init__(message)
        self.reasons = tuple(reasons)


TZ = {"cn_stock": "Asia/Shanghai", "cn_index": "Asia/Shanghai", "cn_fund": "Asia/Shanghai", "cn_future": "Asia/Shanghai",
      "cn_cb": "Asia/Shanghai", "hk_stock": "Asia/Hong_Kong", "us_stock": "America/New_York"}

# 市场 → (akshare 接口, 说明)
SOURCES: dict[str, dict[str, str]] = {
    "cn_stock": {"interface": "stock_zh_a_hist_sina → stock_zh_a_hist_em", "note": "A 股个股日线：新浪优先（整段历史）、东财备用（会限流）；缺省前复权；代码 600036.SH"},
    "cn_index": {"interface": "index_zh_daily_sina → index_zh_hist_em", "note": "境内指数日线：新浪优先、东财备用；不复权；代码 000300.SH"},
    "cn_fund": {"interface": "fund_etf_hist_sina → fund_etf_hist_em", "note": "场内基金 / ETF 日线：新浪（不复权）优先、东财（前复权）备用；代码 510300.SH"},
    "cn_future": {"interface": "futures_main_sina", "note": "国内期货主力连续（新浪），不复权；代码 RB.SHF → RB0；换月规则未公开"},
    "hk_stock": {"interface": "stock_hk_hist_em → stock_hk_daily → yfinance", "note": "港股日线：东财（前复权）优先、新浪备用、yfinance（非官方，0700.HK）第三；代码 00700.HK"},
    "us_stock": {"interface": "stock_us_hist → stock_us_hist_sina → yfinance", "note": "美股日线：东财优先（代码 105.MSFT 这类带市场前缀）、新浪备用、yfinance（非官方，MSFT）第三；前两条路可能不通，如实报"},
}
NOT_AVAILABLE = {
    "global_fx": "外汇：ccxt / FRED 等需要另行授权或网络条件，未接入",
    "global_cryptospot": "加密现货：交易所接口（ccxt）需要网络条件，未接入",
    "global_cryptoswap": "加密永续：同上",
    "cn_cb": "可转债：akshare 的转债日线接口只给当日快照，历史需要数据中枢或自行准备",
}


def _ak():
    try:
        import akshare as ak
    except ImportError as e:
        from ..extras import install_hint

        raise LabError(f"本机未装 akshare：{install_hint('open-data')}（或 pip install akshare）") from e
    return ak


def _yf():
    try:
        import yfinance as yf
    except ImportError as e:
        from ..extras import install_hint

        raise LabError(f"本机未装 yfinance：{install_hint('open-data-yf')}（或 pip install yfinance）") from e
    return yf


def _yf_code(market: str, code: str) -> str:
    """QuantMan 的代码 → yfinance 的代码：美股去掉东财的市场前缀（105.MSFT → MSFT），港股补足 4 位（00700.HK → 0700.HK）。"""
    if market == "us_stock":
        head, _, tail = code.partition(".")
        return tail if head.isdigit() and tail else code
    if market == "hk_stock":
        digits = "".join(ch for ch in code if ch.isdigit())[-4:]
        return f"{digits.zfill(4)}.HK"
    raise LabError(f"{market} 没有 yfinance 接入")


def _yf_history(ticker: str, start: str, end: str, auto_adjust: bool, timeout: float = 15.0) -> pd.DataFrame:
    """yfinance 的日线：Date 索引带时区，列 Open / High / Low / Close / Volume。``end`` 含当天（yfinance 的 end 不含）。"""
    import pandas as pd

    until = (pd.Timestamp(end) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    return _yf().Ticker(ticker).history(start=start, end=until, interval="1d", auto_adjust=auto_adjust, timeout=timeout)


def _via_yfinance(market: str, code: str, start: str, end: str, adjust: str) -> tuple[pd.DataFrame, str]:
    if adjust == "hfq":
        raise RuntimeError("yfinance 不支持后复权（hfq）：用 qfq 或 none")
    raw = _yf_history(_yf_code(market, code), start, end, auto_adjust=(adjust == "qfq"))
    if raw is None or not len(raw):
        raise RuntimeError(f"{_yf_code(market, code)}：返回空表（网络不通或代码不对）")
    return raw.reset_index(), f"yfinance·{adjust}（非官方接口，可能被限流）"


def _open_root() -> Path:
    from .paths import home

    return home() / "data" / "open"


def _code6(code: str) -> str:
    return code.split(".")[0]


def _fn(ak, *names):
    """akshare 的接口随版本改名（1.20.4x 起加 _em / _sina 后缀）：按新名到旧名依次找，都没有就如实报。"""
    for n in names:
        f = getattr(ak, n, None)
        if callable(f):
            return f
    raise LabError(f"akshare {getattr(ak, '__version__', '?')} 没有这些接口：{names}（上游改名或未装）")


def _by_dates(raw: pd.DataFrame, start: str, end: str, col: str | None = None) -> pd.DataFrame:
    """整段历史一次拉回的接口：按日期筛到请求区间。"""
    if raw is None or not len(raw):
        return raw
    c = col or ("date" if "date" in raw.columns else raw.columns[0])
    d = pd.to_datetime(raw[c])
    return raw[(d >= pd.Timestamp(start)) & (d <= pd.Timestamp(end))]


def _pull(lane: str, fn, errors: list[str]):
    """走一条路：抛异常或返回空表都记进 errors（空表也是失败，不把「0 行」当成功），这条路不通返回 None。"""
    try:
        raw = fn()
    except Exception as e:  # noqa: BLE001
        errors.append(f"{lane}: {type(e).__name__}: {str(e)[:100]}")
        return None
    if raw is None or not len(raw):
        errors.append(f"{lane}: {EMPTY_LANE}")
        return None
    return raw


def _all_failed(market: str, code: str, errors: list[str], word: str) -> UpstreamError:
    return UpstreamError(f"{market} {code}：{word}都失败——" + "；".join(errors), tuple(errors))


def _download(market: str, code: str, start: str, end: str, adjust: str) -> tuple[pd.DataFrame, str]:
    """每个市场两条路：新浪优先（不限流、整段历史），东方财富备用（按区间取、会限流）。都失败就如实报。

    返回 (原始表, 口径说明)：走的是哪条路、实际的复权是什么（新浪的 ETF / 指数 / 期货不复权，不随请求变）。
    一条路返回空表（不抛异常）也算这条路失败，接着试下一条——哪条路返回了 0 行写进报错里。
    """
    ak = _ak()
    d0, d1 = start.replace("-", ""), end.replace("-", "")
    c6 = _code6(code)
    errors: list[str] = []
    if market == "cn_stock":
        for lane, fn in (("sina", lambda: _by_dates(_fn(ak, "stock_zh_a_hist_sina", "stock_zh_a_daily")(symbol=f"sh{c6}" if code.endswith(".SH") or not code.endswith(".SZ") else f"sz{c6}", adjust=adjust), start, end)),
                         ("em", lambda: _fn(ak, "stock_zh_a_hist_em", "stock_zh_a_hist")(symbol=c6, period="daily", start_date=d0, end_date=d1, adjust=adjust))):
            raw = _pull(lane, fn, errors)
            if raw is not None:
                return raw, f"{lane}·{adjust if (lane == 'em' or market == 'cn_stock') else 'none'}"
        raise _all_failed(market, code, errors, "两条路")
    elif market == "cn_index":
        for lane, fn in (("sina", lambda: _by_dates(_fn(ak, "index_zh_daily_sina", "stock_zh_index_daily")(symbol=f"sh{c6}" if not c6.startswith(("39", "399")) else f"sz{c6}"), start, end)),
                         ("em", lambda: _fn(ak, "index_zh_hist_em", "index_zh_a_hist")(symbol=c6, period="daily", start_date=d0, end_date=d1))):
            raw = _pull(lane, fn, errors)
            if raw is not None:
                return raw, f"{lane}·{adjust if (lane == 'em' or market == 'cn_stock') else 'none'}"
        raise _all_failed(market, code, errors, "两条路")
    elif market == "cn_fund":
        for lane, fn in (("sina", lambda: _by_dates(_fn(ak, "fund_etf_hist_sina")(symbol=f"sh{c6}" if code.endswith(".SH") else f"sz{c6}"), start, end)),
                         ("em", lambda: _fn(ak, "fund_etf_hist_em")(symbol=c6, period="daily", start_date=d0, end_date=d1, adjust=adjust))):
            raw = _pull(lane, fn, errors)
            if raw is not None:
                return raw, f"{lane}·{adjust if (lane == 'em' or market == 'cn_stock') else 'none'}"
        raise _all_failed(market, code, errors, "两条路")
    elif market == "cn_future":
        raw = _pull("sina", lambda: _by_dates(_fn(ak, "futures_main_sina")(symbol=f"{c6}0"), start, end), errors)  # 主力连续：整段历史，再按日期筛
        if raw is None:
            raise _all_failed(market, code, errors, "这条路")
        return raw, "sina·none"
    else:
        # 港股 / 美股：akshare 两条路在前，yfinance（非官方）第三
        ak_lanes = {
            "hk_stock": (("em", lambda: _fn(ak, "stock_hk_hist_em", "stock_hk_hist")(symbol=c6, period="daily", start_date=d0, end_date=d1, adjust=adjust)),
                         ("sina", lambda: _by_dates(_fn(ak, "stock_hk_daily")(symbol=c6, adjust=adjust), start, end))),
            "us_stock": (("em", lambda: _fn(ak, "stock_us_hist")(symbol=c6, period="daily", start_date=d0, end_date=d1, adjust=adjust)),
                         ("sina", lambda: _by_dates(_fn(ak, "stock_us_hist_sina", "stock_us_daily")(symbol=c6.lower(), adjust=adjust), start, end))),
        }
        if market not in ak_lanes:
            raise LabError(f"{market} 没有开源数据接入（{NOT_AVAILABLE.get(market, '未登记')}）；已接入的：{sorted(SOURCES)}")
        lanes = [*ak_lanes[market], ("yfinance", lambda: _via_yfinance(market, code, start, end, adjust))]
        for lane, fn in lanes:
            got = _pull(lane, fn, errors)
            if got is not None:
                raw, how = got
                return raw, how if lane == "yfinance" else f"{lane}·{adjust}"
        words = {2: "两", 3: "三"}
        raise _all_failed(market, code, errors, f"{words.get(len(lanes), str(len(lanes)))}条路")


def _normalize(raw: pd.DataFrame, market: str, code: str) -> pd.DataFrame:
    """原始表 → 数据中枢的列（time / code / open / high / low / close / volume / amount）。"""
    if raw is None or not len(raw):
        return pd.DataFrame()
    cols = {str(c): c for c in raw.columns}
    lower = {str(c).lower(): c for c in raw.columns}

    def pick(*names):
        for n in names:
            if n in cols:
                return pd.to_numeric(raw[cols[n]], errors="coerce")
            if n.lower() in lower:  # yfinance 的列是 Open / High / Low / Close / Volume
                return pd.to_numeric(raw[lower[n.lower()]], errors="coerce")
        return pd.Series([float("nan")] * len(raw))
    date_col = next((cols[c] for c in ("日期", "date", "Date", "时间") if c in cols), raw.columns[0])
    if "日期" in cols:  # 东财的量：成交量单位是「手」，统一成「股」与新浪 / 数据中枢一致
        pass
    t = pd.to_datetime(raw[date_col])
    tz = TZ.get(market, "Asia/Shanghai")
    t = t.dt.tz_convert(tz) if getattr(t.dt, "tz", None) is not None else t.dt.tz_localize(tz)
    out = pd.DataFrame({
        "time": t,
        "code": code,
        "open": pick("开盘", "开盘价", "open"),
        "high": pick("最高", "最高价", "high"),
        "low": pick("最低", "最低价", "low"),
        "close": pick("收盘", "收盘价", "close"),
        "volume": pick("成交量", "volume"),
        "amount": pick("成交额", "amount"),
    })
    return out.dropna(subset=["close"])


def _save(df: pd.DataFrame, market: str) -> tuple[list[str], int, dict[str, int]]:
    """按年分片落盘（与数据中枢同格式）；已有分片合并后按 (time, code) 去重，新数据在后。

    回 (写了哪些分片, 库里真实多出来的行数, 逐代码多出来的行数)。行数是**合并去重之后减合并之前**：同一行被拉过两次
    只算一次——运行记录的「新增行数」要的是这个，不是拉到的行数（2026-12-22 净室复查：`--full` 重拉报「新增 4353 行」，
    库里一行没多）。
    """
    root = _open_root() / market / "1d"
    root.mkdir(parents=True, exist_ok=True)
    written = []
    by_code: dict[str, int] = {}
    for year, chunk in df.groupby(df["time"].dt.year):
        p = root / f"{year}.parquet"
        old = pd.read_parquet(p) if p.is_file() else None
        allx = pd.concat([old, chunk], ignore_index=True) if old is not None else chunk
        allx = allx.drop_duplicates(subset=["time", "code"], keep="last").sort_values(["code", "time"])
        tmp = p.with_suffix(".tmp.parquet")
        allx.to_parquet(tmp, index=False)
        tmp.replace(p)
        written.append(p.name)
        # 这个代码在这个分片里多出来的 = 去重后的 (time, code) 对数 − 原先就有的（原先的分片里有重复也不记成负数）
        after = allx.groupby("code").size()
        before = old.groupby("code")["time"].nunique() if old is not None else pd.Series(dtype="int64")
        for code, n in (after - before.reindex(after.index, fill_value=0)).clip(lower=0).items():
            if n:
                by_code[str(code)] = by_code.get(str(code), 0) + int(n)
    return written, sum(by_code.values()), by_code


def _store_span(market: str, code: str) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """库里这个代码的最早一天与最后一天（按年分片里只读 time、code 两列）；没有这个代码就是 None。"""
    root = _open_root() / market / "1d"
    first: pd.Timestamp | None = None
    last: pd.Timestamp | None = None
    for p in sorted(root.glob("*.parquet")) if root.is_dir() else []:
        df = pd.read_parquet(p, columns=["time", "code"])
        hit = df.loc[df["code"] == code, "time"]
        if len(hit):
            oldest, newest = hit.min(), hit.max()
            first = oldest if first is None or oldest < first else first
            last = newest if last is None or newest > last else last
    return (first, last) if first is not None and last is not None else None


BACKFILL_GAP_DAYS = 31          # 库里最早一天比任务起点晚这么多天以上，才当成「缺历史」去补
BACKFILL_MEM = ".backfill.json"  # 补过历史、数据源却没有更早数据的代码记在这里：之后只看尾巴，不反复请求上游


def _backfill_mem(market: str) -> dict[str, dict[str, str]]:
    p = _open_root() / market / BACKFILL_MEM
    try:
        import json

        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _note_backfill(market: str, code: str, attempted_from: str, first_after: str) -> None:
    """补历史的结论落盘：从这个起点试过，库里最早一天仍是 first_after（数据源没有更早的）。

    同一个代码记过就留**最早**的那个起点：任务起点只会越试越早，晚的起点试过不代表早的试过。"""
    import json

    mem = _backfill_mem(market)
    old = mem.get(code)
    if isinstance(old, dict) and str(old.get("attempted_from") or "") < attempted_from:
        attempted_from = str(old["attempted_from"])
    mem[code] = {"attempted_from": attempted_from, "first": first_after, "at": time.strftime("%Y-%m-%d")}
    p = _open_root() / market / BACKFILL_MEM
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(mem, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _synthetic_note(market: str, first: str, last: str, codes: int, years: list[str]) -> dict[str, Any]:
    """示例 / 合成行情在「开源数据现状」里要说清（有标记看标记，没有就按 v0.1.4 示例行情的形状认）。"""
    from .. import synthetic
    from .paths import home

    info = synthetic.read(home(), market)
    return synthetic.describe(info, legacy=not info and synthetic.is_legacy_demo(first, last, codes, years))


def _catalog() -> dict[str, Any]:
    root = _open_root()
    markets = []
    if root.is_dir():
        for mdir in sorted(p for p in root.iterdir() if p.is_dir()):
            files = sorted((mdir / "1d").glob("*.parquet")) if (mdir / "1d").is_dir() else []
            if not files:
                continue
            df = pd.concat([pd.read_parquet(f, columns=["time", "code"]) for f in files], ignore_index=True)
            markets.append({"name": mdir.name, "desc": MARKETS.get(mdir.name, ""), "rows": int(len(df)),
                            **_synthetic_note(mdir.name, str(df["time"].min().date()), str(df["time"].max().date()),
                                              int(df["code"].nunique()), [f.stem for f in files]),
                            # 只有一年的分片时首尾是同一个：此前给 ['2024', '2024']（2026-12-24 终验复验 G-87）
                            "years": sorted({f.stem for f in files}), "codes": int(df["code"].nunique()),
                            "first": str(df["time"].min()), "last": str(df["time"].max())})
    return {"root": str(root), "markets": markets, "source": "akshare（公开数据接口，抓取时落盘；不是实时）"}


def run(params: dict, __: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "sources":
        ok = True
        try:
            _ak()
        except LabError:
            ok = False
        yf_ok = True
        try:
            _yf()
        except LabError:
            yf_ok = False
        return {"akshare_installed": ok, "yfinance_installed": yf_ok,
                "sources": [{"market": k, **v} for k, v in SOURCES.items()],
                "not_available": NOT_AVAILABLE,
                "note": "开源数据只覆盖日线；复权与换月口径由数据源决定，研报里要写明"}
    if action == "catalog":
        return _catalog()
    if action == "fetch":
        market = str(params.get("market") or "")
        if market not in SOURCES:
            raise LabError(f"{market} 没有开源数据接入（{NOT_AVAILABLE.get(market, '未登记')}）；已接入的：{sorted(SOURCES)}")
        codes = [str(c) for c in (params.get("codes") or [])]
        if not codes:
            raise LabError("codes 不能为空（如 000300.SH、510300.SH、RB.SHF、600036.SH）")
        end = str(params.get("end") or time.strftime("%Y-%m-%d"))
        start = str(params.get("start") or "2015-01-01")
        if start > end:
            raise LabError("start 晚于 end")
        adjust = str(params.get("adjust") or ("none" if market in ("cn_index", "cn_future") else "qfq"))
        if adjust not in ("qfq", "hfq", "none"):
            raise LabError("adjust 须是 qfq / hfq / none")
        frames, per, errors, lanes = [], [], [], []
        incremental = bool(params.get("incremental"))
        t0 = time.time()
        # 库里若是示例 / 合成行情（demo seed、研究基准），它不算「已有的数据」：增量按空库算，落盘前整库替换——
        # 否则真实的尾巴会接在合成数据后面，两段口径不同的数据拼成一条序列（2026-12-22 净室审查时发现）
        from .. import synthetic
        from .paths import home

        syn = synthetic.store(home(), market)
        for c in codes:
            start_c = start
            backfill = False
            tail_only = False
            if incremental and syn is None:
                # 增量：库里这个代码已有数据时，只拉它最后一天之后的日子（下载任务用；已有的日子不重拉）。
                # 库里最早一天晚于任务起点时缺的不只是尾巴：任务起点到最早一天之间的历史也要补——整段重拉，
                # 落盘按 (time, code) 去重（2026-12-22 净室实测：先拉过 2024 起的一小段，再建 2015 起的任务，
                # 那个代码被当成「已是最新」，永远缺 2015–2023 的历史，运行记录却报成功）
                span = _store_span(market, c)
                if span is not None:
                    first, last = span
                    first_s = first.strftime("%Y-%m-%d")
                    # 缺历史的判定：库里最早一天比任务起点晚一个月以上（晚几天多半只是起点那天没数据 / 新券上市，不算）。
                    # 补过一次、数据源却没有更早数据的代码记在 .backfill.json 里：之后只看尾巴，不反复请求上游
                    # （「已经到期的代码不再碰上游」是下载任务对上游的承诺）。
                    mem = _backfill_mem(market).get(c)
                    tried = bool(mem and mem.get("attempted_from", "") <= start and mem.get("first") == first_s)
                    if first_s > (pd.Timestamp(start) + pd.Timedelta(days=BACKFILL_GAP_DAYS)).strftime("%Y-%m-%d") and not tried:
                        backfill = True
                    else:
                        start_c = max(start, (last + pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
                        # 只拉尾巴：请求区间就是「库里最后一天之后」。此时上游答 0 行是常态（非交易日、当天还没更新、
                        # 已停止交易），不记失败——但明写出来，不跟「代码不对」混在一起
                        tail_only = start_c == (last + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
                        if start_c > end:
                            per.append({"code": c, "rows": 0, "up_to_date": True, "source": "store",
                                        "range": [str(last.date()), str(last.date())], "from": start_c})
                            continue
            try:
                raw_c, how = _download(market, c, start_c, end, adjust)
                df = _normalize(raw_c, market, c)
                if not len(df):  # 路是通的，但归一后一行不剩（收盘价全空）：同样是失败，不当成「0 行」的成功
                    raise UpstreamError(f"{market} {c}：{how} 返回的表归一后是 0 行（收盘价全空）", (f"{how}: 归一后 0 行",))
                lanes.append({"code": c, "source": how})
            except LabError as e:  # 上游失败按代码记下；环境问题（没装 akshare 等）直接抛
                if not isinstance(e, UpstreamError):
                    raise
                if tail_only and any(r.endswith(EMPTY_LANE) for r in e.reasons):
                    # 至少有一条路「答了」0 行（不是每条路都出错）：按「区间内没有新数据」记。别的路的异常照抄进说明，不藏
                    per.append({"code": c, "rows": 0, "from": start_c, "range": None,
                                "empty": f"上游在 [{start_c}, {end}] 返回 0 行（{'；'.join(e.reasons)}）：区间内没有新数据——"
                                          "非交易日、数据源还没更新或已停止交易；不是失败，也没有编数据"})
                    continue
                errors.append({"code": c, "error": str(e)[:300]})
                continue
            except Exception as e:  # noqa: BLE001 — 上游网站变动 / 限流：如实报，不编数据
                errors.append({"code": c, "error": f"{type(e).__name__}: {str(e)[:160]}"})
                continue
            per.append({"code": c, "rows": int(len(df)), "from": start_c,
                        "range": [str(df["time"].min().date()), str(df["time"].max().date())] if len(df) else None,
                        **({"backfill": True, "backfill_note": "库里最早一天晚于任务起点：这一段从头重拉，补齐缺的历史"} if backfill else {}),
                        **(lanes[-1] if lanes else {})})
            if len(df):
                frames.append(df)
            if len(df) and start_c == start:
                # 从任务起点整段拉回（库里没有这个代码 / 合成库被替换 / 不增量）：最早一天仍比起点晚一个多月，说明数据源
                # 没有更早的数据——这一次就把结论记下来，之后只看尾巴。此前只在「补历史」时记：库里没有的新代码要等到第二次
                # 运行才写备忘录，而第二次把整段重拉一遍（库里一行没多）却报「新增」（2026-12-22 净室复查）。
                new_first = df["time"].min()
                if new_first.strftime("%Y-%m-%d") > (pd.Timestamp(start) + pd.Timedelta(days=BACKFILL_GAP_DAYS)).strftime("%Y-%m-%d"):
                    _note_backfill(market, c, start, new_first.strftime("%Y-%m-%d"))
        rec: dict = {"market": market, "source": SOURCES[market]["interface"], "adjust": adjust,
                     "adjust_note": "adjust 是请求值；每个代码实际走的路在 per_code[].source 里（新浪的 ETF / 指数 / 期货不复权）",
                     "requested": [start, end], "per_code": per, "errors": errors, "incremental": incremental,
                     "up_to_date": sum(1 for p in per if p.get("up_to_date")),
                     "conventions": {"time": "交易日 00:00（本地时区）", "adjust": adjust, "unit": "价格元 / 成交量手或股（随数据源）"},
                     "seconds": round(time.time() - t0, 1)}
        if frames:
            allx = pd.concat(frames, ignore_index=True)
            if syn is not None:
                gone = synthetic.clear(home(), market)
                rec["replaced_synthetic"] = {"files": len(gone), "note": "库里原是示例行情（合成数据），已被这次拉到的真实行情整库替换"}
            rec["written"], rec["new_rows"], by_code = _save(allx, market)
            for p in per:
                if not p.get("up_to_date"):
                    p["new_rows"] = by_code.get(str(p["code"]), 0)       # 这个代码库里真实多出来的行数（已有的日子重拉到不算）
            rec["rows"] = int(len(allx))
            rec["rows_note"] = "rows 是这次拉到的行数；new_rows 是落盘按 (time, code) 去重后库里真实多出来的行数"
            rec["store"] = str(_open_root() / market / "1d")
        else:
            rec["rows"] = rec["new_rows"] = 0
        if not incremental or any(p.get("backfill") for p in per):
            rec["refetch"] = True                # 整段重拉（不增量 / 补历史）：拉到的行数不等于新增，看记录时要分清
        if errors and not frames:
            rec["error"] = f"全部失败：{errors[0]['error']}"
        return rec
    raise LabError("action 须是 sources / catalog / fetch")


# 每个 action 认的参数名（数值栈入口统一核对，见 quantman.lab.__main__）；新增参数时同步这里
KNOWN_PARAMS: dict[str, tuple[str, ...]] = {
    "sources": (),
    "catalog": (),
    "fetch": ("market", "codes", "start", "end", "adjust", "incremental"),
}
