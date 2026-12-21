# QuantMan 架构

> 一句话：**HelmOPC 负责（曾用名 loadn）让 agent 跑起来，finhack 负责量化研究本身，QuantMan 负责把两者接成一个可交付的产品。**
> 三层各司其职，边界由「不 import」这条硬约束守着。

## 1. 三层与边界

```
┌──────────────────────────────────────────────────────────────────┐
│  产品层  quantman/（含 packs/）+ web/       GPL-3.0-or-later      │
│  命令行 · dashboard · 任务书 · 技能 · 数字员工 · 研究门禁          │
├──────────────────────────────────────────────────────────────────┤
│  agent 层  HelmOPC  (Apache-2.0)  ← 唯一的底层 agent 框架         │
│  引擎（工具调用/多轮/子代理）· Web 控制面 · 安全栈（egress/沙箱）   │
├──────────────────────────────────────────────────────────────────┤
│  量化投研层  finhack  (GPL-3.0 / 商业双授权)  ← 外部程序，不 import │
│  数据采集 · 因子 · 挖掘 · 训练 · 回测（CLI + 自带 HTTP 服务）       │
└──────────────────────────────────────────────────────────────────┘
```

**两条硬边界，由测试守着（不是靠自觉）：**

| 边界 | 规则 | 守卫 |
|---|---|---|
| QuantMan ↔ finhack | **绝不 `import finhack`**：只当外部程序调用（CLI / HTTP） | `tests/test_license_boundary.py::test_quantman_never_imports_finhack` |
| 产品层 ↔ HelmOPC | 只用 HelmOPC 的公开缝（entry point 组 `helmopc.webui.routers`、`server.frontend_dist`），不改上游源码 | `tests/test_doctor.py::test_seams_present_in_installed_engine` |

为什么要这两条：finhack 是重依赖（pandas/pyarrow/一大堆），import 会把两套环境绑死；
HelmOPC 是上游，改它等于给自己造一个分叉，升级一次崩一次。

## 2. 目录

```
quantman/
  cli.py            命令行入口（24 个子命令，逐条见 docs/cli.md）
  bootstrap.py      init：建数据根、写 config.yaml、装 packs、自建 finhack 项目
  agent.py          命令行研究：拼引擎环境、写任务书、跑引擎、落事件流
  llm.py            模型端点：解析 / 写入 / 验证 / 预设（CLI 与 dashboard 共用）
  doctor.py         环境体检：模型端点 / 引擎 / 白标缝 / finhack / 分析解释器
  launcher.py       任务下发：独立进程组、日志、取消、收尸
  gates.py          确定性研究门禁（五道）
  runs.py           研究运行与对比（读工作区，不解析事件流全文）
  research_files.py 研究产物读取（白名单子树、防路径穿越与符号链接逃逸）
  datajobs.py       数据下载任务：定义 / 增量执行 / 运行记录 / 到期调度（serve 里每分钟查一次）
  datasets.py       数据集总目录（定位 / 删除 / 恢复；扫描交给数值解释器的 lab/datasets）
  fileindex.py      全局文件索引：四区域白名单、检索、占用、删除与导入
  trash.py          回收站（删除一律先进这里，留清单，能恢复）
  api.py            dashboard 的 HTTP 路由（经 entry point 挂进 helmopc-web；数据与文件的路由在 api_data.py）
  server.py         serve：把 helmopc-web 控制面按 QuantMan 的数据根拉起来
  enginewrap.py     引擎包装：控制面起引擎时补齐 QuantMan 环境
  _proc.py          跨平台进程控制（进程组 / 存活探测 / 降级）
  guard.py          进程内命令守卫（补引擎 Bash 规则在管道上的盲区）
  pool.py / steer.py 端点池（限流冷却、换端点续跑）与运行中干预（插话、停下来问人）
  lessons.py / archive.py 教训库（影子模式）与研究工作区归档
  evidence.py / ctxstats.py / topics.py 证据封存与复核、上下文构成遥测、按问题看研究
  bench/            研究基准（七个带已知真值的合成用例）
  mcp_server.py / customtools.py 作为 MCP 服务；声明式自定义工具
  lab/              数值栈：数据 / 数据集目录 / 定价 / 资产定价 / 组合 / 波动率 / 期权 / 归因
  adapters/qlib     qlib 适配器
  packs/            随包分发的内容：角色 / 技能 / 数字员工 / 工具 / 任务库 / 引擎守则
web/                React 19 + Vite + TypeScript 的 dashboard
tests/              单元 + 端到端（含真浏览器冒烟）
```

