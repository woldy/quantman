# 把 QuantMan 当 MCP 服务用

`quantman mcp` 把 QuantMan 作为 MCP（Model Context Protocol）stdio 服务暴露出去：Claude Code、Cursor、你自己写的 agent
都能直接「列一下任务、看那次研究的结论、下发一个任务」。此前 QuantMan 只能经 dashboard 或命令行用——别人想在自己的 agent 里用它，
得自己包一层；这里是官方的那一层。

## 怎么接

在客户端的 MCP 配置里加一项（以 Claude Code 为例，`claude mcp add quantman -- quantman mcp`，或手写）：

```json
{
  "mcpServers": {
    "quantman": {"command": "/path/to/venv/bin/quantman", "args": ["mcp"]}
  }
}
```

Docker 部署：`{"command": "docker", "args": ["compose", "--project-directory", "/path/to/compose-dir", "exec", "-i", "quantman", "quantman", "mcp"]}`。
`--project-directory` 指向放 `compose.yaml` 的目录——MCP 配置给不了工作目录，不带它、客户端又不在 compose 目录下启动时，
`docker compose` 找不到配置文件（`no configuration file provided`，实测退出码 14）。`--home <数据根>` 指定数据根
（缺省 `QUANTMAN_HOME` 或 `~/.quantman`）。它以当前用户身份读本机数据根——不涉及任何凭据。

## 工具面

| 工具 | 读 / 写 | 做什么 |
|---|---|---|
| `quantman_health` | 读 | 数据根、版本、研究工作区数量、HelmOPC 引擎是否找得到 |
| `quantman_list_tasks` | 读 | 任务库里的任务模板：id / 标题 / 领域 / 门禁 / 依赖 |
| `quantman_list_runs` | 读 | 最近的研究运行：结论头条、门禁、状态、起止时间、花费（`limit` 1–100，缺省 20） |
| `quantman_get_run` | 读 | 一次研究的概况：结论、门禁逐关、任务书、花费、是否在等你回答 |
| `quantman_get_run_report` | 读 | 主研报正文（Markdown；`max_chars` 200–20000，缺省 6000，超长保留首尾、回文不超过上限） |
| `quantman_run_task` | **写** | 下发任务库里的一个任务（后台独立进程）。只有布尔值 `yolo: true` 才能无人值守地写文件；返回令牌与日志路径 |

「读 / 写」在协议层靠 `tools[]` 的 `annotations.readOnlyHint` 表达（五个只读工具为 `true`，`quantman_run_task` 为 `false`），
客户端据此决定要不要逐个确认。**读 / 写说的是工具的性质，不是权限**：`quantman_run_task` 不带 `yolo` 照样下发成功、
返回里只是多一个 `yolo: false`——研究员要写文件时被引擎拦下（headless 没有交互，直接拒，不会等你确认），
拦截只记在那次研究的 `work/stream.jsonl` 里，任务照样报 `success`、退出码 0，**调用方从返回里看不出文件没写成**。
要它真写，必须给 `yolo: true`（只认布尔值：`"false"` / `"true"` / `0` / `1` 这类字符串或数字一律回人话错误、不下发）。
`max_turns` 给了要在 1–500 之间，否则同样回人话错误、不下发。任务库里没有这个任务时也是回人话错误、不下发，
只点名名字最接近的两三个（与网页下发同一句话，不把整库灌进一条报错）。

**不暴露**：取消、删除、审批、finhack 透传、任意命令执行——这些留在 dashboard 里由人做（对标 ARTEX 的 `artex-mcp-server`：
审批刻意不暴露）。未知工具、不存在的 slug / 任务 id、入参类型不对都回人话错误（不带异常类名），不回协议层错误。
slug / 任务 id 先去掉首尾空白再查：带路径分隔符、`.` / `..`、超过 200 字符、空值各有一条说明原因的错误，
不会被悄悄换成空串再说「没有这次研究」。

## 协议细节

- 传输：stdio，按行分隔的 JSON-RPC 2.0；`stdout` 上只有协议消息，日志走 `stderr`。
- `initialize` 回客户端给的 `protocolVersion`（缺省 `2024-11-05`）、`capabilities: {"tools": {}}`、`serverInfo: quantman <版本>`。
- 单行输入上限按**字符数**判：一行最多 1,048,576 个字符（Unicode 码点，UTF-8 编码后最多约 4 MiB），超了回
  `{"code": -32600, "message": "单行超过 1 MiB，已拒绝"}`（`id` 为 null）——1,048,576 个汉字（3 MiB 字节）照样放行。
- `limit`（缺省 20）与 `max_chars`（缺省 6000）只认整数：越界的整数按边界取、不报错（`limit: 0` → 1、`101` → 100；
  `max_chars: 1` → 200、`50000` → 20000）；字符串、小数、布尔一律回人话错误（如「limit 要是 1–100 的整数」）。
- `quantman_list_runs` / `quantman_get_run`：研究在跑时 `finished_at` 为 `null`——那是上一轮的结束时间，不让客户端误判已结束。
- 下发记录里的 `exit_code` 与 `finished_at` 由下发的子进程**自己在退出时写回**，不靠 MCP 服务进程收尸（客户端会话结束、服务先断开都一样）：
  研究自己收尾（任何退出码）、或它自己被信号终止（负值，如 `-15`）之后就有，`started_at → finished_at` 就是真实运行时长。
  此前只有下发它的进程顺手收尸才记退出码，经 MCP 下发的多半没有，结束时间也是「下一次有人读」的时刻（2026-12-22 文档验证 D14-04）。
  取消是给**整个进程组**发信号，子进程来不及写：由执行取消的进程按它手里的进程状态补，补不上 `exit_code` 就一直是 `null`、
  `finished_at` 是事后补的时刻——这种情况以日志（返回里的 `log` 路径）与 `quantman_get_run` 的结果为准。
- 实测：用官方 `mcp` 客户端 SDK 走过一遍初始化 → 列工具 → 调两个只读工具（`tests/e2e/test_mcp_handshake.py`）。

## 典型用法

在 Claude Code 里：

> 「用 quantman 看一下最近三次研究，哪次没过门禁、为什么」

它会调 `quantman_list_runs` → 对没过的调 `quantman_get_run` 读门禁逐关 → 用人话回答你。

> 「把低波动因子那个任务下发跑一遍，用复权价」

它会调 `quantman_run_task`（`task_id: low-vol-factor`, `yolo: true`, `note: "用复权价"`），几十秒后你可以在 dashboard 里看它跑到哪了。
