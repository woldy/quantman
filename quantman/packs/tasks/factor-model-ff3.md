---
id: factor-model-ff3
title: A 股三因子（市场 / 规模 / 价值）2015 年以来的构建与检验
domain: equity-factor
needs: [market, analysis-python, panel]
gate: required
writes: workspace
---
研究问题：在 A 股上按 Fama-French 的 2×3 分组自己构建规模（SMB）与价值（HML）因子，2015 年以来它们的溢价有多大、
统计上显不显著；时序回归里常见风格组合的 alpha 加进三因子后还剩多少。这是检验，不是找证据支持。

数据与工具：`QuantAssetPricing`——`factors_build` 用 `panel: {start: "2014-06-01", end: <面板最后一个月>}`（含退市股，
自动算市值、账面市值比与动量；前一年数据用于动量回看），`specs=["SMB","HML","MOM"]`、`rebalance="M"`、`weight="vw"`，
因子落 `work/factors.csv`。

做法：

1. 因子构建后看输出 `summary`：年化均值、波动、t 值、夏普；再看分年收益（自己从因子文件汇总）。
2. 用指数收益做被解释资产（`QuantMarketData kline` market=cn_index，代码如 000300.SH、000905.SH、000985.SH、399006.SZ，
   取收盘价算日收益），`regress` 跑三因子 + 动量（Carhart 四因子）：alpha（年化）、beta、Newey-West t 值、R²。
3. 自己在面板上按单一特征分组（规模 5 组、PB 5 组、过去 12-1 动量 5 组，每期末按市值加权、次月起持有）构造 5 个多空组合，
   跑同样的时序回归：看哪些异象被三因子吸收、哪些还有 alpha。
4. 稳健性：`weight="ew"` 重跑；因子构建 `rebalance="J"`（FF 的 6 月调仓）重跑；样本分 2015–2019 与 2020 至今两段。
   多个 alpha 同时检验时做 BH 校正，给出校正前后的结论。

留痕与门禁：

- 脚本与结果落 `work/`，`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（特征用上期末的值、次月起持有；面板的时间戳与对齐方式）、
  `survivorship`（面板含退市股；退市当日收益记 0 是偏差来源）、`rule_mode`（「未回测：因子构建与回归由 QuantMan 数值栈计算」）。
- 研报 `artifacts/factor-model-ff3.md`：结论先行 → 构建规则（2×3、加权、调仓）→ 因子统计 → 指数与组合回归表 →
  稳健性与多重检验 → 局限 → 复现命令。最后 `quantman gate check .`。
