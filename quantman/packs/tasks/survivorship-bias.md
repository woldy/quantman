---
id: survivorship-bias
title: 幸存者偏差有多大：只看现在还在的股票，收益会被高估多少
domain: equity-factor
needs: [market, delisted, analysis-python]
gate: required
writes: workspace
---
研究问题：做回测时如果只用「现在还在上市」的股票，比起用「当年就在市的全部股票（含后来退市的）」，
平均收益会被高估多少？这个案例把偏差量化出来。

做法：

1. **数据**（只读，用 `$QUANTMAN_PYTHON`；按年分块读，长计算放后台）：
   - 日线：`$QUANTMAN_HOME/finhack_project/data/market/kline/codebased/cn_stock/1d/<年>.parquet`
     （`time` 是 09:30 时间戳；**2026-10-28 整天重复入库，必须按 (time, code) 去重**）；
   - 复权因子：同目录 `reference/cn_stock/cn_stock_adj.csv`；收益用后复权收盘价；
   - 上市与退市日期：`reference/cn_stock/cn_stock_list.csv`（`list_date`、`delist_date`）。
   - **开源数据做不了这项研究**：开源日线只有拉取时还在上市的股票，没有退市股与上市 / 退市日期表——本任务需要数据中枢（`quantman task list --data open` 里没有它）。
2. **股票池**：起点为 2010 年首个交易日前已上市的股票。
   - 全样本：全部；
   - 仅幸存者：截至数据最后一天仍未退市的（`delist_date` 为空）。
   先报告两个池子的股票数量与退市比例，再报告退市发生的年份分布。
3. **收益对比**（2010–2025）：两个池子各自的等权月度收益 → 年化收益、年化波动、最大回撤；
   差值就是幸存者偏差的大小。再做一次「每年初重新按当时信息选池」的版本作对照。
4. **个股层面**：已退市股票从上市到退市的累计收益分布（中位数、亏损比例），与幸存者对比。

**复权口径（必须遵守）**：行情目录与面板里的 `close` 都是**未复权**价——送转 / 除权会被当成亏损（2026-12-13 三因子实跑时量化过：
SMB 年化被虚增约 5 个百分点）。个股收益一律用复权价：`QuantMarketData` 的 `kline` 传 `adjusted: true`（给出 `adj_close`、`ret`，
并抹平因子表的坏点），或面板现取（`QuantAssetPricing` 的 `panel`）的缺省口径。直接拿原始 `close` 相减当收益的，结论不可信；
`attestations.json` 的 `lookahead` 或 `rule_mode` 里写明复权来源。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（按年收益率做统计，不涉及预测信号；「仅幸存者」口径用了
  未来才知道的退市信息，这正是本案例要量化的偏差，已在研报标明）、`survivorship`（全样本含退市股，
  并写明仅幸存者口径是故意做错的对照）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/survivorship-bias.md`：结论先行 → 方法 → 结果表 → 个股层面 → 局限 → 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
