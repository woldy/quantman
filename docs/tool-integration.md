# 工具接入指南

QuantMan 的「集成很多工具」不靠给每个工具写一层包装，而是几条固定的接入路径加统一治理。
新增一个工具时按下表选路径，再在注册表登记。

| 路径 | 适合什么 | 怎么做 | 例子 |
|---|---|---|---|
| **命令行透传** | 有自己的命令行与运行环境的重型框架 | `quantman/finhack.py` 式调用层：守卫 + 默认环境 + 运行记录；再包一个 `helmopc.ext` 工具 | finhack |
| **HTTP 只读接口** | 自带 Web 服务的工具 | 只读白名单的 GET 封装 + dashboard 反代 | finhack 自带服务（`/api/qm/finhack/*`） |
| **finhack vendor 插件** | 回测引擎、数据源、因子集 | 按 finhack 的 Vendor 路由约定写插件类；QuantMan 不改 finhack 源码树，走用户覆盖目录或 fork 副本 | qlib 作为回测引擎（路径 A） |
| **QuantMan 适配器** | 有自己 Python 包的工作流型工具 | `quantman/adapters/<name>.py`：定位解释器、转发命令、不换算口径 | qlib 工作流（路径 B，默认） |
| **MCP 服务** | 以 MCP 形式提供能力的工具 | 在会话或全局 `.mcp.json` 声明；配置要过 `quantman.trade.guard_mcp_config` 这类守卫（传进去的必须是解析后的 dict：字符串、列表、`None` 一律 `TypeError`，不被静默判合规） | unitrader（只读工具面） |
| **数值栈配方** | 有自己的 Python 包、但不需要独立运行环境的计算库 | `quantman/lab/<recipe>.py`：在「数值解释器」（装了 `[lab]` extras）里以子进程执行，JSON 进 JSON 出；包一个 `helmopc.ext` 工具 | 定价 / 资产定价 / 组合 / 波动率 / 期权（QuantLib、cvxpy、arch 都是可选依赖） |
| **独立裁判** | 用来核对 QuantMan 自己算得对不对的成熟库 | 产品工具用自己的配方；库只在测试 / `cross_check` 里对同一份数据再算一遍，逐项比。与数值栈同装的走 `quantman/adapters/_lablib.py` 的体检，要独立解释器的走 `quantman/adapters/<name>.py` | alphalens（因子）、empyrical / quantstats（绩效）、skfolio（组合）、TA-Lib（指标） |

数值栈是「适配器」路径的变体：解释器由 `quantman.lab.runtime` 定位（`QUANTMAN_LAB_PYTHON` > QuantMan 自己的解释器 >
finhack 的解释器），每个配方是一个 `run(params, cwd) -> dict` 函数。命令行走 `quantman lab <recipe> --json '{…}'`（结果 JSON 打到标准输出）；
`quantman lab` 内部调的是模块形式 `python -m quantman.lab <recipe> --params <参数.json> --out <结果.json>`——这两个参数**都必填**，
把 `--json` 的写法直接喂给它会被 argparse 拒绝（`error: the following arguments are required: --params, --out`，退出码 2）。两种写法各一条，可照抄：

```bash
quantman lab pricing --json '{"action":"price","kind":"call","S":100,"K":100,"T":1,"r":0.05,"q":0,"sigma":0.2}'
printf '%s' '{"action":"price","kind":"call","S":100,"K":100,"T":1,"r":0.05,"q":0,"sigma":0.2}' > params.json
python -m quantman.lab pricing --params params.json --out out.json     # 结果写进 out.json
```

研究员侧是 `QuantPricing` 这类工具。细节见 [多品种量化](multi-asset.md)。

## 治理规则（对所有路径一致）

1. **行为在代码里，配置只管话术与开关。** 面板或注册表改不了工具的执行逻辑。
2. **只读的只读。** 行情目录只读挂接 → `collector`、`kline cache` 一律拒绝；交易一期只读 → 非 GET 与写语义路径一律拒绝。
3. **默认口径固定。** 回测默认 `FINHACK_RULE_MODE=versioned`；要换口径得显式传参，运行记录如实写下，门禁据此裁决。
4. **每次执行留记录。** 命令、环境、退出码、耗时、产物路径写到研究工作区的 `work/finhack_runs/`，门禁与复盘都靠它
   （经 `FinhackCLI` 工具或命令行 `quantman finhack -- …` 执行都算；前提是在研究工作区目录下执行，见下文「写一个 `helmopc.ext` 工具」）。