## 3. 一次研究的数据流

```
任务书(packs/tasks/*.md 或你的一句话)
   │
   ├─ CLI：quantman research / quantman task run ──┐
   │                                              ▼
   └─ dashboard：POST /api/qm/tasks/{id}/run → launcher（独立进程组）
                                                  │
                                                  ▼
                            HelmOPC 引擎（HELMOPC_HOME=<数据根>/engine_home）
                                │  调工具：FinhackCLI / QuantPanel / QuantPortfolio …
                                ▼
                    <数据根>/research/<时间戳-slug>/
                      artifacts/    研报、图（交付物）
                      notes/        过程笔记、复核意见
                      work/         脚本、结果文件、stream.jsonl（审计流）
                      attestations.json  三项必需的声明 + 研究声明五键 + 证据登记
                                                  │
                                                  ▼
                              quantman gate check <工作区>
                                五道门：声明 / 规则模式 / 股票池 / 前视 / 数字可溯源
                                退出码即裁决 —— 引擎说做完了不算做完
```

**为什么要门禁**：agent 会「说做完了」。实测见过输出退化成乱码后以 success 收工、见过研报里
出现追不到来源的数字。门禁是确定性的，不信任模型的自我评价。

## 4. 两条执行路径必须同源

| 路径 | 谁起引擎 | 端点配置从哪来 |
|---|---|---|
| dashboard | helmopc-web 控制面（`engines.helmopc` → `HELMOPC_*` 环境变量） | `config.yaml` |
| 命令行 | `quantman research` 自己 `Popen` | **`bootstrap.llm_overrides` 从同一份 `config.yaml` 注入** |

这条是踩过坑补的：此前命令行这条路不读配置文件，改了 `config.yaml` 命令行研究照样打不到自己的端点。
同类问题还有 `QUANTMAN_*` 到不了引擎（控制面起引擎走环境白名单），用 `quantman-engine` 包装在 exec 前补齐。

## 5. 安全边界

- **交易只读**：只查行情 / 账户 / 持仓 / 委托 / 成交；下单未实现，也没有开关。
- **只读挂载**：行情目录与面板以符号链接只读挂接；会写共享目录的命令（`collector`、`kline cache`）在工具层直接拒绝。
- **产物读取**：`research/` 只放行 `artifacts/`、`notes/` 与 `work/` 下的 csv/json；逐级解析后必须仍在白名单内，
  符号链接逃逸与路径穿越一律拒；单文件有大小上限。
- **预览沙箱**：Markdown 渲染出的 HTML 进 `sandbox=""` 的 iframe，没有脚本权限，令牌不进 URL。
- **密钥**：`quantman model set` 写 `config.yaml`（0600），接口与页面只回指纹，永不回明文。

## 6. 扩展点

| 想加什么 | 加在哪 | 说明 |
|---|---|---|
| 一个研究任务 | `quantman/packs/tasks/*.md` | front-matter 写 `id/title/needs/gate/writes/domain`，正文即任务书 |
| 一个技能 | `quantman/packs/skills/<name>/SKILL.md` | 引擎索引 `$HELMOPC_HOME/skills`，init 时装一份过去 |
| 一个数字员工 | `quantman/packs/agents/*.md` | front-matter 声明工具面（只能是内建工具） |
| 一个工具 | `quantman/packs/extensions/quant_tools.py` | 继承 `helmopc.tools.base.Tool`，经 entry point 组注册 |
| 一个数值配方 | `quantman/lab/<name>.py` + `RECIPES` | 统一在数值解释器里子进程执行（JSON 进 JSON 出） |
| 一个 dashboard 页面 | `web/src/*.tsx` + `App.tsx` 的 `NAV` | 路由是 hash 路由 |

