# 命令行参考

`quantman --help` 列出全部子命令，`quantman <命令> --help` 看某个命令的全部参数。这一页把它们摆在一起，方便查找：
先是按用途的索引（手写），后面是完整的命令树（由 `scripts/gen_cli_reference.py` 从命令行入口生成——改了命令就重新生成，不靠手抄）。
参数背后的用法、示例与坑在各专题文档里，索引表的最后一列指向它们。

## 按用途找命令

| 你想做什么 | 命令 | 详见 |
|---|---|---|
| 初始化数据根、体检、启动 | `quantman init`、`quantman doctor`、`quantman serve`（`web` 是它不带参数的别名） | [安装与排错](install.md)、[部署](deploy.md) |
| 配模型端点；多个端点排队、被限流时换端点 | `quantman model …` | [模型端点配置](llm.md) |
| 跑一次研究、下发任务书、看跑过什么与花了多少 | `quantman research`、`quantman task …`、`quantman sessions` / `cost` / `status` | [给它任务](tasks.md) |
| 门禁裁决、复核证据有没有被动过、现在封存 | `quantman gate check` / `verify` / `seal` | [给它任务](tasks.md)、[研究基准](bench.md) |
| 期权与开源行情、数据体检 | `quantman data …` | [多品种研究](multi-asset.md) |
| 定价、资产定价、组合、波动率、期权 | `quantman lab …` | [多品种研究](multi-asset.md) |
| 归档、导出、清理研究工作区 | `quantman archive …` | 下文命令树 |
| 检索文件、看各区域占用、删除进回收站、恢复、清掉回收站条目、把文件放进数据区 | `quantman files list` / `usage` / `delete` / `restore` / `purge` / `trash` / `import` | [数据与文件管理](data.md) |
| 教训库：看、采纳、驳回 | `quantman lesson …` | 下文命令树 |
| 一次研究的上下文构成 | `quantman ctx` | 下文命令树 |
| 接自己的命令行 / 脚本 / HTTP 接口 | `quantman tools list` / `doctor` / `custom` | [自定义工具](custom-tools.md)、[工具接入](tool-integration.md) |
| 给 Claude Code / Cursor / 自己的 agent 用 | `quantman mcp` | [作为 MCP 服务](mcp.md) |
| 换模型、改技能之后看结论有没有变差 | `quantman bench …` | [研究基准](bench.md) |
| 外部工具与许可证体检 | `quantman tools doctor` | [开源金融工具](libraries.md) |
| 示例数据 | `quantman demo seed` | [部署](deploy.md) |
| 带守卫地执行一条 finhack 命令、透传引擎 | `quantman finhack -- …`、`quantman helmopc -- …`（别名 `loadn`） | [finhack 环境](finhack-environment.md) |

## 通用约定

- `--home <数据根>`：多数子命令都接受，缺省 `~/.quantman`（环境变量 `QUANTMAN_HOME`）。下文命令树顶部的统计写着有多少个命令接受它。
- `--json`：带这个开关的命令输出 JSON，便于脚本处理。例外：`quantman lab` 的 `--json` 是**参数**（配方参数的 JSON 对象，必须带值），
  不是输出开关——`lab` 的输出本来就是 JSON；参数写在文件里用 `--params-file`。各配方认哪些参数见各自的文档，示例里的
  `{"action":"price",…}` 只对 `pricing` 配方成立。
- 密钥：模型密钥用 `--api-key-stdin` 或 `--api-key-env <变量名>` 给，不进 shell 历史；交互终端里什么都不给时会问一次（不回显）。带了 `--api-key-stdin` 而标准输入读到空行（或什么都没喂）会报错退出（`2`），配置不动；显式给了 `--api-key` 而只有空白同样报错退出。
- 退出码：`0` 成功；`1` 没做成、但不是用法问题——体检有必需项不过、门禁不通过、研究没跑完、文件没删成、finhack 命令被守卫拒绝，
  以及 `bench report`（带不带 `--history` 都一样）/ `model show` / `model endpoints`（端点池是空的）这类「还没有结果 / 还没配置」；
  `2` 用法错误、取值不对（如 `lesson list --status` 给了词表外的值）、找不到对象（没有这个任务 / 数据集 / 工作区 / 回收站条目）、
  环境没到位（没配模型端点、数据根不存在、没装 finhack）。`task run` 另有 `3`（停下来等你回答）、
  `4`（端点都在冷却且指定了 `--no-wait-endpoints`）、`5`（token 预算用完）、`6`（同一任务已有一份在跑）、`124`（墙钟超时）——含义见[给它任务](tasks.md)；
  `research` 的墙钟超时同样是 `124`、模型输出退化（乱码 / 空转收工）是 `6`。尚未并入口径的两处：`lesson` 找不到教训仍是 `1`，
  `data job history` 对不存在的任务仍按「还没跑过」退出码 `0`。
- `web` 只等于**不带参数**的 `serve`：它不认 `serve` 的 `--home` / `--host` / `--port`（带了会报 unrecognized arguments）。要传参数用 `quantman serve`。
- `quantman research --resume <会话 id>`：续跑已有会话时想法仍要给（这一轮接着做什么），缺省会**另起一个工作区**（`research/<时间戳>-<新想法>`），
  上一轮工作区里的产物不在里面；要回到原来的目录，加 `--workspace <原工作区>`。