5. **高风险能力默认不绑。** 下单类工具不实现；将来开放也必须走引擎的审批确认码且默认关闭。

## 登记到注册表

`quantman/packs/tools.yaml` 每条登记：名称、类型（`cli` / `http` / `file` / `mcp` / `adapter`）、探测方式、读写属性、
是否必需，以及 QuantMan 的哪个工具在用它。`quantman tools doctor` 逐条只读探测（`[✓]` 通过、`[!]` 可选项没就绪、`[✗]` 失败）。
数值栈、裁判库与 finhack 都就绪的一台机器上（摘了几行；路径换成占位写法）：

```
QuantMan 0.1.6 · 外部工具 13 项
[✓] finhack         cli     rw 必需  /path/to/venv-finhack/bin/finhack → finhack 0.0.3.dev2
[✓] finhack-server  http    r  可选  http://127.0.0.1:5000/api/vendors HTTP 200（地址 ← config.yaml 的 quantman.finhack_server）
[✓] quantlab        adapter rw 可选  适配器可用：quantman.adapters.quantlab → /path/to/venv/bin/python3
[✓] quantlib        adapter r  可选  适配器可用：quantman.adapters.quantlib → /path/to/venv/bin/python3
[!] tushare          adapter r  可选  适配器在，但本机未配置 / 未安装它对接的工具（tushare）——跳过并如实标注
[✓] empyrical       adapter r  可选  适配器可用：quantman.adapters.empyrical → /path/to/venv/bin/python3 → empyrical-reloaded 0.7.3
[✓] skfolio         adapter r  可选  适配器可用：quantman.adapters.skfolio → /path/to/venv/bin/python3 → skfolio 1.17.11
[✓] ta-lib          adapter r  可选  适配器可用：quantman.adapters.talib → /path/to/venv/bin/python3 → TA-Lib 0.8.4
```

（每条下面还有一行「↳ 供工具：…」，这里略。`finhack-server` 行末尾标地址来自哪一层——`tools doctor` 没有对应的命令行参数，
只有环境变量 / `config.yaml` / 缺省三层（数据根没有 `config.yaml` 时写「地址 ← 缺省」）；`quantman doctor --finhack-server`
多一层「命令行」（详情里写「地址 ← 命令行」）。两者同一口径；不通时写「不可达：…」并提示去项目目录起服务。
裁判库三行的「→ 解释器 → 发行包 版本」是**数值解释器自己**装的：探测子进程不带 `PYTHONPATH`，借不到 QuantMan 环境里的库，见下文。）

`finhack` 这一行与 `quantman doctor` 同一个口径（共用 `doctor.finhack_version_problem`）：`--version` 退出码 0 还不够，打印的得像 finhack 的版本号。
此前只看退出码——`QUANTMAN_FINHACK_BIN=/bin/true` 在这边 ✓、退出码 0，同一个输入 `quantman doctor` 判 ✗、退出码 1。
现在指向的不是 finhack（环境变量或 `--finhack-bin`）时两个体检逐字同一句，必需项失败退出码都是 1，`--json` 里的
`status` / `required` / `detail` 也对得上（coreutils 的版本号随机器）：

```
[✗] finhack         cli     rw 必需  /bin/true --version 的输出不像 finhack 的版本号：true (GNU coreutils) 8.32——指向的不是 finhack
```

只回显版本号的替身在两个体检里都是 ✓（像上面那行 `/path/to/venv-finhack/bin/finhack → finhack 0.0.3.dev2`）——
`quantman init` 另有一关：建不出项目就拒，见下文。

`quantlab` / `quantlib` / `tushare` 三项是数值栈的体检：`quantlab` 行只写数值解释器在哪（**不列库清单**），`quantlib` 行同样只写解释器
（**不带 QuantLib 版本号**），`tushare` 只报令牌「配了 / 没配」（不显示令牌）。缺东西时整项标 `[!]`（对应的配方不可用，其余照常）：
`quantlab` / `quantlib` / `qlib` 在数值解释器起得来、里面缺库时点名缺的是哪个库；解释器本身起不来（`QUANTMAN_LAB_PYTHON=/bin/false`）时
说明起不来的原因。要独立解释器的 `quantstats` / `alphalens` 报「没解析到数值解释器」；与数值栈同装的裁判库
（`empyrical` / `skfolio` / `ta-lib`）报「未装或 import 失败」并点名缺的发行包与可选依赖（`解释器无输出`：`/bin/false` 什么都不打印）：

