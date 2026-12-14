# 版本兼容矩阵

| 组件 | 已验证版本 | 最低要求 | 许可证 | 说明 |
|---|---|---|---|---|
| QuantMan | 0.1.0.dev0 | — | GPL-3.0-or-later | 本表对应提交见 CHANGELOG |
| loadn | v0.7.94 + 提交 `f447907`（白标缝随版发布；该提交修完工自检两类误判） | 下一个 loadn 发版（含该修复后可去掉提交钉） | Apache-2.0 | QuantMan 依赖 `server.frontend_dist` 与 entry point 组 `loadn.webui.routers`；发版前从源码装。控制面与引擎契约见 loadn `docs/PROTOCOL.md` v1 |
| Python | 3.12.14 | 3.11 | PSF-2.0 | loadn 要求 ≥ 3.11；finhack 的解释器另算 |
| finhack | 0.0.3.dev2（宿主：`/data/ssd2/finhack-dev`，Python 3.13.5；镜像：源码提交 `f06219a`，Python 3.12.16，装在 `/opt/fh`） | 以 finhack 上游为准（Python 3.11.5–3.13） | GPL-3.0 / 商业双授权 | 外部程序，不 import；经命令行与 HTTP 接口调用。命令与结果结构按该提交核对 |
| finhack 自带 HTTP 服务 | 89 条路由（`/api`） | — | 同 finhack | 只读白名单端点：markets / factors / backtests / strategies / data_coverage 等 |
| Node（仅构建 dashboard） | 22.21 | 20.19 | MIT（Node 本身） | Vite 8 的要求 |
| qlib | 未验证 | — | **MIT（干净）** | 可选；适配器 `quantman.adapters.qlib`，未安装时 `quantman tools doctor` 告警 |
| unitrader | MCP 服务脚本 `/data/code/unitrader/mcp/server.py` | — | 内部 | 只读工具面；`UNITRADER_MCP_TRADE=1` 会被判违规 |
| **akshare** | 1.20.78 | ≥1.14 | MIT（干净） | 可选依赖 `[open-data]`；开源数据的唯一来源 |
| **numpy / pandas / scipy / statsmodels / arch / cvxpy / pyarrow / QuantLib** | 见 `[lab]` extras | — | **BSD / Apache / NCSA（均干净）** | 数值栈，可选依赖 |

## 第三方许可证：哪些能商用、哪些不能

开源产品集成外部框架时，许可证是硬约束——用户往往是在被法务拦下时才知道。
`quantman doctor` 会把已安装的受限依赖点名（`licenses` 探测项）。

| 组件 | 许可证 | 商业场景的后果 |
|---|---|---|
| Qlib / akshare / numpy / pandas / scipy / statsmodels / arch / cvxpy / pyarrow / QuantLib | MIT / BSD / Apache / NCSA | 干净，随便用 |
| zipline-reloaded / LEAN / hummingbot | Apache-2.0 | 干净（但 zipline-reloaded 仅维护） |
| **backtrader** | GPL-3.0 | copyleft；且 2023-04 起停止维护 |
| **backtesting.py** | AGPL-3.0 | 网络 copyleft：对外提供服务须开源 |
| **vectorbt / PyBroker** | Apache-2.0 **+ Commons Clause** | 不能卖，也不能提供「价值主要来源于它」的服务 |
| **RQAlpha** | 定制：仅限非商业 | 商业场景直接不能用 |

> 上表的许可证信息来自一份 2026-09 仍维护的技术笔记（见需求报告引用 Q1），**没有逐个打开各项目的 LICENSE 原文核对**——
> 真正选型前请以各仓库的 LICENSE 文件为准。

## 操作系统适配（2026-12-14 静态审计 + 本机 Linux 实测）

| 能力 | Linux | macOS | Windows |
|---|---|---|---|
| `quantman` 命令行、`init`、`doctor`、`model`、`lab`、`gate` | 已实测 | 未实测（预期可用） | 未实测（预期可用） |
| 研究引擎（loadn 子进程） | 已实测 | 预期可用 | 预期可用 |
| **取消 / 超时终止整个进程组**（引擎拉起的回测与分析子进程一起走） | 已实测（`setsid` + `killpg`） | 同 Linux | **降级**：无进程组，退回 `terminate` → `kill`，子进程可能残留 |
| **进程存活探测** | `/proc` + `os.kill(pid, 0)` | `os.kill(pid, 0)` | `OpenProcess` + `GetExitCodeProcess`（**不能用 `os.kill(pid, 0)`**——CPython 在 Windows 上对非 CTRL 信号一律 `TerminateProcess`，传 0 会把进程真的杀掉） |
| **行情 / 面板的符号链接只读挂接** | 已实测 | 预期可用 | **降级**：需要开发者模式或管理员权限；`init` 会如实告警，配置里仍写源路径 |
| Docker 部署 | 已实测 | Docker Desktop 可用 | Docker Desktop 可用 |

跨平台的进程控制收在 `quantman/_proc.py`：`spawn_kwargs()`（POSIX 开新会话，Windows 什么都不加）、
`terminate_group()`（有进程组整组杀，没有退回单进程）、`alive()`（Windows 走 Win32 API）。
**Windows 与 macOS 目前只有静态审计，没有真机验证**——如果你在这两个平台上跑过，欢迎把结果补进这张表。

## 已知的上游缺口

- **pip 安装的 loadn 不带行为类资产**：源码树里 `prompts/` 与 `profiles/` 在仓库根，发布构建时才拷进包；
  直接 `pip install` 得到的 `loadn_webui` 没有这两个目录，建会话会 `IndexError`。QuantMan 的绕行是在数据根
  自带这些文件（`quantman/packs/prompts/`、`quantman/packs/profiles/`）。上游修复后可删。
- **loadn 的测试在本平台的会话环境里会出假红**：会话注入的 `LOADN_*` 变量会改变引擎行为，跑 loadn 测试请用
  `env -i` 的最小环境。

## dashboard 接实时流要注意

控制面的 SSE（`/api/sessions/{sid}/events`）在线 turn 用的是平台自己合成的平台事件：`turn_queued`、`turn_started`、`text`（增量文本）、`tool`、`thinking`、`turn_done`；只有历史回放才可能是 loadn stream-json 的 `assistant` / `user` / `result`。订阅端的事件名清单在 `web/src/api.ts`，端到端用例是 `web/e2e/ui_smoke.py`。
