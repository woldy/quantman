---
name: derivatives-pricing
description: 期权与固收定价手册（QuantMan）：欧式 / 美式 / Heston / 蒙特卡洛定价、希腊字母、隐含波动率与曲面、SABR、债券久期与收益率曲线、期权策略回测口径；做期权、可转债条款、债券、利率这类衍生品研究时使用。
---

# 衍生品与固收定价

工具入口：研究员用 `QuantPricing`（定价）与 `QuantOptions`（期权行情 / 期权链 / 策略回测）；
数字员工与脚本用 `quantman lab pricing --json '{…}'` / `quantman lab options --json '{…}'`。
所有利率、波动率都是**小数**；`T` 是年化期限（或给 `valuation` + `expiry` 两个日期，按 ACT/365 折算）。

## 1. 期权定价怎么选引擎

| 要算什么 | 参数 | 说明 |
|---|---|---|
| 欧式闭式解 + 希腊字母 | `model=bs, engine=python` | Black-Scholes-Merton（含分红率 q）；vega / rho 按 1 单位，theta 按年 |
| 美式 | `style=american, model=binomial` 或 `engine=quantlib` | 二项树 CRR（python）或 Barone-Adesi-Whaley 近似（QL，不提供希腊字母） |
| 随机波动率 | `model=heston, engine=quantlib` | 需给 v0 / kappa / theta / rho / nu，且满足 Feller 条件，否则如实报错 |
| 路径依赖 / 校验 | `model=mc` | 几何布朗运动、对偶变量，带标准误；固定 `seed` 可复现 |
| 实值 / 虚值、分红 | `S, K, r, q, sigma, kind=call|put` | ETF 期权 q 取 0 时要在研报里写明；指数期权可用远期隐含反推 |

两套引擎的欧式结果一致到 1e-9（同一期限下）。QuantLib 按日历把期限取整到天——输出里有 `T_used`，对比时以它为准。

## 2. 隐含波动率

- 单个合约：`implied_vol`（price、S、K、T、r、q、kind）。价格越出无套利区间返回 `nan` 并说明原因（买卖价差、停牌、合约单位、分红假设）。
- 整张链：`QuantOptions chain` 把标的收盘价、剩余期限、隐含波动率拼好；`iv_status` 有六种——`ok` 才是真解，
  `贴无套利边界（取端点值）` 是深度实值 / 虚值合约（时间价值小于半个最小价位），别拿它们画微笑；`低于无套利下界` 多半是数据问题。
- 容差：期权价按最小变动价位报价（ETF 期权 0.0001），边界判断容差取「半个价位 + 标的报价舍入」，别把四舍五入当套利。
- 微笑 / 偏斜：按行权价相对标的的虚实度分档；期限结构按到期月。SABR 标定：`sabr`（F、K、T、iv；`beta` 固定为 1 即对数正态）。

## 3. 期权策略回测的口径（`QuantOptions strategy`）

- 每个调仓日按「剩余自然日最接近 `target_dte` 的到期月」选合约，再按行权价相对标的的虚实度选腿；持有到期前 `min_dte` 天换月。
- 逐日盯市用收盘价；ETF 期权合约单位 10000；手续费按张双边；**不建模保证金、行权交割与股票佣金**——研报的局限里必须写。
- 资金基数：持有标的的策略用标的名义市值；含卖方的策略用「名义 × 15%」当保证金代理；纯买方用首笔权利金。建议显式传 `capital`。
- 记账恒等式：权益 = 资金基数 + 账户权益 − 首日账户权益；交易日志（`out_trades`）可逐笔重算现金。

## 4. 债券与曲线

- `bond`：`settlement`、`maturity`、`coupon`（年票息率小数）、`frequency`、`face`，`ytm` 与 `price` 二选一 → 价格 / 到期收益率 / 修正久期 / 凸性 / 应计息。
  python 引擎按 ACT/365 + 到期日付息复利；QuantLib 引擎用中国日历的日程（付息日遇假期顺延）。
- `curve`：`points=[[年限, 利率]…]`。`bootstrap` 把输入当平价（短端单利、长端年付息）解零息率；`nelson_siegel` / `svensson` 把输入当零息率做参数拟合；
  输出零息 / 6 个月远期 / 贴现因子，`compounding` 可切换连续 / 年 / 半年。输入是哪种利率必须在研报里写清。
- 数据（数据中枢 sqlite，单位 %，列名很省——用之前先核对口径）：
  - `econo_us_tycr`：美债**名义**收益率曲线，m1 / m2 / m3 / m6 / y1 / y2 / y3 / y5 / y7 / y10 / y20 / y30——拟合曲线用它；
  - `econo_us_trycr`：美债**实际利率**（TIPS）曲线，只有 y5–y30——与名义相差约一个通胀预期，不能混进同一条曲线；
  - `econo_us_tbr`：国库券 4 周–52 周的贴现率（`*_bd`）与等效收益率（`*_ce`），用 `*_ce` 与曲线口径一致；
  - `econo_us_tltr` / `econo_us_trltr`：长期国债利率与实际利率的月度均值，只作交叉核对；
  - 国内：`econo_shibor` / `econo_shibor_lpr` / `econo_gz_index`。
  **开工先做口径核对**：取几个日期的关键期限与公开历史对一遍（如美债 10 年期 2022-02-28 约 1.97%），对不上就停下来。

## 5. 研报里必须写清的口径

执行价与成交假设、利率与分红假设、合约单位、年化天数（自然日 / 交易日）、是否含手续费与滑点、是否计保证金、样本期与数据源。
`attestations.json` 的 `rule_mode` 里明写「期权策略回测由 QuantMan 逐日盯市，未走 finhack 引擎，不适用 FINHACK_RULE_MODE」。
