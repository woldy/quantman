---
id: index-comparison
title: 宽基指数长什么样：五大指数的收益、风险与相关性
domain: equity-timing
needs: [market, analysis-python]
gate: required
writes: workspace
beginner: true
---
研究问题：上证 50（000016.SH）、沪深 300（000300.SH）、深证成指（399001.SZ）、创业板指（399006.SZ）、
科创 50（000688.SH）各自的风险收益特征如何？它们的相关性有多高，分散配置有没有用？

做法：

1. **数据**：只读行情目录 `$QUANTMAN_HOME/finhack_project/data/market` 下的
   `kline/codebased/cn_index/1d/<年>.parquet`（列 time/code/open/high/low/close/volume/amount），用 `$QUANTMAN_PYTHON` 读。
   先核对五个指数各自的首末日期；起点不一致的，主口径从公共起点开始，并写明。
   **没有数据中枢的机器**（上面那个目录不存在）：先
   `quantman data fetch-open --market cn_index --codes 000016.SH,000300.SH,399001.SZ,399006.SZ,000688.SH --start 2005-01-01` 把开源日线拉到数据根，
   读 `$QUANTMAN_HOME/data/open/cn_index/1d/<年>.parquet`（列同上；`quantman data catalog` 看已有哪些）——
   直接换路径读，把「用的是开源数据、不复权、口径以数据源为准」写进研报的数据一节。
2. **指标**（全样本 + 分年度）：累计收益、年化收益、年化波动、最大回撤、夏普（无风险利率取 0，写明）、
   最差单日与最差单月。
3. **相关性**：日收益相关系数矩阵；滚动 60 日相关的均值与最低值。
4. **简单配置**：五个指数等权、每年首个交易日再平衡，对比只持沪深 300。
5. **稳健性**：把起点改到 2019 年初再算一遍，看排序有没有变化。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（只用当日及以前的收盘价）、`survivorship`（研究对象是指数，
  成分由指数公司维护；本任务不涉及剔除退市股的问题，说明里保留「退市」二字以便核对）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/index-comparison.md`：结论先行 → 方法 → 结果表 → 稳健性 → 局限 → 复现命令。
- 数字一律取自结果文件；最后 `quantman gate check .`，退出码 0 才算完成。
