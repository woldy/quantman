# 版本兼容矩阵

「已验证版本」是发布与持续集成按仓库 [`constraints.txt`](../constraints.txt) 钉住安装得到的版本（`pip install -c constraints.txt …`）。
不带 constraints 直接装会解析到更新的小版本（2026-12-22 净室容器实测：cvxpy 1.10.0、pyarrow 27.0.0、akshare 1.20.88），那一组不在本表的验证范围内。

| 组件 | 已验证版本 | 最低要求 | 许可证 | 说明 |
|---|---|---|---|---|
| QuantMan | 0.1.4 | — | GPL-3.0-or-later | 本表对应提交见 CHANGELOG |
| HelmOPC（曾用名 loadn） | `>= 0.9.4, < 0.10`（PyPI；2026-12 由 loadn 更名，v0.9 起包名 helmopc。白标缝、完工自检修复、可配的 Task 子代理超时 `--task-timeout` 全系都带；0.9.2–0.9.4 是老装迁移的过渡期修复） | `< 0.10`（v1.0 上游要移除旧名兼容层——`import loadn` / `loadn` 命令 / `LOADN_*`；控制面与引擎的契约按 minor 版本走，上游有破坏性变更时在这里写明并抬上界） | Apache-2.0 | QuantMan 依赖 `server.frontend_dist` 与 entry point 组 `helmopc.webui.routers`（旧组名也读）；直接从 PyPI 装。只装了旧 loadn（0.7.x）的环境不经 pip 依赖也还能跑（代码按「helmopc 优先、loadn 兜底」解析）。控制面与引擎契约见 HelmOPC `docs/PROTOCOL.md` v1 |
| Python | 3.12.14 | 3.11 | PSF-2.0 | HelmOPC 要求 ≥ 3.11；finhack 的解释器另算。3.11–3.12 已实测；3.13 及以上没有验证（包元数据未设上界） |
| finhack | 0.0.3.dev2（宿主：独立检出的 finhack，Python 3.13.5；镜像：公开提交 `71e16e1`——v0.1.0 发布镜像所用的那个，Python 3.12.16，装在 `/opt/fh`） | 以 finhack 上游为准（Python 3.11.5–3.13） | GPL-3.0 / 商业双授权 | 外部程序，不 import；经命令行与 HTTP 接口调用。命令与结果结构按公开提交核对；更早的实测记录基于未公开提交 `f06219a`，两者的依赖锁略有差异（见 [部署](deploy.md)「源码从哪来」） |
| finhack 自带 HTTP 服务 | 89 条路由（`/api`） | — | 同 finhack | 只读白名单端点：markets / factors / backtests / strategies / data_coverage 等 |
| Node（仅构建 dashboard） | 22.21 | 20.19 | MIT（Node 本身） | Vite 8 的要求 |
| qlib | pyqlib 0.9.7（源码检出环境里端到端实测；容器内与发布 wheel 未验证） | — | **MIT（干净）** | 可选；适配器 `quantman.adapters.qlib`，未安装时 `quantman tools doctor` 告警；样例见 `examples/qlib/` |
| unitrader | MCP 服务脚本（unitrader 检出里的 `mcp/server.py`） | — | 内部（不随发布提供） | 只读工具面，没配置时工具如实报不可用；`UNITRADER_MCP_TRADE=1` 会被判违规 |
| **akshare** | 1.20.81 | ≥1.14 | MIT（干净） | 可选依赖 `[open-data]`；A 股 / 指数 / ETF / 期货的开源数据来源 |
| **yfinance** | 1.9.0 | ≥0.2.40 | Apache-2.0（干净；非官方接口） | 可选依赖 `[open-data-yf]`；港美股的第三条路，开发机上实测不通 |
| **numpy / pandas / scipy / statsmodels / arch / cvxpy / pyarrow / QuantLib** | 2.5.5 / 3.1.2 / 1.18.1 / 0.15.0 / 9.0.0 / 1.9.4 / 26.0.1 / 1.44.1 | 见 `[lab]` extras | **BSD / Apache / NCSA（均干净）** | 数值栈，可选依赖 |
| **alphalens-reloaded / empyrical-reloaded / quantstats / skfolio / TA-Lib** | 0.5.1 / 0.7.3 / 0.0.86 / 1.17.11 / 0.8.4 | 见各自 extras | **Apache-2.0 / BSD-3 / BSD-2（均干净）** | 独立裁判，可选依赖 `[lab-factor]` `[lab-perf]` `[lab-portfolio]` `[lab-talib]`；都能与 pandas 3.1 同装（实测） |

## 第三方许可证：哪些能商用、哪些不能

开源产品集成外部框架时，许可证是硬约束——用户往往是在被法务拦下时才知道。
`quantman doctor` 会把已安装的受限依赖点名（`licenses` 探测项）。
下表 2026-12-15 逐个打开了仓库的 LICENSE 原文（PyPI 元数据不可全信：RQAlpha 的元数据写 Apache-2.0，原文是商业用途须授权）。

