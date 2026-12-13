---
id: yield-curve-ns
title: 美债收益率曲线的 Nelson-Siegel 拟合与关键期限的久期风险
needs: [market, analysis-python]
gate: required
writes: workspace
---
研究问题：数据中枢里的美债短端（4 周–52 周）与中长端（5–30 年）利率，能不能用 Nelson-Siegel / Svensson 拟合好；
曲线形态（水平、斜率、曲率）在 2022 年加息与 2024 年降息期间怎么变；一支 10 年期国债在曲线平行上移 100bp 时按久期 / 凸性估算的损失
与逐现金流贴现差多少。

数据：`QuantMarketData table`——`econo_us_tbr`（`w4_ce` … `w52_ce` 是等效收益率，期限 1/12、2/12、3/12、6/12、1 年）、
`econo_us_trycr`（y5、y7、y10、y20、y30）。1–5 年之间的期限库里没有——这是一个已知缺口，写进局限，不要编造中间期限。

做法：

1. 每月取一个交易日（月末），把 10 个期限点喂给 `QuantPricing curve`：`model=nelson_siegel` 与 `svensson`，看 rmse 与 max_fit_error；
   `bootstrap` 把输入当平价利率解零息率做对照，讨论「输入是哪种利率」对结论的影响。
2. 水平（10 年零息）、斜率（10 年 − 1 年）、曲率（Svensson 的 hump 参数）的时序；标出 2022-03 至 2023-07（加息）与 2024-09 之后（降息）。
3. `QuantPricing bond`：票息 4.5%、半年付息的 10 年期国债，分别按当月曲线的 10 年零息利率与整条曲线贴现两种方式估值；
   再把整条曲线上移 100bp 重算，比较「久期 + 凸性近似」与「逐现金流重贴现」的损失差。
4. 独立复算：自己按 NS 公式重算拟合曲线在 10 年点的值，与工具输出对上（误差 <1e-6）。

留痕与门禁：

- 脚本与结果落 `work/`，`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（描述性分析，不涉及信号）、`survivorship`（不涉及股票池，说明里保留「退市」二字）、
  `rule_mode`（「未回测：曲线拟合与债券估值」）。
- 研报 `artifacts/yield-curve-ns.md`：结论先行 → 数据与期限缺口 → 拟合结果 → 形态时序 → 债券估值对比 → 局限 → 复现命令。
  最后 `quantman gate check .`。