- `quantman task run --request <文件>`：请求文件是 JSON 对象，任务 id 的键名是 `task_id`（必填），不是 `id`；其余可选键见命令树里 `--request` 的说明。
- `quantman task show <id>` 打印的是任务书本身；运行时按领域附进去的已采纳教训不在里面（`quantman lesson list` 看）。

## 命令树

<!-- cli:auto-start -->

<!-- 由 scripts/gen_cli_reference.py 从 quantman.cli.build_parser() 生成：不要手改这一段。 -->

24 个子命令、82 个命令节点；其中 63 个接受 `--home <数据根>`。每个命令的帮助原文如下，选项只列名字与一句话说明。

### `doctor`

环境体检（只读：模型端点 / 引擎 / 白标缝 / finhack / finhack server）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）：finhack 路径与服务地址读它的 config.yaml |
| `--json` | 输出 JSON |
| `--online` | 顺带真打一次模型端点（GET /models，6 秒超时；缺省只查配置，离线可跑） |
| `--finhack-bin <finhack_bin>` | finhack 可执行文件路径（缺省读数据根配置，再缺省自动探测） |
| `--finhack-server <finhack_server>` | finhack HTTP 服务地址（这个选项 > 环境变量 QUANTMAN_FINHACK_SERVER > 数据根 config.yaml 的 quantman.finhack_server > 缺省 127.0.0.1:5000；体检只探测，不发请求以外的任何东西） |

### `init`

建数据根、写配置、安装工具包、自建 finhack 项目（幂等）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根（缺省 QUANTMAN_HOME 或 ~/.quantman） |
| `--port <port>` | dashboard 端口（缺省 8793） |
| `--finhack-bin <finhack_bin>` | finhack 可执行文件路径（缺省自动探测） |
| `--finhack-server <finhack_server>` | finhack HTTP 服务地址（写进 config.yaml 的 quantman.finhack_server；不给就用缺省 127.0.0.1:5000） |
| `--finhack-market <finhack_market>` | 只读挂接的行情目录（不传就不挂；没有数据中枢时行情走开源数据 fetch-open） |
| `--force` | 重写 config.yaml |
| `--skip-finhack` | 不创建 finhack 项目 |
| `--panel <panel>` | A 股面板 parquet（只读挂进数据根 data/panel.parquet；不传就不挂） |
| `--private-dir <private_dir>` | 别人的研究目录：agent 不读其脚本与笔记（引擎拒绝规则，--yolo 也不豁免；可重复传） |

### `serve`

启动 dashboard 与控制面（阻塞）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根（缺省 QUANTMAN_HOME 或 ~/.quantman） |
| `--host <host>` | 监听地址（不给取 config.yaml 的 server.host）；设 0.0.0.0 可从别的机器访问，非回环来源要访问令牌 |
| `--port <port>` | 端口（缺省取 config.yaml） |

### `research`

以 HelmOPC 引擎跑一次研究（终端流式输出）

位置参数：`<idea>`（研究想法，例如 "检验低波动因子在 A 股 2023 年的表现"）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根（缺省 QUANTMAN_HOME 或 ~/.quantman） |
| `--provider <provider>` | HELMOPC_PROVIDER（测试用 fake；缺省沿用环境） |
| `--model <model>` | 模型（可填档位别名 sonnet/opus/haiku） |
| `--max-turns <max_turns>` | 最大轮次 |
| `--session-id <session_id>` | 指定会话 id（缺省新建） |
| `--resume <resume>` | 续跑已有会话：<会话 id>。想法仍要给（这一轮接着做什么）；缺省另起一个工作区，要回到原来的目录加 --workspace <原工作区> |
| `--workspace <workspace>` | 指定工作区目录（缺省 <数据根>/research/<时间戳-slug>） |
| `--yolo` | 跳过引擎权限确认（没有平台策略层兜底，后果自负） |
| `--no-grind` | 关闭引擎完工自检（缺省开：模型以纯文本收工前核对任务里提到的产物是否真的存在） |
| `--timeout <timeout>` | 墙钟上限（秒）：超时终止引擎进程组，退出码 124，可 --resume 续跑 |
| `--task-timeout <task_timeout>` | 研究员派出的单个子代理（审稿人 / 风控官 / 调研员）的上限（秒）：到点被掐、成果不回传；不给走引擎缺省（3600 或环境变量 HELMOPC_TASK_TIMEOUT_S） |

### `task`

内置的量化投研任务库：list / show / run

子命令：

| 子命令 | 说明 |
|---|---|
| `list` | 列出任务库里的任务 |
| `run` | 下发任务：以任务正文跑一次研究（旗标同 research） |
| `show` | 打印任务正文（即任务书；不含运行时按领域附进去的已采纳教训——那些看 quantman lesson list） |

#### `task list`

列出任务库里的任务

| 选项 | 说明 |
|---|---|
| `--track <track>` | 按路径筛：beginner = 新手精选（五个任务，从数据体检到一次完整回测） |
| `--no-finhack` | 只列不需要外部 finhack 环境的任务（能不能跑还看数据：面板 / 期权库要自备，见 --data open） |
| `--data <data>` | 按数据依赖筛：open = 只列有开源行情就能跑的任务（quantman data fetch-open 拉日线即可，不需要面板 / 期权库 / 账户网关 / finhack） |
| `--home <home>` | 数据根（任务库在其 tasks/ 下，可自行增删改） |

#### `task show`

