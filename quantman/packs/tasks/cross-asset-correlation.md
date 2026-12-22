---
id: cross-asset-correlation
title: 跨资产相关性：股 / 债 / 金 / 美元 / 比特币在压力期还分散吗
domain: cross-asset
needs: [market, global-market, analysis-python]
gate: required
writes: workspace
---
研究问题：A 股、国债、黄金、美元兑人民币、比特币、纳指（或标普）之间的相关性在平时与压力期（A 股大跌、美债大跌的日子）
各是多少；「危机时相关性趋于 1」在这些资产上成不成立；按滚动相关性做的风险平价在压力期表现如何。这是分析。

数据：`QuantMarketData kline`——cn_fund（510300.SH、511010.SH、518880.SH）、global_fx（USDCNH.FXCM）、
global_cryptospot（BTCUSDT）、us_stock 或 cn_index 里能代表纳指的代码（先 `kline` 核对存在性与起止日期）。
各资产交易日历不同：按日期内连接（取所有资产都有报价的日子）与各自日历对齐后填充两种口径各算一次，说明差异。


**开源数据做不了这项研究**：开源数据没有接入外汇与加密行情——本任务需要数据中枢（`quantman task list --data open` 里没有它）。
做法：

1. 日收益的相关矩阵（全样本）；滚动 60 日相关的时序；压力期定义三种——510300 单日跌超 2%、511010 单日跌超 0.3%、
   两者同日都跌——分别给出压力期的相关性矩阵（用压力期前 60 日窗口估计更稳，写明选择）。
2. `QuantPortfolio metrics`：各资产与「等权」「风险平价」组合的指标；`QuantPortfolio backtest`（rebalance=M）得到组合净值，
   再计算组合在压力期的平均日收益与波动。
3. 相关性的不确定性：用分块 bootstrap（块长 20）给相关系数的 95% 置信区间，说明「0.1 的差异」有没有意义。

留痕与门禁：

- 脚本与结果落 `work/`，`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（滚动相关与权重只用过去数据；压力期是事后标注的描述统计，不构成策略信号）、
  `survivorship`（资产是今天存在的代码里选的，说明里保留「退市」二字）、`rule_mode`（「未回测：相关性与组合分析由数值栈计算」）。
- 研报 `artifacts/cross-asset-correlation.md`：结论先行 → 数据与日历口径 → 全样本与压力期相关矩阵 → 滚动相关 → 组合表现 →
  置信区间 → 局限 → 复现命令。最后 `quantman gate check .`。