```
[!] quantlab        adapter rw 可选  数值解释器 /bin/false 起不来（不存在、不可执行，或不是 Python），未安装 / 未配置它对接的工具（quantlab）——跳过并如实标注
[!] quantstats      adapter rw 可选  没解析到数值解释器（QUANTMAN_LAB_PYTHON、finhack 的解释器、QuantMan 自己的都不行），未配置 / 未安装它对接的工具（quantstats）——跳过并如实标注
[!] skfolio         adapter r  可选  未装或 import 失败（解释器无输出）——数值解释器 /bin/false 里缺 skfolio，装上对应的可选依赖 lab-portfolio（pip install -e ".[lab-portfolio]"）
```

解释器在、里面缺库——比如 `QUANTMAN_LAB_PYTHON` 指向一个新建的空 venv（`python -m venv .venv-empty`；缺几个列几个）。
裁判库的体检**不借 QuantMan 环境里的库**：探测子进程不带 `PYTHONPATH`，只看数值解释器自己装了什么——与 `quantman lab` 同一口径
（此前空 venv 也能借到 QuantMan 的 site-packages，三个裁判照样 ✓、还把借来的版本记在它名上，而同一屏 `quantlab` 写「未安装 numpy、pandas」）。
所以空 venv 下裁判库三行都是 `[!]`，带 import 的原始报错，点名缺的发行包与对应的可选依赖
（提示按安装形态选写法：源码检出是下面这样，pip 安装的是 `pip install "quantman[…]"`）：

```
[!] quantlab        adapter rw 可选  数值解释器 /path/to/.venv-empty/bin/python 未安装 numpy、pandas
[!] empyrical       adapter r  可选  未装或 import 失败（ModuleNotFoundError: No module named 'empyrical'）——数值解释器 /path/to/.venv-empty/bin/python 里缺 empyrical-reloaded，装上对应的可选依赖 lab-perf（pip install -e ".[lab-perf]"）
[!] skfolio         adapter r  可选  未装或 import 失败（ModuleNotFoundError: No module named 'skfolio'）——数值解释器 /path/to/.venv-empty/bin/python 里缺 skfolio，装上对应的可选依赖 lab-portfolio（pip install -e ".[lab-portfolio]"）
[!] ta-lib          adapter r  可选  未装或 import 失败（ModuleNotFoundError: No module named 'talib'）——数值解释器 /path/to/.venv-empty/bin/python 里缺 TA-Lib，装上对应的可选依赖 lab-talib（pip install -e ".[lab-talib]"）
```

`qlib` 行不跟 `QUANTMAN_LAB_PYTHON` 走：它用的是自己解析出的解释器（`QLIB_PYTHON` > PATH 上 `qrun` 同目录 > QuantMan 自己的），
里面没装它对接的库时是：

```
[!] qlib            adapter rw 可选  数值解释器 /path/to/venv/bin/python3.12 里未安装它对接的库（qlib）
```

想看数值解释器里到底装了哪些库、各是什么版本，用 `quantman lab` 跑一条配方或直接在该解释器里 `pip list`。

必需项失败退出码为 1；可选项只告警。2026-12-15 起注册表还登记了五个独立裁判（`empyrical` / `quantstats` / `alphalens` /
`skfolio` / `ta-lib`），未装时如实告警；许可证表 `quantman.doctor.LICENSES` 按仓库 LICENSE 原文更新（见 `docs/libraries.md`）。

## 写一个 `helmopc.ext` 工具

参照 `quantman/packs/extensions/quant_tools.py`：继承 `helmopc.tools.base.Tool`，声明 `name` / `description` /
`input_schema` 与只读标记，实现 `async execute(args, ctx)`，最后在 `load(ext)` 里注册。
`quantman init` 会把它装到数据根的 `engine_home/extensions/`，引擎自动加载。

