---
id: alpha191-screen
title: 49 个 alpha191 因子初筛：谁的 IC 最稳
domain: equity-factor
needs: [panel, analysis-python]
gate: required
writes: workspace
---
研究问题：面板里现成的 49 个 alpha191 因子（`alpha191_001` … `alpha191_185`），在 A 股全市场（含退市股）
月度横截面上，哪些的信息系数最稳、分年度最可靠？这是初筛，不是精选。

做法：

1. **数据**：`$QUANTMAN_PANEL`（panel.parquet，只读）。只读 `time`、`code`、`close` 与 49 个 `alpha191_*` 列。
   先核对：时间区间、每年的行数、每个因子的缺失率。面板里的标签列 `label_*` 是未来收益，只可用于评价，
   不得进入因子。
2. **口径**：每月末取一个横截面，用下一个月的收盘价收益（`close` 后复权口径不可得时用原始收盘价并在研报写明）
   作为评价收益；因子不做额外标准化，写明面板因子的口径未知。
3. **评价**（2015–2026，分年度）：每个因子的月度 Rank IC 均值、ICIR、|t| > 2 的月份比例；按 ICIR 排名的完整榜单。
4. **稳定性**：前 10 名因子的分年度 IC 表；它们两两之间的相关系数（月底横截面相关系数的均值）。
5. **提示**：面板的技术指标与估值列在部分年份大面积为空（2016 全年、2023-08-24 之后、2024 年的技术指标、
   2025-05 之后），本任务只用 alpha191 与价量列，不受影响；在研报里写一句。

**复权口径（必须遵守）**：行情目录与面板里的 `close` 都是**未复权**价——送转 / 除权会被当成亏损（2026-12-13 三因子实跑时量化过：
SMB 年化被虚增约 5 个百分点）。个股收益一律用复权价：`QuantMarketData` 的 `kline` 传 `adjusted: true`（给出 `adj_close`、`ret`，
并抹平因子表的坏点），或面板现取（`QuantAssetPricing` 的 `panel`）的缺省口径。直接拿原始 `close` 相减当收益的，结论不可信；
`attestations.json` 的 `lookahead` 或 `rule_mode` 里写明复权来源。

面板的标签列 `label_5/10/20` 是否按复权价计算，库里没有说明——用复权价自算 5 日收益与它对一遍，对不上就在研报里写明影响。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（因子取 t 月末值，收益从 t+1 月起算；`label_*` 只用于评价；
  不要把 `shift(-n` 写进因子或信号）、`survivorship`（股票池为 panel.parquet 全历史，含退市股，写明依据）、
  `rule_mode`（明写「未回测」）。
- 研报 `artifacts/alpha191-screen.md`：结论先行 → 方法 → 完整榜单 → 前 10 名稳定性 → 局限 → 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
