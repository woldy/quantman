# 声明式自定义工具：写十几行 YAML，给研究员接一个自己的工具

QuantMan 的内置工具是 Python 类。想接自己的东西——数据源的命令行、内部研报接口、一段因子计算的脚本——以前得改代码；
现在在数据根的 `tools.d/` 下放一个 YAML 就行（对标 ARTEX 的自定义工具：command / script / http 三类，带参数 schema 与启用开关）。

## 最小例子

```yaml
# ~/.quantman/tools.d/mytool.yaml
name: MyDataProbe
description: 看一眼我的数据目录里有哪些表、各多少行；查表结构前先用它
kind: command
argv: ["/usr/local/bin/mytool", "tables", "--dir", "{dir}"]
params:
  dir: {type: string, description: 数据目录的绝对路径}
timeout_s: 60
writes: none
```

研究员重启会话后就能看到 `MyDataProbe`；调用时它执行 `/usr/local/bin/mytool tables --dir <你给的路径>`，把输出交回去。
一个文件可以写一个工具，也可以写一个列表（`- name: …` 多段）。

## 三种 kind

| kind | 做什么 | 参数怎么进去 |
|---|---|---|
| `command` | 跑一个命令行程序（**不经 shell**：argv 逐项渲染，分号、管道都只是参数的一部分） | argv 里的 `{参数名}` 占位符 |
| `script` | 在研究工作区里跑一段 Python | 参数以 JSON 从**标准输入**进去（`json.load(sys.stdin)`），脚本把结果打印出来 |
| `http` | GET / POST 一个 HTTP 接口（只允许 http(s)） | GET：地址里的占位符 + 其余参数进查询串；POST：参数整体作为 JSON 请求体 |

`script` 例子：

```yaml
name: FactorIC
description: 算一个信号与未来收益的 IC（我自己写的口径：按日截面、Spearman）
kind: script
writes: workspace
params:
  signal: {type: string, description: "信号文件（工作区内的相对路径）"}
  horizon: {type: integer, description: 未来几天的收益, default: 5}
script: |
  import json, sys
  import pandas as pd
  p = json.load(sys.stdin)
  df = pd.read_csv(p["signal"])
  ic = df.groupby("date").apply(lambda g: g["signal"].corr(g["fwd"], method="spearman")).mean()
  print(json.dumps({"ic": float(ic), "n": int(len(df))}))
```

`http` 例子：

```yaml
name: ResearchNotes
description: 查内部研报库的标题与摘要
kind: http
http:
  method: GET
  url: "https://notes.internal/api/search?q={q}&limit={limit}"
  headers: {Accept: "application/json"}
params:
  q: {type: string, description: 关键词}
  limit: {type: integer, description: 最多几条, default: 10, enum: [5, 10, 20]}
```

## 字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `name` | 是 | 工具名（字母开头，后接字母 / 数字 / `_` / `-`，最多 40 个字符）；不得与内置工具重名（Bash / Read / Write / Edit / Glob / Grep / Task / Skill …）。超长、非法或重名的说明不注册，`quantman tools custom` 点名（如 `name 超长：41 个字符，最多 40 个`） |
| `description` | 是 | 研究员靠它判断什么时候用——至少写清楚「干什么、什么时候用」 |
| `kind` | 是 | `command` / `script` / `http` |
| `params` | 否 | 参数名 → `{type, description, required, default, enum}`；`type` 取 string / integer / number / boolean；最多 20 个。调用时按 `type` 转换，转不了就报错、不静默降级（见下面「守卫」最后一条） |
| `argv` | command 必填 | 字符串列表；第一项是可执行文件（PATH 里找得到，或绝对路径），**不能含占位符**；`{参数名}` 占位符只能是声明过的参数 |
| `script` | script 必填 | 一段 Python（几行以上） |
| `http` | http 必填 | `method`（GET / POST）、`url`（http(s)；协议与主机位置不能含占位符，占位符只能出现在路径与查询串）、可选 `headers` |
| `timeout_s` | 否 | 1–3600 秒，缺省 300 |
| `writes` | 否 | `none`（只读，缺省）/ `workspace`（会写研究工作区） |
| `enabled` | 否 | `false` 时不注册 |

## 守卫（与内置工具同一口径）

- **不经 shell**：`argv` 逐项渲染后直接执行；参数里带分号、管道、反引号都只是字符。
- **占位符只能来自声明的参数，且只能出现在参数位置**：`{undeclared}` 直接判这份说明不合法；`argv` 的第一项（可执行文件）
  与 `http.url` 的协议、主机位置放占位符也不合法——研究员能借它把工具换成任意程序、把请求打到任意地址。
- **可执行文件以说明里登记的为准**：加载说明时解析一次并登记；每次调用再解析一次，不是同一个文件就拒绝（PATH 里换了同名程序也算）。
- **会写共享行情目录的 finhack 命令不接**（`finhack collector` / `finhack kline cache`）：按解析到的真实文件名判，绝对路径与改了名字的符号链接一样。
- **HTTP 工具不跟随重定向**：说明里写的是哪个地址就只打哪个地址（要打别的地址就再写一个工具）。
- **地址落在 finhack 自带服务上时，只放行只读端点**：与 `FinhackAPI` 工具同一套白名单（行情 / 因子 / 回测结果等查询类），
  触发类与删除类路径（`/run/`、`delete`）一律拒——自定义工具不能成为绕开只读白名单的后门。
- **输出只回末尾 6000 字符**，超时按 `timeout_s` 终止；`http` 只允许 http(s)。
- **写错的说明不注册、不阻塞引擎**：`quantman tools custom` 逐个点名原因（`✗ mytool.yaml：找不到可执行文件：'mytool'`）。
- **参数类型不对就报错，不替研究员猜**：`integer` 给 `'1.5'`、`number` 给 `'abc'`、`boolean` 给认不出的字样，工具直接回一句
  `[自定义工具 X] 参数 b 不是 boolean：'maybe'（只认 true / 1 / yes / 是 与 false / 0 / no / 否，不分大小写）`，脚本不跑。
  `boolean` 只认这几种写法（字符串也行）；此前认不出的一律当成 `false`（`'on'`、`'y'` 也被当成关）。

## 怎么确认接上了

```bash
quantman tools custom            # ✓ 能用的；✗ 写错的与原因
quantman tools custom --json     # 给脚本用
```

内置工具没有变化时，研究员在新会话里就能看到它（工具表在会话建立时装配）。

## 边界

- 这些工具以运行 QuantMan 的用户身份执行——YAML 是可信配置，不要把 strangers 给的 `tools.d/` 直接放进数据根。
- 不提供「上传一段代码就变成工具」的页面：写文件这个动作留在文件系统里，谁改了什么一目了然。
