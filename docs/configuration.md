# 配置参考

> 读者：要改 `config.yaml`、或者想用环境变量覆盖配置的人。前置：已经跑过 `quantman init`（它会生成这份文件）。

## 配置从哪儿来

- **`config.yaml`** 在数据根里（缺省 `~/.quantman`，或环境变量 `QUANTMAN_HOME` 指的目录），由 `quantman init` 生成，权限 0600——
  里面有模型密钥。**手改之后要不要重启，看是哪个键**：
  - 立即生效（每次用的时候都重新读文件）：模型端点 `engines.helmopc.*` 与端点池 `engines.endpoints`——`quantman model show`、
    `quantman doctor` 与接口 `GET /api/qm/llm` 马上显示新值，新起的研究（命令行 `quantman research`、网页里新开的会话）按新值走；
    `quantman:` 节的 `finhack_bin` / `finhack_market_readonly` / `panel` / `private_dirs` 同理（命令行与新起的引擎子进程每次都读）。
  - 要重启 `quantman serve` 才换：上游控制面在启动时读一次的那些——`server.*`（地址、端口、令牌、前端目录、Host 白名单）、
    `security.*`、给引擎的 `engines` 段，以及反代 finhack 服务用的 `quantman.finhack_server`（serve 启动时读进进程环境）。
- **读不了的配置不会被静默吞掉**：`config.yaml` 语法坏了，`quantman serve` / `quantman init` / `quantman doctor` 都会说出哪一行坏了、
  以非 0 退出（此前 `serve` 不报错，按上游产品的缺省起在 `127.0.0.1:8792`、首页是上游界面）。
- **缺必需的键会被补上**：手写的配置少了 `server.frontend_dist` 或 `server.port`，`quantman serve` / `quantman init` 按当前安装形态补上
  （界面目录用构建产物，没构建就用占位页；端口 `8793`）并打印改了什么，别的一个字不动。`server.frontend_dist` 指着一个不在的目录时，
  `serve` 回退到包内自带的界面，本机没有可回退的就明确报错、不起服——两种情况都不露出上游产品的界面。
