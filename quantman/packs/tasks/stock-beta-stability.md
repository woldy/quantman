---
id: stock-beta-stability
title: 个股的 beta 稳不稳：六只代表性个股对沪深 300 的滚动 beta
domain: equity-factor
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：同一只股票对大盘的敏感程度（beta）是不是一个稳定的数？用滚动窗口估出来的 beta，拿去预测下一阶段的
beta 靠不靠谱？

做法：

1. **数据**（只读，用 `$QUANTMAN_PYTHON`）：
   - 个股日线：`$QUANTMAN_HOME/finhack_project/data/market/kline/codebased/cn_stock/1d/<年>.parquet`
     中的 600036.SH（招商银行）、000001.SZ（平安银行）、600519.SH（贵州茅台）、300750.SZ（宁德时代）、
     601318.SH（中国平安）、002594.SZ（比亚迪）；`time` 是 09:30 时间戳；**2026-10-28 整天重复入库，
     必须按 (time, code) 去重**；
   - 指数日线：同目录 `kline/codebased/cn_index/1d/<年>.parquet` 的 000300.SH；
   - 复权因子：同目录 `reference/cn_stock/cn_stock_adj.csv`；个股收益用后复权收盘价。
   每只股票写明各自的样本区间（上市晚的从上市满 250 个交易日后开始）。
   **没有数据中枢的机器**（上面那个目录不存在）：
   `quantman data fetch-open --market cn_stock --codes 600036.SH,000001.SZ,600519.SH,300750.SZ,601318.SH,002594.SZ --adjust hfq --start 2013-01-01`
   与 `--market cn_index --codes 000300.SH --start 2013-01-01`，读 `$QUANTMAN_HOME/data/open/<市场>/1d/<年>.parquet`：
   开源日线直接给复权价（`adjust=hfq`），不再乘复权因子；没有上市日期表——上市晚的代码从它第一条数据起、
   满 250 个交易日后开始，写明。
2. **滚动估计**：每月末用过去 250 个交易日的日收益做 OLS，得 beta 与相关系数；再用过去 60 日做一版。
3. **稳定性**：每只股票 beta 的均值、最小、最大、最近一期的值；相邻两期 beta 的自相关系数。
4. **可预测性**：把股票按上期 beta 分成高低两组，看下一期 beta 是否还分得开（分组均值差与 t 检验）。
5. **简要**：用全样本 beta 与年化收益给出简单 CAPM 口径的年化 alpha，写明无风险利率取 0。

**复权口径（必须遵守）**：行情目录与面板里的 `close` 都是**未复权**价——送转 / 除权会被当成亏损（2026-12-13 三因子实跑时量化过：
SMB 年化被虚增约 5 个百分点）。个股收益一律用复权价：`QuantMarketData` 的 `kline` 传 `adjusted: true`（给出 `adj_close`、`ret`，
并抹平因子表的坏点），或面板现取（`QuantAssetPricing` 的 `panel`）的缺省口径。直接拿原始 `close` 相减当收益的，结论不可信；
`attestations.json` 的 `lookahead` 或 `rule_mode` 里写明复权来源。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（滚动窗口只用过去的数据；分组用的是上一期 beta；
  不要把 `shift(-n` 写进信号）、`survivorship`（这是有意选取的六只个股，不是全市场股票池，属于案例演示；
  说明里保留「退市」二字，写明本任务不含退市股及原因）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/stock-beta-stability.md`：结论先行 → 方法 → 结果表 → 可预测性 → 局限 → 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