打印任务正文（即任务书；不含运行时按领域附进去的已采纳教训——那些看 quantman lesson list）

位置参数：`<id>`（任务 id）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `task run`

下发任务：以任务正文跑一次研究（旗标同 research）

位置参数：`<id>`（任务 id（给了 --request 时可省：id 在请求文件里））

| 选项 | 说明 |
|---|---|
| `--request <request>` | 下发端写的请求文件（JSON）：任务 id 与参数都在里面——网页 / MCP 下发时用。不带值时路径取自环境变量 QUANTMAN_LAUNCH_REQUEST；用户写的补充要求不进命令行参数。文件里的键：task_id（必填）、yolo / resume / max_turns / attempts / timeout / provider / note（可选） |
| `--home <home>` | 数据根 |
| `--provider <provider>` | HELMOPC_PROVIDER（测试用 fake；缺省沿用环境） |
| `--model <model>` | 模型（可填档位别名 sonnet/opus/haiku） |
| `--max-turns <max_turns>` | 最大轮次 |
| `--workspace <workspace>` | 指定工作区目录（缺省 <数据根>/research/<时间戳-slug>） |
| `--yolo` | 跳过引擎权限确认（会写文件的任务必须加；没有平台策略层兜底，后果自负） |
| `--no-grind` | 关闭引擎完工自检（缺省开） |
| `--attempts <attempts>` | 最多跑几轮（缺省：任务书 budget.max_resumes + 1；任务书没写就 2 轮——未通过就把逐门结果回灌给同一个会话续跑） |
| `--resume` | 接着这个任务最近一次的工作区与会话继续（required 任务先跑门禁，不过就把结果回灌；研究员停下来问人时，用它带上 --note 回答） |
| `--note <note>` | 给研究员的补充要求：续跑时这一轮按它来；首次下发时追加在任务书后面 |
| `--timeout <timeout>` | 每轮的墙钟上限（秒）：超时终止引擎进程组并按未完成处理 |
| `--task-timeout <task_timeout>` | 单个子代理的上限（秒）：到点被掐、成果不回传；不给走引擎缺省（3600 或环境变量 HELMOPC_TASK_TIMEOUT_S）。缺省取任务书 budget.task_timeout_s |
| `--no-wait-endpoints` | 端点池里的端点都在限流冷却时不等待，直接以退出码 4 停下（缺省等到最早恢复再续跑） |

### `finhack`

在自建 finhack 项目里执行一条 finhack 命令（带守卫，透传输出）

位置参数：`<rest>`（-- 之后是 finhack 子命令与参数）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--finhack-bin <finhack_bin>` | finhack 可执行文件路径 |

### `helmopc`

透传给 HelmOPC 引擎（引擎数据根用 QuantMan 自己的）

位置参数：`<rest>`（-- 之后是引擎的参数）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

### `loadn`

helmopc 的别名（引擎的曾用名；v0.1.0 的写法）

位置参数：`<rest>`（-- 之后是引擎的参数）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

### `gate`

确定性研究门禁：check 裁决 / verify 复核证据有没有被动过 / seal 现在封存证据

子命令：

| 子命令 | 说明 |
|---|---|
| `check` | 检查一个研究工作区（退出码即裁决） |
| `seal` | 现在封存证据（哈希写进 work/verdict.json）；门禁通过时会自动封存，这是补封 |
| `verify` | 对照裁决时封存的哈希复核证据：改了、缺了、数据变过逐个点名（退出码 0 = 一致） |

#### `gate check`

检查一个研究工作区（退出码即裁决）

位置参数：`<research_dir>`（研究工作区目录（数据根 research/ 下的那个目录，或路径））

| 选项 | 说明 |
|---|---|
| `--diagnostics` | 附上警告级诊断（非因果写法 / warm-up 敏感性 / 研究声明：尝试次数、模型、知识截止日）——不参与裁决，但把「已检查过什么」显出来 |
| `--json` | 输出 JSON |
| `--no-numbers` | 跳过数字溯源门 |

#### `gate verify`

对照裁决时封存的哈希复核证据：改了、缺了、数据变过逐个点名（退出码 0 = 一致）

位置参数：`<research_dir>`（研究工作区目录（数据根 research/ 下的那个目录，或路径））

| 选项 | 说明 |
|---|---|
| `--json` | 输出 JSON |

#### `gate seal`

现在封存证据（哈希写进 work/verdict.json）；门禁通过时会自动封存，这是补封

位置参数：`<research_dir>`（研究工作区目录（数据根 research/ 下的那个目录，或路径；不存在退出码 2））

| 选项 | 说明 |
|---|---|
| `--json` | 输出 JSON |

### `tools`

外部工具注册表：list / doctor 逐条体检 / custom（声明式自定义工具，数据根 tools.d/*.yaml）

子命令：

| 子命令 | 说明 |
|---|---|
| `custom` | 声明式自定义工具：数据根 tools.d/*.yaml 里写了什么、哪些能用、哪些写错了 |
| `doctor` | 逐条只读探测 |
| `list` | 列出登记的外部工具 |

#### `tools list`

列出登记的外部工具

#### `tools doctor`

逐条只读探测

| 选项 | 说明 |
|---|---|
| `--json` | 输出 JSON |
| `--finhack-bin <finhack_bin>` | 按这个 finhack 可执行文件体检（不给读数据根配置，再缺省自动探测） |

#### `tools custom`

声明式自定义工具：数据根 tools.d/*.yaml 里写了什么、哪些能用、哪些写错了

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

### `web`

不带参数的 serve：不认 serve 的 --home / --host / --port，要传参数用 quantman serve

### `sessions`

跑过哪些研究：结果、轮次、token、工作区（只读）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--limit <limit>` | 列最近几次（缺省 10） |

