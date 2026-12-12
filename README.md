# QuantMan

[English](README.en.md)

> 开源量化研究智能体：以 **loadn** 为唯一底层 agent 框架，以 **finhack** 为底层量化投研框架，可插接 qlib 等开源量化工具。
> 许可：GPL-3.0-or-later。**Pre-Alpha**：命令行、研究门禁与 dashboard 已可用，详见状态表。

## 三层结构

| 层 | 是什么 | 许可 |
|---|---|---|
| agent 层 | [loadn](https://github.com/loadn-ai/loadn)：agent 引擎 + Web 控制面 + 安全栈 | Apache-2.0 |
| 量化投研层 | [finhack](https://github.com/FinHackCN/finhack)：数据采集、因子、挖掘、训练、回测（外部程序，CLI/HTTP 调用） | GPL-3.0 / 商业双授权 |
| 产品层 | 本仓库：`quantman` 命令行、`web/` dashboard、`packs/` 工具包 | GPL-3.0-or-later |

QuantMan 不 import finhack，也不分发它：把外部安装的 finhack 当独立程序调用，回测写在自己建的 finhack 项目里，
行情目录以符号链接**只读**挂接。ARTEX 只作调研借鉴（通用 agent 内核 + 领域产品），不含其任何代码。

## 快速开始（开发态）

```bash
python3.12 -m venv .venv
# loadn 的白标缝自 v0.7.94 起随 PyPI 发布；发版前从源码装：
.venv/bin/pip install "loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@<commit>"
.venv/bin/pip install -e ".[dev]"
.venv/bin/quantman doctor                                   # 只读体检：loadn 引擎 / 白标缝 / finhack / finhack server
.venv/bin/quantman init                                     # 建数据根（~/.quantman）、安装工具包、自建 finhack 项目（幂等）
.venv/bin/quantman serve                                    # http://127.0.0.1:8793
.venv/bin/quantman research "检验低波动因子在 A 股 2023 年的表现" --provider fake   # fake = 零 token 冒烟
```

dashboard（React 19 + Vite + TypeScript）：

```bash
cd web && npm ci && npm run lint && npm run build     # 产物 web/dist，quantman init 会自动指向它
```

部署：`cp .env.example .env && docker compose up -d --build`，见 [docs/deploy.md](docs/deploy.md)。

## 你得到什么

- **研究会话**：loadn 驱动研究；agent 有六个领域工具（FinhackCLI、FinhackAPI、QuantPanel、QuantBacktest、
  QuantReport、QuantTrade）、五个技能与五个数字员工。
- **带守卫的执行**：会写共享行情目录的命令（`collector`、`kline cache`）一律拒绝；回测默认
  `FINHACK_RULE_MODE=versioned`；每次执行都留运行记录。
- **确定性研究门禁**：`quantman gate check <工作区>` 核对声明、规则模式、股票池含退市、前视写法，
  以及研报里每个带小数或百分号的数字都能回溯到结果文件。退出码即裁决。
- **交易只读**：只查行情、账户、持仓、委托、成交；下单未实现，也没有打开它的开关。
- **工具注册表**：`quantman tools doctor` 逐条体检已登记的外部工具。

## 状态

| 能力 | 状态 |
|---|---|
| `doctor`、`init`、`serve`（`web` 为别名）、`research`、`finhack --`、`loadn --`、`gate check`、`tools` | 已实现 |
| dashboard：概览、研究会话（新建 + 实时流 + 发消息）、回测、因子、数据源 | 已实现 |
| `status` / `sessions` / `cost` | 未实现 |
| 容器内的 finhack | 未提供、未验证 |

## 文档

[部署](docs/deploy.md) · [工具接入](docs/tool-integration.md) · [版本兼容矩阵](docs/compatibility.md) ·
[finhack 环境准备](docs/finhack-environment.md) · [变更记录](CHANGELOG.md)

## 许可与商标

GPL-3.0-or-later，见 [LICENSE](LICENSE)。「QuantMan」是商标权人的商标，许可证不授予商标使用权，
见 [TRADEMARK.md](TRADEMARK.md)。上游归属见 [NOTICE](NOTICE)。
