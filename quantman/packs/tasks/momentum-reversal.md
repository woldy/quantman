---
id: momentum-reversal
title: 动量与反转：12-1 月动量和 1 月反转在 A 股的横截面表现
domain: equity-factor
needs: [market, delisted, analysis-python]
gate: required
writes: workspace
---
研究问题：A 股全市场（含退市股）月度调仓下，「过去 12 个月减最近 1 个月涨得多的继续涨」的动量效应，
和「最近 1 个月涨得多的接下来反转」的短期反转效应，各自有多强、稳不稳？两者是不是同一枚硬币的两面？

做法：

1. **数据**（只读，用 `$QUANTMAN_PYTHON`；按年分块读，长计算放后台）：
   - 日线：`$QUANTMAN_HOME/finhack_project/data/market/kline/codebased/cn_stock/1d/<年>.parquet`
     （`time` 是 09:30 时间戳；**2026-10-28 整天重复入库，必须按 (time, code) 去重**）；
   - 复权因子：同目录 `reference/cn_stock/cn_stock_adj.csv`（code,date,adj_factor）；收益一律用后复权收盘价；
   - 上市日期：`reference/cn_stock/cn_stock_list.csv`（`list_date`），剔除上市不满 12 个月的样本。
   - **开源数据做不了这项研究**：开源日线只有拉取时还在上市的股票，没有退市股、上市日期表与复权因子表——本任务需要数据中枢（`quantman task list --data open` 里没有它）。
2. **因子**（每月最后一个交易日计算）：动量 = t−12 月末到 t−1 月末的复权收益；反转 = t−1 月末到 t 月末的复权收益。
3. **组合**：月末按因子值五等分，等权持有一个月，月末调仓，不计成本（主口径）；另给单边 0.3% 成本的版本。
4. **评价**（2010–2026，分年度）：月度 Rank IC 的均值、ICIR、t 值；Q1–Q5 年化收益；多空（Q5−Q1）年化与最大回撤。
5. **关系**：两个因子的横截面相关系数均值；把样本按月份分涨跌市，看两个效应在哪种行情里更强。
6. **稳健性**：动量窗口换成 6-1 月；反转窗口换成 1 周。

**复权口径（必须遵守）**：行情目录与面板里的 `close` 都是**未复权**价——送转 / 除权会被当成亏损（2026-12-13 三因子实跑时量化过：
SMB 年化被虚增约 5 个百分点）。个股收益一律用复权价：`QuantMarketData` 的 `kline` 传 `adjusted: true`（给出 `adj_close`、`ret`，
并抹平因子表的坏点），或面板现取（`QuantAssetPricing` 的 `panel`）的缺省口径。直接拿原始 `close` 相减当收益的，结论不可信；
`attestations.json` 的 `lookahead` 或 `rule_mode` 里写明复权来源。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（因子只用 t 月末及以前的信息；组合收益从 t+1 月起算；
  不要把 `shift(-n` 写进因子或信号）、`survivorship`（股票池含退市股，写明依据）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/momentum-reversal.md`：结论先行 → 方法 → 结果表 → 分年度与行情 → 稳健性 →
  局限（等权、不计停牌与涨跌停的可成交性、未做行业与市值中性化等）→ 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
