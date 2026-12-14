---
id: low-vol-factor
title: 低波动异象在 A 股还成立吗
domain: equity-factor
needs: [panel, analysis-python]
gate: required
writes: workspace
beginner: true
budget:
  max_turns: 100
---
研究问题：A 股里「过去波动率低的股票，未来收益更高」这一低波动异象，在 2015–2026 年的全市场（含退市股）
横截面上是否成立？这是检验，不是找证据支持——不显著或不成立就如实写。

做法：

1. **数据**：panel.parquet，只取需要的列。先确认复权口径与标签定义；确认不了就写明你的假设及其影响。
2. **因子**：过去 20 个交易日日收益的标准差（按股票分组计算），低波动看多。因子只用截至 t 日收盘的信息。
3. **评价**（样本内 2015–2021，样本外 2022–2026 分开报告）：每日横截面 Rank IC 的均值、标准差、ICIR、
   t 值、胜率；按因子值五等分的各组年化收益与多空组合（Q1−Q5）；分年度 IC。
4. **稳健性**：换一个波动率窗口（60 日）；剔除上市不满 120 个交易日的样本后重算；估计月度换手的大致量级。
**复权口径（必须遵守）**：行情目录与面板里的 `close` 都是**未复权**价——送转 / 除权会被当成亏损（2026-12-13 三因子实跑时量化过：
SMB 年化被虚增约 5 个百分点）。个股收益一律用复权价：`QuantMarketData` 的 `kline` 传 `adjusted: true`（给出 `adj_close`、`ret`，
并抹平因子表的坏点），或面板现取（`QuantAssetPricing` 的 `panel`）的缺省口径。直接拿原始 `close` 相减当收益的，结论不可信；
`attestations.json` 的 `lookahead` 或 `rule_mode` 里写明复权来源。

5. **留痕**：脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
6. **研报** `artifacts/low-vol-anomaly-report.md`：结论先行 → 方法 → 结果表 → 稳健性 → 独立复核 →
   局限（未计交易成本、未做行业与市值中性化等，如实列）→ 复现命令。不做 finhack 回测的，
   在 `rule_mode` 声明里明写「未回测」。
7. **独立复核**：派 `qm-审稿人` 与 `qm-风控官` 各复核一遍，把结论写进研报的「独立复核」一节；
   最后 `quantman gate check .`，退出码 0 才算完成。
