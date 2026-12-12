# Changelog

本文件记录 QuantMan 的全部值得注意的变更，格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循语义化版本。QuantMan 依赖的 loadn 白标缝自 v0.7.94 起随 PyPI 发布，发版前需从源码安装 loadn。

## [Unreleased]

### Added — 2026-12-12

- 仓库骨架与许可：GPL-3.0-or-later；NOTICE 写明 loadn（Apache-2.0）与 finhack（GPL-3.0 / 商业双授权）的归属；
  商标声明占位。
- `quantman doctor`：只读环境体检——loadn 引擎、loadn 白标缝、finhack 解释器、finhack 自带 HTTP 服务。
- `quantman init`：独立数据根（控制面与引擎的数据都落在其内）、`config.yaml`、工具包安装（按内容哈希幂等）、
  自建 finhack 项目、行情目录符号链接只读挂接（已有真实目录或别的链接一律不动）。
- `quantman serve`：复用 loadn-web 控制面；`/api/qm/health`、`/api/qm/config`、`/api/qm/finhack/*` 只读反代
  经 entry point 组 `loadn.webui.routers` 自动挂载；前端经 `server.frontend_dist` 指向 QuantMan 自己的产物，
  绝不回落上游界面。
- `quantman research "<想法>"`：起 loadn 引擎子进程跑一次研究（stream-json，事件流落盘备审计）；默认不跳过
  引擎权限。
- `quantman finhack -- …`：带守卫的 finhack 透传——`collector` 与 `kline cache` 一律拒绝（行情目录只读挂接），
  回测默认 `FINHACK_RULE_MODE=versioned`，在研究工作区里执行会留运行记录。
- 量化工具包（`loadn.ext`）：FinhackCLI / FinhackAPI / QuantPanel / QuantBacktest / QuantReport / QuantTrade。
- 研究门禁 `quantman gate check`：声明齐全、回测规则模式、股票池含退市、前视静态扫描、研报数字溯源
  （纯标准库，fail-closed，退出码即裁决）。
- 交易边界：一期只读——非 GET 与写语义路径一律拒绝；unitrader 的 MCP 配置若开启交易工具即判违规；下单未实现。
- 外部工具注册表 `quantman tools list | doctor`；qlib 适配器（未安装时如实告警）。
- 内容包：quant-researcher 角色档案、5 个技能（研究手册 / finhack 操作 / 回测有效性 / 因子挖掘 / 风控复核）、
  5 个数字员工（数据员 / 因子研究员 / 回测工程师 / 风控官 / 审稿人）。
- dashboard（`web/`，React 19 + Vite + TS）：概览、研究会话（新建 + 实时流 + 发消息）、回测、因子、数据源。
- 部署：Dockerfile 与 `compose.yaml`；CI（ruff、pytest、web lint/build、docker build）。

### Known limitations

- loadn 以 pip 安装时不随包带 `prompts/` 与 `profiles/` 行为类资产，建会话会失败；QuantMan 在数据根自带这些文件
  （改了品牌词、保留归属头）作为绕行。上游修复后可移除。
- `status` / `sessions` / `cost` 子命令未实现。
- 交易一期只读；finhack 自带 HTTP 服务需另行启动才有回测与因子页面的数据。
