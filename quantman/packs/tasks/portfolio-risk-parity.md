---
id: portfolio-risk-parity
title: 股 / 债 / 金 / 商四类 ETF 的风险平价配置走样本外表现如何
domain: portfolio
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：把沪深 300ETF、国债 ETF、黄金 ETF、商品 ETF 四类资产放在一起，风险平价相对等权和最小方差，
走样本外的收益 / 波动 / 回撤有什么差别？成本与调仓频率有多敏感？这是检验，不是找证据支持。

数据：`QuantMarketData kline`（market=cn_fund）取 510300.SH（沪深 300ETF）、511010.SH（国债 ETF）、518880.SH（黄金 ETF）、
159980.SZ 或其他商品 ETF（先用 `kline` 核对每只的起止日期与成交额，不活跃、历史太短的如实剔除并说明）。取四只都有数据的交集区间。
日收益用收盘价算，含分红的价格口径问题写进局限。

做法：

1. `QuantPortfolio backtest`：`method=risk_parity`、`lookback=252`、`rebalance="Q"`、`cost_bps=10`；再跑 `equal`、`min_variance`、
   `hrp` 作对比。统一看 `strategy` 指标（年化收益、波动、夏普 rf=0、最大回撤、卡玛）、`equal_weight`、`best_single_asset`。
2. `QuantPortfolio optimize`：用最近 3 年的数据给出当前风险平价权重与各资产的风险贡献，核对是否接近等风险贡献。
3. 敏感性：调仓月 / 季 / 年；成本 0 / 10 / 30 bps；`lookback` 120 / 252 / 504。
4. 独立复算：自己用 pandas 实现一次「季度调仓、等风险贡献（用最简单的迭代或 SLSQP）」的样本外净值，与工具输出对上主要指标（误差 <5%）。

留痕与门禁：

- 脚本与结果落 `work/`（回测输出的 `out`、`out_weights` 也放这里），`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（协方差只用调仓日及以前的收益；次日成交）、`survivorship`（四只 ETF 是今天在市的——
  选择偏差，说明里保留「退市」二字并写明）、`rule_mode`（「未走 finhack 引擎：组合回测由 QuantMan 数值栈计算，成本按换手计」）。
- 研报 `artifacts/portfolio-risk-parity.md`：结论先行 → 资产与区间 → 各方法样本外对比 → 当前权重与风险贡献 → 敏感性 →
  局限 → 复现命令。最后 `quantman gate check .`。
