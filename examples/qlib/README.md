# 在 QuantMan 里插接 qlib

QuantMan **不 import qlib**：`quantman/adapters/qlib.py` 用 qlib 自己的解释器调它的命令行（`qrun <工作流 yaml>`），
结果口径原样保留。这是「可插接开源量化工具」这条路径（架构里的路径 B）的最小可复现样例。

| 文件 | 作用 |
|---|---|
| `make_mini_dataset.py` | 把 finhack 的 A 股日线（`kline/codebased/cn_stock/1d/<年>.parquet`，只读）转成 qlib 的数据目录——冒烟用的小样本 |
| `workflow_lightgbm_mini.yaml` | Alpha158 特征 + LightGBM + TopkDropout 组合回测 |

**这是冒烟样例，不是研究口径**：价格是不复权价、标的只取覆盖整个区间的头几十只、基准 `SH000300` 是成分股收盘价等权
归一后的合成序列（不是真实指数）。它的用途是证明链路通：finhack 的数据 → qlib → 模型与回测 → 产物。

## 跑法

```bash
# 1) 装了 pyqlib 的解释器（独立 venv，不碰 finhack 与 QuantMan 的环境）
python3 -m venv /tmp/qlib-venv && /tmp/qlib-venv/bin/pip install pyqlib   # 0.9.7 有 cp38–cp312 的 manylinux wheel
export QLIB_PYTHON=/tmp/qlib-venv/bin/python
quantman tools doctor                 # qlib 一项应为 ✓

# 2) 小样本（两年、60 只股票，2023-01-03 ~ 2024-12-31 共 484 个交易日）
<pandas+pyarrow 的解释器> examples/qlib/make_mini_dataset.py \
  --src <行情目录>/kline/codebased/cn_stock/1d --out /tmp/qlib_cn_mini
# `<pandas+pyarrow 的解释器>`：`quantman doctor` 里 analysis_python 那一项给出的路径

# 3) 跑工作流（在研究工作区里执行，产物落 ./mlruns/）
mkdir -p /tmp/qlib-ws && cd /tmp/qlib-ws
"$QLIB_PYTHON" -m qlib.cli.run <仓库>/examples/qlib/workflow_lightgbm_mini.yaml   # 即 qlib 自带的 qrun
```

研究工作区里的研究员不用记这些：`QuantQlib` 工具就是这条链路（`{"args": ["qrun", "work/workflow.yaml"]}`），
qlib 没装时它如实报未安装，不会静默降级。

## 数据格式（转换脚本写的东西）

按 pyqlib 0.9.7 的 `qlib/data/storage/file_storage.py`：

- `calendars/day.txt`：每行一个交易日；
- `instruments/all.txt`：每行「标的\t起始日\t结束日」，标的大写（`SH600000`）；
- `features/<标的小写>/<字段>.day.bin`：float32 数组，第一个数是起始日在日历里的下标，之后逐日取值，缺日为 NaN。

## 验证

`tests/e2e/test_qlib_e2e.py`（需要 `QLIB_PYTHON`、finhack 日线与带 pandas / pyarrow 的解释器，缺任一项自动跳过）：
转换 30 只股票 → `qrun` → 断言退出码 0、产物齐全（`pred.pkl` / `ic.pkl` / `indicator_analysis.pkl`），并读出
IC 与组合指标。实测记录见 [docs/tasks.md](../../docs/tasks.md) 与 CHANGELOG。
