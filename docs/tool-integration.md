# 工具接入指南

QuantMan 的「集成很多工具」不靠给每个工具写一层包装，而是几条固定的接入路径加统一治理。
新增一个工具时按下表选路径，再在注册表登记。

| 路径 | 适合什么 | 怎么做 | 例子 |
|---|---|---|---|
| **命令行透传** | 有自己的命令行与运行环境的重型框架 | `quantman/finhack.py` 式调用层：守卫 + 默认环境 + 运行记录；再包一个 `loadn.ext` 工具 | finhack |
| **HTTP 只读接口** | 自带 Web 服务的工具 | 只读白名单的 GET 封装 + dashboard 反代 | finhack 自带服务（`/api/qm/finhack/*`） |
| **finhack vendor 插件** | 回测引擎、数据源、因子集 | 按 finhack 的 Vendor 路由约定写插件类；QuantMan 不改 finhack 源码树，走用户覆盖目录或 fork 副本 | qlib 作为回测引擎（路径 A） |
| **QuantMan 适配器** | 有自己 Python 包的工作流型工具 | `quantman/adapters/<name>.py`：定位解释器、转发命令、不换算口径 | qlib 工作流（路径 B，默认） |
| **MCP 服务** | 以 MCP 形式提供能力的工具 | 在会话或全局 `.mcp.json` 声明；配置要过 `quantman.trade.guard_mcp_config` 这类守卫 | unitrader（只读工具面） |

## 治理规则（对所有路径一致）

1. **行为在代码里，配置只管话术与开关。** 面板或注册表改不了工具的执行逻辑。
2. **只读的只读。** 行情目录只读挂接 → `collector`、`kline cache` 一律拒绝；交易一期只读 → 非 GET 与写语义路径一律拒绝。
3. **默认口径固定。** 回测默认 `FINHACK_RULE_MODE=versioned`；要换口径得显式传参，运行记录如实写下，门禁据此裁决。
4. **每次执行留记录。** 命令、环境、退出码、耗时、产物路径写到研究工作区的 `work/finhack_runs/`，门禁与复盘都靠它。
5. **高风险能力默认不绑。** 下单类工具不实现；将来开放也必须走 loadn 的审批确认码且默认关闭。

## 登记到注册表

`packs/tools.yaml` 每条登记：名称、类型（`cli` / `http` / `file` / `mcp` / `adapter`）、探测方式、读写属性、
是否必需，以及 QuantMan 的哪个工具在用它。`quantman tools doctor` 逐条只读探测：

```
[✓] finhack         cli     rw 必需  /root/anaconda3/envs/finhack-dev/bin/finhack → finhack 0.0.3.dev2
[!] finhack-server  http    r  可选  http://127.0.0.1:5000/api/vendors 不可达 …
```

必需项失败退出码为 1；可选项只告警。

## 写一个 `loadn.ext` 工具

参照 `packs/extensions/quant_tools.py`：继承 `loadn.tools.base.Tool`，声明 `name` / `description` /
`input_schema` 与只读标记，实现 `async execute(args, ctx)`，最后在 `load(ext)` 里注册。
`quantman init` 会把它装到数据根的 `engine_home/extensions/`，引擎自动加载。

注意：loadn 的子代理（数字员工）工具面只含内建工具，拿不到 `loadn.ext` 工具；让子代理用 Bash 调
`quantman finhack -- …` 这类命令行入口即可（同样有守卫与运行记录）。
