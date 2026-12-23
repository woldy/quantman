# 数据与文件管理

> 读者：用 QuantMan 做研究的人。三件事：要下的数据存成任务、到点自己拉；数据根里有哪些数据一眼看清；文件找得到、删错了能恢复。
> 命令行逐条见[命令行参考](cli.md)，接口见 [HTTP 接口参考](api.md)；dashboard 的「数据」页与「文件」页是同一套能力的界面。

## 先看一眼有什么

下面以拉过 `cn_index` 日线的数据根为例（`quantman data fetch-open --market cn_index --codes 000300.SH`）。
刚 `quantman demo seed` 的库里只有示例行情 `cn_stock`：把 `open:cn_index` 换成 `open:cn_stock` 即可；没采过期的库里同样没有
`options:opt_daily`。数据根里没有的数据集，命令会以「没有数据集」、退出码 2 如实相告——先 `quantman data catalog` 看有什么。

```bash
quantman data catalog          # 数据集总目录 + 下载任务 + 回收站
quantman data inspect open:cn_index        # 一个数据集：有哪些列、前几行、逐代码覆盖到哪一天
quantman data audit --dataset open:cn_index  # 体检：重复入库 / 缺口 / 复权因子坏点 / 幸存者偏差
```

总目录把三类数据合成一张表：开源日线（`data/open/<市场>/`）、期权行情（`data/options/`）、你自己放进数据根 `data/` 的
CSV / parquet（缓存也会列出来，标成「缓存」）。每个数据集给出行数、列、时间范围、代码数、大小、更新时间，
开源日线还会点名**掉队的代码**（最后一天早于全表最后一天一周以上）。一个文件坏了只点名它自己，别的照常列出。
目录里不出现任何一台机器的绝对路径。

<video controls src="assets/recordings/data-and-files.mp4" poster="assets/recordings/data-and-files.jpg" style="width: 100%; max-width: 960px"></video>

dashboard 的「数据」页与「文件」页走一遍（不到一分钟）：数据集总目录（示例行情那一行标着「示例行情（合成数据）」）→ 查看 → 体检 →
新建下载任务 → 立即运行 → 运行记录；文件页上传 → 检索 → 删除进回收站 → 恢复。录屏取自 `quantman demo seed` 的示例数据根，
不含任何真实研究内容。

<!-- github-only -->
![数据与文件（GIF，3 帧 / 秒）](assets/recordings/data-and-files.gif)

（GitHub 的 Markdown 不内嵌视频：上面是 3 帧 / 秒的 GIF 动图；原画质视频在网页版 <https://quantman.cn/docs/data> 里内嵌播放，
原文件是 `assets/recordings/data-and-files.mp4`。）
<!-- /github-only -->

`quantman demo seed` 放进数据根的示例行情是**确定性合成数据**，不是真实行情：总目录里标成「示例行情（合成数据）」，行情工具读到它时
结果里带 `synthetic` 与一句说明。之后往同一个市场拉真实行情（`fetch-open` 或下载任务），示例行情被整库替换、运行记录里写明
（`replaced_synthetic`：替换了几个分片、一句说明）；`demo seed --force` 不会覆盖已经是真实行情的库。

有一条例外是为了让这一页保持快：数代码、算时间范围要把整表读进来，而这一页会被轮询，所以**缓存文件和超过 16 MB 的文件
只给行数与列，超过 200 MB 的连行数也不数**（条目上写明；两条线都按字节算：16 MiB 恰好还照常数，多 1 字节就只剩行数与列），
要逐代码覆盖用 `quantman data inspect`。

有 finhack 数据中枢的机器，总目录里**逐市场**列出它的行情（`hub:cn_stock`、`hub:cn_index`……）和基础表（`hub:tables`），
同样给出行数、年份范围、到哪一天、代码数、大小、掉队的代码；能查看（前几行、逐代码覆盖）、能体检（只体检最新一年那一片日线）。
这一段是**只读**的：没有删除按钮，命令行与接口也都拒绝——新数据由数据中枢自己生产，QuantMan 不采集、不同步。

