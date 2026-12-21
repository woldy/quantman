# 配置参考

> 读者：要改 `config.yaml`、或者想用环境变量覆盖配置的人。前置：已经跑过 `quantman init`（它会生成这份文件）。

## 配置从哪儿来

- **`config.yaml`** 在数据根里（缺省 `~/.quantman`，或环境变量 `QUANTMAN_HOME` 指的目录），由 `quantman init` 生成，权限 0600——
  里面有模型密钥。编辑后要重启 `quantman serve` 才对服务生效；通过接口或 `quantman model set` 改模型端点的话，新起的研究立即生效。
- **环境变量**：安装页的[环境变量一览](install.md#环境变量一览)列全了，设了就优先于配置文件（模型端点四项的解析顺序另有规定，
  见[模型端点配置](llm.md#解析顺序)）。
- 文件里的通用键（上游 HelmOPC 控制面自己的那一部分）不在本页范围，见上游仓库的 `docs/CONFIG.md`。

## `config.yaml` 里 QuantMan 读写的键

| 键 | 类型 | 缺省 | 必填 | 说明 |
|---|---|---|---|---|
| `server.host` | 字符串 | `127.0.0.1` | 否 | 监听地址。只绑本机时保持缺省；改成 `0.0.0.0` 对外时，控制面强制要求访问令牌，访问用的域名要加进 `server.extra_hosts` |
| `server.port` | 整数 | `8793` | 否 | 监听端口 |
| `server.token` | 字符串 | 空 | 否 | 访问令牌。留空 = 用 `<数据根>/var/server_token` 里机生的那一枚，起服后 14 天宽限；自己配了则立即强制、没有宽限 |
| `server.admin_token` | 字符串 | 空 | 否 | 管理面（设置、账号这类）单独的令牌。留空 = 复用访问令牌 |
| `server.extra_hosts` | 字符串列表 | 只有回环地址 | 否 | Host 白名单额外放行的域名（反向代理之后访问时用） |
| `server.frontend_dist` | 路径 | `init` 时写入 | 否 | 界面（dashboard）的静态文件目录。显式指定后不回落到上游产品的界面——这是白标的那道缝，一般不用改 |
| `engines.default` | 字符串 | `helmopc` | 是 | 用哪个引擎。QuantMan 只有这一个；`loadn` 是它的曾用名（旧配置仍读） |
| `engines.helmopc.provider` | `openai_compat` 或 `anthropic` | 空 | 配了端点就需要 | 模型端点的协议形态。`quantman model set` 写这一段 |
| `engines.helmopc.base_url` | 字符串 | 空 | 配了端点就需要 | 模型端点地址。也可以留空改用环境变量（容器部署走这条） |
| `engines.helmopc.api_key` | 字符串 | 空 | 配了端点就需要 | 模型密钥，**明文落盘**（所以文件是 0600）。接口与命令行里只显示指纹 |
| `engines.helmopc.model` | 字符串 | 空 | 配了端点就需要 | 模型名 |
| `engines.helmopc.pass_env` | 字符串列表 | 不设 | 否 | 研究子进程额外拿到的环境变量：写名字，或写以 `_` 结尾的前缀。不给就是只给白名单，见[部署](deploy.md#研究子进程能拿到哪些环境变量) |
| `engines.helmopc.task_timeout_s` | 整数（秒） | 引擎自己的缺省 | 否 | 单个子任务的时限。任务书里的 `budget.task_timeout_s` 或命令行 `--task-timeout` 给了就以它为准 |
| `engines.endpoints` | 列表 | 空 | 否 | 端点池：`name`、`provider`、`base_url`、`api_key`、`model`、`priority`（整数，小的先用）。被限流的端点进冷却，自动换下一个；用 `quantman model endpoint-add` / `endpoint-remove` 维护 |
| `security.sandbox` | 字符串 | `off` | 否 | 引擎执行命令的沙箱档。QuantMan 缺省关着，因为 finhack 跑在宿主环境；要隔离改成 `bwrap` 并给 finhack 目录配 `resource_bridges`（可选值见上游文档） |
| `quantman.finhack_bin` | 路径 | `init` 时探测 | 否 | finhack 可执行文件。也可用环境变量 `QUANTMAN_FINHACK_BIN` |
| `quantman.finhack_server` | 字符串 | `http://127.0.0.1:5000` | 否 | finhack 自带 HTTP 服务的地址（只读代理用它）。也可用 `QUANTMAN_FINHACK_SERVER` |
| `quantman.finhack_market_readonly` | 路径 | 空 | 否 | finhack 数据中枢的行情目录（只读）：`quantman init --finhack-market` 写入并挂接。数据根里没有挂接点时，行情工具与数据集总目录就按它找；禁止对它执行 `collector`、`kline cache` 这类会写的命令。也可用 `QUANTMAN_MARKET_READONLY` |
| `quantman.panel` | 路径 | 数据根下的 `data/panel.parquet` | 否 | A 股面板（只读），经数据根挂接；研究子进程通过 `QUANTMAN_PANEL` 拿到它 |
| `quantman.private_dirs` | 字符串列表 | 空 | 否 | 别人的研究目录：agent 不读这里的脚本与笔记（`--yolo` 也不豁免） |

「交易能力一期只读」不是配置项——QuantMan 不下单、不撤单，接口里写死返回 `trading: read-only`。

## 最常用的几个环境变量

| 变量 | 作用 | 不设时 |
|---|---|---|
| `QUANTMAN_HOME` | 数据根 | `~/.quantman` |
| `QUANTMAN_FINHACK_SERVER` | finhack HTTP 服务地址 | `config.yaml` 里的 `quantman.finhack_server` |
| `HELMOPC_PROVIDER` / `HELMOPC_BASE_URL` / `HELMOPC_API_KEY` / `HELMOPC_MODEL` | 模型端点（`LOADN_` 前缀是旧名，同样认） | `config.yaml` 里 `engines.helmopc` 那一节 |

其余（构建、数据目录、面板、只读行情）见[环境变量一览](install.md#环境变量一览)。

## 示例

一份去掉了密钥的最小配置：

```yaml
server:
  host: 127.0.0.1
  port: 8793
engines:
  default: helmopc
  helmopc:
    provider: openai_compat
    base_url: https://api.deepseek.com/v1
    api_key: "<你的密钥>"
    model: deepseek-chat
  endpoints:
    - {name: spare, provider: openai_compat, base_url: "https://<备用网关>/v1", api_key: "<备用密钥>", model: "<模型名>", priority: 20}
quantman:
  finhack_server: http://127.0.0.1:5000
```

改完用 `quantman doctor` 与 `quantman model show` 核对：前者逐项体检，后者把当前生效的端点打印出来（密钥只显示指纹）。
