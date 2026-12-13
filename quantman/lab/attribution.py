"""归因：把「赚了多少」拆成「从哪赚的」。

三件事，都是量化研究员每天要回答的问题：

1. **Brinson 归因**（:func:`brinson`）：组合相对基准的超额收益，按类别（行业 / 板块 / 资产）拆成
   配置效应（权重差 × 基准收益）、选股效应（基准权重 × 收益差）、交互效应（两者都变）。
   三项之和**恒等于**组合总超额收益——这是本模块唯一允许的「凑」法，且有对赌用例守着。
2. **因子贡献**（:func:`factor_contrib`）：组合收益对因子做回归，`beta × 因子均值` 就是该因子
   贡献的年化收益；alpha 单列。
3. **逐标的盈亏**（:func:`pnl_by_instrument`）：按持仓与价格算每个标的的盈亏贡献，
   区分**已实现 / 未实现**，避免把浮盈当已赚。

约定：收益都是**逐期简单收益的小数**；权重是**期初权重**（不是期末），否则配置效应会被收益本身污染。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import LabError


# ------------------------------------------------------------------ Brinson
def brinson(weights_p: dict, weights_b: dict, returns_p: dict, returns_b: dict) -> dict:
    """Brinson-Fachler 归因：配置 / 选股 / 交互三效应。

    参数是「类别 → 数值」四个字典，键必须一致（缺的类别按 0 权重处理并提示）。
    返回各项效应（逐期小数）与逐类别明细；三项之和与总超额收益的偏差显式给出（应恒为 0）。
    """
    cats = sorted(set(weights_p) | set(weights_b) | set(returns_p) | set(returns_b))
    if not cats:
        raise LabError("归因至少要一个类别")
    missing = [c for c in cats if any(c not in d for d in (weights_p, weights_b, returns_p, returns_b))]
    rows, alloc, sel, inter = [], 0.0, 0.0, 0.0
    for c in cats:
        wp, wb = float(weights_p.get(c, 0) or 0), float(weights_b.get(c, 0) or 0)
        rp, rb = float(returns_p.get(c, 0) or 0), float(returns_b.get(c, 0) or 0)
        a, s, i = (wp - wb) * rb, wb * (rp - rb), (wp - wb) * (rp - rb)
        alloc, sel, inter = alloc + a, sel + s, inter + i
        rows.append({"category": str(c), "weight_p": wp, "weight_b": wb,
                     "return_p": rp, "return_b": rb,
                     "allocation": a, "selection": s, "interaction": i,
                     "total": a + s + i})
    port = sum(float(weights_p.get(c, 0) or 0) * float(returns_p.get(c, 0) or 0) for c in cats)
    bench = sum(float(weights_b.get(c, 0) or 0) * float(returns_b.get(c, 0) or 0) for c in cats)
    excess = port - bench
    return {"total_return_p": port, "total_return_b": bench, "excess": excess,
            "allocation": alloc, "selection": sel, "interaction": inter,
            "sum": alloc + sel + inter,
            "residual": excess - (alloc + sel + inter),
            "by_category": rows, "missing": missing,
            "weights_sum_p": sum(float(weights_p.get(c, 0) or 0) for c in cats),
            "weights_sum_b": sum(float(weights_b.get(c, 0) or 0) for c in cats)}


def brinson_table(df: pd.DataFrame, *, cat: str, weight_p: str, weight_b: str,
                  return_p: str, return_b: str) -> dict:
    """从长表做 Brinson：一行一个类别。列名任一缺失立即报错（不猜）。"""
    for col in (cat, weight_p, weight_b, return_p, return_b):
        if col not in df.columns:
            raise LabError(f"归因表缺列 {col!r}（现有：{list(df.columns)}）")
    d = df.dropna(subset=[cat])
    if d.empty:
        raise LabError("归因表没有可用行")
    return brinson(dict(zip(d[cat], d[weight_p], strict=True)),
                   dict(zip(d[cat], d[weight_b], strict=True)),
                   dict(zip(d[cat], d[return_p], strict=True)),
                   dict(zip(d[cat], d[return_b], strict=True)))


# ------------------------------------------------------------------ 因子贡献
def factor_contrib(returns, factors: pd.DataFrame, periods_per_year: int | None = None) -> dict:
    """组合收益对因子回归，给出每个因子的年化贡献（beta × 因子年均值）与 alpha。

    回归式含截距（alpha）。因子表缺列、样本太少、因子共线导致不可逆——都如实报错，不静默丢因子。
    """
    from .portfolio import infer_periods_per_year

    y = pd.Series(returns, dtype=float).dropna()
    ppy = int(periods_per_year) if periods_per_year else (infer_periods_per_year(y.index) or 252)
    X = factors.loc[:, [c for c in factors.columns]].reindex(y.index).dropna()
    y = y.reindex(X.index).dropna()
    X = X.loc[y.index]
    if len(y) <= max(10, X.shape[1] + 2):
        raise LabError(f"样本太少：{len(y)} 期，少于因子数 + 2")
    Xm = np.column_stack([np.ones(len(y)), X.to_numpy(dtype=float)])
    # 共线检查必须自己做：lstsq 对秩亏矩阵不报错，而是返回「最小范数解」——
    # 那种解的因子贡献是任意的，报出去比报错更糟。
    if np.linalg.matrix_rank(Xm) < Xm.shape[1]:
        raise LabError("回归不可解：因子完全共线（至少一个因子能被其它因子线性表出），"
                       "先去掉共线项再归因")
    try:
        beta, *_ = np.linalg.lstsq(Xm, y.to_numpy(dtype=float), rcond=None)
    except np.linalg.LinAlgError as e:
        raise LabError(f"回归不可解：{e}") from e
    resid = y.to_numpy(dtype=float) - Xm @ beta
    ss_res = float(resid @ resid)
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = (1 - ss_res / ss_tot) if ss_tot > 0 else 0.0
    contrib = []
    for i, c in enumerate(X.columns):
        b = float(beta[i + 1])
        contrib.append({"factor": str(c), "beta": b,
                        "factor_mean_per_period": float(X[c].mean()),
                        "contribution_annual": b * float(X[c].mean()) * ppy})
    return {"alpha_annual": float(beta[0]) * ppy, "r2": r2, "n": int(len(y)),
            "periods_per_year": ppy, "factors": contrib,
            "residual_vol_annual": float(resid.std(ddof=1) * math.sqrt(ppy)) if len(resid) > 1 else None}


# ------------------------------------------------------------------ 逐标的盈亏
def pnl_by_instrument(trades: pd.DataFrame, prices: pd.DataFrame, *, code: str = "code",
                      qty: str = "qty", price: str = "price", date: str = "date",
                      as_of: str | None = None) -> dict:
    """按标的拆盈亏：已实现（卖出配对）+ 未实现（剩余持仓按 ``as_of`` 或最后一价）。

    ``trades`` 一行一笔（qty 正买负卖）；``prices`` 长表或宽表（列为代码）都行。
    这里的「已实现」用**移动加权平均成本**配对——够用且可复核，不假装是税务口径。
    """
    for col in (code, qty, price, date):
        if col not in trades.columns:
            raise LabError(f"成交表缺列 {col!r}（现有：{list(trades.columns)}）")
    if prices is None or prices.empty:
        raise LabError("价格表为空：未实现盈亏算不出来")
    t = trades.copy()
    t[code] = t[code].astype(str)
    t[qty] = pd.to_numeric(t[qty], errors="coerce")
    t[price] = pd.to_numeric(t[price], errors="coerce")
    t = t.dropna(subset=[qty, price]).sort_values(date, kind="stable")
    if t.empty:
        raise LabError("成交表没有有效行")
    if code in prices.columns:                              # 长表
        px = prices.pivot_table(index=date, columns=code, values=price)
    else:                                                   # 宽表
        px = prices.set_index(date) if date in prices.columns else prices
    last = px.ffill().iloc[-1] if as_of is None else px.ffill().loc[:as_of].iloc[-1]

    rows, realized_total, unrealized_total = [], 0.0, 0.0
    for c, g in t.groupby(code, sort=True):
        lots: list[list[float]] = []                        # [数量, 成本价]
        realized = 0.0
        for _, r in g.iterrows():
            q, p = float(r[qty]), float(r[price])
            if q > 0:
                lots.append([q, p])
                continue
            remaining = -q
            while remaining > 1e-12 and lots:
                lot_q, lot_p = lots[0]
                take = min(remaining, lot_q)
                realized += take * (p - lot_p)
                lot_q -= take
                remaining -= take
                if lot_q <= 1e-12:
                    lots.pop(0)
                else:
                    lots[0][0] = lot_q
        qty_left = sum(x[0] for x in lots)
        cost_left = sum(x[0] * x[1] for x in lots)
        px_now = last.get(c)
        px_now = float(px_now) if px_now is not None and pd.notna(px_now) else None
        unreal = (qty_left * px_now - cost_left) if (qty_left > 1e-12 and px_now is not None) else 0.0
        realized_total += realized
        unrealized_total += unreal
        rows.append({"code": c, "realized": realized, "unrealized": unreal,
                     "total": realized + unreal, "qty_left": qty_left,
                     "avg_cost_left": (cost_left / qty_left) if qty_left > 1e-12 else None,
                     "last_price": px_now})
    return {"by_instrument": rows, "realized": realized_total, "unrealized": unrealized_total,
            "total": realized_total + unrealized_total, "as_of": str(as_of or px.index[-1])[:19]}


def run(params: dict, cwd: Path) -> dict:
    from .assetpricing import _read_table

    action = str(params.get("action") or "")
    if action == "brinson":
        if params.get("table"):
            df = _read_table(params, cwd)
            return brinson_table(df, cat=str(params["category"]), weight_p=str(params["weight_p"]),
                                 weight_b=str(params["weight_b"]), return_p=str(params["return_p"]),
                                 return_b=str(params["return_b"]))
        for key in ("weights_p", "weights_b", "returns_p", "returns_b"):
            if not isinstance(params.get(key), dict):
                raise LabError(f"brinson 需要 {key}（类别 → 数值 的对象）")
        return brinson(params["weights_p"], params["weights_b"], params["returns_p"], params["returns_b"])
    if action == "factor":
        r = pd.Series(params["returns"], dtype=float)
        f = pd.DataFrame(params["factors"])
        return factor_contrib(r, f, params.get("periods_per_year"))
    if action == "pnl":
        t = pd.DataFrame(params["trades"])
        p = pd.DataFrame(params["prices"])
        return pnl_by_instrument(t, p, code=str(params.get("code") or "code"),
                                 qty=str(params.get("qty") or "qty"), price=str(params.get("price") or "price"),
                                 date=str(params.get("date") or "date"), as_of=params.get("as_of"))
    raise LabError("action 须是 brinson / factor / pnl")