- **环境变量**：安装页的[环境变量一览](install.md#环境变量一览)列全了，设了就优先于配置文件（模型端点四项的解析顺序另有规定，
  见[模型端点配置](llm.md#解析顺序)）。
- 文件里的通用键（上游 HelmOPC 控制面自己的那一部分）不在本页范围，见上游仓库的配置参考
  [`docs/CONFIG.md`](https://github.com/helmopc/helmopc/blob/main/docs/CONFIG.md)（仓库 <https://github.com/helmopc/helmopc>；
  上游文档里把数据根写作 `$HELMOPC_WEBUI_HOME`）。

## `config.yaml` 里 QuantMan 读写的键

`quantman init` 生成的文件带下面这些键：`server.host` / `server.port` / `server.frontend_dist`、`engines.default`、`engines.helmopc`
的 `provider` / `base_url` / `api_key` / `model`、`security.sandbox`、`quantman.finhack_bin` / `finhack_server` / `finhack_market_readonly` /
`panel` / `private_dirs`。表里另外 6 个键（`server.token`、`server.admin_token`、`server.extra_hosts`、`engines.helmopc.pass_env`、
`engines.helmopc.task_timeout_s`、`engines.endpoints`）**不写就没有这一行**，按需手写，不写就是表里的缺省。

| 键 | 类型 | 缺省 | 必填 | 说明 |
|---|---|---|---|---|
| `server.host` | 字符串 | `127.0.0.1` | 否 | 监听地址。只绑本机时保持缺省；改成 `0.0.0.0` 对外时，控制面强制要求访问令牌，访问用的域名要加进 `server.extra_hosts` |
| `server.port` | 整数 | `8793` | 否 | 监听端口。`init` 写入的就是它；这一行缺失时 `serve` / `init` 也按 QuantMan 的 `8793` 补，不落到上游的 8792 |
| `server.token` | 字符串 | 空 | 否 | 访问令牌。留空 = 用 `<数据根>/var/server_token` 里机生的那一枚，起服后 14 天宽限；自己配了则立即强制、没有宽限（本机访问也要令牌）——此时启动行写明用的是这一枚；从别的机器访问、不带令牌时，401 里带一句提示「远程访问要带访问令牌：就是 config.yaml 里 server.token 配的那一枚」。机生令牌时同一句提示给的是本机真实路径（`cat <数据根>/var/server_token`，不再是占位符）；本机回环访问由上游控制面把关，它的 401 正文不带提示 |
| `server.admin_token` | 字符串 | 空 | 否 | 管理面（设置、账号这类）单独的令牌。留空 = 复用访问令牌 |
| `server.extra_hosts` | 字符串列表 | 只有回环地址 | 否 | Host 白名单额外放行的域名（反向代理之后访问时用） |
| `server.frontend_dist` | 路径 | `init` 写入（构建产物；没构建时是数据根里的占位页） | 否 | 界面（dashboard）的静态文件目录，必须是绝对路径。显式指定后不回落到上游产品的界面——这是白标的那道缝，一般不用改。指向的目录里没有 `index.html` 时由 **`serve`** 处理：有构建产物就用它、没有就用包内自带的界面，并把 `config.yaml` 里这一项**改写成实际用的目录**（起服后文件与起服前不同）；两者都没有就明确报错、不起服。`init` 只在「上次落的是占位页、这次有了构建产物」时切过去，不负责把它改回去。缺 `server.port` 那一行时同样是 `serve` 与 `init` 把它补进文件 |
| `engines.default` | 字符串 | `helmopc` | 是 | 用哪个引擎。QuantMan 只有这一个；`loadn` 是它的曾用名（旧配置仍读） |
| `engines.helmopc.provider` | `openai_compat` 或 `anthropic` | 空 | 配了端点就需要 | 模型端点的协议形态。`quantman model set` 写这一段 |
| `engines.helmopc.base_url` | 字符串 | 空 | 配了端点就需要 | 模型端点地址。也可以留空改用环境变量（容器部署走这条） |
| `engines.helmopc.api_key` | 字符串 | 空 | 配了端点就需要 | 模型密钥，**明文落盘**（所以文件是 0600）。接口与命令行里只显示指纹 |
| `engines.helmopc.model` | 字符串 | 空 | 配了端点就需要 | 模型名 |
| `engines.helmopc.pass_env` | 字符串列表 | 不设 | 否 | 研究子进程额外拿到的环境变量：写名字，或写以 `_` 结尾的前缀。不给就是只给白名单，见[部署](deploy.md#研究子进程能拿到哪些环境变量) |
| `engines.helmopc.task_timeout_s` | 整数（秒） | 引擎自己的缺省 | 否 | 单个子任务的时限。任务书里的 `budget.task_timeout_s` 或命令行 `--task-timeout` 给了就以它为准 |
| `engines.endpoints` | 列表 | 空 | 否 | 端点池：`name`、`provider`、`base_url`、`api_key`、`model`、`priority`（整数，小的先用）。被限流的端点进冷却，自动换下一个；用 `quantman model endpoint-add` / `endpoint-remove` 维护 |
| `security.sandbox` | 字符串 | `off` | 否 | 引擎执行命令的沙箱档。QuantMan 缺省关着，因为 finhack 跑在宿主环境；要隔离改成 `bwrap` 并给 finhack 目录配 `resource_bridges`（可选值见上游文档） |
| `quantman.finhack_bin` | 路径 | `init` 时探测并写入（环境变量 > 常见位置 > `PATH`）；探测不到留空 | 否 | finhack 可执行文件。空 = 用的时候再探测；也可用环境变量 `QUANTMAN_FINHACK_BIN` 覆盖。显式给了 `quantman init --finhack-bin` 时，已有的配置也写进去；指向的不是可用的 finhack 时（`--version` 的输出不像 finhack 的版本号，或建不出项目）拒绝：不写、不建项目、退出码 1 |
| `quantman.finhack_server` | 字符串 | `http://127.0.0.1:5000` | 否 | finhack 自带 HTTP 服务的地址（只读代理与 `doctor` 用它）。也可用 `QUANTMAN_FINHACK_SERVER`。源码 `main` 装的 finhack `server run` 缺省端口是 `5555`（镜像钉住的 `0.0.3.dev2` 才是 `5000`）：配的 `5000` 不通时 `quantman doctor` 会顺手试 `5555` 并提示改成哪个地址 |
| `quantman.finhack_market_readonly` | 路径 | 空 | 否 | finhack 数据中枢的行情目录（只读）：`quantman init --finhack-market` 写入并挂接（目录不存在就不写；没装 finhack、或指向的不是可用的 finhack 时不挂也不写，`init` 会说明原因，装好后重跑同一条命令）。数据根里没有挂接点时，行情工具与数据集总目录就按它找；禁止对它执行 `collector`、`kline cache` 这类会写的命令。也可用 `QUANTMAN_MARKET_READONLY` |
| `quantman.panel` | 路径 | `init --panel` 挂接后写入数据根里的 `data/panel.parquet`；没挂是空 | 否 | A 股面板（只读），经数据根挂接；空 = 用挂接点（没有就没有）。研究子进程通过 `QUANTMAN_PANEL` 拿到它 |
| `quantman.private_dirs` | 字符串列表 | 空 | 否 | 别人的研究目录：agent 不读这里的脚本与笔记（`--yolo` 也不豁免） |

「交易能力一期只读」不是配置项——QuantMan 不下单、不撤单，接口里写死返回 `trading: read-only`。

## 最常用的几个环境变量

| 变量 | 作用 | 不设时 |
|---|---|---|
| `QUANTMAN_HOME` | 数据根 | `~/.quantman` |
| `QUANTMAN_FINHACK_SERVER` | finhack HTTP 服务地址 | `config.yaml` 里的 `quantman.finhack_server`。`quantman doctor` 按命令行（`--finhack-server`）> 这个环境变量 > 配置 > `http://127.0.0.1:5000` 解析，`quantman tools doctor` 没有对应的命令行参数（`--finhack-server` 只有 `quantman doctor` 有）、其余三层相同；两者的详情里都写明地址来自哪一层（「地址 ← QUANTMAN_FINHACK_SERVER」「地址 ← config.yaml 的 quantman.finhack_server」…） |
| `HELMOPC_PROVIDER` / `HELMOPC_BASE_URL` / `HELMOPC_API_KEY` / `HELMOPC_MODEL` | 模型端点（`LOADN_` 前缀是旧名，同样认） | `config.yaml` 里 `engines.helmopc` 那一节 |
| `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN`（或 `ANTHROPIC_API_KEY`）/ `ANTHROPIC_MODEL` | 模型端点（与 claude CLI 共用的名字；引擎也认，同样盖过 `config.yaml`）。同一个字段 `HELMOPC_*` 优先 | 同上。哪儿的都没写 `provider`、只设了这几个时按 `anthropic` 形态解析（`quantman model show` 写「由 … 推断」） |

其余（构建、数据目录、面板、只读行情）见[环境变量一览](install.md#环境变量一览)。

## 示例

一份去掉了密钥的最小配置，存成 `<数据根>/config.yaml` 就能用（`server.frontend_dist` 那一行不用手写：`quantman init` 与 `quantman serve`
都会按当前安装形态补上——有构建产物用产物，没构建用占位页）：

```yaml
server:
  host: 127.0.0.1
  port: 8793
engines:
  default: helmopc
  helmopc:
    provider: openai_compat
    base_url: https://api.deepseek.com/v1
    api_key: "<你的密钥>"      # 占位符必须换成自己的密钥：原样留着 doctor 的 llm 是 ✗（「还是模板里的占位值」），端点也打不通
    model: deepseek-chat
quantman:
  finhack_server: http://127.0.0.1:5000   # 源码 main 装的 finhack 缺省在 5555：按实际端口写
```

改完用 `quantman doctor` 与 `quantman model show` 核对：前者逐项体检（配置坏了会说出哪一行），后者把当前生效的端点打印出来（密钥只显示指纹）。