### `cost`

研究花了多少 token（按运行与合计；只读）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--limit <limit>` | 统计最近几次（缺省 10） |

### `status`

一屏概览：环境体检 + 最近几次研究 + 门禁结论（只读）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--limit <limit>` | 列最近几次（缺省 5） |
| `--finhack-bin <finhack_bin>` | finhack 可执行文件路径（缺省自动探测） |
| `--finhack-server <finhack_server>` | finhack HTTP 服务地址（这个选项 > 环境变量 QUANTMAN_FINHACK_SERVER > 数据根 config.yaml 的 quantman.finhack_server > 缺省 http://127.0.0.1:5000；体检只探测，不发请求以外的任何东西） |

### `lab`

数值栈配方：market-data / pricing / asset-pricing / portfolio / volatility / options / attribution / factor / performance / signals / open-data / datasets（数字员工与脚本走这个入口；研究员侧是同名 Quant* 工具）

位置参数：`<recipe>`（配方名）

| 选项 | 说明 |
|---|---|
| `--json <params_json>` | 参数 JSON 对象（这是参数，不是输出开关；lab 的输出本来就是 JSON）——各配方的参数不同，如 pricing 配方的 '{"action":"price","kind":"call","S":2.6,"K":2.7,"T":0.25,"r":0.02,"q":0,"sigma":0.2}' |
| `--params-file <params_file>` | 参数 JSON 文件（与 --json 二选一） |
| `--cwd <cwd>` | 工作目录（配方的 out / file 相对它；缺省当前目录） |
| `--home <home>` | 数据根 |
| `--timeout <timeout>` | 墙钟上限（秒），缺省 600.0 |
| `--lab-python <lab_python>` | 数值解释器（缺省 QUANTMAN_LAB_PYTHON 或自动探测） |

### `data`

数据管理：期权行情的采集 / 导入 / 现状（fetch-options / import-options / options-status）、开源日线（fetch-open / open-status）、数据体检（audit）、下载任务（job：存成任务，能定时跑）、数据集总目录（catalog / inspect / remove / restore / trash）；多资产 K 线与基础表用 quantman lab market-data

子命令：

| 子命令 | 说明 |
|---|---|
| `audit` | 数据体检：重复入库 / 缺口 / 复权因子坏点 / 幸存者偏差（开工前先看这一眼） |
| `catalog` | 数据集总目录：开源日线 / 期权 / 数据根 data 下的用户文件 / finhack 数据中枢（只读），外加下载任务与回收站 |
| `fetch-open` | 用 akshare 拉开源日线到 QuantMan 数据根（不需要私有数据中枢） |
| `fetch-options` | 从 tushare 增量采集期权日线与合约表到 QuantMan 数据根（不进共享行情目录） |
| `import-options` | 导入 tushare 口径的期权 CSV / parquet 到 QuantMan 数据根 |
| `inspect` | 一个数据集：有哪些列、前几行长什么样、逐代码覆盖到哪一天 |
| `job` | 数据下载任务：把要下的数据存成任务（数据根 data/jobs/<名字>.yaml），能改、能手动跑、能定时跑、能看每次的结果（add / list / show / edit / enable / disable / remove / run / history） |
| `open-status` | 已拉到的开源数据：市场、代码、行数、年份 |
| `options-status` | 已采集的期权行情：交易所、日期范围、合约数 |
| `remove` | 数据集移进回收站（能恢复；正被下载任务写着的不删） |
| `restore` | 从回收站恢复到原处（原处已有东西时不覆盖） |
| `trash` | 数据区的回收站：从哪删的、什么时候、多大 |

#### `data fetch-options`

从 tushare 增量采集期权日线与合约表到 QuantMan 数据根（不进共享行情目录）

| 选项 | 说明 |
|---|---|
| `--exchanges <exchanges>` | 逗号分隔：SSE,SZSE,CFFEX,SHFE,DCE,CZCE,INE,GFEX（缺省 SSE） |
| `--start <start>` | 起始交易日（缺省 2015-02-09，50ETF 期权上市日） |
| `--end <end>` | 结束交易日（缺省今天） |
| `--pause <pause>` | 两次请求之间的间隔秒数（缺省 0.15） |
| `--home <home>` | 数据根 |
| `--tushare-conf <tushare_conf>` | 含 [ts] token=… 的 ini 路径（缺省读数据根 config.yaml 的 tushare_conf，或环境变量 TUSHARE_TOKEN / QUANTMAN_TUSHARE_CONF；令牌不落盘不打印） |
| `--timeout <timeout>` | 墙钟上限（秒），缺省 21600.0 |

#### `data import-options`

导入 tushare 口径的期权 CSV / parquet 到 QuantMan 数据根

| 选项 | 说明 |
|---|---|
| `--file <file>` | tushare opt_daily / opt_basic 口径的文件 |
| `--kind <kind>` | 缺省 daily |
| `--exchange <exchange>` | 缺省 SSE |
| `--home <home>` | 数据根 |

#### `data options-status`

