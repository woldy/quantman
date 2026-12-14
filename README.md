# QuantMan

[English](README.en.md)

> 开源量化研究智能体：以 **loadn** 为唯一底层 agent 框架，以 **finhack** 为底层量化投研框架，可插接 qlib 等开源量化工具。
> 许可：GPL-3.0-or-later。**Pre-Alpha**：命令行、研究门禁与 dashboard 已可用，详见状态表。

## 三层结构

| 层 | 是什么 | 许可 |
|---|---|---|
| agent 层 | [loadn](https://github.com/loadn-ai/loadn)：agent 引擎 + Web 控制面 + 安全栈 | Apache-2.0 |
| 量化投研层 | [finhack](https://github.com/FinHackCN/finhack)：数据采集、因子、挖掘、训练、回测（外部程序，CLI/HTTP 调用） | GPL-3.0 / 商业双授权 |
| 产品层 | 本仓库：`quantman` 命令行、`web/` dashboard、`quantman/packs/` 工具包 | GPL-3.0-or-later |

QuantMan 不 import finhack：把它当独立程序调用（命令行 + HTTP），回测写在自己建的 finhack 项目里，
行情目录以符号链接**只读**挂接。本仓库不分发 finhack 源码；Docker 镜像在构建时从 finhack 上游钉住的提交把它装进
独立环境（见 [部署](docs/deploy.md)）。ARTEX 只作调研借鉴（通用 agent 内核 + 领域产品），不含其任何代码。

## 快速开始（四步，约 5 分钟）

```bash
# 1) 装进虚拟环境
python3.12 -m venv .venv
# loadn 的白标缝自 v0.7.94 起随 PyPI 发布，但 v0.7.94 的完工自检有误判（交付齐全也被连续打回）——钉源码提交 f447907（= v0.7.94 + 修复）：
.venv/bin/pip install "loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@f447907"
.venv/bin/pip install -e ".[dev]"

# 2) 建数据根（~/.quantman）：配置、工具包、自建 finhack 项目（幂等）
.venv/bin/quantman init

# 3) 配模型端点——QuantMan 靠大模型做研究，这一步不做任何研究都跑不起来
.venv/bin/quantman model presets                        # 内置 11 家：智谱 / DeepSeek / 通义 / Moonshot / OpenAI / Ollama / vLLM …
.venv/bin/quantman model set --preset deepseek --api-key-stdin
#   ↑ 粘贴密钥回车（不回显、不进 shell 历史）；也可以 --api-key <密钥> 或 --api-key-env DEEPSEEK_API_KEY
.venv/bin/quantman model test                           # 真打一次端点：列模型 + 一条极短对话，401/404/超时都有人话提示

# 4) 体检并启动
.venv/bin/quantman doctor                               # 必需项：模型端点 / loadn 引擎 / 白标缝 / finhack
.venv/bin/quantman serve                                # http://127.0.0.1:8793（设置页也能改模型端点）
```

没配密钥也能先看个大概：`quantman research "你的问题" --provider fake` 是零 token 冒烟，
`quantman task list` 看内置的量化投研任务。容器部署用环境变量配端点：
`LOADN_PROVIDER / LOADN_BASE_URL / LOADN_API_KEY / LOADN_MODEL`（见 `.env.example`）。

dashboard（React 19 + Vite + TypeScript）：

```bash
cd web && npm ci && npm run lint && npm run build     # 产物 web/dist，quantman init 会自动指向它
```

部署：`cp .env.example .env && docker compose up -d --build`（缺省镜像自带 finhack，不需要宿主上另装），见 [docs/deploy.md](docs/deploy.md)。
模型端点的完整说明（预设表、协议差异、常见报错）见 [docs/llm.md](docs/llm.md)。

dashboard（React 19 + Vite + TypeScript）：

```bash
cd web && npm ci && npm run lint && npm run build     # 产物 web/dist，quantman init 会自动指向它
```

部署：`cp .env.example .env && docker compose up -d --build`（缺省镜像自带 finhack，不需要宿主上另装），见 [docs/deploy.md](docs/deploy.md)。

## 你得到什么

- **研究会话**：loadn 驱动研究；agent 有十三个领域工具——finhack 系（FinhackCLI、FinhackAPI、QuantPanel、
  QuantBacktest、QuantReport、QuantTrade，以及可选的 QuantQlib）与数值栈系（QuantMarketData、QuantPricing、
  QuantAssetPricing、QuantPortfolio、QuantVol、QuantOptions），九个技能与五个数字员工。
- **不止股票**：数值栈（`[lab]` extras：numpy / pandas / scipy / statsmodels / arch / cvxpy，可选 QuantLib）覆盖
  期权与固收定价（BS / 二项树 / Heston / 蒙特卡洛、隐含波动率曲面、SABR、债券久期、Nelson-Siegel 曲线）、
  资产定价（三因子五因子构建、Newey-West、Fama-MacBeth、事件研究、收益复制）、组合优化（均值方差 / 风险平价 / HRP /
  Black-Litterman 与走样本外回测）、波动率（GARCH / HAR / EWMA / 目标波动）与期权策略回测；数据侧直读数据中枢的
  期货、可转债、基金、指数、外汇、加密与港美股行情及合约条款、净值、财务、宏观等基础表。命令行入口 `quantman lab`。
  见 [多品种量化](docs/multi-asset.md)，一条命令跑一遍六个领域的真实数据小例子：`examples/lab/run_examples.py`。
- **开源数据缺省可用**：QuantMan 是开源项目，不假设你有私有数据——`quantman data fetch-open`（akshare：新浪优先、东方财富备用）
  把 A 股 / 指数 / ETF / 期货主力 / 港美股日线拉到 QuantMan 自己的数据根，与数据中枢同一种分片格式，同一套工具与任务书照常跑；
  本机有数据中枢时自动优先用它（只读挂接，界面标明是私有数据）。
- **一眼能看懂的 dashboard**：概览说清这是什么、此刻在做什么、已经做出来了什么；「研究任务」按领域分组、进行中的研究带进度与最新一步；
  「案例」把每份研报的结论先行直接摆在卡片上；每次研究是一个抽屉——结果（研报全文）/ 过程（每一次工具调用的时间线）/
  证据（五道门的逐关结果、三项声明、登记的证据文件）/ 文件；「它能做什么」摆出工作流、门禁、14 个工具、技能、数字员工、
  数据地图与运行环境。明暗两套主题。
- **带守卫的执行**：会写共享行情目录的命令（`collector`、`kline cache`）一律拒绝；回测默认
  `FINHACK_RULE_MODE=versioned`；每次执行都留运行记录。
- **确定性研究门禁**：`quantman gate check <工作区>` 核对声明、规则模式、股票池含退市、前视写法，
  以及研报里每个带小数或百分号的数字都能回溯到回测结果、运行参数或**登记的证据文件**（脚本 → 结果文件 → 研报）。
  退出码即裁决；纯因子筛洗不做回测的，必须明写「未回测」。
- **交易只读**：只查行情、账户、持仓、委托、成交；下单未实现，也没有打开它的开关。
- **工具注册表**：`quantman tools doctor` 逐条体检已登记的外部工具。

## 给它任务

QuantMan 是一个 agent：你给它具体的研究任务，它调工具去做，留下可核查的产物，最后由确定性门禁裁决。
仓库自带一个任务库（`quantman/packs/tasks/`，可在数据根 `tasks/` 下增删改）：

```bash
quantman task list                     # 18 个：数据体检 · 回测 · 因子 · 指数与择时 · 定投 · 日历与宽度 · 幸存者偏差 · 独立复核 …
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
| `doctor`、`init`、`serve`（`web` 为别名）、`research`、`task`、`finhack --`、`loadn --`、`gate check`、`tools`、`sessions` / `cost` / `status` | 已实现 |
| `lab`（定价 / 资产定价 / 组合 / 波动率 / 期权 / 多资产数据）与 `data`（期权行情采集 / 导入 / 现状）：数值栈各配方两套引擎互验（纯 Python 对 QuantLib 到 1e-9） | 已实现，合成数据与真实数据两套用例 |
| dashboard：概览（是什么 / 统计 / 怎么工作）、研究任务（按领域分组 / 进行中进度 / 下发 / 运行记录）、案例（研报结论先行）、它能做什么（工具矩阵 / 技能 / 数字员工 / 数据地图 / 运行环境）、研究抽屉（结果 / 过程 / 证据 / 文件）、研究会话（新建 + 实时流 + 发消息 + **历史回看** + 任务清单 + **计划卡** + **审批卡** + **产物预览**）、finhack 原始数据页；明暗主题 | 已实现 |
| 内置任务用真实模型实跑：股票研究 13 个 + 多品种 11 个，全部过门禁（期权隐含波动率曲面、备兑与领口、期货 CTA、期货期限结构、协整配对、三因子、风险平价、基金风格、GARCH 目标波动、可转债双低、跨资产、收益率曲线） | 已实跑，见 [给它任务](docs/tasks.md#实跑记录2026-12-12) |
| dashboard：控制面其余面板（会话改名 / 删除、定时唤醒、文件浏览与上传、成本面板等）——接口现成，前端未接 | 未实现 |
| **镜像自带 finhack**（缺省镜像，不需要宿主上的 finhack 环境）：首次启动自动建自建项目、数据体检、真实回测（命令行透传与研究工具两条路径）、finhack 服务与 dashboard 取数、compose 一条命令 | 已实测，一条命令 `deploy/finhack-image-smoke.sh`；另有可单独构建的 finhack 镜像（`docker build --target finhack`） |
| 宿主 finhack 环境只读挂进容器：建自建项目、数据体检、真实回测、自带 HTTP 服务与 dashboard 取数 | 已实测，一条命令 `deploy/finhack-smoke.sh` |
| qlib（可选工具）端到端：finhack 日线 → qlib 小样本 → `qrun` LightGBM 工作流 → 预测 / IC / 组合指标 | 已实测（pyqlib 0.9.7），样例在 `examples/qlib/`；容器内未验证 |

## 文档

**上手**：[模型端点配置](docs/llm.md) · [给它任务](docs/tasks.md) · [多品种量化](docs/multi-asset.md) ·
[部署](docs/deploy.md) · [版本兼容矩阵](docs/compatibility.md)

**深入**：[架构](ARCHITECTURE.md)（三层与两条硬边界 / 一次研究的数据流 / 两条执行路径为什么必须同源）·
[工具接入](docs/tool-integration.md) · [finhack 环境准备](docs/finhack-environment.md) ·
[变更记录](CHANGELOG.md)

**参与**：[贡献指南](CONTRIBUTING.md) · [安全策略](SECURITY.md) · [治理](GOVERNANCE.md) ·
[行为准则](CODE_OF_CONDUCT.md) · [路线图](ROADMAP.md)

## 许可与商标

GPL-3.0-or-later，见 [LICENSE](LICENSE)。「QuantMan」是商标权人的商标，许可证不授予商标使用权，
见 [TRADEMARK.md](TRADEMARK.md)。上游归属见 [NOTICE](NOTICE)。
