---
id: factor-ic-decay
title: 一个动量因子在行业 ETF 上的 IC、换手与信息半衰期
domain: equity-factor
needs: [market, analysis-python]
gate: required
writes: workspace
budget:
  max_turns: 100
---
研究问题：在 20 只行业 / 主题 ETF 的横截面上，「过去 20 日收益」这个最朴素的动量因子有没有预测力？如果有，
能持有多久（信息半衰期）、换手有多大？这是检验，不是找证据支持——不显著就如实写。

做法：

1. **数据**：`quantman data fetch-open --market cn_fund --codes <20 只行业 ETF 的代码> --start 2018-01-01`
   （没有私有数据中枢的机器也能跑；有中枢的机器 `QuantMarketData kline` 会自动优先用中枢）。
   先 `QuantMarketData action=catalog` 看这批代码的年份范围与缺口。
2. **对齐（先定口径再算）**：用 `QuantFactor`（`prices` 给宽表收盘价、`factor` 给 date / code / factor 长表），
   因子只用截至 t 日收盘的信息；**缺省 lag=1**（t 日收盘算因子、t+1 日收盘建仓）。先看 `summary` 里的
   `lag_sensitivity`：lag=0 与 lag=1 的 IC 差一个量级，就回去核对因子有没有用到当日收盘才有的信息。
3. **评价**：`ic`（持有 1 / 5 / 10 / 20 日）的均值、ICIR、t 值、胜率；`quantile` 五分组的平均收益、单调性与多空；
   `turnover` 的因子秩自相关与头尾组换手；`decay` 看 IC 随「因子往前挪 k 天」怎么衰减，报信息半衰期。
4. **稳健性**：换一个动量窗口（60 日）；2020 年与 2024 年分段重算 IC；把最活跃的 5 只 ETF 剔掉后重算。
5. **对拍**（装了 alphalens 时）：`cross_check` 对同一份数据让 alphalens 再算一遍，把最大差写进研报；没装就写「未做」。
6. **留痕**：IC / 分层 / 换手序列用 `out` 落到 `work/`，在 `attestations.json` 的 `evidence` 里登记；没做回测的在
   `rule_mode` 声明里明写「未回测」。
7. **研报** `artifacts/factor-ic-decay-report.md`：结论先行 → 口径（lag、持有期、样本）→ 结果表 → 半衰期与换手 →
   稳健性 → 独立复核 → 局限（ETF 数量少、相邻信号日的多期收益重叠、未计成本、未做行业中性化）→ 复现命令。
8. **独立复核**：派 `qm-审稿人` 与 `qm-风控官` 各复核一遍，写进研报的「独立复核」一节；最后
   `quantman gate check .`，退出码 0 才算完成。
