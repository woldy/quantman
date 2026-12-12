# QuantMan

> 开源量化研究智能体：以 **loadn** 为唯一底层 agent 框架，以 **finhack** 为底层量化投研框架，可插接 qlib 等开源量化工具。
> 许可：GPL-3.0。**Pre-Alpha**：当前只有仓库骨架与 `quantman doctor`（只读环境体检），其余能力按计划逐步落地。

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

## 状态

| 能力 | 状态 |
|---|---|
| `quantman --version` / `quantman doctor` | 已实现 |
| `quantman init` / `serve` / `research` 等 | 未实现（见 `quantman --help` 中标注的计划步骤） |
| dashboard（`web/`） | 未实现 |
| finhack 工具包与研究门禁 | 未实现 |

## 商标

「QuantMan」是商标权人的商标，许可证不授予商标使用权，见 [TRADEMARK.md](TRADEMARK.md)。
