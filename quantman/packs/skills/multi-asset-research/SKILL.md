---
name: multi-asset-research
description: 多品种研究手册（QuantMan）：期货 / 可转债 / 基金 / 外汇 / 加密 / 期权的数据在哪、怎么读、各品种的口径与坑（主力连续合约、合约乘数、转股溢价、时区与重复入库），以及回测走哪条路；做股票以外的量化研究时使用。
---

# 多品种研究

## 1. 数据地图（`QuantMarketData catalog`）

| 市场 | 代码 `market` | 内容 | 基础表（`table`） |
|---|---|---|---|
| 国内期货 | `cn_future` | 逐合约 + 数据源给的主力连续（`AU.SHF` 这种无月份代码），日线 2000 起，含 1 分钟 | `futures_basic`（乘数 `per_unit`、上市 / 退市 / 交割日）、`futures_daily`（结算价、持仓量）、`futures_holding`（会员持仓排名） |
| 可转债 | `cn_cb` | 日线 2000 起 | `cb_basic`（转股价、转换期、赎回与利率条款）、`cb_daily`、`cb_call` |
| 场内基金 / ETF | `cn_fund` | 日线行情 | `fund_nav`（场外净值 27M 行）、`fund_basic`、`fund_portfolio` |
| 指数 | `cn_index` | 1.1 万个指数 | `astock_index_member`（历史成分）、`astock_index_weight`、`astock_index_dailybasic` |
| 外汇 / 全球品种 | `global_fx` | FXCM 口径的差价报价（含指数、商品、个股），代码 `USDCNH.FXCM` | `fx_daily` |
| 加密 | `global_cryptospot` / `global_cryptoswap` | 币安现货 / U 本位永续，日线 2022 起 | — |
| 港美股 | `hk_stock` / `us_stock` | 港股 2010、美股 2015 起 | `hstock_basic` |
| 期权 | — | **不在行情目录里**：`QuantOptions fetch` 采到数据根 `data/options/` | — |

A 股财务（资产负债表 / 利润表 / 现金流量表 / 财务指标 / 分红 / 融资融券 / 十大股东）与宏观（CPI、PPI、M2、Shibor、LPR、美债）都在 sqlite。

没有数据中枢的机器：`quantman data fetch-open`（akshare：A 股 / 指数 / ETF / 期货；港美股另有 yfinance 这条
**非官方**的路，可能被限流或整站不通——拿不到就如实写）。`QuantMarketData kline` 缺省 `source=auto`：有中枢的市场
优先中枢、开源数据补缺；返回里的 `source` 写明用的是哪边。


## 2. 读数据的口径

- `kline`：按年份分片读取，`codes` 给代码列表（不给就是全市场，可能几百万行——一定配 `out` 落盘）；
  自动按 `(time, code)` 去重（数据中枢有过重复入库的事故）、时间戳归一成交易所本地时间，日线带 `date` 列。
- **A 股个股收益必须复权**：行情目录与面板里的 `close` 都是未复权价，直接相减会把送转 / 除权当成亏损（小盘、低 PB 股送转更多，
  因子会被系统性高估）。`kline` 传 `adjusted: true` 得到 `adj_close` 与 `ret`（因子来自数据中枢的 `astock_price_adj_factor`，
  落在 QuantMan 数据根的 parquet 缓存里；因子表的坏点——因子跳变而价格没动——按可信锚点抹平，行数写在 `adjusted` 里）。
- 分钟线量大，一次只取少数代码、短区间。
- `table`：条件只接受「列 运算符 字面量」，默认 500 行、上限 5 万，超出会提示 `limit_hit`——加条件或 `out` 落盘。
- `contracts`：期货按品种（`AU`）列全部合约与乘数；可转债、基金按代码查条款。

## 3. 各品种的坑

- **期货**：主力连续合约（`RB.SHF`）的换月规则由数据源决定、未公开，且通常不复权——研究换月规则自己从逐合约 + 持仓量构建；
  回测收益要乘乘数并说明保证金口径；`futures_daily` 的 `settle` 才是逐日盯市用的结算价；夜盘归属交易日。
- **可转债**：转股价值 = 100 / 转股价 × 正股价；转股溢价率 = 转债价 / 转股价值 − 1。转股价会因分红下修，必须用当期值（`cb_basic` 只有最新值，历史值要查公告——这是已知数据缺口）。
- **基金**：场外基金用 `fund_nav` 的 `adj_nav`（复权）；场内用行情。净值日期与行情日期不一定对齐。
- **外汇 / 加密**：24 小时交易，日线的日期按数据源时区；永续合约有资金费，价格指数不含。
- **港股**：分片时区写法不同（已归一），有 Halloween 效应之类的日历差异；交易日历与 A 股不同。

## 4. 回测走哪条路

- finhack 引擎有 `cn_future` / `cn_fund` / `cn_cb` / `hk_stock` / `us_stock` / `global_cryptospot(sw)` 的市场适配器：
  `FinhackCLI` 回测时把 `market=cn_future` 传进去（`FINHACK_RULE_MODE=versioned` 照旧），乘数、保证金、T+0 规则由适配器处理。
- 向量化研究（自写 pandas / numpy，`$QUANTMAN_PYTHON` 里带 numpy / pandas / scipy / statsmodels）要在 `rule_mode` 里明写「未回测，由 work/*.py 计算」。
- 期权策略回测用 `QuantOptions strategy`（逐日盯市，不走 finhack）。



不走 finhack 的回测（`QuantPortfolio backtest`、期权策略、自己写的择时脚本）出来的净值 / 收益序列，用
`QuantPerformance` 的 `stats` 算指标并与 empyrical / quantstats 对拍（装了才有），`tearsheet` 出一份自包含的绩效报告；
索提诺用标准的 `sortino_ddr`。年化因子按日期频率推断，月度数据不要自己乘 252。