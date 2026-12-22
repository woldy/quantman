---
id: seasonality
title: A 股的日历效应：月份、星期与长假前后
domain: equity-timing
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：A 股有没有稳定的日历效应——某些月份、某个星期几、春节和国庆前后，收益是否系统性偏高或偏低？
把 2000 年以来的数据分成前后两段看还成不成立。

做法：

1. **数据**：只读行情目录 `$QUANTMAN_HOME/finhack_project/data/market` 下
   `kline/codebased/cn_index/1d/<年>.parquet` 的 000001.SH（上证指数）与 000300.SH 收盘价，用 `$QUANTMAN_PYTHON` 读。
   000300.SH 从 2005 年起，000001.SH 从 2000 年起，分别写明。
   **没有数据中枢的机器**（上面那个目录不存在）：先
   `quantman data fetch-open --market cn_index --codes 000001.SH,000300.SH --start 2000-01-01` 把开源日线拉到数据根，
   读 `$QUANTMAN_HOME/data/open/cn_index/1d/<年>.parquet`（列同上；`quantman data catalog` 看已有哪些）——
   直接换路径读，把「用的是开源数据、不复权、口径以数据源为准」写进研报的数据一节。
2. **月份效应**：各月份的平均收益、中位数、上涨比例；对「平均收益不为 0」做 t 检验。
3. **周内效应**：星期一到星期五的平均收益与上涨比例。
4. **长假前后**：春节与国庆前各 5 个交易日、后各 5 个交易日的逐日平均收益。
5. **样本内外**：000001.SH 分 2000–2012 与 2013 至今两段，000300.SH 分 2005–2015 与 2016 至今两段，
   前段显著的效应在后段还在不在，列一张对照表。多重检验问题如实讨论。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（只做历史统计，不涉及预测信号）、
  `survivorship`（研究对象是指数本身，不涉及剔除退市股，说明里保留「退市」二字）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/seasonality.md`：结论先行 → 方法 → 结果表 → 样本内外对照 → 局限 → 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
