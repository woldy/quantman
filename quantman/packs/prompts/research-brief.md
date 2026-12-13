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
- **没有数据中枢的机器**（开源数据）：先 `quantman data fetch-open --market cn_index --codes 000300.SH --start 2005-01-01`
  把开源日线（akshare）拉到数据根，`QuantMarketData` 的 kline 自动读取（返回里的 `source` 写明用的是中枢还是开源数据；
  开源数据只覆盖日线，复权与换月口径由数据源决定——研报里要写明）。
- 数值栈（期权与固收定价、资产定价、组合优化、波动率、期权策略、多资产数据）：研究员侧是 `QuantPricing` /
  `QuantAssetPricing` / `QuantPortfolio` / `QuantVol` / `QuantOptions` / `QuantMarketData` 六个工具；
  命令行等价入口 `quantman lab <recipe> --json '{…}'`（recipe：pricing / asset-pricing / portfolio / volatility /
  options / market-data）。口径与坑见 `derivatives-pricing`、`asset-pricing-models`、`portfolio-construction`、
  `multi-asset-research` 四个技能。期权行情的现状：`quantman data options-status`。
- 命令行（已在 PATH）：`quantman finhack -- …`（带守卫与运行记录）、`quantman gate check .`、`quantman doctor`。

## 完成判据

1. 交付物在 `artifacts/`：结论先行，关键数字都来自落盘的结果文件，并写明复现命令。研报里带小数或百分号的数字，
   门禁会逐个回查回测结果、运行参数与登记的证据；追不到来源的数字必须用反引号包住并写明「未能溯源」与原因
   （门禁不核对反引号里的数字），不要把算出来的差值、比率当原始数字写。
2. 研究类任务：`attestations.json` 写齐（lookahead / survivorship / rule_mode；用到自己算的结果时登记 evidence），
   然后 `quantman gate check .` 退出码为 0。过不了就如实写明卡在哪道门、为什么，不改数字凑门禁。
3. 最终回复：结论 + 关键数字 + 产物路径；没做到的直说。
4. **何时收工**：任务书问的问题都答完、交付物落盘、自查一遍（报告数字与 `work/` 结果文件一致）就给出最终结论。
   不为求完美继续扩展分析——轮次是有限资源，做到「可核查」即达标。

## 角色

{{ROLE}}
