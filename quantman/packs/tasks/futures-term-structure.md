---
id: futures-term-structure
title: 商品期货的期限结构与展期收益（carry）能不能预测收益
domain: futures
needs: [market, hub-tables, analysis-python]
gate: required
writes: workspace
---
研究问题：商品期货近月与远月的价差（升贴水）包含了持有成本与库存信息。按「近月相对远月升水（backwardation）做多、贴水（contango）做空」
做的 carry 策略，在 2015 年以后的国内商品上有没有溢价？按品种分组后是否稳定？这是检验，不是找证据支持。

数据：`QuantMarketData` 的 `kline`（market=cn_future，逐合约）与 `table`（`futures_basic`：交割月与乘数；`futures_daily`：结算价、持仓量）。
品种池与 `futures-trend-following` 相同。


**开源数据做不了这项研究**：开源数据只有期货主力连续的日线，没有逐合约的结算价 / 持仓量与品种基础表——本任务需要数据中枢（`quantman task list --data open` 里没有它）。
做法：

1. 每个交易日、每个品种：取当日有成交、距交割最近的合约为近月（距交割 ≥ 15 天），再取其后第二个合约为远月；
   carry = 近月结算价 / 远月结算价 − 1（正 = backwardation）。落 `work/carry/<品种>.csv`。
2. 横截面策略：每个交易日或每 5 个交易日，把品种按 carry 从高到低排序，做多前 1/3、做空后 1/3，按波动率倒数加权；
   持有近月合约，距交割 15 天内换到下一合约（成本同前一任务：1 个最小变动价位 + 合约价值的 0.02%%，敏感性 0.005%% / 0.1%%）。持有期 5 / 20 日两个口径。
3. 时序口径：单一品种上「carry > 0 做多、< 0 做空」的收益。
4. 评价与归因：多空价差的年化收益与 t 值（Newey-West，可用 `QuantAssetPricing regress` 只带常数项或自算）；
   分品种、分年；carry 对未来 20 日收益的 IC（横截面秩相关）的均值与 t 值；对比「只做多高 carry」与「只做空低 carry」两腿各自的贡献。

留痕与门禁：

- 脚本与结果落 `work/`，`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（carry 用 t 日结算价算，t+1 日成交）、
  `survivorship`（品种池按当前流动性选定——选择偏差，说明里保留「退市」二字）、`rule_mode`（「未回测：向量化计算」）。
- 研报 `artifacts/futures-term-structure.md`：结论先行 → carry 定义与合约选择 → 结果表 → IC → 分腿归因 → 分年 → 局限 → 复现命令。
  最后 `quantman gate check .`。