已采集的期权行情：交易所、日期范围、合约数

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `data fetch-open`

用 akshare 拉开源日线到 QuantMan 数据根（不需要私有数据中枢）

| 选项 | 说明 |
|---|---|
| `--market <market>` | cn_stock / cn_index / cn_fund / cn_future / hk_stock / us_stock |
| `--codes <codes>` | 逗号分隔，如 000300.SH,510300.SH 或 RB.SHF |
| `--start <start>` | 起始日期（缺省 2015-01-01） |
| `--end <end>` | 结束日期（缺省今天） |
| `--adjust <adjust>` | qfq / hfq / none（个股与基金缺省前复权，指数与期货缺省不复权） |
| `--home <home>` | 数据根 |

#### `data open-status`

已拉到的开源数据：市场、代码、行数、年份

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `data audit`

数据体检：重复入库 / 缺口 / 复权因子坏点 / 幸存者偏差（开工前先看这一眼）

| 选项 | 说明 |
|---|---|
| `--file <file>` | 长表 CSV / parquet（含 time、code 两列，可选 close / adj_factor） |
| `--source <source>` | panel（面板现取）\| file（给 --file） |
| `--home <home>` | 数据根 |
| `--start <start>` | 体检区间的起点（YYYY-MM-DD；不给就整段） |
| `--end <end>` | 体检区间的终点（YYYY-MM-DD；不给就到数据最后一天） |
| `--dataset <dataset>` | 体检数据集总目录里的一个（quantman data catalog 的 id，如 open:cn_index、hub:cn_stock），不用再给 --file |

#### `data catalog`

数据集总目录：开源日线 / 期权 / 数据根 data 下的用户文件 / finhack 数据中枢（只读），外加下载任务与回收站

| 选项 | 说明 |
|---|---|
| `--json` | 输出 JSON |
| `--home <home>` | 数据根 |

#### `data inspect`

一个数据集：有哪些列、前几行长什么样、逐代码覆盖到哪一天

位置参数：`<id>`（数据集 id（quantman data catalog 里的那一个））

| 选项 | 说明 |
|---|---|
| `--rows <rows>` | 看前多少行（缺省 20） |
| `--json` | 输出 JSON |
| `--home <home>` | 数据根 |

#### `data remove`

数据集移进回收站（能恢复；正被下载任务写着的不删）

位置参数：`<id>`（数据集 id）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `data restore`

从回收站恢复到原处（原处已有东西时不覆盖）

位置参数：`<id>`（回收站条目：quantman data trash 里的编号）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `data trash`

数据区的回收站：从哪删的、什么时候、多大

| 选项 | 说明 |
|---|---|
| `--json` | 输出 JSON |
| `--home <home>` | 数据根 |

#### `data job`

数据下载任务：把要下的数据存成任务（数据根 data/jobs/<名字>.yaml），能改、能手动跑、能定时跑、能看每次的结果（add / list / show / edit / enable / disable / remove / run / history）

子命令：

| 子命令 | 说明 |
|---|---|
| `add` | 新建任务 |
| `disable` | 停掉定时（还能手动跑） |
| `edit` | 改任务（只改给了的项；--end today 表示每次跑到当天） |
| `enable` | 打开定时 |
| `history` | 最近的运行记录（新的在前） |
| `list` | 全部任务与最近一次运行 |
| `remove` | 删掉任务与它的运行记录（不动已下载的数据） |
| `run` | 跑一个任务（缺省增量：库里已有的日子不重拉）；--due 跑所有到期的 |
| `show` | 一个任务的定义与最近几次运行 |

#### `data job add`

新建任务

| 选项 | 说明 |
|---|---|
| `--id <id>` | 任务名：小写字母、数字、连字符（字母或数字开头），如 cn-index-daily |
| `--source <source>` | open 开源日线 / options tushare 期权 |
| `--start <start>` | 起始日期 YYYY-MM-DD（须是真实存在的日期，如 2024-13-40 当场拒绝） |
| `--title <title>` | 一句话说明 |
| `--market <market>` | 开源日线必填：cn_stock / cn_index / cn_fund / cn_future / hk_stock / us_stock |
| `--codes <codes>` | 开源日线必填：逗号分隔，如 000300.SH,000905.SH |
| `--exchanges <exchanges>` | 期权必填：逗号分隔，如 SSE,SZSE |
| `--end <end>` | YYYY-MM-DD 或 today（缺省 today：每次跑到当天；日期须是真实存在的） |
| `--adjust <adjust>` | 开源日线可选：qfq / hfq / none（不给按市场缺省） |
| `--cadence <cadence>` | manual 只手动 / daily 每天 / weekly 每周一（缺省 manual） |
| `--at <at>` | 定时任务几点之后算到期（HH:MM，本地时区），如 18:30 |
| `--notes <notes>` | 备注 |
| `--disabled` | 建出来就是停用的（或把定时停掉） |
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

#### `data job list`

全部任务与最近一次运行

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

#### `data job show`

一个任务的定义与最近几次运行

位置参数：`<id>`（任务名（quantman data job list 里的名字））

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

#### `data job edit`

改任务（只改给了的项；--end today 表示每次跑到当天）

位置参数：`<id>`（任务名（quantman data job list 里的名字））

