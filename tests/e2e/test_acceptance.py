"""端到端验收（真实小样本，LLM 侧不参与）：自建 finhack 项目 → 真实回测 → 用真实指标写研报 → 门禁通过；
再往研报里塞一个编造的数字 → 门禁必须拦下。行情目录只读挂接，全程核对未被写入。
"""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import pytest

from quantman import cli, gates
from quantman import finhack as fh
from quantman.bootstrap import init
from quantman.doctor import resolve_finhack_bin
from quantman.lab.paths import market_root

# 跳过条件与执行上下文用同一个解析结果：用例在临时数据根里跑，按「全局能不能解析」判跳过的话，
# finhack 只登记在真实数据根配置里的机器上就是 FAILED 而不是 SKIPPED（实测）。这里显式把解析到的可执行文件交给调用层。
FH_BIN = resolve_finhack_bin()
MARKET = market_root()          # 行情目录显式传给 init：init 不再猜任何机器上的示例路径
pytestmark = pytest.mark.skipif(FH_BIN is None, reason="本机没有 finhack")


def _newer_than(root: Path, marker: Path, maxdepth: int = 4) -> list[str]:
    if shutil.which("find") is None:
        return []
    r = subprocess.run(["find", str(root), "-maxdepth", str(maxdepth), "-newer", str(marker), "-type", "f"],
                       capture_output=True, text=True, timeout=120, check=False)
    return [x for x in r.stdout.splitlines() if x]


def test_real_small_sample_research_passes_the_gates(tmp_path, capsys):
    home = tmp_path / "home"
    init(home, market_src=market_root())
    marker = tmp_path / "marker"
    marker.touch()
    ws = home / "research" / "acceptance"
    for sub in ("work", "artifacts", "notes"):
        (ws / sub).mkdir(parents=True)

    res = fh.run_cli(
        ["trader", "run", "--vendor=backtest", "market=cn_stock", "start_time=2024-01-02",
         "end_time=2024-02-29", "freq=1d", "strategy=buyhold", "cash=1000000"],
        root=home, finhack=FH_BIN, timeout=300, runs_dir=ws / fh.RUNS_DIR)
    assert res.returncode == 0, res.stderr_tail
    assert res.saved_result.endswith(".pkl")
    assert res.env["FINHACK_RULE_MODE"] == "versioned"

    data = fh.read_backtest_result(res.saved_result)
    ind = data["indicators"]
    (ws / "attestations.json").write_text(
        '{\n "lookahead": "标签用未来收益的负向 shift；本例为买入持有，不构造特征",\n'
        ' "survivorship": "股票池取自 panel.parquet，含退市股；本例只买入 600036.SH",\n'
        ' "rule_mode": "回测经 QuantMan 执行，FINHACK_RULE_MODE=versioned"\n}\n', encoding="utf-8")
    report = ws / "artifacts" / "buyhold-smoke-report.md"
    report.write_text(
        "# 买入持有冒烟研报\n\n"
        f"策略 {data['strategy']}，区间 {data['start_date']} 至 {data['end_date']}，"
        f"初始资金 {float(data['cash']) / 1000000:.0f} 百万元。\n\n"
        f"- 总收益 {ind['total_return'] * 100:.4f}%\n"
        f"- 年化收益 {ind['annual_return'] * 100:.2f}%\n"
        f"- 夏普比率 {ind['sharpe_ratio']:.2f}\n"
        f"- 最大回撤 {ind['max_drawdown'] * 100:.2f}%\n\n"
        f"结果文件：`{res.saved_result}`\n", encoding="utf-8")

    results = {res.saved_result: data}
    assert gates.passed(gates.check(ws, results)), gates.render(gates.check(ws, results))
    assert cli.main(["gate", "check", str(ws)]) == 0
    out = capsys.readouterr().out
    assert "门禁结论：通过" in out and "可溯源" in out

    # 编造一个数字：门禁必须点名拦下
    with open(report, "a", encoding="utf-8") as f:
        f.write("\n补充：年化收益 99.99%。\n")
    assert cli.main(["gate", "check", str(ws)]) == 1
    out = capsys.readouterr().out
    assert "99.99%" in out and "门禁结论：不通过" in out

    # 只读挂接：回测没有往共享行情目录写任何文件
    src = market_root()          # 本机数据中枢的行情目录（没有就跳过这一小项检查）
    if src is not None and src.is_dir():
        time.sleep(1.1)   # 文件系统 mtime 粒度
        written = _newer_than(src, marker)
        assert not written, written[:5]
