# QuantMan

[English](README.en.md)

> **给它一个投研任务，它交回一份可核查的研报。**
>
> 开源量化研究智能体：以 **HelmOPC**（曾用名 loadn）为唯一底层 agent 框架，以 **finhack** 为底层量化投研框架，可插接 qlib 等开源量化工具。
> 许可：GPL-3.0-or-later。**Pre-Alpha**：命令行、研究门禁与 dashboard 已可用，详见状态表。
>
> 最新版本 **v0.1.7**（2026-12-24）：[发布页](https://github.com/woldy/quantman/releases/tag/v0.1.7) · [变更记录](CHANGELOG.md) · [安装](docs/install.md)

## 它长什么样

![概览](docs/assets/screenshots/overview.jpg)

| 研究记录（全部记录 / 案例 / 按问题三种看法） | 一次研究（结论 / 过程 / 证据 / 上下文） |
|---|---|
| ![研究记录](docs/assets/screenshots/studies.jpg) | ![研究详情](docs/assets/screenshots/run-result.jpg) |

| 研究记录 · 按问题：同一问题的所有尝试 | 基准：研究员的结论对不对 |
|---|---|
| ![按问题](docs/assets/screenshots/topics.jpg) | ![基准](docs/assets/screenshots/bench.jpg) |

录屏（v0.1.7 的真实界面，每段不到一分钟、原速。GitHub 的 Markdown 不内嵌视频，下面是 3 帧 / 秒的 GIF 动图；
原画质视频在网页版 <https://quantman.cn> 里内嵌播放）：

| ![从安装到打开面板（GIF，3 帧 / 秒）](docs/assets/recordings/install-and-first-look.gif) | ![第一次研究（GIF，3 帧 / 秒）](docs/assets/recordings/first-research.gif) |
|---|---|
| **从安装到打开面板**：pip 安装 → init → 示例数据 → 配端点 → doctor → serve（终端那一段是真实命令与输出的回放） | **第一次研究**：新建对话 → 发一句话 → 实时流里的工具调用 → 侧栏产物 → 研究详情（结果 / 过程 / 证据） |

另两段（GIF 在各自的文档页里，这里给原画质视频）：[数据与文件](docs/assets/recordings/data-and-files.mp4)（总目录 → 查看 → 体检 → 下载任务；上传 → 检索 → 回收站 → 恢复） ·
[任务库与对比](docs/assets/recordings/tasks-and-compare.mp4)（按领域分组 → 读任务书 → 从页面下发 → 并排对比）。
录屏里的对话由演示用的假模型驱动（`HELMOPC_PROVIDER=fake`），数据是示例行情（合成数据），不含任何密钥与真实研究内容。

更多：[任务库](docs/assets/screenshots/tasks.jpg) · [案例](docs/assets/screenshots/cases.jpg) · [一个问题的全部尝试](docs/assets/screenshots/topic-detail.jpg) · [它能做什么](docs/assets/screenshots/capabilities.jpg) ·
[上下文构成](docs/assets/screenshots/run-context.jpg) · [教训](docs/assets/screenshots/lessons.jpg) · [设置（含端点池）](docs/assets/screenshots/settings.jpg)。
截图来自 `quantman demo seed` 生成的示例数据根（合成数据，不含任何真实研究内容）。

## 三层结构

| 层 | 是什么 | 许可 |
|---|---|---|
| agent 层 | [HelmOPC](https://github.com/helmopc/helmopc)（曾用名 loadn）：agent 引擎 + Web 控制面 + 安全栈 | Apache-2.0 |
| 量化投研层 | [finhack](https://github.com/FinHackCN/finhack)：数据采集、因子、挖掘、训练、回测（外部程序，CLI/HTTP 调用） | GPL-3.0 / 商业双授权 |
| 产品层 | 本仓库：`quantman` 命令行、`web/` dashboard、`quantman/packs/` 工具包 | GPL-3.0-or-later |

QuantMan 不 import finhack：把它当独立程序调用（命令行 + HTTP），回测写在自己建的 finhack 项目里，
行情目录以符号链接**只读**挂接。本仓库不分发 finhack 源码；Docker 镜像在构建时从 finhack 上游钉住的提交把它装进
独立环境（见 [部署](docs/deploy.md)）。ARTEX 只作调研借鉴（通用 agent 内核 + 领域产品），不含其任何代码。

## 快速开始（约 5 分钟）

三种装法，完整步骤、排错与升级见[安装与排错](docs/install.md)：

- **有 Docker**（最省事）：`curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --with-demo`
  ——预构建镜像自带 finhack，装完打开 http://127.0.0.1:8793，按提示配模型端点。
- **装进自己的 Python 环境**：从[发布页](https://github.com/woldy/quantman/releases/tag/v0.1.7)下载 wheel，按下面四步走。
- **要改代码**：见下面[从源码安装](#从源码安装开发者)。

```bash
# 0) 先备好 Python 3.11–3.12（Ubuntu 22.04 自带的是 3.10）
#    Ubuntu：sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt update && sudo apt install python3.12 python3.12-venv
#    macOS：brew install python@3.12      Windows：python.org 的安装包（勾选 Add python.exe to PATH）
#    Windows 下把下面的 python3.12 换成 py -3.12，.venv/bin/ 换成 .venv\Scripts\
python3.12 -m venv .venv

# 1) 装：在发布页下载 quantman-0.1.7-py3-none-any.whl 与 SHA256SUMS，在下载目录里
sha256sum -c SHA256SUMS --ignore-missing            # 核对下载的文件没被动过；签名怎么核对见 docs/deploy.md
.venv/bin/pip install "./quantman-0.1.7-py3-none-any.whl[lab,lab-quantlib,open-data]"   # 数值栈、QuantLib、开源数据接口（akshare）；界面与工具包都在 wheel 里
.venv/bin/quantman --version                        # quantman 0.1.7

# 2) 建数据根（~/.quantman）：配置、工具包、自建 finhack 项目（幂等）
#    没装 finhack 时这一步会跳过建项目（⚠ 提示，退出码 0）；不想看到提示加 --skip-finhack
.venv/bin/quantman init
.venv/bin/quantman demo seed                          # 可选：示例行情 + 三份示例研究，先看看产品长什么样

# 3) 配模型端点——QuantMan 靠大模型做研究，这一步不做任何研究都跑不起来
.venv/bin/quantman model presets                        # 内置 11 家：智谱 / DeepSeek / 通义 / Moonshot / OpenAI / Ollama / vLLM …
.venv/bin/quantman model set --preset deepseek --api-key-stdin
#   ↑ 粘贴密钥回车（不回显、不进 shell 历史）；也可以 --api-key <密钥> 或 --api-key-env DEEPSEEK_API_KEY
.venv/bin/quantman model test                           # 真打一次端点：列模型 + 一条极短对话，401/404/超时都有人话提示

# 4) 体检并启动
.venv/bin/quantman doctor                               # 必需项：模型端点 / HelmOPC 引擎 / 白标缝 / finhack（pip 安装没带 finhack 时这一项是 ✗，不影响起服务）
.venv/bin/quantman serve                                # http://127.0.0.1:8793（设置页也能改模型端点）；启动时打印自动生成的访问令牌文件的位置（数据根 var/server_token；令牌本身不打印，看它：cat ~/.quantman/var/server_token）
```

没配密钥也能先看个大概：`quantman demo seed` 之后打开 dashboard 就是带示例数据的样子；`quantman research "你的问题" --provider fake` 是零 token 冒烟
（只有一句话的收尾：不产研报，也不会有门禁裁决文件），
`quantman task list` 看内置的量化投研任务。容器部署用环境变量配端点：
`HELMOPC_PROVIDER / HELMOPC_BASE_URL / HELMOPC_API_KEY / HELMOPC_MODEL`（见 `.env.example`）。

`pip install "quantman[lab,lab-quantlib,open-data]"`（Python 3.11+；只装核心就去掉方括号——能对话与研究，但没有数值栈、拉不了开源行情）。也可以从[发布页](https://github.com/woldy/quantman/releases/latest)下载 wheel 与源码包。

### 从源码安装（开发者）

```bash
git clone https://github.com/woldy/quantman.git && cd quantman
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev,lab,lab-quantlib,open-data]"       # HelmOPC（agent 框架，>=0.9.4）会作为依赖从 PyPI 一起装好
.venv/bin/pip install -e ".[lab-factor,lab-perf,lab-portfolio,lab-talib,open-data-yf]"   # 可选：独立裁判与港美股数据（都是 MIT·BSD·Apache）
cd web && npm ci && npm run lint && npm run build && cd ..          # dashboard 是前端产物，源码检出要自己构建（Node 22；约 10 秒）
```

之后同上面第 2–4 步（`quantman init` 会自动指向 `web/dist`）。要改镜像里的东西、或需要 arm64 镜像：
`cp .env.example .env && docker compose up -d --build`（见 [部署](docs/deploy.md)）。模型端点的完整说明（预设表、协议差异、常见报错）见 [模型端点配置](docs/llm.md)。

## 你得到什么

- **研究会话**：HelmOPC 引擎驱动研究；agent 有十七个领域工具——finhack 系（FinhackCLI、FinhackAPI、QuantPanel、
  QuantBacktest、QuantReport、QuantTrade，以及可选的 QuantQlib）与数值栈系（QuantMarketData、QuantPricing、
  QuantAssetPricing、QuantPortfolio、QuantVol、QuantOptions、QuantAttribution，以及 2026-12-15 新增的 QuantFactor
  因子诊断、QuantPerformance 绩效与对拍、QuantSignals 技术指标），十个技能与五个数字员工。
- **接了更多开源工具，并且互相对拍**：因子诊断（IC / 分层 / 换手 / 衰减）、组合的尾部风险目标（最小 CVaR / CDaR、
  鲁棒均值方差、持仓只数约束）与嵌套走样本外验证、技术指标（含 warm-up 敏感性）、港美股开源数据的第三条路（yfinance）。
  产品工具是 QuantMan 自己的配方；alphalens、empyrical、quantstats、skfolio、TA-Lib 只当独立裁判，在测试里逐项对拍
  （夏普 / 回撤 < 1e-8，CVaR / CDaR 目标值 < 1e-7，技术指标逐位）。许可证逐个打开原文核过，口径差逐条写明——见
  [开源金融工具](docs/libraries.md)。
- **不止股票**：数值栈（`[lab]` extras：numpy / pandas / scipy / statsmodels / arch / cvxpy，可选 QuantLib）覆盖
  期权与固收定价（BS / 二项树 / Heston / 蒙特卡洛、隐含波动率曲面、SABR、债券久期、Nelson-Siegel 曲线）、
  资产定价（三因子五因子构建、Newey-West、Fama-MacBeth、事件研究、收益复制）、组合优化（均值方差 / 风险平价 / HRP /
  Black-Litterman 与走样本外回测）、波动率（GARCH / HAR / EWMA / 目标波动）与期权策略回测；数据侧直读数据中枢的
  期货、可转债、基金、指数、外汇、加密与港美股行情及合约条款、净值、财务、宏观等基础表。命令行入口 `quantman lab`。
  见 [多品种量化](docs/multi-asset.md)，一条命令跑一遍六个领域的真实数据小例子：`examples/lab/run_examples.py`。
- **开源数据缺省可用**：QuantMan 是开源项目，不假设你有私有数据——`quantman data fetch-open`（akshare：新浪优先、东方财富备用）
  把 A 股 / 指数 / ETF / 期货主力 / 港美股日线拉到 QuantMan 自己的数据根，与数据中枢同一种分片格式，同一套工具与任务书照常跑；
  本机有数据中枢时自动优先用它（只读挂接，界面标明是私有数据）。
- **一眼能看懂的 dashboard**：侧栏只有十二个入口——概览，加上按你关心的对象分组的四组：研究（任务库 / 直接对话 / 研究记录 / 教训）、
  数据与文件（数据 / 文件）、能力（它能做什么 / 基准）、系统（定时任务 / 成本 / 设置）。「研究记录」是同一批研究的三种看法：全部记录、案例（把每份研报的
  结论先行直接摆在卡片上）、按问题（同一问题的多次尝试）；研究 / 对话 / 问题 / 对比共用同一种详情页——返回、类型、标题、
  元信息总在同一个位置。一次研究的详情是 结果（研报全文）/ 过程（每一次工具调用的时间线）/ 证据（五道门的逐关结果、
  研究声明、登记的证据文件）/ 文件 / 上下文；「它能做什么」摆出工作流、门禁、17 个工具、技能、数字员工、数据地图与运行环境
  （内置回测引擎自己的原始记录折叠在页尾，只给排错用，不占导航）。明暗两套主题。
- **带守卫的执行**：会写共享行情目录的命令（`collector`、`kline cache`）一律拒绝；回测默认
  `FINHACK_RULE_MODE=versioned`；每次执行都留运行记录。
- **确定性研究门禁**：`quantman gate check <工作区>` 核对声明、规则模式、股票池含退市、前视写法，
  以及研报里每个带小数或百分号的数字都能回溯到回测结果、运行参数或**登记的证据文件**（脚本 → 结果文件 → 研报）。
  退出码即裁决；纯因子筛洗不做回测的，必须明写「未回测」。
- **交易只读**：只查行情、账户、持仓、委托、成交；下单未实现，也没有打开它的开关。
- **工具注册表**：`quantman tools doctor` 逐条体检已登记的外部工具。
- **声明式自定义工具**：在数据根 `tools.d/*.yaml` 里写十几行，就给研究员接上一个自己的命令行 / Python 脚本 / HTTP 接口
  （不经 shell；占位符只能来自声明的参数；`quantman tools custom` 逐个点名写错的）。见 [自定义工具](docs/custom-tools.md)。
- **研究基准**：七个带已知真值的合成数据用例（前视 / 幸存者偏差 / 标错的口径 / 重复入库 / 年化频率 / 没有数据…），
  每次换模型、改技能、改任务书之后跑一轮 `quantman bench run`，分数往下走就是改坏了。门禁只管数字可溯源，基准管结论对不对。
- **按问题看研究**（研究记录的一种看法）：同一个研究问题的所有尝试放在一处——试过几次、几次过门禁、最新结论、逐轮血缘（每一轮是谁让谁做的）、用过哪些数据。
- **运行中干预**：研究在跑时能插话（引擎下一轮读到）；研究员拿不准只有你能定的事会停下来写 `ASK.md`，页面上回答它再继续；
  任务书可设 `budget.max_tokens / max_resumes`，过 80% 强制收尾。
- **端点池**：多个模型端点按优先级排队，被网关限流的进冷却、换下一个接着同一个会话续跑（`quantman model endpoints`）。
- **证据封存与复现**：门禁通过那一刻把证据文件的哈希与数据指纹写进裁决，`quantman gate verify` 离线复核改没改；一键按同一任务书复现并进对比。
- **教训库（影子模式）**：研究结题后把「下次还会踩的坑」记下来；新教训只展示，你点过采纳才附进同领域的任务书。
- **上下文构成遥测**：按轮看工具结果 / 助手输出 / 思考各占多少字节，长研究为什么越跑越慢有数可查（只有长度，没有内容）。
- **作为 MCP 服务**：`quantman mcp` 把 QuantMan 暴露给 Claude Code / Cursor / 自己的 agent（只读 + 下发任务，不暴露取消 / 删除 / 审批）。见 [MCP](docs/mcp.md)。
- **数据不会被悄悄删掉**：删除进回收站、归档只搬不删；真要释放磁盘走 `archive export` → `archive purge --apply --yes`，
  只删「有导出且逐文件核对一致」的归档。

## 给它任务

QuantMan 是一个 agent：你给它具体的研究任务，它调工具去做，留下可核查的产物，最后由确定性门禁裁决。
仓库自带一个任务库（`quantman/packs/tasks/`，可在数据根 `tasks/` 下增删改）：

```bash
quantman task list                     # 33 个：数据体检 · 回测 · 因子 · 指数与择时 · 定投 · 日历与宽度 · 幸存者偏差 · 独立复核 …
quantman task show low-vol-factor      # 看任务正文（即下发给研究员的任务书）
quantman task run data-health --yolo   # 下发；会写文件的任务要 --yolo 才能自主写（没有平台策略层兜底）
```

- 标了「门禁：required」的任务以 `quantman gate check` 收口，退出码即裁决——引擎说做完了不算做完。
- 每次研究一个工作区（`~/.quantman/research/<时间戳-slug>/`）：`artifacts/` 是交付物，`notes/` 是过程记录，
  `work/` 是脚本、结果文件与引擎事件流（`work/stream.jsonl`，可审计）。
- 自己写任务：一个 markdown 文件，front-matter 写 `id / title / needs / gate / writes`，正文就是任务书。
  也可以不给任务书，直接 `quantman research "你的研究问题"`。

## 状态

| 能力 | 状态 |
|---|---|
| 命令行 24 个子命令（逐条见[命令行参考](docs/cli.md)）：环境 `doctor` / `init` / `serve`（`web` 为别名）/ `status`；模型 `model`（含端点池）；研究 `research` / `task` / `gate`（check / verify / seal）/ `sessions` / `cost` / `ctx` / `archive` / `lesson` / `bench`；数据与扩展 `data` / `files` / `lab` / `tools` / `mcp` / `demo` / `finhack --` / `helmopc --`（别名 `loadn --`） | 已实现 |
| `lab`（定价 / 资产定价 / 组合 / 波动率 / 期权 / 多资产数据）与 `data`（期权行情采集 / 导入 / 现状）：数值栈各配方两套引擎互验（纯 Python 对 QuantLib 到 1e-9） | 已实现，合成数据与真实数据两套用例 |
| dashboard：十二个入口（概览；研究：任务库 / 直接对话 / 研究记录 / 教训；数据与文件：数据 / 文件；能力：它能做什么 / 基准；系统：定时任务 / 成本 / 设置）；研究记录三种看法（全部记录 / 案例 / 按问题）；研究、对话、问题、对比共用一种详情页（结果 / 过程 / 证据 / 文件 / 上下文）；直接对话（新建 + 实时流 + 发消息 + **历史回看** + 任务清单 + **计划卡** + **审批卡** + 产物预览 + 文件上传）；会话改名 / 删除；定时任务；成本面板；设置页（含端点池）；内置引擎的原始记录（折叠在「它能做什么」页尾）；明暗主题 | 已实现 |
| 内置任务用真实模型实跑：股票研究 13 个 + 多品种 11 个，全部过门禁（期权隐含波动率曲面、备兑与领口、期货 CTA、期货期限结构、协整配对、三因子、风险平价、基金风格、GARCH 目标波动、可转债双低、跨资产、收益率曲线） | 已实跑，见 [给它任务](docs/tasks.md#实跑记录2026-12-12) |
| **镜像自带 finhack**（缺省镜像，不需要宿主上的 finhack 环境）：首次启动自动建自建项目、数据体检、真实回测（命令行透传与研究工具两条路径）、finhack 服务与 dashboard 取数、compose 一条命令 | 已实测，一条命令 `deploy/finhack-image-smoke.sh`；另有可单独构建的 finhack 镜像（`docker build --target finhack`） |
| 研究基准：七个合成用例（参考算法独立算出的真值；参考答卷全过、判分器的反向用例全拦）；真实模型首轮得分见 [基准](docs/bench.md) | 已实现；合成数据零 token 用例 + 真实模型实跑 |
| MCP stdio 服务（只读 + 下发任务）：用官方客户端 SDK 真握手 | 已实现并实测 |
| 声明式自定义工具（command / script / http） | 已实现，每条守卫都配了反向用例（占位符绕过、重定向、只读白名单旁路都实测过已关）；示例见 docs/custom-tools.md |
| 宿主 finhack 环境只读挂进容器：建自建项目、数据体检、真实回测、自带 HTTP 服务与 dashboard 取数 | 已实测；复验这条路的命令是 `deploy/finhack-smoke.sh <finhack 环境目录> <行情目录>`（行情目录现在必填；这个写法已在 v0.1.7 的导出上整跑复验：构建镜像、真实回测、反代取数全部通过） |
| qlib（可选工具）端到端：finhack 日线 → qlib 小样本 → `qrun` LightGBM 工作流 → 预测 / IC / 组合指标 | 已实测（pyqlib 0.9.7），样例在 `examples/qlib/`；容器内未验证 |

## 文档

**上手**：[安装与排错](docs/install.md) · [命令行参考](docs/cli.md) · [模型端点配置](docs/llm.md) · [给它任务](docs/tasks.md) · [常见问题](docs/faq.md) · [按现象排错](docs/troubleshooting.md) · [多品种量化](docs/multi-asset.md) ·
[部署](docs/deploy.md)

**版本**：[发布页](https://github.com/woldy/quantman/releases) · [变更记录](CHANGELOG.md) · [版本兼容矩阵](docs/compatibility.md)

**深一层**：[研究基准](docs/bench.md) · [自定义工具](docs/custom-tools.md) · [MCP 服务](docs/mcp.md) · [配置参考](docs/configuration.md) · [HTTP 接口参考](docs/api.md) · [数据与文件管理](docs/data.md) · [维护者指南](docs/maintainers.md)

**English**：上手三篇有英文版（命令与中文版一致）：[Install & troubleshoot](docs/en/install.md) · [Model endpoint](docs/en/llm.md) ·
[Give it a task](docs/en/tasks.md)；其余文档目前只有中文。

**深入**：[架构](ARCHITECTURE.md)（三层与两条硬边界 / 一次研究的数据流 / 两条执行路径为什么必须同源）·
[工具接入](docs/tool-integration.md) · [finhack 环境准备](docs/finhack-environment.md) ·
[变更记录](CHANGELOG.md)

**参与**：[贡献指南](CONTRIBUTING.md) · [安全策略](SECURITY.md) · [治理](GOVERNANCE.md) ·
[行为准则](CODE_OF_CONDUCT.md) · [路线图](ROADMAP.md) · [引用](CITATION.cff)

**求助与反馈**：[常见问题](docs/faq.md) · [按现象排错](docs/troubleshooting.md)；还是卡住就[开一个议题](https://github.com/woldy/quantman/issues/new/choose)，文档写错了也走这里（有单独的「文档问题」模板）。
安全漏洞请按[安全策略](SECURITY.md)走私密渠道。致谢：上游与第三方工具的归属见 [NOTICE](NOTICE)。

## 免责声明

QuantMan 是**研究工具**：它产出的研报、回测与指标不构成投资建议，也不构成任何形式的法律、税务或会计意见。
历史回测不代表未来收益；样本内结果可能因前视偏差、幸存者偏差、过拟合，或模型「记得」训练语料里回测期之后的事而虚高
（[研究门禁与研究声明](docs/tasks.md)会把能查的查出来，查不出的要求研报写明）。
交易能力一期只读：QuantMan 不下单、不撤单。据此做出的任何决策由你自己负责。

## 许可

GPL-3.0-or-later，见 [LICENSE](LICENSE)。上游归属见 [NOTICE](NOTICE)。
