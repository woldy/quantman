---
id: volatility-garch-targeting
title: GARCH 波动率预测与波动率目标策略在沪深 300 上有没有用
domain: volatility
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：沪深 300ETF 的日收益有没有波动率聚集，GARCH(1,1) 的一步预测比 EWMA 和历史窗更准吗；
按预测把仓位缩放到 10% 年化波动的策略，相对不管理能不能改善夏普与回撤？这是检验，不是找证据支持。

数据：`QuantMarketData kline`（market=cn_fund，510300.SH；区间取 2013 年以来全部）落 `work/hs300etf.csv`，含 open/high/low/close。

做法：

1. `QuantVol realized`（window=21）：五种已实现波动率估计，比较它们与 21 日后已实现波动率的相关性，看哪种更贴近。
2. `QuantVol garch`（dist=normal 与 t 各一次）：omega / alpha / beta、持续性、半衰期；alpha+beta 接近 1 说明什么要解释。
   `QuantVol ewma`（lam=0.94）与滚动 21 日方差作对照。
3. `QuantVol har`：HAR-RV 的系数与样本外评价。把三种预测对齐到同一张表（`work/forecasts.csv`：realized、ewma、garch、har），
   `QuantVol evaluate`：MSE / QLIKE / Mincer-Zarnowitz 斜率，两两 Diebold-Mariano。注意评价的是**方差**口径。
4. `QuantVol target_vol`（target=0.10、cap=1.0 与 1.5 两版）：策略与未管理的收益、波动、夏普、最大回撤、平均仓位。
   检查有没有前视：暴露用的是 t−1 日收盘可知的预测。
5. 分年：哪几年目标波动帮忙、哪几年拖累（缓慢上涨的年份会降收益）。

留痕与门禁：

- 脚本与结果落 `work/`，`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（GARCH 用到 t 日收益估出的 t+1 预测；暴露在 t 日收盘按预测定、作用于 t+1）、
  `survivorship`（单一 ETF，说明里保留「退市」二字）、`rule_mode`（「未回测：波动率策略向量化计算，不计交易成本；仓位调整成本另做敏感性」）。
- 研报 `artifacts/volatility-garch-targeting.md`：结论先行 → 数据 → 模型与预测评价表 → 目标波动策略 → 分年 → 局限 → 复现命令。
  最后 `quantman gate check .`。
