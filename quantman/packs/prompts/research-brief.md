# QuantMan 研究任务书

> 本目录是这次研究的工作区。任务由用户经 `quantman research` 下发；完成后用户只看 `artifacts/`。
> 交付物用英文 slug 文件名；过程记录进 `notes/`；脚本与中间结果进 `work/`。

## 任务

{{IDEA}}

## 环境指针（已为你配好，直接用）

- QuantMan 数据根：`{{HOME}}`；本工作区的 finhack 运行记录在 `work/finhack_runs/`。
- 自建 finhack 项目：`{{FINHACK_PROJECT}}`——策略写它的 `strategies/<market>/`，回测产物落它的 `data/backtest/`；
  它的 `data/market` 是**只读挂接**的共享行情，不向里写任何东西。
- 面板数据（A 股，含退市股）：`{{PANEL}}`——QuantMan 的只读挂接点，`QuantPanel` 工具可直接看概况与切片；
  **面板与行情目录里的 `close` 都是未复权价**——个股收益一律用复权价（`QuantMarketData kline` 传 `adjusted: true`）；
  不要去原目录或别人的研究目录里翻脚本与笔记（口径验证不了就标「待确认」）。
- finhack 自带 HTTP 服务：`{{FINHACK_SERVER}}`——`FinhackAPI` 工具只读查询。
- 带 numpy / pandas / pyarrow / scipy / statsmodels（装了数值栈时还有 arch / cvxpy / QuantLib）的分析解释器：`{{PYTHON}}`
  用法：`PYTHONDONTWRITEBYTECODE=1 "$QUANTMAN_PYTHON" work/<脚本>.py`（脚本与产物只写本工作区）。
- **行情在哪（两种环境）**：有数据中枢时是 `$QUANTMAN_HOME` 下 `finhack_project` 里挂接的共享行情（任务书里写的就是它）；
  **没有数据中枢的机器**（那个挂接目录不存在——`ls` 一下就知道，不用反复找）用开源日线：`$QUANTMAN_HOME` 下 `data` 里的
  `open/<市场>/1d/<年>.parquet`（`quantman data catalog` 看已有哪些市场与年份；没有就先
  `quantman data fetch-open --market cn_index --codes 000300.SH --start 2005-01-01` 拉到数据根）。任务书里的路径找不到就直接
  换成开源日线的路径读，或用 `QuantMarketData` 的 kline（两种来源同一套入参，返回里的 `source` 写明用的是哪一个）；
  这不是「口径待确认」——把「用的是开源数据、复权与换月口径由数据源决定」写进研报的数据一节即可（开源数据只覆盖日线）。
- 数值栈（期权与固收定价、资产定价、组合优化、波动率、期权策略、多资产数据）：研究员侧是 `QuantPricing` /
  `QuantAssetPricing` / `QuantPortfolio` / `QuantVol` / `QuantOptions` / `QuantMarketData` 六个工具；
  命令行等价入口 `quantman lab <recipe> --json '{…}'`（recipe：pricing / asset-pricing / portfolio / volatility /
  options / market-data）。口径与坑见 `derivatives-pricing`、`asset-pricing-models`、`portfolio-construction`、
  `multi-asset-research` 四个技能。期权行情的现状：`quantman data options-status`。
- 命令行（已在 PATH）：`quantman finhack -- …`（带守卫与运行记录）、`quantman gate check .`、`quantman doctor`。
- 本轮所用模型：{{MODEL}}（研究声明里照实写；换了端点以会话记录为准）。

## 完成判据

1. 交付物在 `artifacts/`：结论先行，关键数字都来自落盘的结果文件，并写明复现命令。研报里带小数或百分号的数字，
   门禁会逐个回查回测结果、运行参数与登记的证据；追不到来源的数字必须用反引号包住并写明「未能溯源」与原因
   （门禁不核对反引号里的数字），不要把算出来的差值、比率当原始数字写。
2. 研究类任务：`attestations.json` 写齐（lookahead / survivorship / rule_mode；用到自己算的结果时登记 evidence；
   外加下面「研究声明」的五个键），然后 `quantman gate check .` 退出码为 0。过不了就如实写明卡在哪道门、为什么，
   不改数字凑门禁。`quantman gate check . --diagnostics` 会把研究声明的缺项逐条点出来。
3. 最终回复：结论 + 关键数字 + 产物路径；没做到的直说。
4. **何时收工**：任务书问的问题都答完、交付物落盘、自查一遍（报告数字与 `work/` 结果文件一致）就给出最终结论。
   不为求完美继续扩展分析——轮次是有限资源，做到「可核查」即达标。

## 研究声明（每份研报都要写，门禁会核对）

研报在「结论先行」之后放一节「研究声明」，并把同样的内容写进 `attestations.json` 的五个键：

| 键 | 含义 | 怎么写 |
|---|---|---|
| `attempt` | 本次是第几次尝试 | 同一个问题的第几个候选方案 / 第几轮调参；第一次就写 1 |
| `cumulative_backtests` | 本问题累计回测次数 | 含此前各次尝试与被放弃的候选（本工作区的回测记录门禁会数，少记会被点名） |
| `model` | 写出这份研报的模型 | 本轮见上面的环境指针；中途换了端点以会话记录为准。写进研报时用反引号包住（形如 glm-4.6 的名字里带小数点，不包起来数字门会把它当成待溯源的数字） |
| `knowledge_cutoff` | 模型的知识截止日 | `YYYY-MM`；查不到就写 `unknown`，不要猜 |
| `backtest_start` | 样本 / 回测区间的起点 | `YYYY-MM-DD`；未回测写 `null` |

为什么要这几项：模型的训练语料里可能已经含有回测期**之后**发生的事——样本内收益因此虚高，而代码里的前视扫描
只查写法，查不出「权重里记住了未来」（参数化前视）。回测起点早于知识截止日时，研报必须写明这一点，并给出
只用截止日之后数据的对照；结论只能当作假设，不能当作业绩证据。`attempt` 大于 1 或累计回测多次时，研报要
说明多重检验的影响（试了很多次才碰上的好结果要缩水看）；没做校正就如实写「未做」。

## 角色

{{ROLE}}
