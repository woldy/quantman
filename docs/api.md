# HTTP 接口参考（`/api/qm/*`）

> 读者：要把 QuantMan 接进自己的脚本或面板的人。前置：已按[安装与排错](install.md)装好，并用 `quantman serve` 起了服务。

QuantMan 自有的 HTTP 接口都挂在控制面的 `/api/qm/` 下，给 dashboard 用，也可以直接调。交互式文档在服务的 `/docs`
（要访问令牌）——那是上游控制面自带的 OpenAPI 页，连上游自己的会话、事件流等接口一起列；本页只列 QuantMan 自有的这一组。
「接口清单」一节由 `scripts/gen_api_reference.py` 从路由对象生成（改了路由就重新生成，有用例核对）。

## 约定

- **基地址**：`http://127.0.0.1:8793`（容器部署或改过端口的以你的为准；远程访问见[部署](deploy.md)）。
- **鉴权**：控制面对 `/api/*` 强制访问令牌——请求头 `Authorization: Bearer <访问令牌>`。令牌在 `<数据根>/var/server_token`
  （权限 0600，`cat` 出来就是；`quantman serve` 首次启动只打印它的路径，不打印令牌本身）。全新部署起服后的 14 天是宽限期：
  **只对本机回环访问**不带令牌也放行（服务端日志里有告警）；从别的机器访问（包括宿主经容器发布的端口）宽限期内从第一天起就要令牌，
  否则 401。在 `config.yaml` 里自己配了 `server.token` 则立即强制（本机也要）。请求的 `Host` 必须在白名单里（回环地址；
  用域名访问要把域名加进 `server.extra_hosts`），否则 403。
- **请求与响应**都是 JSON；文件、研报导出、数据曲线这几类例外，见表里「用途」一列。成功响应里的路径字段
  （`workspace` / `moved_to` / `log` / `path`）是服务器上的绝对路径。
- **出错**分三类，形状不同：
  - 业务规则不对回 `{"detail": "<说清楚的原因>"}`（字符串，不带堆栈与服务器上的路径）：`400` 参数不对 · `404` 没有这个对象 ·
    `409` 现在的状态不允许（还在跑、已存在、没在跑）· `413` 文件超过 512 KB（`/file`，请用命令行取）· `503` 依赖的 finhack 服务不可达
    （只在配了内置引擎而服务没起时出现；没配引擎的 pip 安装回 200 + `unavailable: true`）。
  - 查询参数缺失 / 类型不对、请求体校验不过、写接口没带请求体：都是 `422`，`detail` 是 pydantic 的错误对象数组
    `[{"type", "loc", "msg", "input"}]`（`msg` 是英文）。例外是几处**手写的校验**：同样回 422，`detail` 却是一句话字符串，按字符串读——
    `GET /api/qm/runs/compare` 的条数（少于 2 次或多于 6 次）；`POST /api/qm/runs/{slug}/save-task` 的 `id` 不合法、`budget`
    不是整数或越界、`gate` 不认识、写不成合法的任务书；`POST /api/qm/runs/{slug}/reproduce` 的 `max_turns` 不是整数
    （这两处的其余业务规则——没有这个研究、任务书已存在——仍是 404 / 409）。
  - 鉴权层与路由层的拒绝不带 `detail`：`401` / `403` 是 `{"error": "<代号>", "hint": "<怎么办>"}`（`hint` 可缺），
    找不到路由的 `404` 是 `{"error": "not found"}`。方法不对分两种：**接口没有声明 GET、却用 GET 访问**，回的是与找不到路由
    同形的 `404`（`{"error": "not found"}`——GET 落到了页面的兜底路由上，不是 405；只有 POST 的 `/research`、只有 DELETE 的
    `/llm/endpoints/{name}`、只有 PATCH / DELETE 的 `/data-jobs/{job_id}` 都是这样）；**其余没声明的方法**回 `405`
    （`{"detail": "Method Not Allowed"}`——对只有 POST 的接口用 PUT / DELETE / PATCH，对 GET 接口用 POST 或 HEAD）。
- **密钥类字段只返回指纹**：模型密钥与端点池里的密钥都是首尾各 4 位（过短的全遮成 `********`）；地址里嵌的凭证（`https://user:口令@host`）同样只留指纹。
- 时间是带时区的 ISO 8601（`+0800` 或 `+00:00`）。

## 示例

列出最近的研究运行（只看前几十行）：

