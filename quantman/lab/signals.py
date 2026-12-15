"""技术指标与信号：趋势 / 动量 / 波动 / 成交量指标、金叉死叉事件、每个指标的 warm-up 长度与 warm-up 敏感性。

口径（与 TA-Lib 对得上，见 docs/libraries.md）：

- EMA：``ema_seed=sma``（缺省，TA-Lib 口径）——第 n 个值上先用前 n 个值的简单均值做种子，再按 α=2/(n+1) 递推；
  ``ema_seed=first``——从第一个值起递推（pandas ``ewm(span=n, adjust=False)``）。两种在开头差别很大，往后收敛。
- RSI：Wilder 平滑（α=1/n），第 n 个变化值上先用前 n 个涨跌的简单均值做种子；取值 0–100。
- MACD：快慢两条 EMA（SMA 种子）之差，线从第 slow 个值起可用；信号线是对 MACD 再做一次同口径 EMA\n  （从第 slow+signal−1 个值起）。TA-Lib 的 MACD 从零初始化的缓冲区起递推，开头约 150 根 K 线与这里不同、\n  之后一致到 1e-12；三列在 TA-Lib 里都从第 slow+signal−1 个值才输出。
- 布林带：中轨 SMA(n)，上下轨 = 中轨 ± k 倍**总体**标准差（ddof=0，TA-Lib 与主流行情软件同口径）。
- ATR：Wilder 平滑的真实波幅（需要 high / low）。
- KDJ(9,3,3)：国内口径——K = ⅔·昨 K + ⅓·RSV，D = ⅔·昨 D + ⅓·K，初值 50（TA-Lib 没有这个指标）。
- ROC：(C − C[t−n]) / C[t−n]，**小数**（TA-Lib 的 ROC 是百分数，差 100 倍）。
- OBV：按收盘涨跌方向累加成交量；第一天没有「昨收」记 0（TA-Lib 把第一天的成交量也算成流入——
  它的初值是昨收 = 0；两者只差首日成交量这一个常数，逐日流量完全相同）。

warm-up：一个指标在开头有多少个「按定义就没有」的值（没有的记缺失，不拿残缺窗口凑数）。
但「有定义」不等于「稳定」：递推型指标（EMA / RSI / MACD / ATR / KDJ）的值取决于起点在哪——
``action=warmup`` 把历史逐段截短重算，量出末尾几行与全长计算的差，找出「多长历史才算稳定」。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError
from .paths import in_cwd, read_input

TRADING_DAYS = 252


# ------------------------------------------------------------------ 指标（全部只用当日及以前的数据）
def _sma(x: pd.Series, n: int) -> pd.Series:
    return x.rolling(n, min_periods=n).mean()


def _wma(x: pd.Series, n: int) -> pd.Series:
    w = np.arange(1.0, n + 1)

    def f(a):
        return np.nan if np.isnan(a).any() else float(a @ w / w.sum())

    return x.rolling(n, min_periods=n).apply(f, raw=True)


def _ema(x: pd.Series, n: int, seed: str = "sma") -> pd.Series:
    """EMA：``seed=sma``（TA-Lib）从第一个有效值起数 n 个，用它们的简单均值做种子，再按 α=2/(n+1) 递推；
    ``seed=first`` 从第一个有效值起递推（pandas ``ewm(span=n, adjust=False)``）。开头的缺失原样保留——
    MACD 的信号线就是对一条开头有缺失的线再做 EMA。
    """
    v = x.to_numpy(dtype=float)
    out = np.full(len(v), np.nan)
    valid = np.flatnonzero(np.isfinite(v))
    if len(valid) == 0:
        return pd.Series(out, index=x.index)
    f = int(valid[0])
    if seed == "first":
        out[f] = v[f]
        alpha = 2.0 / (n + 1.0)
        prev = v[f]
        for i in range(f + 1, len(v)):
            if np.isnan(v[i]):
                continue
            prev = (v[i] - prev) * alpha + prev
            out[i] = prev
        return pd.Series(out, index=x.index)
    if len(v) - f < n or np.isnan(v[f:f + n]).any():
        return pd.Series(out, index=x.index)
    alpha = 2.0 / (n + 1.0)
    out[f + n - 1] = float(np.mean(v[f:f + n]))
    prev = out[f + n - 1]
    for i in range(f + n, len(v)):
        if np.isnan(v[i]):
            continue
        prev = (v[i] - prev) * alpha + prev
        out[i] = prev
    return pd.Series(out, index=x.index)


def _wilder(x: pd.Series, n: int) -> pd.Series:
    """Wilder 平滑：第 n 个值 = 前 n 个值的简单均值，之后 prev + (cur − prev) / n。``x`` 的第 0 个值须为缺失。"""
    v = x.to_numpy(dtype=float)
    out = np.full(len(v), np.nan)
    if len(v) < n + 1 or np.isnan(v[1:n + 1]).any():
        return pd.Series(out, index=x.index)
    out[n] = float(np.mean(v[1:n + 1]))
    prev = out[n]
    for i in range(n + 1, len(v)):
        if np.isnan(v[i]):
            out[i] = np.nan
            continue
        prev = prev + (v[i] - prev) / n
        out[i] = prev
    return pd.Series(out, index=x.index)


def _rsi(close: pd.Series, n: int) -> pd.Series:
    d = close.diff()
    up, down = d.clip(lower=0.0), (-d).clip(lower=0.0)
    au, ad = _wilder(up, n), _wilder(down, n)
    rsi = 100.0 * au / (au + ad)
    both = (au == 0.0) & (ad == 0.0)
    return rsi.where(~both, 50.0).where(~(au.isna() | ad.isna()))


def _true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    pc = close.shift(1)
    return pd.concat([high - low, (high - pc).abs(), (low - pc).abs()], axis=1).max(axis=1)


def _stdev(x: pd.Series, n: int) -> pd.Series:
    """总体标准差（ddof=0）：TA-Lib 的 BBANDS 与主流行情软件同口径（实测 ddof=0 对上到 5e-14，ddof=1 差 2e-3）。"""
    return x.rolling(n, min_periods=n).std(ddof=0)


def _parse(spec: str) -> tuple[str, list[int]]:
    name = spec.strip().lower()
    if "(" in name:
        head, rest = name.split("(", 1)
        args = [int(a) for a in rest.rstrip(")").split(",") if a.strip()]
        return head.strip(), args
    return name, []


def _need(args: list[int], k: int, spec: str) -> list[int]:
    if len(args) != k:
        raise LabError(f"{spec!r} 需要 {k} 个参数")
    if any(a < 1 for a in args):
        raise LabError(f"{spec!r} 的参数须 ≥ 1")
    return args


def _nan_before(df: pd.DataFrame, col: str) -> int:
    s = df[col]
    return int(s.index.get_loc(s.first_valid_index())) if s.notna().any() else len(s)


def _series_of(name: str, args: list[int], df: pd.DataFrame, ema_seed: str) -> dict[str, pd.Series]:
    """一个指标规格 → 输出列（列名 = 规格）。"""
    c = df["close"]
    if name == "sma":
        (n,) = _need(args, 1, name)
        return {f"sma({n})": _sma(c, n)}
    if name == "ema":
        (n,) = _need(args, 1, name)
        tag = f"ema({n})" if ema_seed == "sma" else f"ema({n},seed=first)"
        return {tag: _ema(c, n, ema_seed)}
    if name == "wma":
        (n,) = _need(args, 1, name)
        return {f"wma({n})": _wma(c, n)}
    if name == "rsi":
        (n,) = _need(args, 1, name)
        return {f"rsi({n})": _rsi(c, n)}
    if name == "roc":
        (n,) = _need(args, 1, name)
        return {f"roc({n})": c / c.shift(n) - 1.0}
    if name == "vol":
        (n,) = _need(args, 1, name)
        return {f"vol({n})": c.pct_change().rolling(n, min_periods=n).std(ddof=1) * np.sqrt(TRADING_DAYS)}
    if name == "macd":
        f, s, sig = _need(args, 3, name)
        if f >= s:
            raise LabError("macd 的快线须短于慢线")
        line = _ema(c, f, ema_seed) - _ema(c, s, ema_seed)
        signal = _ema(line, sig, ema_seed)
        return {f"macd({f},{s},{sig})": line, f"macd_signal({f},{s},{sig})": signal,
                f"macd_hist({f},{s},{sig})": line - signal}
    if name == "boll":
        n, k = _need(args, 2, name)
        mid = _sma(c, n)
        sd = _stdev(c, n)
        return {f"boll_mid({n})": mid, f"boll_up({n},{k})": mid + k * sd, f"boll_low({n},{k})": mid - k * sd}
    if name == "atr":
        (n,) = _need(args, 1, name)
        _need_cols(df, ["high", "low"], "atr")
        return {f"atr({n})": _wilder(_true_range(df["high"], df["low"], c), n)}
    if name == "kdj":
        n, m1, m2 = _need(args, 3, name)
        _need_cols(df, ["high", "low"], "kdj")
        llv, hhv = df["low"].rolling(n, min_periods=n).min(), df["high"].rolling(n, min_periods=n).max()
        rsv = 100.0 * (c - llv) / (hhv - llv).replace(0.0, np.nan)
        kv = np.full(len(c), np.nan)
        dv = np.full(len(c), np.nan)
        pk = pd_ = 50.0  # 初值 50（国内口径）：K = ⅔·昨 K + ⅓·RSV，D = ⅔·昨 D + ⅓·K
        for i, r in enumerate(rsv.to_numpy()):
            if not np.isfinite(r):
                continue
            pk = (m1 - 1) / m1 * pk + r / m1
            pd_ = (m2 - 1) / m2 * pd_ + pk / m2
            kv[i], dv[i] = pk, pd_
        k, d = pd.Series(kv, index=c.index), pd.Series(dv, index=c.index)
        return {f"kdj_k({n},{m1},{m2})": k, f"kdj_d({n},{m1},{m2})": d, f"kdj_j({n},{m1},{m2})": 3 * k - 2 * d}
    if name == "obv":
        _need_cols(df, ["volume"], "obv")
        sign = np.sign(c.diff()).fillna(0.0)
        return {"obv": (sign * df["volume"]).cumsum()}
    raise LabError(f"不认识的指标 {name!r}：可用 sma / ema / wma / rsi / roc / vol / macd / boll / atr / kdj / obv")


def _need_cols(df: pd.DataFrame, cols: list[str], what: str) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise LabError(f"{what} 需要这些列：{missing}（现有：{list(df.columns)}）")


# ------------------------------------------------------------------ 配方
def load(params: dict, cwd: Path) -> pd.DataFrame:
    """单标的 OHLCV：一列 close 必须；open / high / low / volume 有就用。"""
    if not params.get("file"):
        raise LabError("要给 file（单标的 OHLCV：date + close，可带 open / high / low / volume）")
    p = read_input(str(params["file"]), cwd)
    df = pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p)
    df = df.rename(columns={c: str(c).lower() for c in df.columns})
    if "code" in df.columns and df["code"].nunique() > 1:
        raise LabError(f"一次只看一个标的（文件里有 {df['code'].nunique()} 个代码）：先筛选或分组后再算指标")
    if "date" in df.columns:
        df = df.set_index("date")
    elif not isinstance(df.index, pd.DatetimeIndex):
        raise LabError("文件没有日期列（date）：指标的 warm-up 要按交易日数")
    df.index = pd.to_datetime(df.index)
    df = df.sort_index()
    if "close" not in df.columns:
        raise LabError("缺 close 列")
    keep = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
    return df[keep].astype(float)


def compute(df: pd.DataFrame, specs: list[str], ema_seed: str = "sma") -> tuple[pd.DataFrame, dict]:
    out = df.copy()
    info: dict[str, dict] = {}
    for spec in specs:
        name, args = _parse(spec)
        cols = _series_of(name, args, df, ema_seed)
        for col, s in cols.items():
            out[col] = s
            info[col] = {"spec": col, "from": spec, "warmup": _nan_before(out, col), "last": (None if s.iloc[-1] != s.iloc[-1] else float(s.iloc[-1])),
                         "causal": True}
    return out, info


def specs_of(params: dict) -> list[str]:
    raw = params["indicators"] if "indicators" in params else params.get("specs")
    if raw is None:
        raw = ["sma(5)", "sma(20)", "ema(12)", "rsi(14)"]
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        raise LabError("indicators 须是指标规格的非空列表，如 [\"sma(5)\", \"ema(12)\", \"rsi(14)\", \"macd(12,26,9)\"]")
    return [str(x) for x in raw]


def indicators_action(params: dict, cwd: Path) -> dict:
    df = load(params, cwd)
    specs = specs_of(params)
    ema_seed = str(params.get("ema_seed") or "sma")
    if ema_seed not in ("sma", "first"):
        raise LabError("ema_seed 须是 sma（TA-Lib 口径）或 first")
    full, info = compute(df, specs, ema_seed)
    out = {"n_rows": int(len(full)), "range": [str(full.index[0].date()), str(full.index[-1].date())], "ema_seed": ema_seed,
           "indicators": list(info.values()),
           "columns": [c for c in full.columns if c not in df.columns],
           "note": "warmup 是开头按定义就没有值的行数；递推型指标（ema / rsi / macd / atr / kdj）「有定义」≠「稳定」，"
                   "稳定要多久用 action=warmup 量"}
    if params.get("out"):
        dest = in_cwd(str(params["out"]), cwd)
        (full.to_parquet if str(dest).endswith(".parquet") else full.to_csv)(dest)
        out["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    else:
        out["tail"] = full.tail(int(params.get("tail") or 3)).reset_index().astype(str).to_dict("records")
    return out


def cross_events(fast: pd.Series, slow: pd.Series | float, kind: str) -> pd.Series:
    """金叉 / 死叉（qtpylib 的口径）：金叉 = 今天严格在上、昨天在不高于；死叉 = 今天严格在下、昨天在不低于。

    相等的那天不算穿越。任一边今天或昨天缺值的日子不报事件。
    """
    other = slow if isinstance(slow, pd.Series) else pd.Series(float(slow), index=fast.index)
    pf, ps = fast.shift(1), other.shift(1)
    ok = fast.notna() & other.notna() & pf.notna() & ps.notna()
    if kind == "golden":
        ev = (fast > other) & (pf <= ps)
    elif kind == "dead":
        ev = (fast < other) & (pf >= ps)
    else:
        raise LabError("kind 须是 golden（金叉：上穿）或 dead（死叉：下穿）")
    return (ev.fillna(False) & ok).astype(bool)


def events_action(params: dict, cwd: Path) -> dict:
    df = load(params, cwd)
    specs = specs_of(params)
    ema_seed = str(params.get("ema_seed") or "sma")
    full, _ = compute(df, specs, ema_seed)
    fast, slow = params.get("fast"), params.get("slow")
    if not fast:
        raise LabError("events 需要 fast 与 slow（指标列名，如 ema(5) 与 ema(20)；slow 也可以是数值，如 0）")
    if fast not in full.columns:
        raise LabError(f"fast={fast!r} 不在算出来的列里（先把它写进 indicators）")
    if isinstance(slow, str) and slow not in full.columns:
        raise LabError(f"slow={slow!r} 不在算出来的列里（先把它写进 indicators）")
    slow_v = full[slow] if isinstance(slow, str) else float(slow)
    g, d = cross_events(full[fast], slow_v, "golden"), cross_events(full[fast], slow_v, "dead")
    ev = pd.concat([pd.DataFrame({"date": g.index[g], "event": "golden", "fast": full.loc[g, fast].to_numpy()}),
                    pd.DataFrame({"date": d.index[d], "event": "dead", "fast": full.loc[d, fast].to_numpy()})]).sort_values("date")
    out = {"fast": fast, "slow": slow, "golden": int(g.sum()), "dead": int(d.sum()),
           "events": ev.assign(date=ev["date"].astype(str)).to_dict("records")[: int(params.get("limit") or 50)],
           "note": "事件按「今天严格在上（下）、昨天在不高于（不低于）」定义（相等不算穿越），只用当日及以前的数据；信号日收盘才确认，最早次日才能照此交易"}
    if params.get("out"):
        dest = in_cwd(str(params["out"]), cwd)
        ev.assign(date=ev["date"].dt.date).to_csv(dest, index=False)
        out["written"] = str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest)
    return out


def warmup_action(params: dict, cwd: Path) -> dict:
    """warm-up 敏感性：把历史逐段截短重算，比较末尾 ``tail`` 行与全长计算的差。"""
    df = load(params, cwd)
    specs = specs_of(params)
    ema_seed = str(params.get("ema_seed") or "sma")
    tail = int(params["tail"]) if "tail" in params else 5
    tol = float(params.get("tol") or 1e-6)
    if tail < 1 or not 0 < tol < 1:
        raise LabError("tail 须 ≥ 1，tol 须在 (0, 1) 之间")
    full, info = compute(df, specs, ema_seed)
    rows = []
    for col, meta in info.items():
        nominal = meta["warmup"] + 1
        cands = sorted({nominal + x for x in (0, 5, 10, 20, 40, 60, 120, 250)} | {int(params.get("max_history") or len(df))})
        ref = full[col].iloc[-tail:].to_numpy(dtype=float)
        scale = float(np.nanmax(np.abs(ref))) if np.isfinite(ref).any() else 1.0
        scale = scale if scale > 0 else 1.0
        diffs = []
        converged = None
        for h in cands:
            if h > len(df):
                continue
            part = df.iloc[-h:]
            try:
                got = compute(part, [meta["from"]], ema_seed)[0][col].iloc[-tail:].to_numpy(dtype=float)
            except LabError:  # 历史太短，这个指标算不出来
                diffs.append({"history": h, "max_rel_diff": None, "note": "历史不足以计算"})
                continue
            with np.errstate(invalid="ignore", divide="ignore"):
                rel = float(np.nanmax(np.abs(got - ref)) / scale) if np.isfinite(got - ref).all() else None
            diffs.append({"history": h, "max_rel_diff": rel})
            if rel is not None and rel <= tol and converged is None:
                converged = h
        finite = [d["max_rel_diff"] for d in diffs if d["max_rel_diff"] is not None]
        mono = all(a >= b - 1e-15 for a, b in zip(finite, finite[1:], strict=False))
        rows.append({"spec": col, "warmup": meta["warmup"], "stable_history": converged, "monotone": mono, "by_history": diffs,
                     "note": (f"stable_history：末尾 {tail} 行与全长计算的最大相对差 ≤ {tol} 所需的最少历史行数"
                              + ("（候选里都没达到：历史太短或 tol 太严）" if converged is None else ""))})
    return {"tail": tail, "tol": tol, "rows": rows,
            "note": "差随历史变长应当不增（monotone）；递推型指标的 stable_history 往往远大于 warmup——"
                    "回测里 warm-up 不够，指标在样本开头的值就与实盘不一致（freqtrade 的 recursive-analysis 说的就是这件事）"}


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "indicators":
        return indicators_action(params, cwd)
    if action == "events":
        return events_action(params, cwd)
    if action == "warmup":
        return warmup_action(params, cwd)
    raise LabError("action 须是 indicators / events / warmup")