| 组件 | 许可证（原文） | 商业场景的后果 |
|---|---|---|
| qlib / akshare / yfinance / numpy / pandas / scipy / statsmodels / arch / cvxpy / pyarrow / QuantLib / scikit-learn / exchange_calendars / pandas-datareader | MIT / BSD / Apache / NCSA | 干净，随便用（yfinance 是 Yahoo 的非官方接口，许可干净但有被封的风险） |
| alphalens-reloaded / empyrical-reloaded / pyfolio-reloaded / quantstats / zipline-reloaded / OpenBB 5 | Apache-2.0 | 干净（alphalens 仅维护；zipline-reloaded 仅维护；OpenBB 旧版是 AGPL-3.0） |
| skfolio / Riskfolio-Lib / hmmlearn / sktime | BSD-3 | 自身干净；**Riskfolio-Lib 硬依赖带 Commons Clause 的 vectorbt** |
| TA-Lib（ta-lib-python）/ ruptures | BSD-2（TA-Lib 的 C 库是 BSD-3） | 干净 |
| PyPortfolioOpt / LightGBM / shap / ccxt / vn.py | MIT | 干净（ccxt、vn.py 含实盘交易接口，QuantMan 一期只读不用） |
| **backtrader** | GPL-3.0 | copyleft；且 2023-04-19 起没有再发版 |
| **backtesting.py** | AGPL-3.0 | 网络 copyleft：对外提供服务须开源 |
| **vectorbt / PyBroker** | Apache-2.0 **+ Commons Clause** | 不能卖，也不能提供「价值主要来源于它」的服务 |
| **RQAlpha** | 定制：非商业用途按 Apache-2.0，**商业用途须米筐科技书面授权** | 商业场景直接不能用 |
| **freqtrade** | GPL-3.0-only | copyleft；加密交易机器人，含实盘 |
| **nautilus_trader** | LGPL-3.0-or-later | 动态链接一般可用；含实盘 |
| **FinancePy** | GPL-3.0-or-later | 与 QuantMan 同款，但与 QuantLib 重叠 |
| pandas-ta | PyPI 元数据没写，仓库原文未取到 | **未核实**，不要当成干净 |

QuantMan 是 GPL-3.0-or-later：GPL 类库在许可证上兼容，但产品口径是只把 MIT / BSD / Apache 的库接为可选依赖
（理由写在 `docs/libraries.md`）。未核实的（pandas-ta）不接。

## 操作系统适配（2026-12-14 静态审计 + 本机 Linux 实测）

| 能力 | Linux | macOS | Windows |
|---|---|---|---|
| `quantman` 命令行、`init`、`doctor`、`model`、`lab`、`gate` | 已实测 | 未实测（预期可用） | 未实测（预期可用） |
| 研究引擎（HelmOPC 子进程） | 已实测 | 预期可用 | 预期可用 |
| **取消 / 超时终止整个进程组**（引擎拉起的回测与分析子进程一起走） | 已实测（`setsid` + `killpg`） | 同 Linux | **降级**：无进程组，退回 `terminate` → `kill`，子进程可能残留 |
| **进程存活探测** | `/proc` + `os.kill(pid, 0)` | `os.kill(pid, 0)` | `OpenProcess` + `GetExitCodeProcess`（**不能用 `os.kill(pid, 0)`**——CPython 在 Windows 上对非 CTRL 信号一律 `TerminateProcess`，传 0 会把进程真的杀掉） |
| **行情 / 面板的符号链接只读挂接** | 已实测 | 预期可用 | **降级**：需要开发者模式或管理员权限；`init` 会如实告警，配置里仍写源路径 |
| Docker 部署 | 已实测 | Docker Desktop 可用 | Docker Desktop 可用 |

跨平台的进程控制收在 `quantman/_proc.py`：`spawn_kwargs()`（POSIX 开新会话，Windows 什么都不加）、
`terminate_group()`（有进程组整组杀，没有退回单进程）、`alive()`（Windows 走 Win32 API）。
**Windows 与 macOS 目前只有静态审计，没有真机验证**——如果你在这两个平台上跑过，欢迎把结果补进这张表。

## 已知的上游缺口

- **引擎的行为类资产（历史说明，支持范围内已不成立）**：更早的 wheel 里 `prompts/` 与 `profiles/` 只在源码树、发布构建时才拷进包，
  直接 `pip install` 得到的 `helmopc_webui` 没有这两个目录，建会话会 `IndexError`。上表支持范围 `>= 0.9.4` 内实测都带（0.9.4 与 0.9.21：
  `helmopc_webui/prompts/` 1 个文件、`helmopc_webui/profiles/` 6 个）。QuantMan 仍在数据根自带一份（`quantman/packs/prompts/`、
  `quantman/packs/profiles/`，`init` 复制到数据根的 `prompts/`、`profiles/`）作兜底，不影响现在的安装。
- **引擎自己的测试在本平台的会话环境里会出假红**：会话注入的 `HELMOPC_*` 变量会改变引擎行为，跑它的测试请用
  `env -i` 的最小环境。

## dashboard 接实时流要注意

控制面的 SSE（`/api/sessions/{sid}/events`）在线 turn 用的是平台自己合成的平台事件：会话生命周期 `turn_queued`、`turn_started`、
`turn_done`、`turn_error`、`turn_stopped`、`turn_deleted`，内容 `text`（增量文本）、`thinking`、`tool_use`、`tool_result`（工具调用是
`tool_use`，**不是** stream-json 的 `tool`），以及 `todos`、`files`、`steer`、`approval`、`plan` 等；只有历史回放才可能是引擎
stream-json 的 `assistant` / `user` / `result`。订阅端的完整事件名清单在 `web/src/api.ts` 的 `EVENT_TYPES`，端到端用例是 `web/e2e/ui_smoke.py`。
