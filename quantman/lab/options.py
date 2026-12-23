"""期权：行情采集（tushare，落到 QuantMan 数据根，不进共享行情目录）、期权链整理（标的价、剩余期限、隐含波动率）、
希腊字母、到期收益与常见策略的逐日盯市回测（备兑 / 保护性认沽 / 领口 / 跨式 / 价差 / 单腿）。

数据存放：``<数据根>/data/options/opt_basic_<交易所>.parquet`` 与 ``opt_daily_<交易所>.parquet``（tushare 口径的列）。
tushare 的令牌只从 ``TUSHARE_TOKEN`` 环境变量或 ``QUANTMAN_TUSHARE_CONF`` 指向的 ini（``[ts] token=…``）读，**不落盘、
不打印**；没有令牌就用 ``action=import`` 导入同口径的 CSV。tushare 的期权接口单次最多回 15000 行，所以按交易所分页取
（郑商所在 tushare 里叫 CZCE）。

回测口径（写进输出，研报照抄即可）：每个调仓日按「剩余自然日最接近 target_dte 的到期月 + 行权价最贴近目标虚实度」
选合约，按当日收盘价开 / 平，持有到期前 ``min_dte`` 天换月；盯市用收盘价；ETF 期权合约单位默认 10000；
手续费按张双边计；不建模保证金与行权交割（换月发生在到期前，正常不会持有到到期日）。
"""
from __future__ import annotations

import configparser
import datetime as dt
import json
import math
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError
from .paths import in_cwd, options_dir, read_input

EXCHANGES = ("SSE", "SZSE", "CFFEX", "SHFE", "DCE", "CZCE", "INE", "GFEX")
TUSHARE_URL = "https://api.tushare.pro"
PAGE = 15000
DEFAULT_R = 0.02


# ------------------------------------------------------------------ tushare（裸 HTTP，不依赖 tushare 包）
def token() -> str:
    env = os.environ.get("TUSHARE_TOKEN")
    if env:
        return env.strip()
    conf = os.environ.get("QUANTMAN_TUSHARE_CONF") or _conf_from_config()
    if conf and Path(conf).is_file():
        cp = configparser.ConfigParser()
        cp.read(conf, encoding="utf-8")
        for sec in cp.sections():
            if cp[sec].get("token"):
                return cp[sec]["token"].strip()
    raise LabError("没有 tushare 令牌：设 TUSHARE_TOKEN，或设 QUANTMAN_TUSHARE_CONF 指向含 [ts] token=… 的 ini；"
                   "没有 tushare 权限可用 action=import 导入同口径 CSV")


def _conf_from_config() -> str:
    """数据根 config.yaml 里的 ``tushare_conf``（ini 路径）——QuantMan 自己的文件里不放令牌。"""
    try:
        from ..bootstrap import read_config

        root = Path(os.environ.get("QUANTMAN_HOME") or Path.home() / ".quantman")
    except Exception:  # noqa: BLE001
        return ""
    whole = read_config(root, whole=True)
    cfg = read_config(root)
    return str(cfg.get("tushare_conf") or (whole.get("tushare_conf") if isinstance(whole, dict) else "") or "").strip()


