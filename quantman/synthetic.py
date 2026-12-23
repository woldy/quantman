"""合成行情的标记：哪些开源日线目录里是「示例 / 基准用的确定性合成数据」，不是真实行情。

为什么要有它（2026-12-22 净室实测）：``quantman demo seed`` 把 300 只、五年的合成日线写进 ``data/open/cn_stock/``——
与真实 akshare 日线同一个库。于是①数据集总目录把它列成「开源日线（akshare / yfinance 抓取时落盘）」，用户分不清哪份是演示数据；
②之后拉真实行情时，「增量」只看最后一天，真实的尾巴直接接在合成数据后面——两段口径不同的数据悄悄拼成一条序列。
示例代码还是 600000.SH 起的真实代码，撞得上。

做法：生成器在市场目录旁落一份 ``.synthetic.json``；读它的人有三处——
- 数据集总目录 / 查看 / open-status：标成「示例行情（合成数据）」；
- 真实行情写进同一个市场时（``fetch-open``、下载任务）：先把合成数据整库移走再写，结果里写明「示例行情已被真实数据替换」；
- 行情工具（``QuantMarketData``）读到合成市场时，结果里带 ``synthetic`` 与一句说明——研究员不会把它当真实行情下结论。

v0.1.4 及更早的示例数据没有这份标记：按它的固定形状认出来（2019-01-02 ~ 2023-10-31、300 个代码、一年一片共 5 片），
``legacy`` 一节如实写「按形状推断」。标记文件只记录「这是合成的」，不含任何行情内容。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

NAME = ".synthetic.json"
LEGACY = {"first": "2019-01-02", "last": "2023-10-31", "codes": 300, "years": ["2019", "2020", "2021", "2022", "2023"]}


def market_dir(root: Path, market: str) -> Path:
    return Path(root) / "data" / "open" / market


def mark(root: Path, market: str, *, codes: int, first: str, last: str, demo: bool = False) -> Path:
    """生成器落盘后调用：在市场目录旁写标记（0600 不必——里面没有敏感内容）。"""
    d = market_dir(root, market)
    d.mkdir(parents=True, exist_ok=True)
    info = {"synthetic": True, "market": market, "codes": int(codes), "range": [str(first)[:10], str(last)[:10]],
            "by": "quantman demo seed" if demo else "quantman bench（研究基准的合成数据）",
            "note": "示例行情：确定性合成数据，不是真实行情；数字只能用来看产品长什么样，不能当市场结论"}
    p = d / NAME
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return p


def read(root: Path, market: str) -> dict[str, Any] | None:
    """这个市场的库是不是合成的：是就回标记（没有标记文件但形状对得上 v0.1.4 的示例行情时，按形状认）。"""
    d = market_dir(root, market)
    p = d / NAME
    if p.is_file():
        try:
            info = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            info = {}
        if isinstance(info, dict) and info.get("synthetic"):
            return info
    return None


def store(root: Path, market: str) -> dict[str, Any] | None:
    """这个市场的库是不是合成的：先看标记；没有标记就按形状认 v0.1.4 的示例行情（要读 time / code 两列，只在写入前与
    「开源数据现状」里调用——目录那一页用的是自己已经算好的行数与范围，见 datasets）。"""
    info = read(root, market)
    if info:
        return info
    d = market_dir(root, market) / "1d"
    files = sorted(d.glob("*.parquet")) if d.is_dir() else []
    if not files:
        return None
    import pandas as pd

    df = pd.concat([pd.read_parquet(f, columns=["time", "code"]) for f in files], ignore_index=True)
    if is_legacy_demo(str(df["time"].min().date()), str(df["time"].max().date()), int(df["code"].nunique()),
                      [f.stem for f in files]):
        return {"synthetic": True, "market": market, "legacy": True, "by": "v0.1.4 及更早的 quantman demo seed"}
    return None


def is_legacy_demo(first: str | None, last: str | None, codes: int | None, years: list[str] | None) -> bool:
    """按形状认 v0.1.4 及更早的示例行情（那时还没有标记）。"""
    return (str(first or "")[:10] == LEGACY["first"] and str(last or "")[:10] == LEGACY["last"]
            and codes == LEGACY["codes"] and [str(y) for y in (years or [])] == LEGACY["years"])


def describe(info: dict[str, Any] | None, *, legacy: bool = False) -> dict[str, Any]:
    """给目录条目 / 工具结果用的几句话。"""
    if not info and not legacy:
        return {}
    if legacy:
        return {"synthetic": True, "synthetic_legacy": True,
                "note": "示例行情（按形状认出：v0.1.4 及更早的 demo seed 生成的合成数据，不是真实行情）"}
    return {"synthetic": True, "note": f"示例行情（{(info or {}).get('by', '合成数据生成器')} 生成的合成数据，不是真实行情）"}


def clear(root: Path, market: str) -> list[str]:
    """把一个市场的库整个移走（合成数据遇到真实数据时调用）：删分片与标记，回被删的文件名。"""
    d = market_dir(root, market)
    gone: list[str] = []
    for p in sorted((d / "1d").glob("*.parquet")) if (d / "1d").is_dir() else []:
        p.unlink()
        gone.append(p.name)
    (d / NAME).unlink(missing_ok=True)
    return gone