注意：引擎的子代理（数字员工）工具面只含内建工具，拿不到 `helmopc.ext` 工具；让子代理用 Bash 调
`quantman finhack -- …` 这类命令行入口即可（同样有守卫与运行记录）。留运行记录的前提是**在研究工作区目录下执行**
（当前目录里有 `work/`，记录写进 `work/finhack_runs/`）；在别的目录执行只有守卫与默认环境、不留记录，命令行会打印一行说明。
没装 finhack 时它会直接说「未找到 finhack 可执行文件」（此时 `quantman init` 只是跳过了 finhack 项目，重跑 init 没有用）。
`quantman init --finhack-bin` 指向的不是 finhack 的可执行文件时（`--version` 的输出不像 finhack 的版本号，或建不出项目），
`init` 拒绝：不把这条路径写进配置、不建项目，回 `failed：不是可用的 finhack（…）：…` 并以退出码 1 结束，
不再回「finhack 项目 created」（见[finhack 环境准备](finhack-environment.md)第 2 节）。

## qlib 适配器（已实测，pyqlib 0.9.7）

路径 B 的落地：`quantman/adapters/qlib.py` 用 qlib **自己的解释器**（`QLIB_PYTHON`，或 PATH 上 `qrun` 同目录的 python）
跑 `qrun <工作流 yaml>`，QuantMan 不 import qlib、不换算口径；研究员侧是 `QuantQlib` 工具。最小可复现样例在
[`examples/qlib/`](../examples/qlib/)（finhack 日线转 qlib 数据目录 + Alpha158 / LightGBM 工作流，约 16 秒出产物）。

实测踩到的四件事，换 qlib 版本时值得先看：

1. `qrun` 的入口模块随版本变过：0.9.x 是 `python -m qlib.cli.run`，0.8.x 是 `qlib.workflow.cli`。适配器按 0.9.x 写。
2. qlib 把实验记录写在 mlflow 的文件后端（工作区 `mlruns/`）；mlflow 3 起缺省拒绝文件后端，适配器只给那个子进程设
   `MLFLOW_ALLOW_FILE_STORE=true`。手工跑 `qrun` 要自己带这个环境变量。
3. `qlib.tools.data` 的旧下载地址多已失效，数据自己准备更稳：`examples/qlib/make_mini_dataset.py` 按文件格式直接写
   （`calendars/day.txt`、`instruments/all.txt`、`features/<标的>/<字段>.day.bin`，首个 float 是起始日下标）。
4. 回测的结束日至少比数据集最后一天早一个交易日（每一步要取「下一交易日」做步长终点，否则索引越界）。

体检：`QLIB_PYTHON=/path/to/python quantman tools doctor` 的 qlib 一项应为 ✓，并指出实际使用的解释器。

## 独立裁判适配器（2026-12-15）

产品工具是 QuantMan 自己的配方，裁判只在测试与 `cross_check` 里出现——所以裁判缺席不影响任何产品能力。

- **与数值栈同装**（empyrical / skfolio / TA-Lib / alphalens 0.5.1+）：`quantman/adapters/_lablib.py` 的 `probe_lab_lib(module, dist)`
  在**数值解释器**里 import 一下（配方是在那里跑的，体检也得看同一个解释器；探测子进程不带 `PYTHONPATH`——
  靠别的环境的 site-packages 蒙混过关的不算装了，与 `quantman lab` 同一口径）。每个库一个十来行的适配器模块
  （`empyrical.py` / `skfolio.py` / `talib.py`），提供 `available()` / `resolved()` 给 `tools doctor`。
- **要独立解释器**（quantstats；alphalens 也可以）：`quantman/adapters/quantstats.py` 的解析序是
  `QUANTSTATS_PYTHON` > 数值解释器（装了 quantstats 就用它）；报表由 quantstats 写在工作区里，指标以 JSON 回传。
  alphalens 是 `ALPHALENS_PYTHON` > 数值解释器，对拍脚本 `quantman/adapters/xcheck/xcheck_alphalens_factor.py` 随包分发——
  pip / wheel 安装形态同样可用（它不 import quantman，按路径在 alphalens 的解释器里跑；单独占一个目录，免得同目录的适配器模块抢在裁判库前面）。
- **写一个新的裁判**：加 extras（`pyproject.toml`）→ 十来行的适配器 → `quantman/packs/tools.yaml` 登记 → `doctor.LICENSES` 按原文登记 →
  在对应配方的测试里加一条「设了环境变量才跑」的对拍用例 → `docs/libraries.md` 写明版本、许可证、口径差。
  对拍用例必须**先对齐口径再比**：无风险利率是逐期还是年化、标准差是样本还是总体、年化按期数还是按日历天数——
  这一轮四处口径差（索提诺的分母、布林带的标准差、TA-Lib 的 MACD 开头、CDaR 的峰值）都是对拍逼出来的。
