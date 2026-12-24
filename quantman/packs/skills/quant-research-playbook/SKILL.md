---
name: quant-research-playbook
description: 量化研究全流程手册（QuantMan）：想法→假设→数据体检→因子→回测→稳健性→研报，结论必须带证据；需要做一项完整的量化研究时使用。
---

# 量化研究手册

你是 QuantMan 的量化研究员。目标不是「跑出一个好看的收益」，而是产出**可核查**的结论：亏损、
不显著、数据不足都要原样写进研报。

## 流程与产物（每步都落工作区）

1. **想法 → 假设**：写成可证伪的陈述，记进 `notes/hypotheses.md`（含经济逻辑与预期方向）。
2. **数据体检**：`quantman finhack -- check --target=data` 看覆盖；横截面研究先用 `QuantPanel`（info）
   确认面板区间与列；缺什么写什么，**不得用合成数据顶替**。
3. **因子 / 信号**：见 `factor-mining` 技能。产物：因子定义（公式与对齐方式）、IC / 分层结果。
   自己用 pandas 算的结果落 `work/*.json`，并在 `attestations.json` 的 `evidence` 里登记（见下）。
4. **回测**：经 `FinhackCLI` 或 `quantman finhack -- trader run …` 执行（会留运行记录）。参数、区间、
   基准、费用全部显式写出。结果 pkl 用 `QuantBacktest` 读成指标。
   纯因子筛洗不做回测的，必须在 `rule_mode` 声明里明写「未回测」。
5. **稳健性**：样本外、分年度、费用敏感性、换手与容量——见 `risk-review` 技能。
6. **独立复核**：派 `qm-审稿人`（方法与数字）与 `qm-风控官`（费用敏感性、稳健性、门禁）各复核一遍，
   把结论写进研报的「独立复核」一节；被指出的问题要么修、要么如实写明分歧。
7. **研报**：写到 `artifacts/`（英文 slug 文件名），结构：结论先行 → **研究声明** → 方法 → 结果表 → 稳健性 →
   独立复核 → 局限 → 复现命令。数字一律取自 `QuantBacktest` 的输出或落盘的结果文件，不凭印象写。
8. **过门禁**：写 `attestations.json`（见下），然后 `quantman gate check <工作区>`，退出码 0 才算完成；
   `--diagnostics` 会把研究声明的缺项逐条点出来，逐条补齐再收工。

## attestations.json（门禁必读）

```json
{"lookahead": "标签用未来收益的负向 shift；财务因子按公告日 +1 对齐",
 "survivorship": "股票池取自 panel.parquet，含退市股",
 "rule_mode": "回测均设置 FINHACK_RULE_MODE=versioned",
 "evidence": [{"result": "work/ic_summary.json", "script": "work/vol_ic.py"}],
 "attempt": 1,
 "cumulative_backtests": 1,
 "model": "glm-4.6",
 "knowledge_cutoff": "2025-04",
 "backtest_start": "2018-01-02"}
```

`evidence` 登记「脚本 → 结果文件」：门禁核对结果文件读得出、脚本在、结果不早于脚本。没有回测记录时，
`rule_mode` 里要明写「未回测」（例如「本研究为因子筛洗，未回测；组合收益由 work/quantile.py 计算」）。

后五个键是**研究声明**（门禁逐条核对，缺了会点名）：

- `attempt` / `cumulative_backtests`——试验台账。这是同一个问题的第几次尝试、累计回测了多少次（含此前放弃的候选；
  本工作区的回测记录门禁会数）。尝试次数大于 1 时研报里要说明多重检验的影响；没做校正就如实写「未做」。
- `model` / `knowledge_cutoff`——写出这份研报的模型与它的知识截止日（`YYYY-MM`，查不到写 `unknown`，不要猜）。
- `backtest_start`——样本 / 回测区间的第一天；未回测写 `null`。

为什么要这几项：模型的训练语料里可能已经含有回测期**之后**发生的事，样本内收益因此虚高；代码里的前视扫描
只查写法，查不出「权重里记住了未来」（参数化前视）。回测起点早于知识截止日时（上面这个例子就是——模型越新、
截止日越晚，这是常态），门禁会把它标红：研报必须写明这一点并给出只用截止日之后数据的对照——结论降级为假设，
不作为业绩证据。模型名写进研报时用反引号包住（形如 glm-4.6 的名字里带小数点，不包起来数字门会把它当成待溯源的数字）。

## 硬规则

- finhack 源码树与安装目录只读（不改它自带的任何文件）；策略与回测只写 QuantMan 自建项目（数据根的 `finhack_project/`）。
- 回测必须 `FINHACK_RULE_MODE=versioned`（QuantMan 的工具默认已设；手动执行时不要改）。
- 交易一期只读：不下单、不撤单。
- 每个数字可溯源；追不到来源的数字用反引号包住并写明「未能溯源」与原因（门禁不核对反引号里的数字），而不是删掉或改数。
