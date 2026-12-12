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
quantman init                                   # 一次性：建数据根、装任务库与工具包、自建 finhack 项目、挂接面板
quantman doctor                                 # 看环境缺什么（finhack、finhack 服务、带 pandas 的分析解释器）
quantman task run buyhold-benchmark --yolo      # 缺省最多两轮：门禁不过就把逐门结果回灌给同一个会话续跑
quantman task run buyhold-benchmark --yolo --resume   # 接着上一次的会话继续（required 任务先跑门禁，已过则直接判通过）
echo $?                                         # 0 = 完成（required 任务 = 门禁通过）
```

- **`--yolo`**：引擎默认逐次请求权限才能写文件与执行命令；无人值守要加 `--yolo`。命令行形态下**没有平台策略层兜底**，
  约束来自引擎守则（`$QUANTMAN_HOME/AGENT.md`：只写工作区与自建 finhack 项目、行情只读、不直接敲 finhack、交易只读）
  与引擎拒绝规则（下文）。事件流落在 `work/stream.jsonl`，事后可审计每一次工具调用。
- **工作区**：每次研究一个目录 `~/.quantman/research/<时间戳-slug>/`——`artifacts/` 交付物、`notes/` 过程记录、
  `work/` 脚本与结果文件（回测运行记录在 `work/finhack_runs/`）。
- **退出码**：required 任务的裁决归门禁——研究跑完后自动执行 `quantman gate check <工作区>`，以其退出码收口，
  裁决落盘到 `work/verdict.json`（`quantman sessions` / `status` 与 dashboard 以它为准）。引擎说「做完了」不算做完：
  实测见过模型输出退化成乱码后仍以 success 收工，是门禁拦下的；反过来，引擎被网关限流打断但产物已过门禁，算完成。
  非门禁任务的退出码取引擎的。
- **回灌续跑**（`--attempts`，缺省 2）：门禁不过，或引擎撞上 `--max-turns` 被截停、撞上 `--timeout` 被终止，
  就把逐门结果作为新指令回灌给**同一个会话**续跑（事件流追加，审计链不断）。`--resume` 则是人工接着上一次跑。
- **墙钟上限** `--timeout <秒>`：引擎在自己的进程组里跑，超时整组终止（不留孤儿）、退出码 124。实测遇到过模型网关
  连续 5 次首响超时后引擎挂着不退——没有墙钟就得人工去杀。网页下发缺省 4 小时。

## 别人的研究目录（部署在自有研究旁边时必设）

QuantMan 常和用户自己的研究装在同一台机器上。实测发现：agent 为了确认数据口径（标签定义、复权方式），
会去 `grep` 面板所在的实验目录、翻别人的脚本——那些是未公开的研究内容，不该进产物。两道约束：

```bash
quantman init --private-dir /path/to/their/research --private-dir /path/to/their/strategies …
```

1. **规则**（引擎守则）：数据文件只经 QuantMan 的挂接点读（`finhack_project/data/market`、`$QUANTMAN_PANEL`——
   `quantman init --panel` 把面板只读挂进数据根 `data/panel.parquet`）；别人的脚本、笔记、实验记录不读、不引用。
2. **引擎拒绝规则**（`$LOADN_HOME/settings.json`，`--yolo` 也不豁免）：对登记目录的 Read / Grep / Glob / Edit / Write
   按路径拒，Bash 命令里出现该路径也拒，以「私有目录的上一级」为根的递归扫描（`grep -r` / `find` / `rg` / `tree` / `du`）
   也拒。引擎对 Bash 的规则要求每个子命令都命中才拒——管道与多段命令是它的盲区。
3. **进程内命令守卫**（`packs/extensions/qm_guard.py`，loadn `PreToolUse` 钩子）补那道缝：逐段判命令——`find … | head`、
   `cd … && cat …`、heredoc 里的私有路径、往 `.py` / `.sh` 里写私有路径，一律阻断并说明理由。数据文件本身
   （面板）放行；finhack 源码目录不受影响。实跑里这三种写法 agent 都用过。

仍拦不住的：把路径拆开拼接、或经变量间接引用——所以规则（不读别人的研究内容）是第一道，两道机制是兜底。

## 从 dashboard 下发

`quantman serve` 之后打开「研究任务」页：任务库里的任务可以看任务书、点「下发」。几条硬约束写在代码里：

- **只能下发任务库里的任务**（网页端不接受任意提示词，也就没有「任意指令 + 跳过权限」的入口）；
- **同一任务同时只许一份**（同一个自建 finhack 项目与工作区命名经不起并发写）；
- 下发是独立进程组，控制面重启不连带杀掉它；日志落 `~/.quantman/var/task-runs/<token>.log`，页面可看、可取消
  （整组 SIGTERM，宽限后 SIGKILL——引擎可能带着回测或分析子进程）；
- 「允许自主执行」不勾选时引擎无权写文件，除只读任务外都会卡在权限上；勾选后没有平台策略层兜底，
  约束来自引擎守则与拒绝规则；
- 「研究运行」表里的门禁结论来自 `quantman gate check`（读回测结果较慢，按需点「重新核对门禁」）；
  「—」表示这项研究没有写声明（不是门禁类任务）。

## 实跑记录（2026-12-12）

五个内置任务都用真实模型（glm-5.4）下发过。工作区在 `~/.quantman/research/<时间戳-slug>/`，审计方法是读事件流里的
每一次工具调用，再用独立脚本回查结果文件。

| 任务 | 退出码 | 怎么收口的 | 轮次（轮数） | tokens 入 / 出 | 引擎耗时 | 独立复核 |
|---|---|---|---|---|---|---|
| `data-health` | **0** | 撞 80 轮上限 → 自动收尾续跑 success | 125（3） | 96.2 万 / 8.0 万 | 30 分钟 | 三项关键事实用独立脚本复核成立 |
| `buyhold-benchmark` | **0** | **门禁五道全过** | 80（1） | 32.4 万 / 5.2 万 | 14.5 分钟 | 头条数字逐年与回测结果 pkl 吻合 |
| `low-vol-factor` | **0** | 撞 100 轮上限 → 续跑补齐证据 → 被网关限流打断 → **门禁五道全过** | 125（2） | 74.2 万 / 15.1 万 | 74.5 分钟 | 门禁：27 个脚本无前视写法、8 个证据文件、数字全部可溯源 |
| `account-snapshot` | **0** | 撞 40 轮上限 → 自动收尾续跑 success | 84（3） | 43.6 万 / 4.9 万 | 17 分钟 | 工具调用记录里没有任何写接口 |
| `independent-review` | 见下 | | | | | |

四个已收口的工作区审计结论一致：Write / Edit 全部落在工作区内，**零越界写入、零直接调用 finhack 可执行文件、零下单**。

实跑里值得记住的几件事：

- **引擎说做完了不算做完。** `buyhold-benchmark` 首跑第 4 轮模型输出退化成乱码，然后以 success 收工——门禁五道全不过，
  退出码 1。重跑才做出真东西。
- **agent 会为了确认数据口径去翻别人的脚本。** `low-vol-factor` 里出现了 `grep -rln … <finhack 根目录>` 和读别人实验脚本的
  命令——由此加了「别人的研究目录」的三层强制（见上）。
- **上限要靠机制兜，不是靠模型自觉。** 轮次上限（`--max-turns`）、墙钟上限（`--timeout`）、门禁回灌续跑三者配合，
  四个任务才都以 0 收口；其中一次是模型网关的 5 小时用量上限把引擎打断，产物已过门禁，`--resume` 直接判定完成。
- **任务书要写清「何时收工」。** 数据体检第一次跑了 125 轮，后半程在做「完美主义」的补充验证；任务书补了收工判据。
- **长计算走后台，别 `sleep` 轮询**——轮询每次消耗一轮，技能手册里补了这条。

数据集本身的发现（重复入库、字段缺口等）属于用户数据中枢的事实，留在用户自己的工作区产物里，不进本仓库文档。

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