| 选项 | 说明 |
|---|---|
| `--source <source>` | open 开源日线 / options tushare 期权 |
| `--start <start>` | 起始日期 YYYY-MM-DD（须是真实存在的日期） |
| `--title <title>` | 一句话说明 |
| `--market <market>` | 开源日线必填：cn_stock / cn_index / cn_fund / cn_future / hk_stock / us_stock |
| `--codes <codes>` | 开源日线必填：逗号分隔，如 000300.SH,000905.SH |
| `--exchanges <exchanges>` | 期权必填：逗号分隔，如 SSE,SZSE |
| `--end <end>` | YYYY-MM-DD 或 today（缺省 today：每次跑到当天；日期须是真实存在的） |
| `--adjust <adjust>` | 开源日线可选：qfq / hfq / none（不给按市场缺省） |
| `--cadence <cadence>` | manual 只手动 / daily 每天 / weekly 每周一（缺省 manual） |
| `--at <at>` | 定时任务几点之后算到期（HH:MM，本地时区），如 18:30 |
| `--notes <notes>` | 备注 |
| `--disabled` | 建出来就是停用的（或把定时停掉） |
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

#### `data job enable`

打开定时

位置参数：`<id>`（任务名（quantman data job list 里的名字））

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `data job disable`

停掉定时（还能手动跑）

位置参数：`<id>`（任务名（quantman data job list 里的名字））

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `data job remove`

删掉任务与它的运行记录（不动已下载的数据）

位置参数：`<id>`（任务名（quantman data job list 里的名字））

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `data job run`

跑一个任务（缺省增量：库里已有的日子不重拉）；--due 跑所有到期的

位置参数：`<id>`（任务名；与 --due 二选一）

| 选项 | 说明 |
|---|---|
| `--due` | 跑所有到期的任务（给外部调度器用） |
| `--full` | 从头重拉（不增量） |
| `--json` | 输出 JSON |
| `--timeout <timeout>` | 墙钟上限（秒），缺省 21600.0 |
| `--home <home>` | 数据根 |

#### `data job history`

最近的运行记录（新的在前）

位置参数：`<id>`（任务名（quantman data job list 里的名字））

| 选项 | 说明 |
|---|---|
| `--limit <limit>` | 看最近多少次（缺省 20） |
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

### `files`

全局文件管理：跨研究运行、会话、数据区、任务书检索文件（list / usage），下载以外的操作：删除进回收站（delete）、恢复（restore）、看回收站（trash）、真的清掉一个回收站条目（purge，要 --yes）、把文件放进数据区（import）

子命令：

| 子命令 | 说明 |
|---|---|
| `delete` | 把文件移进回收站（能恢复）；在跑的研究、只读区域、系统文件不删 |
| `import` | 把一个文件放进数据区（data/uploads/）：CSV / parquet 会出现在数据集总目录里；不覆盖同名文件 |
| `list` | 检索：关键字、区域、工作区 / 会话、扩展名；按时间 / 大小 / 名字排 |
| `purge` | 真的删掉回收站里的一个条目（不可恢复）；只给命令行，界面里没有这个按钮 |
| `restore` | 从回收站恢复到原处（原处已有东西时不覆盖） |
| `trash` | 回收站：从哪删的、什么时候、多大 |
| `usage` | 各区域占多少、最大的几个工作区 / 会话与文件 |

#### `files list`

检索：关键字、区域、工作区 / 会话、扩展名；按时间 / 大小 / 名字排

| 选项 | 说明 |
|---|---|
| `--area <area>` | 只看一个区域（缺省全部） |
| `--q <q>` | 路径里的关键字（不分大小写） |
| `--ws <ws>` | 只看某个研究工作区 / 会话（给 research/ 或 workspace/ 下的完整目录名，不支持前缀） |
| `--ext <ext>` | 扩展名，如 csv |
| `--limit <limit>` | 最多列多少条（缺省 100；须为正整数） |
| `--offset <offset>` | 跳过前面多少条（翻页用） |
| `--sort <sort>` | 排序：mtime 按修改时间（新的在前）/ size 按大小（大的在前）/ name 按文件名（A→Z） |
| `--json` | 输出 JSON |
| `--home <home>` | 数据根 |

#### `files usage`

各区域占多少、最大的几个工作区 / 会话与文件

| 选项 | 说明 |
|---|---|
| `--top <top>` | 最大的列几个（缺省 10） |
| `--json` | 输出 JSON |
| `--home <home>` | 数据根 |

#### `files delete`

把文件移进回收站（能恢复）；在跑的研究、只读区域、系统文件不删

| 选项 | 说明 |
|---|---|
| `--item <item>` | 要删的：区域 + 路径（quantman files list 里的 path），可以给多组 |
| `--json` | 输出 JSON |
| `--home <home>` | 数据根 |

#### `files restore`

从回收站恢复到原处（原处已有东西时不覆盖）

位置参数：`<id>`（回收站条目编号（quantman files trash 里的））

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `files purge`

真的删掉回收站里的一个条目（不可恢复）；只给命令行，界面里没有这个按钮

位置参数：`<id>`（回收站条目编号（quantman files trash 里的））

| 选项 | 说明 |
|---|---|
| `--yes` | 确认不可恢复（不带只预演） |
| `--home <home>` | 数据根 |

#### `files trash`

回收站：从哪删的、什么时候、多大

| 选项 | 说明 |
|---|---|
| `--json` | 输出 JSON |
| `--home <home>` | 数据根 |

#### `files import`

把一个文件放进数据区（data/uploads/）：CSV / parquet 会出现在数据集总目录里；不覆盖同名文件

