"""绩效分析与独立对拍：自有指标、empyrical-reloaded 对拍、自包含 HTML tearsheet、quantstats 报表（独立解释器）。

为什么要对拍：绩效指标是最容易「看着像样、其实算错」的一类数（年化口径、无风险利率、自由度、下行偏差的分母）。
QuantMan 自己的指标是产品口径；empyrical-reloaded 只当独立裁判——两边的口径逐项写明，差异不抹平。

两种 Sortino 并存（都写进输出，谁是谁一目了然）：

- ``sortino_ddr``：标准定义——下行偏差 = sqrt(均值(min(r − 目标, 0)²))，**分母是全部期数**（empyrical 同口径；
  参见其文档引的 Sunrise Capital 那篇为什么「负收益子集的标准差」不对）。
- ``sortino``（``quantman.lab.portfolio.metrics`` 里的旧字段）：负收益子集的样本标准差。保留是为了历史研报可复现，
  新研报请用 ``sortino_ddr``。
"""
from __future__ import annotations

import html
import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError
from .paths import in_cwd, read_input
from .portfolio import infer_periods_per_year, metrics


def _parse_dates(idx: pd.Index) -> pd.DatetimeIndex:
    """日期列按 ISO 8601 解析（``2019-01-31``、带时分秒或时区都认）；解析不了就报错让用户改写法。

    不用 pandas 的「逐个猜格式」回退：同一个文件里两种写法会被猜成两个口径，而且 pandas 3 起每次都告警
    （2026-12-22 全量测试里每次读净值文件都出一条 UserWarning）。
    """
    try:
        return pd.to_datetime(idx, format="ISO8601")
    except (ValueError, TypeError) as e:
        raise LabError(f"日期列不是 ISO 8601 写法（如 2019-01-31、2019-01-31 00:00:00）：先改成这种写法再算（{e}）") from e


# ------------------------------------------------------------------ 数据装载
def load_returns(params: dict, cwd: Path) -> tuple[pd.DataFrame, int, float, dict]:
    """每期简单收益（date 索引 × 策略列）。``nav: true`` 表示输入是净值 / 价格水平，由本配方取 pct_change。"""
    if not params.get("file"):
        raise LabError("要给 file（CSV / parquet：日期列 + 一列或多列收益，或净值）")
    p = read_input(str(params["file"]), cwd)
    df = pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p)
    names = [str(c) for c in df.columns]
    date_col = next((c for c in names if c.lower() in ("date", "time", "index") or c.lower().startswith("unnamed")), None)
    if date_col is not None:
        df = df.set_index(date_col)
    has_dates = date_col is not None or isinstance(df.index, pd.DatetimeIndex)
    if has_dates:
        if date_col is not None and pd.api.types.is_integer_dtype(df.index):
            raise LabError("日期列是整数而不是日期（如 0 / 1 / 2）：写成 YYYY-MM-DD，或去掉这一列并给 periods_per_year")
        df.index = _parse_dates(df.index)
        df = df.sort_index()
    elif not params.get("periods_per_year"):
        raise LabError("文件没有日期列：请给 periods_per_year（年化因子）——没有它年化口径无从推断")
    cols = [str(c) for c in (params.get("columns") or ([params["column"]] if params.get("column") else []))]
    num = df.select_dtypes(include=[np.number])
    if cols:
        missing = [c for c in cols if c not in num.columns]
        if missing:
            raise LabError(f"文件里没有这些列：{missing}（现有数值列：{list(num.columns)}）")
        num = num[cols]
    if num.shape[1] == 0:
        raise LabError("文件里没有数值列")
    if bool(params.get("nav")):
        if (num <= 0).any().any():
            raise LabError("净值 / 价格里有非正数，取不了收益率")
        rets = num.pct_change().iloc[1:]
    else:
        rets = num
    rets = rets.dropna(how="all")
    if len(rets) < 2:
        raise LabError("收益观测不足 2 期")
    ppy = int(params.get("periods_per_year") or 0) or (infer_periods_per_year(rets.index) or 252)
    rf = float(params.get("rf") or 0.0)
    meta = {"file": str(params["file"]), "input": "nav" if params.get("nav") else "returns", "periods_per_year": ppy,
            "periods_per_year_inferred": not params.get("periods_per_year"), "rf": rf, "n_periods": int(len(rets)),
            "range": ([str(rets.index[0].date()), str(rets.index[-1].date())] if has_dates else None),
            "columns": list(map(str, rets.columns))}
    return rets.astype(float), ppy, rf, meta


