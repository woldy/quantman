"""qlib 端到端（可选用例）：finhack 日线 → qlib 小样本数据 → qrun LightGBM 工作流 → 经适配器拿到产物。

前置（缺任一项自动跳过）：
- ``QLIB_PYTHON`` 指向装了 pyqlib 的解释器（本机此前没有任何解释器装了 qlib，见 examples/qlib/README.md）；
- 本机数据中枢里有 finhack 的 A 股日线（``QUANTMAN_MARKET`` 或 ``quantman init`` 建的挂接点）；
- 有一个带 pandas 与 pyarrow 的解释器（QuantMan 自己的或 finhack 的）——转换脚本要读 parquet。
真实数据的小子集，不造数据；不调模型（LightGBM 是本地训练，零 token）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from quantman.adapters import qlib
from quantman.doctor import safe_path_flags

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "qlib"


def _can_run(py: str, code: str) -> bool:
    try:
        r = subprocess.run([py, *safe_path_flags(py), "-c", code], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def _qlib_python() -> str | None:
    py = os.environ.get("QLIB_PYTHON") or qlib.python_bin()
    return py if py and _can_run(py, "import qlib") else None


def _parquet_python() -> str | None:
    from quantman.doctor import resolve_finhack_bin

    candidates = [sys.executable]
    fb = resolve_finhack_bin()
    if fb:
        candidates.append(str(Path(fb).parent / "python"))
    return next((py for py in candidates if _can_run(py, "import pandas, pyarrow")), None)


def _market_src() -> Path | None:
    from quantman.lab.paths import market_root
    root = market_root()
    if root is None:
        return None
    src = Path(root) / "kline" / "codebased" / "cn_stock" / "1d"
    return src if (src / "2023.parquet").is_file() and (src / "2024.parquet").is_file() else None


needs = pytest.mark.skipif(
    _qlib_python() is None or _parquet_python() is None or _market_src() is None,
    reason="需要 QLIB_PYTHON（装了 pyqlib 的解释器）、finhack 日线与带 pandas/pyarrow 的解释器")


@needs
def test_qlib_workflow_runs_through_adapter(tmp_path):
    qpy, ppy, src = _qlib_python(), _parquet_python(), _market_src()
    data, ws = tmp_path / "qlib_data", tmp_path / "ws"
    ws.mkdir()
    conv = subprocess.run([ppy, *safe_path_flags(ppy), str(EXAMPLE / "make_mini_dataset.py"), "--src", str(src),
                           "--out", str(data), "--years", "2023", "2024", "--num", "30"],
                          capture_output=True, text=True, timeout=600)
    assert conv.returncode == 0, conv.stderr[-800:]

    template = (EXAMPLE / "workflow_lightgbm_mini.yaml").read_text(encoding="utf-8")
    assert 'provider_uri: "/tmp/qlib_cn_mini"' in template
    (ws / "workflow.yaml").write_text(
        template.replace('provider_uri: "/tmp/qlib_cn_mini"', f'provider_uri: "{data}"'), encoding="utf-8")

    # 没有解释器时的明确报错、解析顺序与命令拼装在 tests/test_qlib_adapter.py；这里只跑真链路
    res = qlib.run(["qrun", "workflow.yaml"], cwd=ws, python=qpy, timeout=900)
    assert res.returncode == 0, res.output_tail[-1500:]
    assert res.cmd[:3] == [qpy, "-m", "qlib.cli.run"], "qrun 走 qlib 自己的命令行入口（0.9.7 即 qlib.cli.run）"

    def find(name: str) -> Path:
        hits = sorted((ws / "mlruns").rglob(name))
        assert hits, f"没找到产物 {name}：{res.output_tail[-800:]}"
        return hits[-1]

    # 产物：SigAnaRecord 的预测与 IC、PortAnaRecord 的风险指标与换手指标（各自落一个 pkl）
    ic_file, port_file, ind_file, pred_file = (find("ic.pkl"), find("port_analysis_1day.pkl"),
                                               find("indicator_analysis_1day.pkl"), find("pred.pkl"))
    report = subprocess.run(
        [qpy, *safe_path_flags(qpy), "-c",
         "import sys, pandas as pd, json; "
         "ic = pd.read_pickle(sys.argv[1]); port = pd.read_pickle(sys.argv[2]); ind = pd.read_pickle(sys.argv[3]); "
         "pred = pd.read_pickle(sys.argv[4]); "
         "names = [tuple(x) if isinstance(x, tuple) else ('', str(x)) for x in port.index]; "
         "print(json.dumps({'ic_rows': int(len(ic)), 'risk_kinds': sorted({a for a, _ in names}), "
         "'risk_rows': sorted({b for _, b in names}), 'indicators': sorted(map(str, ind.index)), "
         "'pred_rows': int(len(pred))}))",
         str(ic_file), str(port_file), str(ind_file), str(pred_file)],
        capture_output=True, text=True, timeout=120)
    assert report.returncode == 0, report.stderr[-800:]
    out = json.loads(report.stdout)
    assert out["ic_rows"] > 200 and out["pred_rows"] > 1000, out
    # 风险指标是「收益口径 × 指标」的两级行标：口径含扣费超额，指标含年化 / 回撤 / 信息比率
    assert {"annualized_return", "max_drawdown", "information_ratio"} <= set(out["risk_rows"]), out
    assert any("excess_return_with_cost" in k for k in out["risk_kinds"]), out
    assert {"ffr", "pa", "pos"} <= set(out["indicators"]), out