位置参数：`<file>`（要放进去的文件）

| 选项 | 说明 |
|---|---|
| `--name <name>` | 放进去以后叫什么（缺省沿用原文件名） |
| `--json` | 输出 JSON |
| `--home <home>` | 数据根 |

### `archive`

研究工作区的归档与清理：list 看现状 / prune 按规则归档（默认只预演）/ export 导出 / purge 删掉有导出且逐文件核对一致的归档

子命令：

| 子命令 | 说明 |
|---|---|
| `export` | 把已归档的工作区逐个打包（tar.gz + 逐文件 sha256 清单）到一个目录 |
| `list` | 列出研究工作区：时间、有没有研报、门禁结论、占多少地方 |
| `prune` | 把「排名在 keep 之外」且「超过 older-than 天」的工作区归档 |
| `purge` | 真的删掉「有导出且逐文件核对一致」的归档目录：产品里唯一会真删研究产物的操作 |

#### `archive list`

列出研究工作区：时间、有没有研报、门禁结论、占多少地方

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

#### `archive prune`

把「排名在 keep 之外」且「超过 older-than 天」的工作区归档

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--keep <keep>` | 保留最近多少个工作区（缺省 20） |
| `--older-than <older_than>` | 只动超过多少天没跑过的（缺省 30） |
| `--apply` | 真的动文件（不带只预演） |
| `--json` | 输出 JSON |

#### `archive export`

把已归档的工作区逐个打包（tar.gz + 逐文件 sha256 清单）到一个目录

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--out <out>` | 导出目录（放冷盘 / 备份盘上） |
| `--all` | 连未归档的工作区一起导出（缺省只导已归档的） |
| `--include-secrets` | 连各工作区的 secrets.yaml 一起打包（缺省不带） |

#### `archive purge`

真的删掉「有导出且逐文件核对一致」的归档目录：产品里唯一会真删研究产物的操作

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--out <out>` | 导出目录（与 export 的 --out 同一个） |
| `--apply` | 真的删（不带只预演） |
| `--yes` | 与 --apply 同时给才生效：我确认过导出包在 |

### `model`

模型端点：show / set / test / presets；端点池：endpoints / endpoint-add / endpoint-remove / endpoint-test（LLM 配置的唯一入口）

子命令：

| 子命令 | 说明 |
|---|---|
| `endpoint-add` | 往池里新增或更新一个端点（按 name；没给密钥或 --priority 就保留原值） |
| `endpoint-remove` | 从池里删掉一个端点 |
| `endpoint-test` | 只测池里的某一个端点（真打一次：列模型 + 一条极短对话） |
| `endpoints` | 端点池：多个模型端点按优先级排队，被限流的冷却、换下一个续跑 |
| `presets` | 列出内置的模型网关预设 |
| `set` | 写入模型端点（落 config.yaml 的 engines.helmopc，0600） |
| `show` | 当前生效的模型端点与来源（不显示明文密钥） |
| `test` | 真打一次端点：列模型 + 发一条极短对话（零成本级） |

#### `model show`

当前生效的模型端点与来源（不显示明文密钥）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

#### `model presets`

列出内置的模型网关预设

| 选项 | 说明 |
|---|---|
| `--json` | 输出 JSON |

#### `model set`

写入模型端点（落 config.yaml 的 engines.helmopc，0600）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--preset <preset>` | 预设名（见 quantman model presets）：带了它，没给的三项取预设的值；不带时没给的项保留配置里现有的值，配置里一项都没有才用缺省预设 zhipu（输出里会说明） |
| `--provider <provider>` | openai_compat（多数网关）\| anthropic；别的值报错退出 |
| `--base-url <base_url>` | 端点地址，OpenAI 兼容一般以 /v1 结尾 |
| `--model <model>` | 模型名，如 glm-4.6 / deepseek-chat |
| `--api-key <api_key>` | 密钥（会留在 shell 历史里；更稳妥用 --api-key-stdin）；空白值报错退出（与同组其它选项互斥） |
| `--api-key-stdin` | 从标准输入读一行密钥（echo 'sk-…' \| quantman model set …；交互终端里会提示粘贴，不回显）；读到空行报错退出（与同组其它选项互斥） |
| `--api-key-env <api_key_env>` | 从该环境变量读密钥（如 DEEPSEEK_API_KEY），密钥不进命令行（与同组其它选项互斥） |

#### `model test`

真打一次端点：列模型 + 发一条极短对话（零成本级）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--timeout <timeout>` | 单请求超时秒（缺省 12.0） |
| `--no-chat` | 只探 /models，不发对话 |
| `--json` | 输出 JSON |

#### `model endpoints`

端点池：多个模型端点按优先级排队，被限流的冷却、换下一个续跑

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |

#### `model endpoint-add`

往池里新增或更新一个端点（按 name；没给密钥或 --priority 就保留原值）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--name <name>` | 端点名（英文、数字、连字符） |
| `--preset <preset>` | 用预设的 provider / base_url / model（见 quantman model presets） |
| `--provider <provider>` | openai_compat \| anthropic |
| `--base-url <base_url>` | 端点地址 |
| `--model <model>` | 模型名 |
| `--priority <priority>` | 数字小的先用（新增的端点缺省 100；更新已有端点而没给时保留原值；缺省端点是 1000） |
| `--api-key <api_key>` | 密钥（会留在 shell 历史里；更稳妥用 --api-key-stdin）；空白值报错退出（与同组其它选项互斥） |
| `--api-key-stdin` | 从标准输入读一行密钥（echo 'sk-…' \| quantman model set …；交互终端里会提示粘贴，不回显）；读到空行报错退出（与同组其它选项互斥） |
| `--api-key-env <api_key_env>` | 从该环境变量读密钥（如 DEEPSEEK_API_KEY），密钥不进命令行（与同组其它选项互斥） |

