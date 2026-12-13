---
id: option-iv-surface
title: 50ETF 期权隐含波动率的期限结构、微笑与偏斜
domain: options
needs: [market, analysis-python, options-data]
gate: required
writes: workspace
---
研究问题：上证 50ETF 期权的隐含波动率长什么样——平值隐含波动率的水平与期限结构（近月 vs 远月）、
同一到期月内的微笑 / 偏斜（虚值认沽比虚值认购贵多少）、随时间怎么变（恐慌时升到哪、平平时落到哪）。
这是描述性研究，不做策略。

数据与工具：

1. `QuantOptions` 的 `status` 看数据根里已采集的交易所与日期范围；`chain`（exchange=SSE、underlying=510050、
   start/end 取覆盖范围里完整的一段时间，至少两年、含 2024 年 2 月与 2024 年 9–10 月两段大波动）落盘期权链：
   标的收盘价、剩余期限 T、隐含波动率 iv、`iv_status`。无风险利率 `r` 显式给（如 0.02）并写明是假设。
2. 只用 `iv_status == "ok"` 的合约。深度实值 / 虚值合约的隐含波动率贴边界，没有信息量。

分析（自己用 `$QUANTMAN_PYTHON` 写脚本，落 `work/`，结果落 `work/*.json`）：

- **平值期限结构**：每个交易日、每个到期月取虚实度绝对值最小的认购与认沽，IV 取两者均值；汇总各到期月的时序均值与分位。
- **微笑 / 偏斜**：按剩余期限把合约分成近月（15–35 天）与远月（60 天以上）两组，行权价相对标的的虚实度分 7 档
  （≤ −8%、−8%~−4%、−4%~−1%、−1%~1%、1%~4%、4%~8%、>8%），每档取认购认沽 IV 均值；给 25Δ风险逆转指标（虚值认沽 IV − 虚值认购 IV）。
- **时间序列**：近月平值 IV 与标的 20 日已实现波动率（`QuantVol realized`）画在同一张图上；标出 IV 最高的 10 天与标的当月涨跌幅。
- **合理性核对**：用 `QuantPricing` 的 `implied_vol` 独立反解三行（近平值、深实、深虚）与 chain 的 iv 对比，误差应在 1e-4 量级。

留痕与门禁：

- 脚本落 `work/`，结果落 `work/*.json`，`attestations.json` 的 `evidence` 登记「脚本 → 结果文件」。
- `attestations.json` 三项声明：`lookahead`（只用当日及以前的收盘价；不做预测）、`survivorship`（只研究 50ETF 一个标的，
  说明里保留「退市」二字并写明不涉及股票池）、`rule_mode`（「未回测：描述性统计，无交易」）。
- 研报 `artifacts/option-iv-surface.md`：结论先行 → 数据与口径（利率假设、ACT/365、IV 的状态分布）→ 结果表 → 两段大波动期的对比
  → 局限（tushare 的 SSE 日线只覆盖部分合约、收盘价成交假设、未计分红）→ 复现命令。最后 `quantman gate check .`。
