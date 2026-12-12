---
name: finhack-operations
description: finhack 操作手册（QuantMan 自建项目内）：命令格式、数据布局、回测参数与结果解析；需要执行 finhack 命令或读懂其输出时使用。
---

# finhack 操作手册（QuantMan 内）

finhack 是外部程序：经 `FinhackCLI` 工具或 `quantman finhack -- <子命令>` 调用，不 import。
所有命令都在 QuantMan 自建的 finhack 项目（`finhack_project/`）里执行。

## 命令格式

`finhack {module} {action} [参数]`，参数三写法等价：`key=value` / `--key=value` / `--key value`。

| 目的 | 命令 |
|---|---|
| 数据体检 | `check --target=data`（另有 `cache`、`factors`）→ 报告落 `data/reports/check_report.{md,json,html}` |
| 行情→基础字段 | `factor init market=cn_stock` |
| 计算因子 | `factor run market=cn_stock task_list=alpha101` |
| 回测 | `trader run --vendor=backtest market=cn_stock start_time=2024-01-01 end_time=2024-06-30 freq=1d strategy=buyhold` |
| 自带 Web 服务 | `server run`（默认端口 5000；只读查询经 `FinhackAPI`） |

回测常用参数：`cash`、`benchmark=000300.SH`、`open_commission` / `close_commission`（如 0.00025）、
`min_commission=5`、`close_tax=0.001`、`slip=0.001`、`params='{"top_n":10}'`。

## 环境变量

- `FINHACK_RULE_MODE=versioned`：回测撮合按模拟当日有效的规则版本执行。**QuantMan 默认已设，门禁要求它**。
- `FINHACK_CACHE_TYPE=file`：固定用文件缓存（本机没有 Redis 时）。

## 数据布局（项目内 `data/`）

- `market/`：QuantMan 里是**只读挂接**的符号链接 → 不要对其执行 `collector` 或 `kline cache`（会被拒绝）。
- `factors/{matrix,vector}/`、`cache/factors/`、`models/`、`preds/`：计算产物，写在本项目内。
- `backtest/*.pkl`：回测结果；路径在命令输出的「回测结果已保存:」一行。
- `reports/check_report.*`：数据体检报告。

## 用哪个解释器做面板分析

QuantMan 自己的环境不带 pandas：分析脚本用 `$QUANTMAN_PYTHON`（带 pandas / pyarrow，通常就是 finhack 的解释器），
且不写字节码缓存：

```bash
PYTHONDONTWRITEBYTECODE=1 "$QUANTMAN_PYTHON" work/vol_ic.py
```

- 脚本与结果只写工作区；读 `panel.parquet` 只读打开，按列 / 按区间取子集（`pyarrow.parquet.read_table(..., columns=...)`
  再转 pandas），不整表读。不 `import finhack`。
- 结果落 `work/*.json`（进研报的数字都从这份文件抄），并在 `attestations.json` 的 `evidence` 里登记
  `{"result": "work/xxx.json", "script": "work/xxx.py"}`——门禁据此核对数字来源与是否过期。
- `$QUANTMAN_PYTHON` 为空（`quantman doctor` 的 analysis_python 告警）时不要硬算：改用 `QuantPanel` 切片，
  并在结论里写明没做定量分析的原因。
- **长计算别轮询**：预计超过一分钟的脚本用 Bash 的后台方式启动（`run_in_background`，输出重定向到 `work/*.log`），
  期间去做别的（写 notes、搭研报骨架、准备下一步的脚本），最后一次取结果。`sleep` 轮询每次都消耗一轮，
  实测会把轮次额度耗在等待上。

## 读回测结果

结果 pkl 的结构：顶层 `market / strategy / freq / start_date / end_date / cash / performance / trades /
daily_history`；`performance.indicators` 含 `total_return`、`annual_return`、`annual_volatility`、
`sharpe_ratio`、`max_drawdown`、`excess_return`、`tracking_error`、`information_ratio`；
另有 `turnover`、`win_ratio`、`trade_num`。用 `QuantBacktest` 工具读取，不要手写 pickle 解析。

## 口径

A 股年化 252 个交易日；最小交易单位 100 股。回测的买入信号若在当日收盘后才可得，应以次日开盘成交假设。