def _call(api: str, params: dict) -> tuple[list[str], list[list]]:
    body = json.dumps({"api_name": api, "token": token(), "params": params, "fields": ""}).encode()
    last: Exception | None = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(TUSHARE_URL, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.loads(r.read())
            if d.get("code") != 0:
                raise LabError(f"tushare {api} 报错：{d.get('msg')}")
            return d["data"]["fields"], d["data"]["items"]
        except (urllib.error.URLError, TimeoutError, OSError) as e:  # 超时是内建 TimeoutError（socket.timeout 的别名）
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise LabError(f"tushare {api} 网络失败：{last!r}")


def _pages(api: str, base: dict) -> pd.DataFrame:
    """翻页取全量：接口单页上限随接口变（期权合约表实测 12000），所以按「本页接近上限就再翻」并按实际行数推进 offset。"""
    frames, offset = [], 0
    while True:
        fields, items = _call(api, {**base, "offset": offset, "limit": PAGE})
        frames.append(pd.DataFrame(items, columns=fields))
        if len(items) < 10000:
            break
        offset += len(items)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def trade_days(start: str, end: str) -> list[str]:
    f, items = _call("trade_cal", {"exchange": "SSE", "start_date": start, "end_date": end})
    cal = pd.DataFrame(items, columns=f)
    days = sorted(cal.loc[cal["is_open"].astype(str) == "1", "cal_date"].astype(str))
    if not days:
        raise LabError(f"交易日历为空（{start}–{end}）")
    return days


def _store_path(name: str) -> Path:
    return options_dir() / f"{name}.parquet"


def _save(df: pd.DataFrame, path: Path, keys: list[str]) -> None:
    tmp = path.with_suffix(".tmp.parquet")
    df.drop_duplicates(subset=keys, keep="last").sort_values(keys).reset_index(drop=True).to_parquet(tmp, index=False)
    os.replace(tmp, path)


def _load(path: Path) -> pd.DataFrame | None:
    return pd.read_parquet(path) if path.is_file() else None


def fetch(params: dict, _: Path) -> dict:
    """按交易所、按交易日增量采集 opt_daily 与 opt_basic。已有的交易日不重取。"""
    exchanges = [str(x).upper() for x in (params.get("exchanges") or ["SSE"])]
    bad = [x for x in exchanges if x not in EXCHANGES]
    if bad:
        raise LabError(f"不认识的交易所 {bad}：{list(EXCHANGES)}")
    today = dt.date.today().isoformat()
    start = str(params.get("start") or "2015-02-09").replace("-", "")
    end = str(params.get("end") or today).replace("-", "")
    if start > end:
        raise LabError("start 晚于 end")
    days = trade_days(start, end)
    out: dict = {"start": days[0], "end": days[-1], "exchanges": {}, "errors": []}
    basic_fields = ["ts_code", "exchange", "name", "per_unit", "opt_code", "opt_type", "call_put", "exercise_type",
                    "exercise_price", "maturity_date", "list_date", "delist_date", "min_price_chg"]
    for ex in exchanges:
        t0 = time.monotonic()
        dpath, bpath = _store_path(f"opt_daily_{ex}"), _store_path(f"opt_basic_{ex}")
        have = _load(dpath)
        done = set(have["trade_date"].astype(str)) if have is not None and len(have) else set()
        todo = [d for d in days if d not in done]
        rows, got, basic_n = 0, 0, None
        pause = float(params.get("pause_s") or 0.15)
        for d in todo:
            try:
                f, items = _call("opt_daily", {"trade_date": d, "exchange": ex})
            except LabError as e:
                out["errors"].append(f"{ex} {d}: {e}")
                continue
            time.sleep(pause)
            if items:
                have = pd.concat([have, pd.DataFrame(items, columns=f)], ignore_index=True) if have is not None \
                    else pd.DataFrame(items, columns=f)
                rows += len(items)
            got += 1
            if got % 100 == 0:
                _save(have, dpath, ["ts_code", "trade_date"])
        # 合约基本信息（全量重取，一万多行）
        try:
            basic = _pages("opt_basic", {"exchange": ex})
            keep = [c for c in basic_fields if c in basic.columns]
            _save(basic[keep], bpath, ["ts_code"])
            basic_n = int(len(basic))
        except LabError as e:
            out["errors"].append(f"{ex} opt_basic: {e}")
        if have is not None and len(have):
            _save(have, dpath, ["ts_code", "trade_date"])
        out["exchanges"][ex] = {"days_requested": len(todo), "days_fetched": got, "rows_added": rows,
                                "rows_total": int(len(have)) if have is not None else 0,
                                "first": str(have["trade_date"].min()) if have is not None and len(have) else None,
                                "last": str(have["trade_date"].max()) if have is not None and len(have) else None,
                                "basic_rows": basic_n,
                                "seconds": round(time.monotonic() - t0, 1)}
    return out


def import_csv(params: dict, cwd: Path) -> dict:
    """导入 tushare 口径的期权 CSV / parquet：kind=daily（ts_code, trade_date, …）或 kind=basic。"""
    kind = str(params.get("kind") or "daily")
    ex = str(params.get("exchange") or "SSE").upper()
    if kind not in ("daily", "basic") or ex not in EXCHANGES:
        raise LabError("kind 须是 daily / basic，exchange 须是交易所代码")
    if not params.get("file"):
        raise LabError("import 需要 file：tushare 口径的期权 CSV / parquet（daily 至少要有 ts_code、trade_date；"
                       "basic 至少要有 ts_code、call_put、exercise_price、maturity_date）")
    p = read_input(str(params["file"]), cwd)
    # 不强制 dtype=str：价格 / 持仓量要保持数值，只有文本列去空白
    df = pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p)
    need = ["ts_code", "trade_date"] if kind == "daily" else ["ts_code", "call_put", "exercise_price", "maturity_date"]
    miss = [c for c in need if c not in df.columns]
    if miss:
        raise LabError(f"导入文件缺列 {miss}；tushare 口径的列名见 quantman.data 文档")
    if not len(df):
        # 只有表头的文件以前是 rc=0、imported=0，还在数据根落一个空的期权库（status 里多出一个 0 行的文件）——
        # 十有八九是上游导出没成功，当错误报，不落盘
        raise LabError(f"导入文件没有数据行（{p.name} 只有表头或为空表）：不写库；{kind} 的必填列是 {need}")
    for c in df.columns:
        if pd.api.types.is_string_dtype(df[c]) or df[c].dtype == object:
            df[c] = df[c].astype(str).str.strip()
        if c in ("trade_date", "list_date", "delist_date", "maturity_date") and pd.api.types.is_numeric_dtype(df[c]):
            df[c] = df[c].astype("int64").astype(str)
    path = _store_path(f"opt_{kind}_{ex}")
    old = _load(path)
    allx = pd.concat([old, df], ignore_index=True) if old is not None else df
    keys = ["ts_code", "trade_date"] if kind == "daily" else ["ts_code"]
    _save(allx, path, keys)
    # rows_total 是落盘后的行数（按主键去重之后）；rows_added 是这次真正新增的——重复导入同一个文件时
    # 此前 rows_total 是去重前的行数，脚本会把它当成库里真有那么多（2026-12-24 终验复验 F1-N2）
    stored = allx.drop_duplicates(subset=keys, keep="last")
    return {"kind": kind, "exchange": ex, "imported": int(len(df)), "rows_total": int(len(stored)),
            "rows_added": int(len(stored) - (len(old) if old is not None else 0)), "path": str(path)}