```bash
curl -s -H "Authorization: Bearer <访问令牌>" http://127.0.0.1:8793/api/qm/runs | python3 -m json.tool | head -n 40
```

改模型端点但不换密钥（`api_key` 不传 = 保留原值；只有空白的 `api_key` 回 `400`、文件不动）：

```bash
curl -s -X POST -H "Authorization: Bearer <访问令牌>" -H "Content-Type: application/json" \
  -d '{"provider":"openai_compat","base_url":"https://api.deepseek.com/v1","model":"deepseek-chat"}' \
  http://127.0.0.1:8793/api/qm/llm
```

返回里 `api_key_masked` 是密钥指纹、`saved: true` 表示已写入 `config.yaml`（新起的研究立即生效，正在跑的沿用旧值）。

真打一次端点确认能通（列模型 + 一条极短对话，会消耗几个 token）：

```bash
curl -s -X POST -H "Authorization: Bearer <访问令牌>" http://127.0.0.1:8793/api/qm/llm/test
```

## 接口清单

下表由脚本生成。「参数」一列只列路径参数以外的：`名字:类型=缺省值`；`body! {…}` 是**必带**的请求体（字段都能缺省时也要发 `{}`，
不带就 422），`body?`（只有 reproduce / save-task）可以不带；体字段里带 `?` 的缺省是 `None`，`=''` 的缺省是空串（不传时落盘的就是空串）。
「成功」一列是正常返回时的状态码（没写的就是 200）。

<!-- api:auto-start -->

