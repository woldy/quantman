---
id: lookahead-demo
title: 前视偏差值多少钱：同一个信号，「当天成交」与「次日成交」差多少
domain: equity-timing
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：同一个均线择时信号，如果错误地假设「当天收盘算出信号、当天收盘就成交」，会比「次日收盘才成交」
高估多少收益？这是一个方法演示案例：把前视偏差的代价量化出来。

做法：

1. **数据**：只读行情目录 `$QUANTMAN_HOME/finhack_project/data/market` 下
   `kline/codebased/cn_index/1d/<年>.parquet` 的 000300.SH 收盘价，用 `$QUANTMAN_PYTHON` 读。
   **没有数据中枢的机器**（上面那个目录不存在）：先
   `quantman data fetch-open --market cn_index --codes 000300.SH --start 2005-01-01` 把开源日线拉到数据根，
   读 `$QUANTMAN_HOME/data/open/cn_index/1d/<年>.parquet`（列同上；`quantman data catalog` 看已有哪些）——
   直接换路径读，把「用的是开源数据、不复权、口径以数据源为准」写进研报的数据一节。
2. **信号**：收盘价高于 200 日简单移动平均为 1，否则为 0（与 `index-trend-timing` 同一规则）。
3. **两种成交时点**：
   - **正确**：t 日收盘算信号，t+1 日收盘起持仓，持有期收益从 t+1 收盘到 t+2 收盘；
   - **前视（仅作对照，不可实现）**：t 日收盘算信号，t 日收盘即持仓，持有期收益从 t 收盘到 t+1 收盘。
4. **对比**：年化收益、年化波动、最大回撤的差；把差值按信号切换日拆开，说明差异集中在切换日附近。
5. **延伸**：换成「t 日收盘算信号、t+1 日开盘成交」（开盘价在数据里）再算一遍，作为更贴近实盘的版本。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
  两种口径写在同一个脚本里，用参数区分。
- `attestations.json` 三项声明写清：`lookahead`（主口径只用当日及以前的信息、次日成交；前视口径是故意做错的
  对照，已在研报标明）、`survivorship`（研究对象是指数本身，不涉及剔除退市股，说明里保留「退市」二字）、
  `rule_mode`（明写「未回测」）。
- 研报 `artifacts/lookahead-demo.md`：结论先行 → 方法 → 结果表 → 延伸 → 局限 → 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
