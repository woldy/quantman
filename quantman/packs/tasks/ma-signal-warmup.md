---
id: ma-signal-warmup
title: 均线金叉死叉在沪深 300 上还有没有用：先把 warm-up 量清楚
domain: equity-timing
needs: [market, analysis-python]
gate: required
writes: workspace
budget:
  max_turns: 100
---
研究问题：沪深 300 指数上「5 日均线上穿 20 日均线买入、下穿卖出」这条最朴素的规则，2010 年以来相对买入持有
表现如何？回测开头的 warm-up 不够会让指标值与「用足够长历史算出来的」不一样——这个偏差有多大？这是检验，不是找证据支持。

做法：

1. **数据**：`QuantMarketData kline`（market=cn_index）取 000300.SH 2010 年起的日线；没有数据中枢的机器先
   `quantman data fetch-open --market cn_index --codes 000300.SH --start 2005-01-01`。
   **多拉 5 年**：warm-up 敏感性要有「足够长的历史」当基准。
2. **先量 warm-up**：`QuantSignals action=warmup`（indicators=["ema(5)", "sma(20)", "ema(20)"]、tail=5）：
   报每个指标的 `warmup`（按定义没有值的行数）与 `stable_history`（末尾 5 行与全长计算的最大相对差 ≤ 1e-6
   所需的最少历史）。把「只给 20 行历史」时 EMA(20) 末值的相对差写进研报——这就是回测 warm-up 不足的量级。
3. **信号**：`QuantSignals action=events`（fast="ema(5)"、slow="sma(20)"，也可用 ema(5)/ema(20)）：
   金叉 = 今天严格在上、昨天在不高于（相等不算穿越）。信号日收盘才确认，**最早次日收盘才能照此交易**——
   回测里持仓从信号日的下一个交易日收盘开始，别用当日收盘。
4. **回测**（自己写脚本或 `QuantPortfolio` 的收益序列）：信号期间持有指数、否则持现金（不计利息），扣单边
   0.1% 的成本；与买入持有对比年化 / 波动 / 最大回撤 / 交易次数；对照两条：(a) warm-up 给足 250 行；
   (b) 回测从数据第一天就开始（warm-up 不足）。两头的净值差多少，就是 warm-up 的影响。
5. **稳健性**：换一组均线（10 / 60）；信号确认后延迟一天再交易；2015 年前后分段。
6. **留痕**：信号表用 `out` 落 `work/`，净值与指标落 `work/*.csv`，登记进 `attestations.json` 的 `evidence`；
   没做 finhack 回测的在 `rule_mode` 声明里明写「未回测」。
7. **研报** `artifacts/ma-signal-warmup-report.md`：结论先行 → 口径（穿越的定义、成交时点、成本）→ warm-up 敏感性 →
   回测结果 → 稳健性 → 独立复核 → 局限（单一指数、单一规则、未做多重检验校正）→ 复现命令。
8. **独立复核**：派 `qm-审稿人` 与 `qm-风控官` 各复核一遍，写进研报的「独立复核」一节；最后
   `quantman gate check .`，退出码 0 才算完成。