def downside_deviation(r: pd.Series, target_per_period: float = 0.0, ppy: int = 252) -> float:
    """标准下行偏差（年化）：sqrt(均值(min(r − 目标, 0)²)) × sqrt(年化因子)，分母是全部期数。"""
    diff = np.clip(r.to_numpy(dtype=float) - target_per_period, -np.inf, 0.0)
    return float(np.sqrt(np.mean(diff ** 2)) * math.sqrt(ppy))


def sortino_ddr(r: pd.Series, rf: float = 0.0, ppy: int = 252) -> float | None:
    """标准 Sortino：年化超额收益 / 标准下行偏差。"""
    x = r.dropna()
    if len(x) < 2:
        return None
    dd = downside_deviation(x, rf / ppy, ppy)
    ann = float(x.mean() - rf / ppy) * ppy
    return ann / dd if dd > 0 else None


def drawdown(r: pd.Series) -> pd.Series:
    """回撤序列：历史峰值含起点净值 1.0——开局亏损也是回撤（empyrical / quantstats 同口径）。

    ``portfolio.metrics`` 曾经算的是 nav / nav.cummax() − 1：cummax 不含起点，序列开头连跌时第一段亏损不算回撤
    （收益 [−5%, +1%, −2%]：净值 0.95 → 0.9595 → 0.9403，它报 −2.0%，empyrical 报 −5.97%）；2026-12-22 起
    两处同一个口径。绩效配方与对拍一律用这里的口径，卡玛与回撤的起止日期（:func:`drawdown_dates`）跟着它算。
    """
    nav = (1 + r.astype(float)).cumprod()
    return nav / nav.cummax().clip(lower=1.0) - 1.0


def drawdown_dates(r: pd.Series) -> tuple[str | None, str | None]:
    """(回撤起点, 谷底) 的日期：起点是谷底之前净值最高的那一天，净值从一开始就没回到 1 的记序列第一天。

    ``max_dd_start`` 此前写的是谷底日期（``dd.idxmin()``），字段名与内容对不上（2026-12-24 终验复验 F3-libs-N1）；
    现在它是真正的峰值日，谷底另给 ``max_dd_trough``。索引不是日期时两个都是 None。
    """
    nav = (1 + r.astype(float)).cumprod()
    dd = nav / nav.cummax().clip(lower=1.0) - 1.0
    trough = dd.idxmin()
    before = nav.loc[:trough]
    peak = before.idxmax() if float(before.max()) >= 1.0 else before.index[0]
    fmt = lambda x: str(x.date()) if hasattr(x, "date") else None  # noqa: E731
    return fmt(peak), fmt(trough)


def drawdown_metrics(m: dict, r: pd.Series) -> dict:
    """把 ``portfolio.metrics`` 的结果换成含起点净值的回撤 / 卡玛（其余指标不动），并给出回撤的起点与谷底日期。"""
    dd = drawdown(r)
    mdd = float(dd.min())
    m["max_drawdown"] = mdd
    m["calmar"] = float(m["annual_return"] / abs(mdd)) if mdd < 0 else None
    m["max_dd_start"], m["max_dd_trough"] = drawdown_dates(r)
    return m


# ------------------------------------------------------------------ 独立裁判：empyrical
_EMPYRICAL = {"sharpe": "sharpe", "annual_volatility": "annual_volatility", "annual_return": "annual_return",
              "max_drawdown": "max_drawdown", "calmar": "calmar", "sortino_ddr": "sortino_ratio"}


def _empyrical_available() -> bool:
    try:
        import empyrical  # noqa: F401
    except ImportError:
        return False
    return True


def _non_finite(x) -> str | None:
    """不是有限数的浮点叫什么（NaN / Infinity / -Infinity）；有限数、None、非数值返回 None。"""
    if isinstance(x, (float, np.floating)) and not math.isfinite(float(x)):
        return "NaN" if math.isnan(float(x)) else ("Infinity" if x > 0 else "-Infinity")
    return None