def status(_: dict, __: Path) -> dict:
    d = options_dir()
    out: dict = {"dir": str(d), "files": []}
    for p in sorted(d.glob("opt_*.parquet")):
        df = pd.read_parquet(p, columns=None)
        rec: dict = {"file": p.name, "rows": int(len(df)), "mb": round(p.stat().st_size / 1e6, 2)}
        if "trade_date" in df.columns:
            rec["range"] = [str(df["trade_date"].min()), str(df["trade_date"].max())]
            rec["contracts"] = int(df["ts_code"].nunique())
            rec["by_exchange"] = df["exchange"].value_counts().to_dict() if "exchange" in df.columns else None
        out["files"].append(rec)
    return out


# ------------------------------------------------------------------ 期权链
def _basic(ex: str) -> pd.DataFrame | None:
    return _load(_store_path(f"opt_basic_{ex}"))


def _quotes(ex: str, start: str, end: str) -> pd.DataFrame | None:
    df = _load(_store_path(f"opt_daily_{ex}"))
    if df is None:
        return None
    td = df["trade_date"].astype(str)
    return df[(td >= start.replace("-", "")) & (td <= end.replace("-", ""))]


def chain(params: dict, cwd: Path) -> dict:
    """把某个标的的全部期权合约（一段日期）整理成链：加标的收盘价、剩余期限、隐含波动率。"""
    ex = str(params.get("exchange") or "SSE").upper()
    underlying = str(params.get("underlying") or "510050")
    variety = str(params.get("variety") or f"OP{underlying}")
    start, end = str(params.get("start") or ""), str(params.get("end") or "")
    if not (start and end):
        raise LabError("chain 需要 start 与 end（YYYY-MM-DD）")
    basic = _basic(ex)
    q = _quotes(ex, start, end)
    if basic is None or q is None:
        raise LabError(f"数据根里没有 {ex} 的期权行情 / 合约表：先 quantman data fetch-options（或 import）")
    sel = basic[basic["opt_code"].astype(str).str.upper().str.startswith(variety.upper())]
    if sel.empty:  # 退回按名称匹配（「50ETF」）
        sel = basic[basic["name"].astype(str).str.contains(underlying)]
    if sel.empty:
        raise LabError(f"{ex} 的合约表里没有标的 {underlying} 的期权（opt_code 以 {variety} 开头）")
    df = q[q["ts_code"].isin(sel["ts_code"])].merge(
        sel[["ts_code", "call_put", "exercise_price", "maturity_date", "per_unit", "name"]], on="ts_code", how="inner")
    if df.empty:
        raise LabError(f"{start}–{end} 没有这些合约的行情")
    df["date"] = pd.to_datetime(df["trade_date"].astype(str))
    df["expiry"] = pd.to_datetime(df["maturity_date"].astype(str))
    df["strike"] = df["exercise_price"].astype(float)
    df["cp"] = df["call_put"].astype(str).str.upper().str[0].map({"C": "C", "P": "P"})
    df = df.dropna(subset=["cp"])
    und_price = params.get("underlying_prices")
    if und_price:  # 调用方直接给标的价格表（date, close）
        up = read_input(str(und_price), cwd)
        u = pd.read_parquet(up) if str(up).endswith(".parquet") else pd.read_csv(up)
    else:
        from .marketdata import kline

        market = str(params.get("underlying_market") or "cn_fund")
        tmp = cwd / ".chain_underlying.parquet"
        code = underlying if underlying.endswith((".SH", ".SZ")) else f"{underlying}.SH"
        kl = kline({"market": market, "codes": [code], "start": start, "end": end,
                    "columns": ["time", "code", "close"], "out": ".chain_underlying.parquet"}, cwd)
        if not kl.get("rows") or not tmp.is_file():
            raise LabError(f"行情目录里取不到标的 {code} 的收盘价")
        u = pd.read_parquet(tmp)
        tmp.unlink()
    u = u.rename(columns={c: str(c).lower() for c in u.columns})
    dcol = "date" if "date" in u.columns else u.columns[0]
    u["date"] = pd.to_datetime(u[dcol])
    u = u[["date", "close"]].dropna().drop_duplicates("date").rename(columns={"close": "underlying"})
    df = df.merge(u, on="date", how="inner")
    if df.empty:
        raise LabError("期权行情与标的收盘价对不上日期（检查标的代码与交易所）")
    r = float(params.get("r") if params.get("r") is not None else DEFAULT_R)
    qq = float(params.get("q") or 0.0)
    T = ((df["expiry"] - df["date"]).dt.days.to_numpy(dtype=float)) / 365.0
    from .pricing import iv_vector

    lo, hi = float(params.get("min_vol") or 1e-6), float(params.get("max_vol") or 5.0)
    # 用哪个价：收盘价是当日最后一笔成交（可能发生在标的另一个价位上，非同步），结算价是交易所按收盘口径算的。
    # 实测（50ETF 2015–2026）：结算价反解的成功率更高，深度实值合约尤其明显——缺省用 settle，没有该列才用 close。
    price_col = str(params.get("price_col") or ("settle" if "settle" in df.columns and df["settle"].notna().mean() > 0.5 else "close"))
    price = df[price_col].to_numpy(dtype=float)
    method = str(params.get("method") or "parity")
    S_eff, r_eff = df["underlying"].to_numpy(dtype=float), r
    fwd_note: dict = {"method": method, "price_col": price_col}
    if method == "parity":
        # 认沽认购平价从近平值的 C / P 对反推远期：F = K + e^{rT}(C − P)，再按 Black-76 反解
        # （等价于把贴现后的远期当标的、利率与分红取 0）。深度实值合约是跟着远期报价的；用即期 + 假设的分红率
        # 去卡无套利下界，会把大量实值合约误判成「低于下界」（2026-12-13 实测 9%）。
        # 贴现后的远期当标的，利率照旧（行权价仍要按 e^{-rT} 贴现）：这才是 Black-76 的等价形式
        S_eff, r_eff, fwd_note["parity"] = _imply_forward(df, price, T, r, price_col)
    iv, st = iv_vector(price, S_eff, df["strike"].to_numpy(dtype=float),
                       T, r_eff, 0.0, (df["cp"] == "C").to_numpy(), lo=lo, hi=hi)
    if params.get("clamp"):  # 深度虚值挂在对价上的合约：夹到区间端点（输出里仍标状态）
        iv = np.where(st == 1, lo * 10, np.where(st == 2, hi, iv))
    df["T"] = T
    df["iv"] = iv
    from .pricing import IV_STATUS_SERIES

    df["iv_status"] = IV_STATUS_SERIES(st).to_numpy()
    df = df[(df["T"] > 0)].sort_values(["date", "expiry", "cp", "strike"]).reset_index(drop=True)
    df = df.rename(columns={"close": "opt_close"})
    keep = ["date", "ts_code", "name", "cp", "strike", "expiry", "opt_close", "settle", "vol", "oi", "underlying", "T",
            "iv", "iv_status", "per_unit"]
    df = df[[c for c in keep if c in df.columns]]
    rec: dict = {"exchange": ex, "underlying": underlying, "rows": int(len(df)), "contracts": int(df["ts_code"].nunique()),
                 "dates": int(df["date"].nunique()), "range": [str(df["date"].min().date()), str(df["date"].max().date())],
                 "expiries": sorted(df["expiry"].dt.strftime("%Y-%m-%d").unique().tolist()),
                 "r": r, "q": qq, "forward": fwd_note,
                 "conventions": {"T": "ACT/365 自然日", "iv": "欧式 BS 反解",
                                 "price": "settle（交易所结算价，与标的收盘同步）" if price_col == "settle" else "close（当日最后一笔成交，可能非同步）",
                                 "forward": "平价反推（近平值 C/P 对的隐含远期中位数），按 Black-76 反解" if method == "parity"
                                 else "即期 + 假设的 r / q"},
                 "iv_solved": round(float((df["iv_status"] == "ok").mean()), 4),
                 "iv_unsolved": df["iv_status"].value_counts().to_dict()}
    out = params.get("out") or f"work/option_chain_{underlying}.parquet"
    dest = in_cwd(str(out), cwd)
    df.to_parquet(dest, index=False)
    rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    atm = df.assign(m=lambda x: (x["strike"] / x["underlying"] - 1).abs(), dte=lambda x: (x["expiry"] - x["date"]).dt.days)
    atm = atm[(atm["dte"] >= 20) & (atm["dte"] <= 40) & (atm["m"] < 0.03) & (atm["iv_status"] == "ok")]
    rec["atm_iv_near_1m"] = {str(k.date()): float(v) for k, v in
                             atm.groupby("date")["iv"].median().round(4).tail(int(params.get("preview") or 10)).items()}
    rec["head"] = json_records(df.head(5))
    return rec


