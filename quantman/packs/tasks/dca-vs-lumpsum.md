---
id: dca-vs-lumpsum
title: 定投还是一次性买入：沪深 300 上的滚动窗口对比
domain: equity-timing
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：投资沪深 300（000300.SH），每月定投与期初一次性买入同样多的钱，哪个更好？在不同的起投时点上，
结论稳不稳？

做法：

1. **数据**：只读行情目录 `$QUANTMAN_HOME/finhack_project/data/market` 下
   `kline/codebased/cn_index/1d/<年>.parquet` 的 000300.SH 收盘价，用 `$QUANTMAN_PYTHON` 读。
   **没有数据中枢的机器**（上面那个目录不存在）：先
   `quantman data fetch-open --market cn_index --codes 000300.SH --start 2005-01-01` 把开源日线拉到数据根，
   读 `$QUANTMAN_HOME/data/open/cn_index/1d/<年>.parquet`（列同上；`quantman data catalog` 看已有哪些）——
   直接换路径读，把「用的是开源数据、不复权、口径以数据源为准」写进研报的数据一节。
2. **规则**：每月首个交易日买入固定金额，共 12×N 期；一次性买入为在第 1 期投入全部金额。
   定投期间尚未投入的钱按 0 收益计（写明这一假设，并给出按 2% 年化计的对照版本）。
3. **滚动窗口**：N = 3 / 5 / 10 年，起点逐月滚动；统计定投终值更高的比例（胜率）、终值差的均值与中位数、
   差得最多和最好的各一个区间。
4. **解释**：用窗口内的收益路径说明什么行情下定投占优（先跌后涨 / 单边上涨 / 震荡），给 2–3 个具体区间当例子。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（只是历史收益的滚动统计，不涉及预测信号）、
  `survivorship`（研究对象是指数本身，不涉及剔除退市股，说明里保留「退市」二字）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/dca-vs-lumpsum.md`：结论先行 → 方法 → 结果表 → 解释 → 局限（不计费用与税费、
  未投入资金按 0 收益等）→ 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
