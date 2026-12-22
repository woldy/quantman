---
id: market-breadth
title: 市场宽度看未来：站上均线的股票比例能预示指数涨跌吗
domain: equity-timing
needs: [market, delisted, analysis-python]
gate: required
writes: workspace
---
研究问题：全 A 股里「收盘价在 200 日均线上方的股票占比」等市场宽度指标，与沪深 300 下一个月的收益
有没有稳定关系？

做法：

1. **数据**（只读，用 `$QUANTMAN_PYTHON`；按年分块读，长计算放后台）：
   - 个股日线：`$QUANTMAN_HOME/finhack_project/data/market/kline/codebased/cn_stock/1d/<年>.parquet`
     （`time` 是 09:30 时间戳；**2026-10-28 整天重复入库，必须按 (time, code) 去重**；含退市股）；
   - 指数日线：同目录 `kline/codebased/cn_index/1d/<年>.parquet` 的 000300.SH。
   - **开源数据做不了这项研究**：开源日线只有拉取时还在上市的股票，没有退市股——「含退市股」的宽度做不出来——本任务需要数据中枢（`quantman task list --data open` 里没有它）。
2. **宽度指标**（每月末计算，2010–2026）：
   - 收盘价高于自身 200 日均线的股票占比（均线不满 200 日的股票剔除）；
   - 收盘价创 250 日新高的股票占比；
   - 全市场成交额的 60 日均值 ÷ 200 日均值（`amount` 求和）。
3. **关系**：每个指标与沪深 300 下月收益的 IC（时间序列上的相关系数，样本为月度点）、
   按指标三分位分的下月平均收益与上涨比例。
4. **稳健性**：指标换成 50 日均线；下月收益换成未来 3 个月累计收益。样本内外（2010–2017 与 2018 至今）对照。

**复权口径（必须遵守）**：行情目录与面板里的 `close` 都是**未复权**价——送转 / 除权会被当成亏损（2026-12-13 三因子实跑时量化过：
SMB 年化被虚增约 5 个百分点）。个股收益一律用复权价：`QuantMarketData` 的 `kline` 传 `adjusted: true`（给出 `adj_close`、`ret`，
并抹平因子表的坏点），或面板现取（`QuantAssetPricing` 的 `panel`）的缺省口径。直接拿原始 `close` 相减当收益的，结论不可信；
`attestations.json` 的 `lookahead` 或 `rule_mode` 里写明复权来源。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（宽度指标只用 t 月末及以前的信息，评价收益从 t+1 月起算；
  不要把 `shift(-n` 写进指标或信号）、`survivorship`（股票池含退市股，写明依据）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/market-breadth.md`：结论先行 → 方法 → 结果表 → 稳健性 → 局限（指标相关、样本短、
  未做多重检验校正）→ 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
