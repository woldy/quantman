---
id: drawdown-recovery
title: 沪深 300 跌得有多深、爬回来要多久：历史回撤事件全表
domain: equity-timing
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：沪深 300（000300.SH）自发布以来，每一次幅度达到 10% 的回撤各有多深、跌了多久、又用了多久修复？
现在处在什么位置？

做法：

1. **数据**：只读行情目录 `$QUANTMAN_HOME/finhack_project/data/market` 下
   `kline/codebased/cn_index/1d/<年>.parquet` 的 000300.SH 收盘价，用 `$QUANTMAN_PYTHON` 读；写明起止日期。
   **没有数据中枢的机器**（上面那个目录不存在）：先
   `quantman data fetch-open --market cn_index --codes 000300.SH --start 2005-01-01` 把开源日线拉到数据根，
   读 `$QUANTMAN_HOME/data/open/cn_index/1d/<年>.parquet`（列同上；`quantman data catalog` 看已有哪些）——
   直接换路径读，把「用的是开源数据、不复权、口径以数据源为准」写进研报的数据一节。
2. **回撤事件**：从前高回撤达到 10% 记为一次事件，列出前高日、谷底日、修复日（收盘重新回到前高）、
   深度、下跌交易日数、修复交易日数；尚未修复的单独标出。
3. **汇总**：深度的中位数与最大值、下跌与修复时长的中位数和分布；深度与修复时长的关系（散点数据落 JSON）。
4. **当前位置**：截至数据最后一天，距离历史最高点的回撤幅度与已经持续的交易日数，在历史事件里排第几。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`（事件表也落 `work/drawdown_events.csv`），
  在 `attestations.json` 的 `evidence` 里登记「脚本 → 结果文件」。
- `attestations.json` 三项声明写清：`lookahead`（只做历史统计，不涉及预测信号）、
  `survivorship`（研究对象是指数本身，不涉及剔除退市股，说明里保留「退市」二字）、`rule_mode`（明写「未回测」）。
- 研报 `artifacts/drawdown-recovery.md`：结论先行 → 方法 → 事件全表 → 汇总 → 当前位置 → 局限 → 复现命令。
- 最后 `quantman gate check .`，退出码 0 才算完成。
