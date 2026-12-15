"""在装了 alphalens-reloaded 的解释器里跑（QuantMan 自己的环境不装它）：对同一份数据算 IC、分层、秩自相关、换手。

用法：python xcheck_alphalens_factor.py '<spec JSON>'    # spec: {"prices": 路径, "factor": 路径, "lag": L,
                                                          #       "periods": [1, 5], "quantiles": 5}
stdout 最后一行是结果 JSON。``lag=L`` 对应把价格表整体前移 L 行（alphalens 的缺省是 lag=0：按信号日收盘建仓）。
"""
from __future__ import annotations

import json
import sys

import alphalens
import pandas as pd
from alphalens.performance import (
    factor_information_coefficient,
    factor_rank_autocorrelation,
    mean_return_by_quantile,
    quantile_turnover,
)
from alphalens.utils import get_clean_factor_and_forward_returns


def main() -> int:
    spec = json.loads(sys.argv[1])
    prices = pd.read_csv(spec["prices"], index_col=0, parse_dates=True)
    fd_in = pd.read_csv(spec["factor"])
    factor = pd.Series(
        fd_in["factor"].to_numpy(),
        index=pd.MultiIndex.from_arrays([pd.to_datetime(fd_in["date"]), fd_in["code"].astype(str)],
                                        names=["date", "asset"]))
    shifted = prices.shift(-int(spec["lag"]))
    fd = get_clean_factor_and_forward_returns(factor, shifted, periods=tuple(spec["periods"]),
                                              quantiles=int(spec["quantiles"]), filter_zscore=None, max_loss=1.0)
    ic = factor_information_coefficient(fd)
    mq = mean_return_by_quantile(fd, demeaned=False)[0]  # 0.5.x 起返回 (均值, 标准误)
    q = int(spec["quantiles"])
    out = {"alphalens": alphalens.__version__, "rows_used": int(len(fd)),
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
