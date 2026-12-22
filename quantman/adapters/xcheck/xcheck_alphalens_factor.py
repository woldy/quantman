"""在装了 alphalens-reloaded 的解释器里跑（QuantMan 自己的环境不装它）：对同一份数据算 IC、分层、秩自相关、换手。

用法：python <这个文件的路径> '<spec JSON 或存着它的文件路径>'
      spec: {"prices": 路径, "factor": 路径, "lag": L, "periods": [1, 5], "quantiles": 5}
stdout 最后一行是结果 JSON。``lag=L`` 对应把价格表整体前移 L 行（alphalens 的缺省是 lag=0：按信号日收盘建仓）。

随包分发（pip / wheel 安装形态同样有），由 quantman/adapters/alphalens.py 按路径起子进程调用——所以它只依赖
alphalens / numpy / pandas，不 import quantman。放在单独的目录里：不带 -P 按路径执行时 sys.path[0] 是脚本所在目录，
放在 quantman/adapters/ 下会被同目录的 alphalens.py（QuantMan 自己的适配器）抢在真正的 alphalens 包前面。
"""
from __future__ import annotations

import json
import sys

import alphalens
import numpy as np
import pandas as pd
from alphalens.performance import (
    factor_information_coefficient,
    factor_rank_autocorrelation,
    mean_return_by_quantile,
    quantile_turnover,
)
from alphalens.utils import get_clean_factor_and_forward_returns


def _day(idx) -> pd.DatetimeIndex:
    """日期键归一到交易日：去时区（留墙钟时间）、去时刻。

    真实行情导出的日期常带收盘时刻（16:00:00）或 +08:00 时区：两边的日期键只要有一边是 YYYY-MM-DD，逐日 IC 就全部错位
    （only_ours = only_ref = 全部日期、max_abs_diff 为 null），汇总数却对得上（2026-12-22 净室复查 D12-06）。
    """
    idx = pd.DatetimeIndex(idx)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx.normalize()


def main() -> int:
    raw = sys.argv[1]
    spec = json.loads(raw) if raw.lstrip().startswith("{") else json.loads(open(raw, encoding="utf-8").read())  # 内联 JSON 或文件路径
    prices = pd.read_csv(spec["prices"], index_col=0, parse_dates=True)
    prices.index = _day(prices.index)
    fd_in = pd.read_csv(spec["factor"])
    factor = pd.Series(
        fd_in["factor"].to_numpy(),
        index=pd.MultiIndex.from_arrays([_day(pd.to_datetime(fd_in["date"])), fd_in["code"].astype(str)],
                                        names=["date", "asset"]))
    shifted = prices.shift(-int(spec["lag"]))
    fd = get_clean_factor_and_forward_returns(factor, shifted, periods=tuple(spec["periods"]),
                                              quantiles=int(spec["quantiles"]), filter_zscore=None, max_loss=1.0)
    ic = factor_information_coefficient(fd)
    mq = mean_return_by_quantile(fd, demeaned=False)[0]  # 0.5.x 起返回 (均值, 标准误)
    q = int(spec["quantiles"])
    daily = {}
    for col, mine in (spec.get("ours_ic") or {}).items():
        ours = pd.Series([np.nan if v is None else float(v) for v in mine["values"]],
                         index=_day(pd.to_datetime(mine["dates"])), dtype=float)
        theirs = ic[str(col) + "D"] if str(col) + "D" in ic.columns else pd.Series(dtype=float)
        theirs.index = _day(theirs.index)
        both = pd.concat([ours.rename("ours"), theirs.rename("ref")], axis=1)
        d = (both["ours"] - both["ref"]).abs()
        daily[str(col) + "D"] = {"max_abs_diff": (float(d.max()) if d.notna().any() else None),
                                 "n_dates_diff_over_1e-10": int((d > 1e-10).sum()),
                                 "only_ours": int((both["ours"].notna() & both["ref"].isna()).sum()),
                                 "only_ref": int((both["ref"].notna() & both["ours"].isna()).sum())}
    out = {"alphalens": alphalens.__version__, "rows_used": int(len(fd)), "ic_daily_max_abs_diff": daily,
           "ic_mean": {str(k): float(v) for k, v in ic.mean().items()},
           "ic_n": {str(k): int(v) for k, v in ic.count().items()},
           "quantile_mean": {str(k): float(mq.loc[k].iloc[0]) for k in mq.index},
           "rank_autocorr_mean": float(factor_rank_autocorrelation(fd, 1).mean()),
           "turnover_top_mean": float(quantile_turnover(fd["factor_quantile"], q, 1).mean()),
           "turnover_bottom_mean": float(quantile_turnover(fd["factor_quantile"], 1, 1).mean())}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
