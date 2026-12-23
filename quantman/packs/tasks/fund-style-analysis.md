---
id: fund-style-analysis
title: 三只主动基金的收益归因与风格复制
domain: funds
needs: [market, hub-tables, analysis-python]
gate: required
writes: workspace
---
研究问题：任选三只成立满 5 年的主动权益基金，它们的收益有多少能被几种风格资产（大盘、小盘、成长、价值、债券、黄金）解释；
滚动风格暴露稳不稳定；「风格复制组合」能否以更低的费率跟上它们？这是分析，不是推荐。

数据：`QuantMarketData table`（`fund_basic` 按类型筛股票型 / 偏股混合型，`fund_nav` 取 `adj_nav`；管理费、托管费在 `fund_basic`）；
风格资产用 `kline`（market=cn_fund 的 ETF 或 market=cn_index 的宽基与风格指数，如 000300.SH、000905.SH、000985.SH、
399372.SZ 大盘成长、399371.SZ 大盘价值、511010.SH、518880.SH——先核对各自起止日期）。


**开源数据做不了这项研究**：开源数据只有六个市场的日线，没有基金基础表与净值表——本任务需要数据中枢（`quantman task list --data open` 里没有它）。
做法：

1. 对每只基金：`QuantAssetPricing regress`——用风格资产日收益做多因子时序回归（风格资产 4–6 个，多了会共线），
   给 R²、beta、Newey-West t 值；`rolling_beta`（window=252、step=21）看暴露漂移，落盘画图。
2. `QuantAssetPricing replicate`（long_only=true、sum_to_one=true）：约束最小二乘得到平均风格暴露，给 R²、年化跟踪误差、
   年化 alpha 与 t 值。对比 regress 的结论是否一致。
3. 用复制权重构造「同风格组合」：按季度用过去两年数据重估权重（走样本外），扣掉 ETF 费用与换手成本，与基金净值的累计收益对比；
   基金费率（管理费 + 托管费）从 `fund_basic` 取，算 5 年累计费差。
4. 评价：R² 低于 0.8 的基金要讨论「还有什么没解释」（行业集中、择时、打新）；结论只谈统计解释力。

留痕与门禁：

- 脚本与结果落 `work/`，`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（复制权重用过去两年估、下季度用；滚动 beta 窗口只用过去）、
  `survivorship`（基金是「今天还在且成立满 5 年」里选的——幸存者偏差，说明里保留「退市」二字并写清清盘偏差的方向）、
  `rule_mode`（「未回测：归因与风格复制，不做交易」）。
- 研报 `artifacts/fund-style-analysis.md`：结论先行 → 基金与风格资产 → 归因表 → 滚动暴露 → 复制组合样本外对比 → 局限 → 复现命令。
  最后 `quantman gate check .`。