def cross_check(r: pd.Series, ours: dict, rf: float, ppy: int) -> dict:
    """与 empyrical-reloaded 逐项比（口径先对齐：逐期无风险利率、年化因子、样本标准差）。

    任一侧的值不是有限数时这一项对不了拍，状态不会是 ``match``（``undefined``：只有这类对不了；
    ``differences``：另有对不上的数）。"""
    if not _empyrical_available():
        from ..extras import install_hint

        return {"status": "unavailable",
                "note": f"未装 empyrical-reloaded（可选依赖 lab-perf：{install_hint('lab-perf')}）——没有独立裁判，只有自有口径"}
    import importlib.metadata as md

    import empyrical

    x = r.dropna()
    rf_pp = rf / ppy
    raw = {"sharpe": float(empyrical.sharpe_ratio(x, risk_free=rf_pp, annualization=ppy)),
           "annual_volatility": float(empyrical.annual_volatility(x, annualization=ppy)),
           "annual_return": float(empyrical.annual_return(x, annualization=ppy)),
           "max_drawdown": float(empyrical.max_drawdown(x)),
           "calmar": float(empyrical.calmar_ratio(x, annualization=ppy)),
           "sortino_ddr": float(empyrical.sortino_ratio(x, required_return=rf_pp, annualization=ppy))}
    diffs = []
    non_finite: dict[str, dict] = {}
    for k, ev in raw.items():
        ov = ours.get(k)
        e_tag, o_tag = _non_finite(ev), _non_finite(ov)
        if e_tag or o_tag:
            # 任一侧不是有限数：这项没有定义，对不了拍，也不能记成 match（常数序列：本方夏普 null、裁判给 Infinity；
            # 全程上涨：裁判卡玛 NaN）。非有限数不进 JSON（RFC 8259 没有这两个字面量），记下它原来是什么。
            non_finite[k] = {"ours": o_tag or ov, "empyrical": e_tag or ev}
            diffs.append({"metric": k, "kind": "non_finite", "ours": None if o_tag else ov, "empyrical": None if e_tag else ev,
                          "abs_diff": None,
                          "why": f"这一项的值不是有限数（本方 {o_tag or '有限数'}，裁判 {e_tag or '有限数'}）："
                                 f"多半是分母为 0，指标没有定义，对不了拍"})
            continue
        if ov is None and ev is None:
            continue  # 两边都没有定义（如全程上涨：最大回撤为 0，卡玛与索提诺无意义）
        if ov is None or ev is None:
            diffs.append({"metric": k, "kind": "one_sided", "ours": ov, "empyrical": ev, "abs_diff": None,
                          "why": "只有一边有定义（如最大回撤为 0 时的卡玛、无下行波动时的索提诺）"})
            continue
        d = abs(float(ov) - ev)
        if not (d <= 1e-8 * max(1.0, abs(ev))):
            diffs.append({"metric": k, "kind": "mismatch", "ours": float(ov), "empyrical": ev, "abs_diff": d,
                          "why": "口径没对上，需要人工看"})
    theirs = {k: (None if _non_finite(v) else v) for k, v in raw.items()}
    only_non_finite = bool(non_finite) and all(d["kind"] == "non_finite" for d in diffs)
    status = "match" if not diffs else ("undefined" if only_non_finite else "differences")
    legacy = ours.get("sortino")
    finite = {k: v for k, v in theirs.items()
              if v is not None and isinstance(ours.get(k), (int, float)) and math.isfinite(ours[k])}
    out = {"status": status, "engine": "empyrical-reloaded",
           "engine_version": md.version("empyrical-reloaded"), "empyrical": theirs, "differences": diffs,
           "max_abs_diff": max((abs(float(ours[k]) - v) for k, v in finite.items()), default=None),
           "non_finite": non_finite,
           **({"note": "有指标的值不是有限数（NaN / Infinity，JSON 里写成 null）：多半是分母为 0（常数序列的夏普、"
                       "全程上涨的卡玛），这些指标没有定义、对不了拍——状态记 undefined，不算 match"} if non_finite else {}),
           "sortino_legacy_vs_ddr": {"ours_legacy": legacy, "ours_ddr": ours.get("sortino_ddr"),
                                     "note": "旧的 sortino 字段用的是负收益子集的样本标准差（非标准定义），"
                                             "与 empyrical 的差是口径差，不算错——新研报用 sortino_ddr"}}
    return out