数据中枢不是一类要「同步」的数据源：finhack 在 QuantMan 里就是一个配置项。`quantman init --finhack-market <目录>` 把行情目录
只读挂进自建的 finhack 项目并写进 `config.yaml` 的 `finhack_market_readonly`（没装 finhack 时不挂也不写，`init` 会说明原因；装好后重跑同一条命令），之后回测、行情工具、这张总目录看到的都是同一份数据
（找不到挂接点时就按配置项找）。逐市场读「最新一年分片」的结果按分片签名缓存在数据根 `var/cache/`，界面轮询目录时不会反复读；
分钟线一年上亿行，目录里只给它的分片概况（年份、行数、大小），不加载数据。

没有装数值栈（numpy / pandas）的机器上，数据集那一段会如实说看不了并给出原因；下载任务与回收站照常能看、能管。

## 下载任务：下什么、多久下一次

此前下载只有按次敲参数的命令（`quantman data fetch-open`），每次重敲市场、代码、起止日期，也没有记录——
数据是哪天拉的、拉到哪一天、哪个代码失败了，过后没人说得清。下载任务把这些存下来：

```bash
quantman data job add --id cn-index --source open --market cn_index \
    --codes 000300.SH,000905.SH --start 2015-01-01 --cadence daily --at 18:30 \
    --title "沪深 300 与中证 500 日线"
quantman data job list
quantman data job run cn-index          # 立即跑一次（增量：库里已有的日子不重拉）
quantman data job history cn-index
```

- **任务定义**在数据根 `data/jobs/<名字>.yaml`，可以给人看、可以备份。起止日期必须是真实存在的日期（`YYYY-MM-DD`，`--end`
  另认 `today`）：`--start 2024-13-40` 建任务 / 改任务时就被拒绝，退出码 2 并说清是哪个参数、错在哪，不会等到运行时才失败。
  字段是白名单，**令牌不进任务文件**：
  tushare 的令牌放数据根 `config.yaml` 的 `tushare_conf`，或环境变量 `TUSHARE_TOKEN`。
- **增量**：开源日线按代码看库里最后一天，只拉之后的日子；已经到期的代码不再碰上游。库里最早一天比任务起点还晚一个月以上
  （比如先手动拉过 2024 年起的一小段，再建 2015 年起的任务），那一段缺的历史会整段补拉（运行记录里这个代码标 `backfill`）；
  补过一次、数据源却没有更早数据的代码记在 `data/open/<市场>/.backfill.json` 里，之后只看尾巴——库里没有的代码（数据源最早一天
  比任务起点晚一个多月）第一次拉完就记，不会第二次再整段重拉一遍。`run --full` 从头重拉。
- **运行记录**在 `data/jobs/<名字>.runs.jsonl`，一行一次：结论（成功 / 部分失败 / 失败）、新增行数（`rows`：落盘按
  (time, code) 去重后库里真实多出来的行数，同一行被两个任务拉过只算一次）、拉到的行数（`fetched`）、哪些已是最新、
  逐代码的错误、是谁触发的（手动、到点自动、命令行）。失败就记失败，不编行数。整段重拉（补历史或 `run --full`）另标
  `refetch`，`job history` 里写成「重拉 N 行，新增 M 行」；替换了示例行情的记 `replaced_synthetic`（几个分片、一句说明）。
- **定时**：`--cadence daily --at 18:30` 表示每天 18:30 之后算到期（本地时区）；`weekly` 是每周一；`manual` 只在手动时跑。
  「最近一个应跑时刻之后没跑过」才算到期——应跑时刻不早于任务的创建时间，所以**新建的定时任务到它的第一个应跑时刻才跑**
  （建好不会被 `run --due` 或 `serve` 当场跑一遍，`job show` 的「下次到期」就是它）；**失败的那一次也算跑过**，不会每分钟
  重试把上游打爆；想马上再试就手动跑。
  `quantman serve` 运行时每分钟看一眼到期任务并执行；只用命令行的人用 cron 调 `quantman data job run --due`。