def _imply_forward(df: pd.DataFrame, price: np.ndarray, T: np.ndarray, r: float, price_col: str) -> tuple[np.ndarray, float, dict]:
    """按（日期, 到期月）用近平值的认购 / 认沽对反推远期，返回 (贴现后的远期序列, 利率原值, 统计)。

    之后按 BS(S = F·e^{-rT}, K, r, q = 0) 反解，等价于 Black-76：价格 = e^{-rT}[F·N(d1) − K·N(d2)]。
    没有可用配对的组退回「即期按无风险利率滚到到期」（等价于 q=0）。隐含分红率 = r − ln(F/S)/T 只做诊断输出。
    """
    work = df[["date", "expiry", "cp", "strike", "underlying"]].copy()
    work["px"] = price
    work["T"] = T
    S_eff = work["underlying"].to_numpy(dtype=float) * np.exp(r * T)
    covered = np.zeros(len(work), dtype=bool)
    q_impl: list[float] = []
    pos = {ix: i for i, ix in enumerate(work.index)}
    for _, g in work.groupby(["date", "expiry"], sort=False):
        piv = g.pivot_table(index="strike", columns="cp", values="px")
        if "C" not in piv.columns or "P" not in piv.columns:
            continue
        piv = piv.dropna()
        if piv.empty:
            continue
        S0 = float(g["underlying"].iloc[0])
        t = float(g["T"].iloc[0])
        ks = piv.index.to_numpy(dtype=float)
        c, p = piv["C"].to_numpy(dtype=float), piv["P"].to_numpy(dtype=float)
        live = (c > 2e-4) & (p > 2e-4)  # 挂在对价上的合约没有信息量
        if not live.any():
            continue
        # 取最平值的 4 对：深度实值 / 虚值配对的价差噪声大（价格按 0.0001 报价），会把远期带偏
        order = np.argsort(np.abs(ks / S0 - 1.0) + np.where(live, 0.0, 10.0))
        use = order[: min(4, int(live.sum()))]
        F = float(np.median(ks[use] + math.exp(r * t) * (c[use] - p[use])))
        if not (0.5 * S0 < F < 2.0 * S0) or t <= 0:
            continue
        rows = g.index.to_numpy()
        S_eff[np.array([pos[ix] for ix in rows])] = F * math.exp(-r * t)
        covered[np.array([pos[ix] for ix in rows])] = True
        q_impl.append(r - math.log(F / S0) / t)
    stats: dict = {"share_with_parity_forward": round(float(covered.mean()), 4) if len(work) else None}
    if q_impl:
        qs = np.array(q_impl)
        stats["implied_dividend_yield"] = {"median": round(float(np.median(qs)), 4), "p10": round(float(np.percentile(qs, 10)), 4),
                                           "p90": round(float(np.percentile(qs, 90)), 4)}
    _ = price_col
    return S_eff, r, stats