# ------------------------------------------------------------------ 配方
def stats(params: dict, cwd: Path) -> dict:
    rets, ppy, rf, meta = load_returns(params, cwd)
    out = {"alignment": meta, "strategies": {}, "cross_check": {}}
    for col in rets.columns:
        r = rets[col].dropna()
        m = drawdown_metrics(metrics(r, ppy, rf), r)  # 回撤 / 卡玛含起点净值 1.0（与 empyrical 同口径）
        m["sortino_ddr"] = sortino_ddr(r, rf, ppy)
        m["downside_deviation_annual"] = downside_deviation(r, rf / ppy, ppy)
        m["sortino_definition"] = ("sortino = 年化超额 / 负收益子集样本标准差（旧口径，仅兼容历史研报）；"
                                   "sortino_ddr = 年化超额 / 标准下行偏差（分母为全部期数）")
        out["strategies"][str(col)] = m
        if params.get("cross_check", True):
            out["cross_check"][str(col)] = cross_check(r, m, rf, ppy)
    if params.get("benchmark"):
        b = str(params["benchmark"])
        if b not in rets.columns:
            raise LabError(f"benchmark 列 {b!r} 不在数据里")
        for col in rets.columns:
            if col == b:
                continue
            ex = (rets[col] - rets[b]).dropna()
            out["strategies"][str(col)]["excess_vs_" + b] = drawdown_metrics(metrics(ex, ppy, 0.0), ex)
    return out


# ------------------------------------------------------------------ 自包含 tearsheet
_COLORS = ["#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed", "#0891b2", "#be123c", "#4d7c0f"]


def _polyline(y: pd.Series, x0: float, w: float, h: float, ymin: float, ymax: float) -> str:
    n = len(y)
    if n < 2:
        return ""
    span = (ymax - ymin) or 1.0
    pts = []
    for i, v in enumerate(y.to_numpy(dtype=float)):
        px = x0 + w * i / (n - 1)
        py = h - h * (float(v) - ymin) / span if np.isfinite(v) else None
        pts.append((px, py))
    d, pen = [], False
    for px, py in pts:
        if py is None:
            pen = False
            continue
        d.append(("M" if not pen else "L") + f"{px:.1f},{py:.1f}")
        pen = True
    return " ".join(d)


def _chart(frames: list[tuple[str, pd.Series]], width: int = 920, height: int = 300) -> str:
    pad_l, pad_r, pad_t, pad_b = 70, 20, 16, 28
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    vals = pd.concat([s for _, s in frames]).to_numpy(dtype=float)
    vals = vals[np.isfinite(vals)]
    if len(vals) == 0:
        return "<p>（没有可画的数值）</p>"
    ymin, ymax = float(np.min(vals)), float(np.max(vals))
    padv = (ymax - ymin) or abs(ymax) or 1.0
    ymin, ymax = ymin - 0.05 * padv, ymax + 0.05 * padv
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" style="max-width:{width}px;background:#fff;font-size:12px" '
             f'role="img" xmlns="http://www.w3.org/2000/svg">']
    for k in range(6):
        v = ymin + (ymax - ymin) * k / 5
        y = pad_t + h - h * k / 5
        parts.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" stroke="#e5e7eb"/>'
                     f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" fill="#374151">{v:.4g}</text>')
    for i, (name, s) in enumerate(frames):
        color = _COLORS[i % len(_COLORS)]
        d = _polyline(s, pad_l, w, h, ymin, ymax)
        if d:
            parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6"><title>{html.escape(name)}</title></path>')
    first, last = frames[0][1].index[0], frames[0][1].index[-1]
    lab = lambda x: x.date() if hasattr(x, "date") else f"#{x}"  # noqa: E731
    parts.append(f'<text x="{pad_l}" y="{height - 6}" fill="#374151">{lab(first)}</text>'
                 f'<text x="{width - pad_r}" y="{height - 6}" text-anchor="end" fill="#374151">{lab(last)}</text>')
    lx = pad_l
    for i, (name, _) in enumerate(frames):
        color = _COLORS[i % len(_COLORS)]
        parts.append(f'<rect x="{lx}" y="{pad_t - 4}" width="10" height="10" fill="{color}"/>'
                     f'<text x="{lx + 14}" y="{pad_t + 5}" fill="#111">{html.escape(name)}</text>')
        lx += 22 + 7 * len(name) + 20
    parts.append("</svg>")
    return "".join(parts)