#### `model endpoint-remove`

从池里删掉一个端点

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--name <name>` | 端点名 |

#### `model endpoint-test`

只测池里的某一个端点（真打一次：列模型 + 一条极短对话）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--name <name>` | 端点名 |
| `--timeout <timeout>` | 单请求超时秒（缺省 12.0） |
| `--no-chat` | 只探 /models，不发对话 |
| `--json` | 输出 JSON |

### `lesson`

教训库（跨任务）：list / show / add / adopt / reject——只有 adopt 过的才附进任务书

子命令：

| 子命令 | 说明 |
|---|---|
| `add` | 新增一条教训（缺省 proposed：只展示，采纳后才注入任务书） |
| `adopt` | 采纳：从此附进同领域的任务书 |
| `list` | 列教训（可按状态 / 领域筛） |
| `reject` | 驳回：不再展示为待办 |
| `show` | 看一条教训的全文 |

#### `lesson list`

列教训（可按状态 / 领域筛）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--status <status>` | proposed / adopted / rejected |
| `--domain <domain>` | 领域（与任务书的 domain 一致，如 rates / equity） |
| `--json` | 输出 JSON |

#### `lesson show`

看一条教训的全文

位置参数：`<lesson_id>`（教训 id）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `lesson add`

新增一条教训（缺省 proposed：只展示，采纳后才注入任务书）

位置参数：`<lesson>`（一句话教训）

| 选项 | 说明 |
|---|---|
| `--domain <domain>` | 领域（与任务书的 domain 一致） |
| `--trigger <trigger>` | 什么时候该想起它（一句话） |
| `--source-run <source_run>` | 来源研究工作区的目录名（给了才能登记证据文件） |
| `--evidence <evidence>` | 证据文件（来源工作区内的相对路径，可重复） |
| `--body <body>` | 正文：为什么、怎么发现的、复核命令 |
| `--home <home>` | 数据根 |

#### `lesson adopt`

采纳：从此附进同领域的任务书

位置参数：`<lesson_id>`（教训 id）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

#### `lesson reject`

驳回：不再展示为待办

位置参数：`<lesson_id>`（教训 id）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |

### `demo`

示例数据：一条命令让新装的数据根里有东西可看——示例行情、三份标明「示例」的研究、两条待采纳的教训

子命令：

| 子命令 | 说明 |
|---|---|
| `seed` | 落示例数据与研究（幂等；--force 重建） |

#### `demo seed`

落示例数据与研究（幂等；--force 重建）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--force` | 重建示例工作区 |
| `--json` | 输出 JSON |

### `mcp`

作为 MCP stdio 服务运行（给 Claude Code / Cursor / 自己的 agent 用）：只读 + 下发任务，不暴露取消 / 删除 / 审批

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根（缺省 QUANTMAN_HOME 或 ~/.quantman） |

### `bench`

研究基准：七个带已知真值的合成数据用例，量「研究员的结论对不对」——list / run / report

子命令：

| 子命令 | 说明 |
|---|---|
| `list` | 有哪些用例、各考什么 |
| `report` | 看最近一轮的结果（或历史上每一轮的得分） |
| `run` | 跑一轮（逐题：沙盒数据根 → 真实研究流程 → 逐键判分）；用的是你配的模型端点 |

#### `bench list`

有哪些用例、各考什么

| 选项 | 说明 |
|---|---|
| `--json` | 输出 JSON |

#### `bench run`

跑一轮（逐题：沙盒数据根 → 真实研究流程 → 逐键判分）；用的是你配的模型端点

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根（结果落 <数据根>/bench/last.json，研究工作区落 research/） |
| `--case <case>` | 只跑点名的用例（可重复）；缺省全部 |
| `--provider <provider>` | 研究用的 provider；fake = 零 token 冒烟：不连模型端点，只确认链路通不通（fake 不写 answers.json，得分不作数）。数据根里配了模型端点时以端点为准——只设环境变量 HELMOPC_PROVIDER=fake 不算，要写在这里 |
| `--max-turns <max_turns>` | 每题最多多少轮（缺省 40） |
| `--timeout <timeout>` | 每题的墙钟上限秒（缺省 1800） |
| `--force` | 重建沙盒数据（缺省复用已生成的——数据是确定性的） |
| `--background` | 后台跑：日志落 var/bench.log，状态在 var/bench_state.json |

#### `bench report`

看最近一轮的结果（或历史上每一轮的得分）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--history` | 列历史上每一轮的得分 |
| `--json` | 输出 JSON |

### `ctx`

一次研究的上下文构成：按轮次看工具结果 / 助手输出 / 思考各占多少（只有长度，没有内容）

位置参数：`<target>`（研究工作区的目录名（在数据根 research/ 下）或路径）

| 选项 | 说明 |
|---|---|
| `--home <home>` | 数据根 |
| `--json` | 输出 JSON |
<!-- cli:auto-end -->