- **同一个任务不并发**：上一次还没跑完就拒绝，并告诉你是什么时候开始的。
- 期权任务：`--source options --exchanges SSE,SZSE --start 2015-02-09`，走它自己的增量采集。
- **数据源库随 finhack 的环境走**：开源日线要 akshare。QuantMan 自己的环境没装、而你配置的 finhack 环境里装了，下载就直接
  借用 finhack 的解释器跑同一份配方（配置项穿透），运行记录里写 `interpreter: finhack`；两边都没有就如实说缺什么、怎么装。
  显式指定了解释器（`--lab-python` 或 `QUANTMAN_LAB_PYTHON`）时不替你换。

其余命令：`job show`（定义 + 最近几次运行）、`job edit`（只改给了的项）、`job enable` / `disable`（停掉定时，还能手动跑）、
`job remove`（删任务与运行记录，不动已下载的数据）。

## 删除与回收站

数据集与文件的删除一律先进回收站（`<数据根>/.trash/<区域>/<时间戳>-<名字>/`，旁边留一份清单记原路径），能恢复：

```bash
quantman data remove file:uploads/old.csv      # 或 open:cn_index（整个数据集）、options:opt_daily
quantman data trash                             # 回收站里有什么
quantman data restore data/20260101-120000-old.csv
```

- 开源日线与期权只能**整个数据集**删，不拆分片；正被下载任务写着的数据集不删。
- 恢复时原处已经有东西就不覆盖（两个都留着，由你决定）。
- 回收站里的东西要真正清掉是另一个显式动作：`quantman files purge <编号>`（不带 `--yes` 只预演）；「文件」页与「数据」页只提供恢复。

## 文件：找得到、删错了能恢复

```bash
quantman files list --q 净值 --ext csv        # 跨研究运行、会话、数据区、任务书检索
quantman files list --area research --ws 20260101-010101-demo
quantman files usage                           # 各区域占多少、最大的工作区与文件
quantman files delete --item research 20260101-010101-demo/work/result.csv
quantman files import my_data.csv              # 放进数据区（data/uploads/）：CSV / TSV / parquet 会出现在数据集总目录里，别的格式只落在数据区
quantman files trash
quantman files restore research/20260101-120000-result.csv
quantman files purge research/20260101-120000-result.csv --yes   # 真的清掉（不可恢复）
```

**能看、能下载的只有白名单里的位置**（与 dashboard 原有的文件读取面同一口径）：

| 区域 | 开放的位置 |
|---|---|
| 研究产物（`research/<工作区>/`） | `artifacts/`、`notes/`、`work/` 里的数据文件（表格、JSON、图片、文本）、`attestations.json` |
| 会话文件（`workspace/<会话>/`） | `artifacts/`（交付物）、`inputs/`（你上传的） |
| 数据（`data/`） | 开源日线、期权、用户文件与缓存；下载任务目录另有入口 |
| 任务书（`tasks/`） | 只读 |

系统目录（引擎数据、`var/`、角色、技能）、配置与密钥文件、隐藏文件、符号链接一律不索引、不提供下载；
隔着符号链接目录的文件也算在外面。删除规则同上：在跑的研究不删，任务书只读，数据区里开源日线与期权按数据集整体删。
导入不覆盖同名文件，单文件上限 500 MB。

## dashboard

- **数据**页：「数据集」页签列总目录（查看列与前几行、逐代码覆盖、体检、删除进回收站、回收站恢复）；finhack 数据中枢逐市场列出，
  只读（能看、能体检，没有删除）；「下载任务」页签建任务、立即运行、停 / 开定时、看运行记录、改、删。
- **文件**页：四个区域的占用卡、关键字 / 区域 / 类型检索、打开与下载、删除进回收站、恢复、把文件放进数据区。

## 边界

- 开源数据只覆盖日线，复权与换月口径由数据源决定；研报里要写明。akshare / yfinance 要另外装（pip 安装：`pip install "quantman[open-data,open-data-yf]"`；源码检出：`pip install -e ".[open-data,open-data-yf]"`；
  缺的时候命令会按你的安装形态给出该敲的那一条）；
  配置了 finhack 且它的环境里有 akshare 时，开源日线下载直接借用 finhack 的解释器，不必往 QuantMan 的环境里再装一遍。
- 定时下载依赖常驻的 `quantman serve`；服务没起的时候不会自己跑，起来之后到期的会补跑一次。
- 这里不做实时行情订阅、不做数据清洗与在线编辑、不同步到别的机器。
