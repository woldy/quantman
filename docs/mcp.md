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

Docker 部署：`{"command": "docker", "args": ["compose", "exec", "-i", "quantman", "quantman", "mcp"]}`（在 compose 目录下执行）。
`--home <数据根>` 指定数据根（缺省 `QUANTMAN_HOME` 或 `~/.quantman`）。它以当前用户身份读本机数据根——不涉及任何凭据。

## 工具面

| 工具 | 读 / 写 | 做什么 |
|---|---|---|
| `quantman_health` | 读 | 数据根、版本、研究工作区数量、loadn 引擎是否找得到 |
| `quantman_list_tasks` | 读 | 任务库里的任务模板：id / 标题 / 领域 / 门禁 / 依赖 |
| `quantman_list_runs` | 读 | 最近的研究运行：结论头条、门禁、状态、起止时间、花费（`limit` 1–100） |
| `quantman_get_run` | 读 | 一次研究的概况：结论、门禁逐关、任务书、花费、是否在等你回答 |
| `quantman_get_run_report` | 读 | 主研报正文（Markdown；`max_chars` 200–20000，超长保留首尾） |
| `quantman_run_task` | **写** | 下发任务库里的一个任务（后台独立进程）。`yolo: true` 才能无人值守地写文件；返回令牌与日志路径 |

**不暴露**：取消、删除、审批、finhack 透传、任意命令执行——这些留在 dashboard 里由人做（对标 ARTEX 的 `artex-mcp-server`：
审批刻意不暴露）。未知工具、不存在的 slug / 任务 id 都回人话错误，不回协议层错误。

## 协议细节

- 传输：stdio，按行分隔的 JSON-RPC 2.0；`stdout` 上只有协议消息，日志走 `stderr`。
- `initialize` 回客户端给的 `protocolVersion`（缺省 `2024-11-05`）、`capabilities: {"tools": {}}`、`serverInfo: quantman <版本>`。
- 单行输入上限 1 MiB；slug / 任务 id 不得带路径分隔符。
- 实测：用官方 `mcp` 客户端 SDK 走过一遍初始化 → 列工具 → 调两个只读工具（`tests/e2e/test_mcp_handshake.py`）。

## 典型用法

在 Claude Code 里：

> 「用 quantman 看一下最近三次研究，哪次没过门禁、为什么」

它会调 `quantman_list_runs` → 对没过的调 `quantman_get_run` 读门禁逐关 → 用人话回答你。

> 「把低波动因子那个任务下发跑一遍，用复权价」

它会调 `quantman_run_task`（`task_id: low-vol-factor`, `yolo: true`, `note: "用复权价"`），几十秒后你可以在 dashboard 里看它跑到哪了。
