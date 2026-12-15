---
id: portfolio-cvar-vs-variance
title: 最小方差与最小 CVaR 组合：尾部风险与样本外表现差多少
domain: portfolio
needs: [market, analysis-python]
gate: required
writes: workspace
budget:
  max_turns: 100
---
研究问题：股 / 债 / 金 / 商四类 ETF 放在一起，「最小 CVaR」「最小 CDaR」相对「最小方差」，样本内的尾部风险小多少？
走样本外还成立吗？再加「最多持有 2 只」的约束会怎样？这是检验，不是找证据支持。

做法：

1. **数据**：`QuantMarketData kline`（market=cn_fund）取 510300.SH（沪深 300ETF）、511010.SH（国债 ETF）、
   518880.SH（黄金 ETF）、159985.SH（豆粕 ETF）等 5–6 只的日线，2018 年起；没有数据中枢的机器先
   `quantman data fetch-open --market cn_fund --codes …` 拉到数据根。算每期简单收益落 `work/returns.csv`。
2. **样本内**：`QuantPortfolio action=optimize` 分别用 `min_variance`、`cvar`（β=0.95）、`cdar`（β=0.95）、`mdd`：
   并排报权重、年化波动、输出里的 `tail_risk`（cvar / cdar / max_drawdown）。**读清楚口径**：CVaR 是最差 5%
   时期的平均单期损失；CDaR 是最差 5% 时期的平均回撤（加法口径，从峰值算）；max_drawdown 是复利净值的最大回撤；
   `mdd` 是启发式（一组 β 的 CDaR 解里挑真实回撤最小的），不是全局最优——研报里要这么写。
3. **约束**：`max_assets=2` 重解最小方差与最小 CVaR；输出 `cardinality.selection` 写明是穷举还是启发式。
4. **样本外**：`action=backtest`（lookback=250、按季度调仓、cost_bps=10）对比四种方法的样本外年化 / 波动 /
   最大回撤 / 换手；再用 `action=nested_cv`（method=cvar、grid=[{beta:0.90},{beta:0.95},{beta:0.99}]、
   train=500、test=60、inner=120）看 β 该怎么选、内层分数比样本外乐观多少（`optimism_gap`）。**别用 inner=60**：内层训练窗只剩 80 期，β=0.99 的 CVaR 至少要 100 期（算不出来的折会记在 `grid_errors` 里）。
5. **对拍**（装了 skfolio 时）：同一份数据、同一个 β，skfolio 的 MeanRisk(CVAR / CDAR) 解与 QuantMan 的解比目标值；
   没装就写「未做」。
6. **留痕**：权重、净值与指标落 `work/*.json` / `work/*.csv`，登记进 `attestations.json` 的 `evidence`；
   没做 finhack 回测的在 `rule_mode` 声明里明写「未回测」（本任务的样本外是 `QuantPortfolio backtest`）。
7. **研报** `artifacts/cvar-vs-variance-report.md`：结论先行 → 口径 → 样本内表 → 约束的影响 → 样本外 → 嵌套验证 →
   独立复核 → 局限（资产少、成本假设、CDaR 是加法口径）→ 复现命令。
8. **独立复核**：派 `qm-审稿人` 与 `qm-风控官` 各复核一遍，写进研报的「独立复核」一节；最后
   `quantman gate check .`，退出码 0 才算完成。