def _fmt(x, pct=True):
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "—"
    return f"{x * 100:.2f}%" if pct else f"{x:.4f}"


def _stats_table(strategies: dict, keys: list[tuple[str, str, bool]]) -> str:
    head = "".join(f"<th>{html.escape(k)}</th>" for k in strategies)
    rows = []
    for key, label, pct in keys:
        cells = "".join(f"<td>{_fmt(strategies[k].get(key), pct)}</td>" for k in strategies)
        rows.append(f"<tr><th>{label}</th>{cells}</tr>")
    return ('<table style="border-collapse:collapse"><tr><th></th>' + head + "</tr>" + "".join(rows) + "</table>")


def _monthly_table(r: pd.Series) -> str:
    if not isinstance(r.index, pd.DatetimeIndex):
        return "<p>（输入没有日期，无法按月汇总）</p>"
    x = r.dropna()
    m = ((1 + x).groupby([x.index.year, x.index.month]).prod() - 1)
    if m.empty:
        return "<p>（不足一个月）</p>"
    tab = m.unstack()
    months = sorted({c for c in tab.columns})
    head = "<tr><th>年</th>" + "".join(f"<th>{mo}</th>" for mo in months) + "<th>全年</th></tr>"
    rows = []
    for year, row in tab.iterrows():
        cells = []
        for mo in months:
            v = row.get(mo)
            if v is None or not np.isfinite(v):
                cells.append("<td></td>")
                continue
            bg = f"rgba(5,150,105,{min(abs(v) * 6, 0.75):.2f})" if v >= 0 else f"rgba(220,38,38,{min(abs(v) * 6, 0.75):.2f})"
            cells.append(f'<td style="text-align:right;background:{bg};color:#fff">{v * 100:.2f}</td>')
        yr = float(np.prod(1 + row.dropna().to_numpy()) - 1)
        rows.append(f"<tr><th>{year}</th>{''.join(cells)}<td style='text-align:right;font-weight:600'>{yr * 100:.2f}%</td></tr>")
    return '<table style="border-collapse:collapse">' + head + "".join(rows) + "</table>"


def tearsheet(params: dict, cwd: Path) -> dict:
    if str(params.get("engine") or "quantman") == "quantstats":
        return quantstats_report(params, cwd)
    rets, ppy, rf, meta = load_returns(params, cwd)
    if not params.get("out"):
        raise LabError("tearsheet 需要 out（研究工作区内的 .html 路径）")
    dest = in_cwd(str(params["out"]), cwd)
    title = html.escape(str(params.get("title") or "QuantMan 绩效报告"))
    nav = (1 + rets.fillna(0.0)).cumprod()
    dd = pd.DataFrame({str(c): drawdown(rets[c].dropna()) for c in rets.columns})  # 峰值含起点净值：开局亏损也画进回撤
    strategies = {}
    for col in rets.columns:
        m = drawdown_metrics(metrics(rets[col].dropna(), ppy, rf), rets[col].dropna())
        m["sortino_ddr"] = sortino_ddr(rets[col], rf, ppy)
        strategies[str(col)] = m
    keys = [("total_return", "累计收益", True), ("annual_return", "年化收益", True), ("annual_volatility", "年化波动", True),
            ("sharpe", "夏普", False), ("sortino_ddr", "索提诺（标准下行偏差）", False), ("max_drawdown", "最大回撤", True),
            ("calmar", "卡玛", False), ("cvar_95_per_period", "CVaR 95%（单期）", True), ("pct_positive", "上涨期占比", True)]
    parts = [
        "<!doctype html><html lang='zh'><head><meta charset='utf-8'><title>", title, "</title>"
        "<style>body{font-family:system-ui,-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;max-width:1100px;margin:24px auto;"
        "padding:0 16px;color:#111}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}"
        "table{border-collapse:collapse;font-size:13px}th,td{border:1px solid #e5e7eb;padding:3px 8px;text-align:right}"
        "th:first-child{text-align:left}.meta{color:#6b7280;font-size:13px}.note{color:#6b7280;font-size:12px}</style></head><body>",
        f"<h1>{title}</h1><p class='meta'>{' → '.join(meta['range']) if meta['range'] else '（无日期）'} ｜ {meta['n_periods']} 期 ｜ 年化因子 {ppy}"
        f"（{'推断' if meta['periods_per_year_inferred'] else '指定'}）｜ 无风险利率 {rf:.2%}（年化）｜ 输入："
        f"{'净值' if meta['input'] == 'nav' else '每期收益'}</p>",
        "<h2>指标</h2>", _stats_table(strategies, keys),
        "<p class='note'>收益是每期简单收益；年化 = 净值^(年化因子/期数) − 1；夏普与索提诺用年化因子开根号；"
        "索提诺的分母是标准下行偏差（分母为全部期数）。</p>",
        "<h2>净值（起点 = 1）</h2>", _chart([(str(c), nav[c]) for c in nav.columns]),
        "<h2>回撤（峰值含起点净值 1.0）</h2>", _chart([(c, dd[c]) for c in dd.columns]),
    ]
    for col in rets.columns:
        parts.append(f"<h2>月度收益：{html.escape(str(col))}</h2>")
        parts.append(_monthly_table(rets[col]))
    parts.append("<p class='note'>由 QuantMan 生成，自包含（无外部脚本与样式）。</p></body></html>")
    dest.write_text("".join(parts), encoding="utf-8")
    return {"engine": "quantman", "written": str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest),
            "bytes": dest.stat().st_size, "alignment": meta, "strategies": strategies}


