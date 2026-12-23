---
id: index-trend-timing
title: 均线趋势择时在沪深 300 上还有用吗
domain: equity-timing
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：用均线做趋势择时（站上均线持有、跌破空仓），相对一直持有沪深 300（000300.SH）能不能降低回撤、
改善风险调整后收益？这是检验，不是找证据支持。

做法：

1. **数据**：只读行情目录 `$QUANTMAN_HOME/finhack_project/data/market` 下
   `kline/codebased/cn_index/1d/<年>.parquet` 的 000300.SH 收盘价，用 `$QUANTMAN_PYTHON` 读；写明起止日期。
   **没有数据中枢的机器**（上面那个目录不存在）：先
   `quantman data fetch-open --market cn_index --codes 000300.SH --start 2005-01-01` 把开源日线拉到数据根，
   读 `$QUANTMAN_HOME/data/open/cn_index/1d/<年>.parquet`（列同上；`quantman data catalog` 看已有哪些）——
   直接换路径读，把「用的是开源数据、不复权、口径以数据源为准」写进研报的数据一节。
2. **规则**：主口径为「收盘价高于 200 日简单移动平均则下一个交易日收盘持有，否则空仓」；均线用满 N 日才开始，
   之前不持仓。空仓期间收益记 0。每次换仓计单边 0.1% 的成本（主口径），另给不计成本的版本。
3. **评价**：年化收益、年化波动、最大回撤、夏普（无风险利率取 0）、换仓次数、在场时间占比、
   错过的最好 10 个交易日里在场几天。
4. **敏感性**：均线窗口 120 / 200 / 250 日；另做 20 日与 60 日双均线（金叉持有、死叉空仓）。
5. **分年度**：逐年对比择时与持有，指出择时明显跑输的年份。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（信号只用当日及以前的收盘价，成交在下一个交易日收盘；
  不要把 `shift(-n` 写进信号）、`survivorship`（研究对象是指数本身，不涉及剔除退市股，说明里保留「退市」二字）、
  `rule_mode`（明写「未回测」）。
- 研报 `artifacts/index-trend-timing.md`：结论先行 → 方法（参数全部显式写出）→ 结果表 → 敏感性 →
  局限（单一指数、未计滑点细节、样本内选择窗口等，如实列）→ 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
