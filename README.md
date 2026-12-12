# QuantMan

> 开源量化研究智能体：以 **loadn** 为唯一底层 agent 框架，以 **finhack** 为底层量化投研框架，可插接 qlib 等开源量化工具。
> 许可：GPL-3.0。**Pre-Alpha**：`doctor` / `init` / `serve` / `research` 已可用（界面为占位页），工具包、研究门禁与 dashboard 按计划逐步落地。

## 三层结构

| 层 | 是什么 | 许可 |
|---|---|---|
| agent 层 | [loadn](https://github.com/loadn-ai/loadn)：agent 引擎 + Web 控制面 + 安全栈 | Apache-2.0 |
| 量化投研层 | [finhack](https://github.com/FinHackCN/finhack)：数据采集、因子、挖掘、训练、回测（外部程序，CLI/HTTP 调用） | GPL-3.0 / 商业双授权 |
| 产品层 | 本仓库：`quantman` 命令行、`web/` dashboard、`packs/` 工具包 | GPL-3.0 |

## 安装（开发态）

```bash
python3.12 -m venv .venv
# loadn 的白标缝（server.frontend_dist / loadn.webui.routers）自 commit 2b585c8 起提供、尚未随 PyPI 版本发布：
# 发版前先从源码安装 loadn（不要对 finhack 源码树做任何安装）
.venv/bin/pip install "/path/to/loadn[webui]"
.venv/bin/pip install -e ".[dev]"
.venv/bin/quantman --version
.venv/bin/quantman doctor          # 只读体检：loadn 引擎 / 白标缝 / finhack / finhack server
.venv/bin/python -m pytest tests/ -q
.venv/bin/ruff check .
```

## 快速开始

```bash
.venv/bin/quantman doctor                                   # 只读体检：loadn 引擎 / 白标缝 / finhack / finhack server
.venv/bin/quantman init                                     # 建数据根（~/.quantman）、安装工具包、自建 finhack 项目（幂等）
.venv/bin/quantman serve                                    # http://127.0.0.1:8793（界面暂为占位页，API 已可用）
.venv/bin/quantman research "检验低波动因子在 A 股 2023 年的表现" --provider fake   # fake = 零 token 冒烟
```

`init` 把控制面与引擎的数据都放进 QuantMan 自己的数据根（`LOADN_WEBUI_HOME` / `LOADN_HOME`），
与本机其他 loadn 实例互不相干；finhack 项目是自建的，行情目录只以符号链接**只读**挂接，
不向 finhack-dev 源码树与 `demo_project` 写任何文件。`research` 默认不跳过引擎权限，需要引擎自主写文件时显式 `--yolo`。

## 状态

| 能力 | 状态 |
|---|---|
| `quantman --version` / `quantman doctor` | 已实现 |
| `quantman init` | 已实现：隔离数据根、`config.yaml`、packs 安装、自建 finhack 项目、行情只读挂接 |
| `quantman serve` | 已实现：复用 loadn-web 控制面，`/api/qm/*` 经 entry point 挂载；界面暂为占位页 |
| `quantman research "<想法>"` | 已实现：loadn 引擎子进程 + stream-json，事件流落盘备审计 |
| `status` / `sessions` / `cost` / `finhack` / `loadn` / `web` / `gate` / `tools` | 未实现（见 `quantman --help` 中标注的计划步骤） |
| dashboard（`web/`） | 未实现（当前为占位页，绝不回落上游界面） |
| finhack 工具包与研究门禁 | 未实现 |

## 商标

「QuantMan」是商标权人的商标，许可证不授予商标使用权，见 [TRADEMARK.md](TRADEMARK.md)。