def json_records(df: pd.DataFrame) -> list[dict]:
    d = df.copy()
    for c in d.columns:
        if d[c].dtype == object or str(d[c].dtype).startswith("string"):
            d[c] = d[c].astype(str)
    return json.loads(d.to_json(orient="records", date_format="iso", force_ascii=False))


def greeks(params: dict, cwd: Path) -> dict:
    """给期权链逐行加 delta / gamma / vega / theta（BS，用链里的 iv）。"""
    from .pricing import bs_greeks

    if not params.get("file"):
        # 先校验再取值：不给 file 时 read_input 会去检查工作目录本身，报「输入文件不存在：<工作目录>」（净室复查 D2b-12）
        raise LabError("greeks 需要 file：期权链行情 CSV / parquet（action=chain 的输出；至少要有 date、cp、strike、expiry、"
                       "opt_close、underlying、T、iv）")
    p = read_input(str(params.get("file") or ""), cwd)
    df = pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p)
    need = {"date", "cp", "strike", "expiry", "opt_close", "underlying", "T", "iv"}
    if not need <= set(df.columns):
        raise LabError(f"期权链缺列 {sorted(need - set(df.columns))}：用 action=chain 生成")
    r = float(params.get("r") if params.get("r") is not None else DEFAULT_R)
    q = float(params.get("q") or 0.0)
    ok = df["iv_status"] == "ok" if "iv_status" in df.columns else np.isfinite(df["iv"])
    rows = []
    for cp, S, K, T, v in zip(df.loc[ok, "cp"], df.loc[ok, "underlying"], df.loc[ok, "strike"], df.loc[ok, "T"],
                              df.loc[ok, "iv"], strict=True):
        g = bs_greeks(float(S), float(K), float(T), r, q, float(v), "call" if cp == "C" else "put")
        rows.append(g)
    gdf = pd.DataFrame(rows, index=df.index[ok])
    for c in ("delta", "gamma", "vega", "theta", "rho"):
        df[c] = np.nan
        df.loc[ok, c] = gdf[c].to_numpy()
    rec: dict = {"rows": int(len(df)), "with_greeks": int(ok.sum()), "r": r, "q": q,
                 "conventions": "vega / rho 按 1 单位，theta 按年；theta_per_day = theta/365"}
    sel = df[ok]
    if len(sel):
        rec["by_date_delta_sum"] = None
        rec["summary"] = {c: {"mean": float(sel[c].mean()), "min": float(sel[c].min()), "max": float(sel[c].max())}
                          for c in ("delta", "gamma", "vega", "theta")}
    out = params.get("out") or str(p).replace(".parquet", "").replace(".csv", "") + "_greeks.parquet"
    dest = in_cwd(str(out), cwd)
    df.to_parquet(dest, index=False)
    rec["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    rec["head"] = json_records(df.head(5))
    return rec


# ------------------------------------------------------------------ 策略回测
STRATEGIES = {
    "covered_call": [("stock", 1, 0.0), ("call", -1, 0.05)],
    "protective_put": [("stock", 1, 0.0), ("put", 1, -0.05)],
    "collar": [("stock", 1, 0.0), ("put", 1, -0.05), ("call", -1, 0.05)],
    "long_call": [("call", 1, 0.0)],
    "long_put": [("put", 1, 0.0)],
    "long_straddle": [("call", 1, 0.0), ("put", 1, 0.0)],
    "short_straddle": [("call", -1, 0.0), ("put", -1, 0.0)],
    "bull_call_spread": [("call", 1, -0.03), ("call", -1, 0.03)],
    "bear_put_spread": [("put", 1, 0.03), ("put", -1, -0.03)],
    "risk_reversal": [("call", 1, 0.05), ("put", -1, -0.05)],
}


def strategy(params: dict, cwd: Path) -> dict:
    from .portfolio import metrics

    name = str(params.get("strategy") or "")
    if name not in STRATEGIES:
        raise LabError(f"strategy 须是 {sorted(STRATEGIES)} 之一")
    legs_tpl = [(k, q, m) for k, q, m in STRATEGIES[name]]
    for k, q, m in (params.get("legs") or []):  # 允许自定义腿：[[kind, qty, moneyness], …]
        legs_tpl.append((str(k), int(q), float(m)))
    if not params.get("file"):
        raise LabError("strategy 需要 file：期权链行情 CSV / parquet（action=chain 的输出；至少要有 date、cp、strike、expiry、"
                       "opt_close、underlying）")
    p = read_input(str(params.get("file") or ""), cwd)
    df = pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p)
    need = {"date", "cp", "strike", "expiry", "opt_close", "underlying"}
    if not need <= set(df.columns):
        raise LabError(f"期权链缺列 {sorted(need - set(df.columns))}：用 action=chain 生成")
    for c in ("date", "expiry"):
        df[c] = pd.to_datetime(df[c])
    target_dte = int(params.get("target_dte") or 30)
    min_dte = int(params.get("min_dte") or 7)
    per_unit = int(params.get("per_unit") or 10000)
    units = int(params.get("units") or 1)
    fee = float(params.get("fee_per_contract") or 1.3)
    slip = float(params.get("slippage") or 0.0001)
    ppy = 252
    dates = sorted(pd.DatetimeIndex(df["date"].unique()))
    S = df.drop_duplicates("date").set_index("date")["underlying"]
    cash, shares, pos = 0.0, 0, []
    capital = params.get("capital")
    trades, equity, last_roll = [], [], None
    hold_stock = any(k == "stock" for k, _, _ in legs_tpl)
    fees_paid = 0.0

    def px(row, side: int) -> float:  # 成交价含滑点：买高卖低
        return float(row["opt_close"]) + side * slip

    def close_legs(day, why):
        nonlocal cash, fees_paid
        for lg in pos:
            row = df[(df["date"] == day) & (df["ts_code"] == lg["code"])] if "ts_code" in df.columns else None
            if row is not None and len(row):
                price = float(row.iloc[0]["opt_close"])
                if why == "到期":
                    Sx = float(S.get(day, lg["S_entry"]))
                    price = max(Sx - lg["strike"], 0.0) if lg["kind"] == "call" else max(lg["strike"] - Sx, 0.0)
            else:
                price = lg["last"]
            cash += lg["qty"] * per_unit * price
            cash -= fee * abs(lg["qty"]) * units
            fees_paid += fee * abs(lg["qty"]) * units
            trades.append({"date": str(pd.Timestamp(day).date()), "action": "平仓", "code": lg["code"], "kind": lg["kind"],
                           "qty": lg["qty"], "price": price, "why": why})
        pos.clear()

    for day in dates:
        today = df[df["date"] == day]
        S_t = float(S.get(day, np.nan))
        # 持仓的当日价（给盯市），到期的按内在价值结算
        for lg in pos:
            row = today[today["ts_code"] == lg["code"]]
            if len(row):
                lg["last"] = float(row.iloc[0]["opt_close"])
        expired = [lg for lg in pos if lg["expiry"] <= day]
        if expired:
            close_legs(day, "到期")
        need_roll = (not pos) or (min(lg["expiry"] for lg in pos) - day).days <= min_dte
        roll_every = params.get("roll_every")
        if roll_every and pos and last_roll is not None and (day - last_roll).days < int(roll_every):
            need_roll = False
        if need_roll and len(today):
            if pos:
                close_legs(day, "换月")
            # 选到期月：剩余天数最接近 target_dte
            dte = (today["expiry"] - day).dt.days
            cand = today[dte >= min_dte]
            if cand.empty:
                cand = today
            expiry_sel = (cand["expiry"] - day).dt.days.sub(target_dte).abs().idxmin()
            exp_sel = cand.loc[expiry_sel, "expiry"]
            month = today[today["expiry"] == exp_sel]
            S_ref = float(month["underlying"].iloc[0])
            for kind, qty, mny in legs_tpl:
                if kind == "stock":
                    if shares == 0:
                        shares = units * per_unit
                        cash -= shares * S_t
                        cash -= fee * 0  # 股票佣金未建模
                        trades.append({"date": str(pd.Timestamp(day).date()), "action": "开仓", "code": "STOCK",
                                       "kind": "stock", "qty": shares, "price": S_t, "why": "建仓"})
                    continue
                side_c = "C" if kind == "call" else "P"
                leg_c = month[month["cp"] == side_c]
                if leg_c.empty:
                    continue
                strike_sel = (leg_c["strike"] / S_ref - 1.0 - mny).abs().idxmin()
                row = df.loc[strike_sel]
                qty_c = qty * units
                price = float(row["opt_close"]) + (slip if qty_c > 0 else -slip)
                cash -= qty_c * per_unit * price
                cash -= fee * abs(qty_c)
                fees_paid += fee * abs(qty_c)
                pos.append({"code": row["ts_code"], "kind": kind, "qty": qty_c, "strike": float(row["strike"]),
                            "expiry": row["expiry"], "last": float(row["opt_close"]), "S_entry": S_t})
                trades.append({"date": str(pd.Timestamp(day).date()), "action": "开仓", "code": row["ts_code"], "kind": kind,
                               "qty": qty_c, "strike": float(row["strike"]), "expiry": str(row["expiry"].date()),
                               "price": price, "dte": int((row["expiry"] - day).days), "why": "建仓 / 换月"})
            last_roll = day
        opt_val = sum(lg["qty"] * per_unit * lg["last"] for lg in pos)
        equity.append({"date": day, "account": cash + shares * S_t + opt_val, "cash": cash, "shares": shares,
                       "n_legs": len(pos)})
    eq = pd.DataFrame(equity).set_index("date")
    note_cap = None
    if capital is None:
        s0 = float(S.loc[eq.index[0]])
        if hold_stock:
            capital = units * per_unit * s0  # 持有标的的策略：本金 = 标的名义市值
        elif any(q < 0 for k, q, _ in legs_tpl if k != "stock"):
            capital = units * per_unit * s0 * 0.15  # 含卖方的策略：用名义市值的 15% 当保证金代理
            note_cap = "资金基数用「标的名义市值 × 15%」当保证金代理；交易所实际保证金按规则逐日变，建议显式传 capital"
        else:
            capital = float(-eq["cash"].iloc[0]) if eq["cash"].iloc[0] < 0 else units * per_unit * s0 * 0.1
            note_cap = "纯买方策略：资金基数 = 首次开仓付出的权利金"
    # 账户权益在开仓前约为 0，直接取 pct_change 会爆炸：改成「资金基数 + 累计盈亏」
    eq["equity"] = float(capital) + eq["account"] - eq["account"].iloc[0]
    rets = eq["equity"].pct_change().dropna()
    bh = S.loc[eq.index].pct_change().dropna()
    out = {"strategy": name, "legs": [{"kind": k, "qty": q, "moneyness": m} for k, q, m in legs_tpl],
           "params": {"target_dte": target_dte, "min_dte": min_dte, "per_unit": per_unit, "units": units,
                      "fee_per_contract": fee, "slippage": slip, "capital": float(capital)},
           "conventions": "调仓日按收盘价开平；剩余天数最接近 target_dte 的到期月；行权价最贴近目标虚实度；持有到期前 min_dte 天换月；"
                          "到期按内在价值结算（ETF 期权实物交割未建模）；保证金与股票佣金未建模",
           "range": [str(eq.index[0].date()), str(eq.index[-1].date())], "days": int(len(eq)),
           "rolls": int(sum(1 for t in trades if t["why"] == "换月")),
           "metrics": metrics(rets, ppy) if len(rets) > 2 else None,
           "buy_hold_underlying": metrics(bh, ppy) if len(bh) > 2 else None,
           "total_pnl": float(eq["equity"].iloc[-1]), "fees_paid": round(fees_paid, 2),
           "by_year": (1 + rets).groupby(rets.index.year).prod().sub(1).round(4).to_dict()}
    if out["metrics"] is not None:  # 收益率按权益变动算；总收益 / 年化按资金基数口径重算
        out["metrics"]["total_return"] = float(eq["equity"].iloc[-1] / capital - 1.0)
        base = float(eq["equity"].iloc[-1] / capital)
        # 权益 ≤ 0（卖方策略亏穿资金基数）时年化没有定义：记 −100% 并写明，不让负底数的幂运算出 nan
        out["metrics"]["annual_return"] = float(base ** (ppy / len(rets)) - 1.0) if base > 0 else -1.0
        if base <= 0:
            out["metrics"]["note"] = "期末权益不为正：年化收益按 −100% 记，实际已亏穿资金基数（保证金口径未建模）"
        mdd = eq["equity"] / eq["equity"].cummax() - 1.0
        out["metrics"]["max_drawdown"] = float(mdd.min())
    if note_cap:
        out["capital_note"] = note_cap
    outp = params.get("out") or f"work/option_strategy_{name}.csv"
    dest = in_cwd(str(outp), cwd)
    eq.to_csv(dest)
    out["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    tdest = in_cwd(str(params.get("out_trades") or f"work/option_strategy_{name}_trades.csv"), cwd)
    pd.DataFrame(trades).to_csv(tdest, index=False)
    out["written_trades"] = str(tdest.relative_to(cwd)) if tdest.is_relative_to(cwd) else str(tdest)
    out["trades"] = trades[: int(params.get("preview") or 12)]
    return out


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "fetch":
        return fetch(params, cwd)
    if action == "import":
        return import_csv(params, cwd)
    if action == "status":
        return status(params, cwd)
    if action == "chain":
        return chain(params, cwd)
    if action == "greeks":
        return greeks(params, cwd)
    if action == "strategy":
        return strategy(params, cwd)
    raise LabError("action 须是 fetch / import / status / chain / greeks / strategy")