# ------------------------------------------------------------------ quantstats（独立解释器）
def quantstats_report(params: dict, cwd: Path) -> dict:
    """quantstats 的 HTML 报表：在它自己的解释器里跑（QUANTSTATS_PYTHON），QuantMan 不 import 它。"""
    from ..adapters import quantstats as qs_adapter

    if not params.get("out"):
        raise LabError("tearsheet 需要 out（研究工作区内的 .html 路径）")
    rets, ppy, rf, meta = load_returns(params, cwd)
    column = str(params.get("column") or rets.columns[0])
    if column not in rets.columns:
        raise LabError(f"quantstats 一次只画一条收益序列：column={column!r} 不在数据里")
    dest = in_cwd(str(params["out"]), cwd)
    if dest.suffix.lower() != ".html":
        raise LabError("quantstats 报表的 out 须以 .html 结尾")
    tmp = in_cwd(f".perf/{dest.stem}.returns.csv", cwd)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    rets[[column]].to_csv(tmp)
    try:
        res = qs_adapter.report(tmp, dest, title=str(params.get("title") or column), periods_per_year=ppy, rf=rf)
    finally:
        tmp.unlink(missing_ok=True)
        try:
            tmp.parent.rmdir()  # 临时目录用完即收，不给工作区留空壳
        except OSError:
            pass
    if res.returncode != 0:
        raise LabError(f"quantstats 报表失败（退出码 {res.returncode}）：{res.output_tail[-600:]}")
    return {"engine": "quantstats", "engine_version": res.version, "python": res.python,
            "written": str(dest.relative_to(cwd)) if dest.is_relative_to(cwd) else str(dest),
            "bytes": dest.stat().st_size if dest.is_file() else 0, "alignment": meta,
            "note": "报表由 quantstats 生成（图是内联 SVG，无外部脚本）；指标口径以 quantstats 为准"}


def run(params: dict, cwd: Path) -> dict:
    action = str(params.get("action") or "")
    if action == "stats":
        return stats(params, cwd)
    if action == "tearsheet":
        return tearsheet(params, cwd)
    raise LabError("action 须是 stats / tearsheet")


# 每个 action 认的参数名（数值栈入口统一核对，见 quantman.lab.__main__）；新增参数时同步这里
KNOWN_PARAMS: dict[str, tuple[str, ...]] = {
    "stats": ("file", "nav", "columns", "column", "periods_per_year", "rf", "cross_check", "benchmark"),
    "tearsheet": ("file", "nav", "columns", "column", "periods_per_year", "rf", "engine", "out", "title"),
}