| 方法 | 路径 | 用途 | 参数 | 成功 |
|---|---|---|---|---|
| GET | `/api/qm/bench` | 研究基准：有哪些用例、最近一轮逐键结果、历史得分、这一轮的状态。 | `—` | 200 |
| POST | `/api/qm/bench/run` | 后台起一轮基准（独立进程）。用的是你配的模型端点：七题 × 几十轮工具调用。 | `body! {cases:list[str] \| None?, max_turns:int=40, timeout_s:float=1800}` | 202 |
| GET | `/api/qm/capabilities` | QuantMan 会什么：工具矩阵、工作流与门禁、技能、数字员工、数据地图、运行环境。慢的两块（数据地图、运行环境）在后台算： 就绪前回 `status: loading`，超过 60 秒算不出来回 `status: error` 与原因，不会永久「加载中」。 | `—` | 200 |
| GET | `/api/qm/config` | 运行期非敏感配置（给 dashboard 用；不含任何密钥）。 | `—` | 200 |
| GET | `/api/qm/data-jobs` | 全部下载任务：定义、是否在跑、下次到期、最近一次运行。 | `—` | 200 |
| POST | `/api/qm/data-jobs` | 新建下载任务：`id` 必填（小写字母、数字、连字符），缺了 400；PATCH 里带了 `id` 也忽略（id 不动）。 最小可用示例 `{"id":"idx","source":"open","market":"cn_index","codes":["000300.SH"],"start":"2024-01-01","cadence":"daily","at":"18:30"}` （开源日线要给 `market` 与 `start`；`cadence` 不是 manual 时要给 `at`）。字段白名单；令牌不进任务文件 （tushare 的令牌放数据根 config.yaml 或环境变量）。 | `body! {id:str \| None?, title:str \| None?, source:str \| None?, market:str \| None?, codes:list[str] \| str \| None?, exchanges:list[str] \| str \| None?, start:str \| None?, end:str \| None?, adjust:str \| None?, cadence:str \| None?, at:str \| None?, enabled:bool \| None?, notes:str \| None?}` | 200 |
| DELETE | `/api/qm/data-jobs/{job_id}` | 删掉下载任务与它的运行记录（不动已下载的数据）；正在跑的不删。 | `—` | 200 |
| PATCH | `/api/qm/data-jobs/{job_id}` | 修改下载任务（只改带了的字段；id 不动）。暂停 / 恢复就是改 enabled。 | `body! {id:str \| None?, title:str \| None?, source:str \| None?, market:str \| None?, codes:list[str] \| str \| None?, exchanges:list[str] \| str \| None?, start:str \| None?, end:str \| None?, adjust:str \| None?, cadence:str \| None?, at:str \| None?, enabled:bool \| None?, notes:str \| None?}` | 200 |
| GET | `/api/qm/data-jobs/{job_id}/history` | 一个下载任务最近的运行记录（新的在前）：结论、行数、逐代码的错误、触发方式。没有这个下载任务回 404—— 与「有这个任务、还没跑过」的 200 + 空列表分开（此前两者都是 200 + 空列表，客户端分不出任务在不在，2026-12-22 文档验证 D14-06）。 | `limit:int=30` | 200 |
| POST | `/api/qm/data-jobs/{job_id}/run` | 立即在后台跑一个下载任务（缺省增量）；同一个任务已在跑则 409。进度看 history。 | `body! {full:bool=False}` | 200 |
| GET | `/api/qm/datasets` | 数据集总目录：开源日线、期权行情、数据根里的用户文件（行数、列、时间范围、代码数、大小、更新时间、哪个代码掉队）， finhack 数据中枢逐市场一行（`hub:<市场>`，只读）外加基础表一行（`hub:tables`），还有下载任务与数据区回收站。 没有数值解释器的机器上数据集那一段如实说明原因，后两段照常。 | `—` | 200 |
| POST | `/api/qm/datasets/audit` | 对一个数据集做体检（重复入库 / 缺口 / 复权因子坏点 / 幸存者偏差）：要有时间列与代码列。 数据中枢的 `hub:<市场>` 只体检最新一年那一片日线（目录里 `auditable` 为真的才能体检）。 | `body! {id:str}` | 200 |
| GET | `/api/qm/datasets/detail` | 一个数据集：有哪些列、前几行、逐代码覆盖到哪一天、空值比例。`id` 取自总目录。 数据中枢的 `hub:<市场>` 取最新一年分片（`note` 里写明），`hub:tables` 给基础表清单与现数的行数（`tables`）。 | `id:str；rows:int=20` | 200 |
| POST | `/api/qm/datasets/remove` | 数据集移进回收站（能恢复，见 files/trash）。开源日线与期权只能整个数据集删；正被下载任务写着的不删； 数据中枢的东西（`hub:…`）只读，一律 400。 | `body! {id:str}` | 200 |
| GET | `/api/qm/file` | 下载（或内联打开）白名单里的一个文件：`area` 取 research / sessions / data / tasks，`path` 取自 files。 `download=1` 强制按附件下载。配置与密钥、隐藏文件、符号链接、系统目录一律 404；超过 512 KB 的文件 413（请用命令行取）。 | `area:str；path:str；download:int=0` | 200 |
| GET | `/api/qm/files` | 全局文件检索：研究产物、会话文件、数据、任务书四个区域；按关键字、扩展名、工作区 / 会话、分组筛， 按修改时间 / 大小 / 文件名排。只列白名单里的位置；每条带能不能删、不能删的原因。 | `area:str=''；q:str=''；ext:str=''；ws:str=''；group:str=''；limit:int=100；offset:int=0；sort:str='mtime'` | 200 |
| POST | `/api/qm/files/delete` | 把一批文件移进回收站（能恢复）：`items` 是 [{area, path}]。在跑的研究、只读区域、系统文件逐条说原因不动。 | `body! {items:list}` | 200 |
| POST | `/api/qm/files/restore` | 把回收站里的一个条目恢复到原处（原处已有东西时不覆盖）。 | `body! {id:str}` | 200 |
| GET | `/api/qm/files/trash` | 回收站：从哪删的、什么时候、多大。旧式的研究回收站（整次研究）只列出来，不能在这里恢复。 | `—` | 200 |
| POST | `/api/qm/files/upload` | 把一个文件放进数据区（data/uploads/）：CSV / parquet 会出现在数据集总目录里。不覆盖同名文件，上限 500 MB。 | `file:UploadFile` | 200 |
| GET | `/api/qm/files/usage` | 各区域占多少磁盘、最大的几个工作区 / 会话、最大的几个文件。 | `top:int=10` | 200 |
| GET | `/api/qm/finhack/{path:path}` | 只读反代 finhack 自带 HTTP 服务：/api/qm/finhack/vendors → finhack /api/vendors。只放行只读前缀（/api/markets、 /api/factors、/api/backtests、/api/vendors 等，与 FinhackAPI 工具同一套白名单），触发类与删除类一律 400；配了引擎而服务 不可达才 503。没配内置引擎（pip 安装的常态：找不到 finhack 可执行文件）回 200 与 `unavailable: true` 的说明，不是 503。 | `—` | 200 |
| GET | `/api/qm/health` | QuantMan 面探活：身份、版本、依赖的 loadn 版本。无副作用。 | `—` | 200 |
| GET | `/api/qm/lessons` | 教训库：按状态 / 领域筛，附带各状态的条数。status 给了不认识的值返回 400。 | `status:str \| None=None；domain:str \| None=None` | 200 |
| POST | `/api/qm/lessons` | 往教训库加一条（一句话、触发条件、证据）；写不进去返回 400 并说明原因。带 `evidence` 时每一项都要是 `source_run` 工作区里真实存在的相对路径（如 `artifacts/report.md`），那次研究也要存在，否则 400。 | `body! {lesson:str, domain:str, trigger:str='', evidence:list[str] \| None?, source_run:str='', body:str=''}` | 201 |
| POST | `/api/qm/lessons/{lesson_id}/status` | 改一条教训的状态（采纳 / 驳回）；没有这条教训或状态值不认识时返回 4xx 并说明原因。 | `body! {status:str}` | 200 |
| GET | `/api/qm/llm` | 当前生效的模型端点（密钥只给指纹）。dashboard「设置」页与命令行 `quantman model show` 同一份。 | `—` | 200 |
| POST | `/api/qm/llm` | 写入模型端点（落 config.yaml，0600）。没传的字段保留原值；只有空白的 api_key 回 400（要保留原密钥就不要传这个字段， 文件没有改动），provider 只认 openai_compat / anthropic（表外取值回 400）。写完要重启控制面才生效于已存在的会话。 | `body! {provider:str \| None?, base_url:str \| None?, model:str \| None?, api_key:str \| None?}` | 200 |
| POST | `/api/qm/llm/endpoints` | 新增或更新池里的一个端点（按 name）。没传 api_key / priority 时，已有同名端点保留原密钥与原优先级（新端点的优先级是 100）； 只有空白的密钥拒掉（与命令行同口径）。 「读出整池 → 换这一个 → 整池写回」在 pool.upsert_endpoint 里整段上锁：并发新增不丢端点、不写坏 config.yaml。 | `body! {name:str, provider:str, base_url:str='', model:str, api_key:str \| None?, priority:int \| None?}` | 200 |
| DELETE | `/api/qm/llm/endpoints/{name}` | 从池里删掉一个端点（池里没有这个名字时 removed 为空，文件不动）。删了之后至少还会剩下缺省端点（engines.loadn） 或环境变量那个。 | `—` | 200 |
| POST | `/api/qm/llm/endpoints/{name}/test` | 只测池里的某一个端点（真打一次：列模型 + 一条极短对话）。 | `—` | 200 |
| GET | `/api/qm/llm/pool` | 端点池现状：每个端点是否可用、还要冷却多久、最近二十条冷却事件。密钥只给指纹。 | `—` | 200 |
| POST | `/api/qm/llm/test` | 真打一次端点（列模型 + 一条极短对话）。失败时带可操作提示。 | `—` | 200 |
| GET | `/api/qm/research` | 研究运行（命令行与网页下发的都在内）：结果、轮次、token；`gate=1` 时带门禁结论。 `when` 是这次研究开始的时间，带时区的 ISO 8601（此前是 `MM-DD HH:MM` 这种不带年份与时区的短格式，与约定不符；dashboard 不读这个字段）。 | `limit:int=8；gate:int=0` | 200 |
| GET | `/api/qm/research/{slug}/export` | 把研报导出成**自包含**的 HTML（图片内联、样式内嵌），发给同事直接双击就能看。`format` 只认 `html`（缺省， 不分大小写：`HTML` 照样导出），其它值回 400——不留一个看似可选、实际不生效的旋钮（此前 `format=docx` 照样回 HTML， 2026-12-22 净室实测）。 | `format:str='html'` | 200 |
| GET | `/api/qm/research/{slug}/file` | 读研究工作区白名单内的一个文件；`render=html` 把 Markdown 转成消毒过的自包含 HTML。 | `path:str；render:str=''` | 200 |
| GET | `/api/qm/research/{slug}/files` | 研究工作区的产物清单（只读）：只看 `artifacts/`、`notes/` 与顶层 `attestations.json`。 | `—` | 200 |
| GET | `/api/qm/research/{slug}/series` | 把工作区里的一份 CSV 读成数值序列给 dashboard 画图（只读；只放行 artifacts/ notes/ work/ 下的 .csv）。 | `path:str` | 200 |
| GET | `/api/qm/runs` | 研究运行（给 dashboard 的「研究任务 / 案例」视图）：任务标题、领域、头条结论、门禁结论、是否在跑。 | `limit:int=40` | 200 |
| GET | `/api/qm/runs/compare` | 实验对比：2–6 次研究并排（基本信息 / 结论 / 门禁逐关 / 同名 CSV）。`slugs` 逗号分隔。 条数不对（少于 2 次或多于 6 次）回 422 而 `detail` 是一句话字符串——这是「422 的 detail 是对象数组」约定的例外，按字符串读 （2026-12-22 文档验证 D14-02）。 | `slugs:str` | 200 |
| DELETE | `/api/qm/runs/{slug}` | 删一次研究：**移进 `research/.trash/` 而不是真删**（可手工捞回）；控制面下发的任务还在跑时拒绝（409，先到「任务运行」里取消）。 | `—` | 200 |
| GET | `/api/qm/runs/{slug}` | 一次研究的过程时间线、声明与证据、各道门的结果、产物清单。slug 不合法或不存在返回 404。 `running` / `steer_pending` 与 `/runs/{slug}/steer` 同一判据：在跑只认一处（控制面下发、此刻在跑的才算在跑）； `steer_pending` 是写了还没被引擎消费的插话条数，与 `/steer` 的 `pending` 同一个算法——研究停了以后没消费的照样计（续跑时才消费）。 | `—` | 200 |
| GET | `/api/qm/runs/{slug}/context` | 这次研究的上下文构成：按轮次、按引擎轮统计工具结果 / 助手输出 / 思考的字节数与 token 用量。只有长度，没有内容。 | `—` | 200 |
| POST | `/api/qm/runs/{slug}/reproduce` | 同一任务书、同一口径再跑一次，结果进「对比」：任务库里的研究重新下发；基准用例重跑该题； 其余的（命令行自由研究、`demo seed` 的示例研究）没有可重放的任务书——回 409 如实拒绝，要复现先「存为任务」； 同一任务已有一份下发在跑、或这一题已从基准里下线，也是 409。原研究用到的数据文件变过时带 `data_changed` 提示。 | `body? {任意 JSON}` | 202 |
| POST | `/api/qm/runs/{slug}/save-task` | 把一次研究沉淀成任务书模板（G5）：聊出一个好问题，应该能一键变成可复用的东西。 | `body? {任意 JSON}` | 200 |
| GET | `/api/qm/runs/{slug}/steer` | 这次研究的插话：全部、已消费、待消费（`pending` 与 `/runs/{slug}` 详情的 `steer_pending` 同一个算法）。 | `—` | 200 |
| POST | `/api/qm/runs/{slug}/steer` | 给正在跑的研究插一句话：引擎在下一轮调用模型前消费。只对控制面下发、此刻在跑的研究有效。 | `body! {text:str}` | 200 |
| POST | `/api/qm/runs/{slug}/verify` | 对照裁决时封存的哈希复核证据（改了 / 缺了 / 数据变过逐个点名）。 | `—` | 200 |
| GET | `/api/qm/task-runs` | 下发记录：在跑的（带日志尾部）与最近结束的。 | `—` | 200 |
| POST | `/api/qm/task-runs/{token}/cancel` | 取消一次在跑的下发：给整个进程组发终止信号，宽限期后还没退再强杀；返回这条下发的最新记录。没有这次下发返回 404。 | `—` | 200 |
| GET | `/api/qm/tasks` | 任务库 + 哪些任务此刻有下发在跑。 | `—` | 200 |
| POST | `/api/qm/tasks/{task_id}/run` | 下发任务库里的一个任务（独立进程组；日志落盘；同一任务同时只许一份）。任务库里没有这个任务回 404 （`detail` 只点名最接近的两三个）；同一任务已有一份在跑才是 409。 | `body! {yolo:bool=False, max_turns:int \| None?, attempts:int \| None?, timeout_s:float=14400, resume:bool=False, note:str \| None?}` | 202 |
| GET | `/api/qm/topics` | 按研究问题聚合：每个问题几次尝试、几次过门禁、最新结论。首回可能要算几秒（后台线程），`computing` 为真时先回上一份。 | `—` | 200 |
| GET | `/api/qm/topics/detail` | 一个问题的全部尝试：每次的门禁 / 结论 / 花费、逐轮血缘（指令摘要）、用到的数据。 | `key:str` | 200 |

<!-- api:auto-end -->
