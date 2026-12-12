"""把 finhack 的 A 股日线（codebased parquet）转成 qlib 的数据目录——给 qlib 冒烟用的小样本。

qlib 的文件格式（pyqlib 0.9.7，``qlib/data/storage/file_storage.py``）：
- ``calendars/day.txt``：每行一个交易日；
- ``instruments/all.txt``：每行「标的\\t起始日\\t结束日」（标的大写，如 SH600000）；
- ``features/<标的小写>/<字段>.day.bin``：float32 数组，第一个数是起始日在日历里的下标，之后是逐日取值（缺日为 NaN）。

只读 finhack 的行情目录，只写输出目录。价格是不复权价——冒烟用，不是研究口径。
基准 ``SH000300`` 是成分股收盘价等权归一后的均值（合成的，不是真实指数）。

用法：python make_mini_dataset.py --src <…/kline/codebased/cn_stock/1d> --out /tmp/qlib_cn_mini [--years 2023 2024] [--num 60]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

FIELDS = ("open", "high", "low", "close", "volume", "amount")
BENCHMARK = "SH000300"


def to_qlib_symbol(code: str) -> str:
    """finhack 的 ``600000.SH`` → qlib 约定的 ``SH600000``。"""
    symbol, exchange = code.split(".")
    return f"{exchange.upper()}{symbol}"


def write_feature(directory: Path, field: str, start: int, values: np.ndarray) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    np.concatenate([[float(start)], values]).astype("<f4").tofile(directory / f"{field}.day.bin")


def convert(src: Path, out: Path, years: list[str], num: int) -> dict:
    frames = [pd.read_parquet(src / f"{year}.parquet", columns=["time", "code", *FIELDS]) for year in years]
    df = pd.concat(frames, ignore_index=True)
    df["date"] = pd.to_datetime(df["time"]).dt.strftime("%Y-%m-%d")
    calendar: list[str] = sorted(df["date"].unique())
    counts = df.groupby("code")["date"].agg(["min", "max", "size"])
    # 只要覆盖整个区间的标的：免得除权、停牌之类的缺口把冒烟变成排查
    full = counts[(counts["min"] == calendar[0]) & (counts["max"] == calendar[-1])
                  & (counts["size"] == len(calendar))]
    codes = sorted(full.index)[:num]
    if len(codes) < 5:
        raise SystemExit(f"覆盖整个区间的标的只有 {len(codes)} 只，样本太少")
    sub = df[df["code"].isin(codes)]
    for name in ("calendars", "instruments", "features"):
        (out / name).mkdir(parents=True, exist_ok=True)
    (out / "calendars" / "day.txt").write_text("\n".join(calendar) + "\n", encoding="utf-8")
    rows = []
    for code in codes:
        one = sub[sub["code"] == code].set_index("date")
        symbol = to_qlib_symbol(code)
        for field in FIELDS:
            write_feature(out / "features" / symbol.lower(), field, 0,
                          one[field].reindex(calendar).to_numpy(dtype="float64"))
        rows.append(f"{symbol}\t{calendar[0]}\t{calendar[-1]}")
    closes = sub.pivot_table(index="date", columns="code", values="close").reindex(calendar)[codes]
    bench = (closes / closes.iloc[0]).mean(axis=1).to_numpy(dtype="float64")
    for field in FIELDS:
        write_feature(out / "features" / BENCHMARK.lower(), field, 0,
                      bench if field == "close" else np.zeros(len(calendar)))
    rows.append(f"{BENCHMARK}\t{calendar[0]}\t{calendar[-1]}")
    (out / "instruments" / "all.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return {"calendar_days": len(calendar), "instruments": len(codes), "from": calendar[0], "to": calendar[-1],
            "out": str(out)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", required=True, help="finhack 的 kline/codebased/cn_stock/1d 目录（只读）")
    ap.add_argument("--out", required=True, help="输出的 qlib 数据目录")
    ap.add_argument("--years", nargs="+", default=["2023", "2024"])
    ap.add_argument("--num", type=int, default=60, help="取多少只股票（缺省 60）")
    a = ap.parse_args()
    info = convert(Path(a.src), Path(a.out), a.years, a.num)
    print("; ".join(f"{k}={v}" for k, v in info.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
