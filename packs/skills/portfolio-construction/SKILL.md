---
name: portfolio-construction
description: 组合构建与风险手册（QuantMan）：均值方差 / 最小方差 / 最大夏普 / 风险平价 / 最大分散 / HRP / Black-Litterman 怎么选、估计误差与走样本外回测、成本、风险指标；做资产配置、组合优化、风险预算研究时使用。
---

# 组合构建与风险

工具：`QuantPortfolio`（命令行 `quantman lab portfolio`）。收益是逐期简单收益的小数；`periods_per_year` 缺省 252；`rf` 年化小数。

## 1. 优化器怎么选

| method | 输入 | 适合 | 注意 |
|---|---|---|---|
| `equal` | — | 基准 | 任何优化器都要跟它比 |
| `min_variance` | 协方差 | 保守配置 | 只用二阶矩，估计误差小 |
| `mean_variance` | 协方差 + 均值、`risk_aversion` | 有可靠均值预测时 | 对均值极其敏感 |
| `max_sharpe` | 协方差 + 均值 + `rf` | 同上 | 非凸，多起点求解；样本外衰减最明显 |
| `risk_parity` | 协方差 | 风险预算 | 等风险贡献；上下限裁剪后不再是严格 ERC |
| `max_diversification` | 协方差 | 分散化 | 最大化加权平均波动 / 组合波动 |
| `hrp` | 协方差 | 相关结构复杂、协方差病态 | 层次聚类 + 递归二分 |
| `black_litterman` | 协方差 + 观点 | 有主观观点 | `Q` 是逐期收益（`q_annual=true` 可按年化给），`P` 是观点矩阵 |

凸问题有 cvxpy 就精确解，没有用 SLSQP 近似（输出里的 `solver` 会写明）。权重上下限 `lb` / `ub`。

## 2. 评价与走样本外

- `optimize` 的 `in_sample` 是用同一段历史算的样本内绩效，**不是预测**。
- `backtest`：`lookback` 估协方差与均值，`rebalance` 按月 / 季 / 年或 N 天，`cost_bps` 是每单位换手的成本；输出策略 / 等权 / 最佳单资产的指标、换手与逐次权重。
- 指标：年化收益（几何）、年化波动、夏普、索提诺、最大回撤、卡玛、VaR / CVaR（历史模拟）、偏度、峰度。
- 风险贡献 `risk_contributions` 加总为 1；`diversification_ratio` 大于 1 才有分散效果。

## 3. 研报里要写的

协方差与均值的估计窗口、是否收缩（本工具不做收缩——协方差病态时用 HRP 或在脚本里先 Ledoit-Wolf）、
权重约束、调仓频率、成本假设、样本外的起止、与等权的逐段对比。结论以样本外为准，样本内只作参考。