## 7. 已知的设计妥协（诚实登记）

- **finhack 打进镜像，但不进 QuantMan 的环境**：完整镜像（Dockerfile 缺省目标 `app`）在构建时把 finhack 从上游钉住的
  提交装进独立环境 `/opt/fh`，与 QuantMan 的依赖装在两套环境里互不相干；调用层不变（子进程 + 共享文件系统，不 import）。
  没有「另起一个 finhack 容器给 QuantMan 用」——跨容器要再造一层远程执行协议（命令、环境、超时、取消、取回结果），
  换来的只是镜像小一点；独立镜像（`--target finhack`）只给单独跑 finhack 的场景。`/opt/fh/bin` 不进 `PATH`：
  引擎在同一个容器里，裸 `finhack` 会绕开 `quantman finhack` 的守卫。
- **镜像里的 finhack 版本钉死**：finhack 源码提交写死在 Dockerfile（`FINHACK_REF`），升级靠重建；缺系统库这类
  「装得上、跑不起来」的问题靠构建期全量 import 自检（`deploy/finhack/check-imports.py`）拦在构建时。
- **控制面起引擎走环境白名单**：dashboard 会话由控制面起引擎，`QUANTMAN_*` 到不了它——用 `quantman-engine` 包装在 exec 前补齐；
  命令行研究这条路（`quantman research` / `task run` 自己拉起子进程）把 `QUANTMAN_*` 直接带过去，另有点名透传清单
  （`config.yaml` 的 `engines.helmopc.pass_env`，见 `docs/deploy.md`）。没改上游源码。
- **pip 安装形态的 dashboard 是预构建产物**：`scripts/build_wheel.sh` 先 `npm run build` 再把 `web/dist`
  塞进 `quantman/static`；不从源码构建就只能用占位页。
- **Windows/macOS 只有静态审计**：进程控制与符号链接都做了降级，但没有真机验证。

### 2026-12-14 追加：围着「一次研究」的外围八件

- **端点池**（`pool.py`）：端点按优先级排队，限流后冷却并换端点续跑——处置逻辑从一次性的队列脚本收进产品；不依赖引擎的模型档位。
- **运行中干预**（`steer.py` + `task run`）：用引擎现成的 steer 插话通道；「停下来问人」不改上游——约定 `work/ASK.md`，
  运行以退出码 3 停下，回答经既有的 `--resume --note` 回去。
- **预算**：任务书 `max_tokens / max_resumes`；用量从 `session.history.jsonl` 的 result 事件累加（事件流里逐消息的 usage 恒为 0）。
- **上下文构成遥测**（`ctxstats.py`）：只统计长度与次数；token 取自轮次级 result，字节取自事件流。
- **研究基准**（`bench/`）：每题一个隔离的数据根（`QUANTMAN_HOME` 换掉，`QUANTMAN_MARKET / DB / PANEL` 指到不存在的位置），
  同一套引擎与工具跑一遍，`answers.json` 逐键判分；真值由参考算法从数据算出，不抄生成参数。
- **按问题看研究**（`topics.py`，研究记录页的一种看法，详情是独立路由 `#/topics/<key>`）：不另造存储——问题键、血缘（`session.history.jsonl` 每轮的指令摘要）、用到的数据（事件流里的工具参数）都从现有产物读出。
- **界面上的对象只有几种**（`web/src/ui.tsx` 的 `DetailHead`）：研究、对话、问题、对比、任务书共用一个详情头；侧栏十个入口按对象分组，
  内置回测引擎自己的原始记录不配一级入口（折叠在「它能做什么」页尾，排错用）。
- **证据封存**（`evidence.py`）：裁决通过那一刻把证据文件的 sha256 与数据文件的指纹写进 `verdict.json`；它证明「裁决之后证据没被动过」，
  **不证明裁决本身不可伪造**（verdict.json 没有签名）。
- **MCP 服务**（`mcp_server.py`）与**声明式自定义工具**（`customtools.py`）：前者只读 + 下发任务，取消 / 删除 / 审批不暴露；
  后者不经 shell、占位符只能来自声明的参数，坏文件不阻塞引擎。
