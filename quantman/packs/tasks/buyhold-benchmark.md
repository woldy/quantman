---
id: buyhold-benchmark
title: 买入持有招商银行（600036.SH）的 2023 年：回测与研报
domain: equity-timing
needs: [finhack]
gate: required
writes: finhack-project
beginner: true
budget:
  max_turns: 100
  max_backtests: 12
---
研究问题：2023 年全年买入并持有招商银行（600036.SH），相对沪深 300（000300.SH）表现如何？

做法：

1. 用自建 finhack 项目里的 buyhold 策略回测：日线，2023-01-03 至 2023-12-29，初始资金 100 万，
   佣金 0.00025、最小佣金 5、印花税 0.001、滑点 0.001，基准 000300.SH。
   经 `FinhackCLI` 工具或 `quantman finhack --` 执行（不要直接敲 finhack 可执行文件）。
2. 用 `QuantBacktest` 读指标：总收益、年化收益、年化波动、夏普、最大回撤、超额收益、跟踪误差、信息比率。
3. 稳健性：换两个相邻区间（2022 年、2024 年）各跑一次，看结论是不是只在一个区间成立。
4. 研报 `artifacts/buyhold-600036-2023.md`：结论先行 → 方法（参数全部显式写出）→ 结果表 → 稳健性 →
   局限（单一个股、不复权口径对收益的影响等，如实列）→ 复现命令。
5. 写 `attestations.json`，然后 `quantman gate check .`，退出码 0 才算完成。

数字一律取自 `QuantBacktest` 的输出，不凭印象写；回测亏损或没有超额收益就如实写。
