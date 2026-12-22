---
id: liquidity-premium
title: 流动性溢价：越「难交易」的股票收益越高吗
domain: equity-factor
needs: [market, delisted, analysis-python]
gate: required
writes: workspace
---
研究问题：用 Amihud 非流动性（单位成交额引起的价格变动）衡量的「难交易程度」，在 A 股全市场（含退市股）
月度横截面上有没有正向的收益补偿？把规模的影响剔掉以后还在不在？

做法：

1. **数据**（只读，用 `$QUANTMAN_PYTHON`；按年分块读，长计算放后台）：
   - 日线：`$QUANTMAN_HOME/finhack_project/data/market/kline/codebased/cn_stock/1d/<年>.parquet`
     （`time` 是 09:30 时间戳；**2026-10-28 整天重复入库，必须按 (time, code) 去重**）；
   - 复权因子：同目录 `reference/cn_stock/cn_stock_adj.csv`；收益用后复权收盘价；
   - 上市日期：`reference/cn_stock/cn_stock_list.csv`，剔除上市不满 12 个月的样本。
   - **开源数据做不了这项研究**：开源日线只有拉取时还在上市的股票，没有退市股、上市日期表与复权因子表——本任务需要数据中枢（`quantman task list --data open` 里没有它）。
2. **因子**（每月末计算）：Amihud = 过去 21 个交易日 |日收益| ÷ 当日成交额 的均值（成交额用 `amount`）。
   规模代理 = 过去 21 日成交额均值（`amount`），没有流通市值数据，写明这是替代。
3. **组合**：月末按因子五等分，等权持有一个月，月末调仓；不计成本为主口径，另给单边 0.3% 的版本。
4. **评价**（2010–2026，分年度）：月度 Rank IC、ICIR、t 值；Q1–Q5 年化收益；多空年化与最大回撤。
5. **剔规模**：每月把 Amihud 对规模代理的对数做横截面回归，用残差再分组，重复第 4 步。
6. **稳健性**：窗口换成 63 日。

**复权口径（必须遵守）**：行情目录与面板里的 `close` 都是**未复权**价——送转 / 除权会被当成亏损（2026-12-13 三因子实跑时量化过：
SMB 年化被虚增约 5 个百分点）。个股收益一律用复权价：`QuantMarketData` 的 `kline` 传 `adjusted: true`（给出 `adj_close`、`ret`，
并抹平因子表的坏点），或面板现取（`QuantAssetPricing` 的 `panel`）的缺省口径。直接拿原始 `close` 相减当收益的，结论不可信；
`attestations.json` 的 `lookahead` 或 `rule_mode` 里写明复权来源。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（因子只用 t 月末及以前的信息；组合收益从 t+1 月起算；
  不要把 `shift(-n` 写进因子或信号）、`survivorship`（股票池含退市股，写明依据）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/liquidity-premium.md`：结论先行 → 方法 → 结果表 → 剔规模 → 稳健性 →
  局限（规模代理不是市值、未考虑交易本身的冲击成本）→ 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
