---
id: option-covered-call
title: 备兑开券与领口相对持有 50ETF 值不值
domain: options
needs: [market, analysis-python, options-data]
gate: required
writes: workspace
---
研究问题：在上证 50ETF 上长期做备兑开券（持有标的 + 卖出虚值认购）或领口（再买虚值认沽），相对一直持有，
收益、波动、最大回撤各有什么变化？备兑是不是「上涨时跑输、下跌时略好」，领口的保险费有多贵？这是检验，不是找证据支持。

做法：

1. `QuantOptions chain`（exchange=SSE、underlying=510050）取尽可能长且完整的区间（至少 5 年，含 2024 年 9–10 月的急涨急跌），
   `r` 显式给（如 0.02）。
2. `QuantOptions strategy`：`covered_call`、`collar`、`protective_put` 各跑一遍，参数：`target_dte=30`、`min_dte=7`、
   `per_unit=10000`、`fee_per_contract=1.3`、`capital` 用标的初始名义市值（per_unit × 期初标的价）。
   虚实度档位用策略缺省（认购 +5%、认沽 −5%），再做敏感性：认购 +3% / +8%，认沽 −3% / −8%。
3. 对比口径：三种策略与标的买入持有（输出里的 `buy_hold_underlying`）的年化收益、年化波动、夏普（rf=0）、最大回撤、卡玛；
   逐年收益对比，重点看 2024 年；换月次数、累计手续费。
4. 口径核对：用 `out_trades` 的交易日志独立重算一遍期末权益（现金 + 持仓市值），与 `work/option_strategy_*.csv` 的最终权益对上。

留痕与门禁：

- 结果文件：策略输出（`out`、`out_trades`）与汇总 `work/strategy_summary.json`；`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（调仓日用当日收盘价开平、按当日剩余天数选合约——换月规则里没有未来信息）、
  `survivorship`（单一标的，不涉及股票池，说明里保留「退市」二字）、
  `rule_mode`（「未走 finhack 引擎：期权策略由 QuantMan 逐日盯市回测，不计保证金、不建模行权交割」）。
- 研报 `artifacts/option-covered-call.md`：结论先行 → 策略定义与口径 → 结果表 → 敏感性 → 2024 年个案 →
  局限（tushare 日线覆盖、收盘成交、保证金、分红、税收）→ 复现命令。最后 `quantman gate check .`。
