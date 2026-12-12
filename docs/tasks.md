# 给它任务：QuantMan 的任务库

QuantMan 是一个 agent：你给它一项**具体的**量化投研任务，它调工具去做（查数据、跑回测、算因子、写研报），
把可核查的产物留在工作区，最后由**确定性门禁**裁决——引擎说「做完了」不算做完。

## 任务库

```bash
quantman task list                   # 有哪些任务
quantman task show low-vol-factor    # 任务正文（即下发给研究员的任务书）
quantman task run data-health --yolo # 下发
```

| id | 任务 | 需要 | 写入 | 门禁 |
|---|---|---|---|---|
| `data-health` | A 股数据体检：行情覆盖、面板结构、退市股估计、字段可得时点 | finhack、panel | 只读 | 无 |
| `buyhold-benchmark` | 买入持有 600036.SH 的 2023 年：回测、相邻区间稳健性、研报 | finhack | 自建 finhack 项目 | **必须通过** |
| `low-vol-factor` | 低波动异象在 A 股还成立吗：IC / 分层 / 样本内外 / 稳健性 / 独立复核 | panel、分析解释器 | 研究工作区 | **必须通过** |
| `independent-review` | 独立复核工作区里已有的研报（配合 `--workspace <已有工作区>`） | — | 研究工作区 | 无 |
| `account-snapshot` | 账户与持仓快照（unitrader 只读查询） | unitrader | 只读 | 无 |

## 怎么跑

```bash
quantman init                                   # 一次性：建数据根、装任务库与工具包、自建 finhack 项目
quantman doctor                                 # 看环境缺什么（finhack、finhack 服务、带 pandas 的分析解释器）
quantman task run buyhold-benchmark --yolo      # --max-turns 80 可限轮次
echo $?                                         # 0 = 完成（required 任务 = 门禁通过）
```

- **`--yolo`**：引擎默认逐次请求权限才能写文件与执行命令；无人值守要加 `--yolo`。命令行形态下**没有平台策略层兜底**，
  约束来自引擎守则（`$QUANTMAN_HOME/AGENT.md`：只写工作区与自建 finhack 项目、行情只读、不直接敲 finhack、交易只读）。
  事件流落在 `work/stream.jsonl`，事后可审计每一次工具调用。
- **工作区**：每次研究一个目录 `~/.quantman/research/<时间戳-slug>/`——`artifacts/` 交付物、`notes/` 过程记录、
  `work/` 脚本与结果文件（回测运行记录在 `work/finhack_runs/`）。
- **退出码**：研究失败取引擎退出码；标了「门禁：required」的任务在研究跑完后自动执行 `quantman gate check <工作区>`，
  以门禁退出码收口。

## 自己写任务

任务是一个 markdown 文件，放在数据根的 `tasks/` 下（数据根有的话以它为准，否则读仓库 `packs/tasks/`）：

```markdown
---
id: my-factor-check            # 小写字母 / 数字 / 连字符，与文件名一致
title: 一句话标题
needs: [panel, analysis-python]  # 可选：提示这个任务依赖什么
gate: required                 # required = 以 quantman gate check 收口；none = 没有回测与研报数字的任务
writes: workspace              # read-only / workspace（只写研究工作区）/ finhack-project（还会往自建 finhack 项目写策略）
---
研究问题：……（写成一句可以被证伪的话）

做法：
1. …
2. …（要留下哪些产物：artifacts/ 下的研报、notes/ 下的记录、work/ 下的脚本与结果）

完成判据：……；不成立或不显著就如实写。
```

任务书里**写清楚**四件事，agent 才做得好：研究问题（可证伪）、方法约束（口径、区间、样本内外）、
产物（放哪、叫什么）、完成判据（门禁 / 哪些话必须说）。不确定的事要求它标「待确认」而不是猜。

不给任务书也可以直接下发一句话：`quantman research "你的研究问题" --yolo`。

## 设计说明

- **为什么以门禁收口**：agent 的自我评价不可信，退出码才是裁决。门禁是纯标准库的确定性代码：声明齐全、回测按当日有效
  规则版本撮合、股票池含退市股、没有前视写法、研报数字可回溯到回测结果 / 运行参数 / **登记的证据文件**
  （`attestations.json` 的 `evidence`：脚本 → 结果文件 → 研报数字；结果早于脚本即不通过）。
- **为什么只读任务也要 `--yolo`**：引擎执行任何命令都要权限；只读指的是任务不写工作区以外的文件。
- **为什么给 `$QUANTMAN_PYTHON`**：QuantMan 自己的环境不带 pandas；面板分析用 finhack 的解释器（与回测同一套 pandas），
  并且不写字节码缓存——finhack 源码树按约定只读。
