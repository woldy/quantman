"""``python -m quantman.lab <recipe> --params p.json --out o.json``：数值解释器里的配方入口。

正常退出码 0 且 ``--out`` 文件里是结果 JSON；配方抛错退出码 1，``--out`` 里是 ``{"error": …, "type": …}``
（把原因回给模型，不留下半截输出）。任何未预期的异常也收敛成 JSON——调用方只认 JSON。

入口统一做两件事（所有配方、所有调用方一视同仁）：

- **参数名核对**：配方模块用 ``KNOWN_PARAMS`` 登记「每个 action 认哪些参数」，给了不认识的键就报错、退出码 1——
  此前拼错的参数被静默忽略，按缺省值算出一个「看着像样」的结果（Heston 的 ``xi``、绩效的 ``engine``）。
- **严格 JSON**：结果里不是有限数的浮点（NaN / Infinity）写成 ``null``，位置记在顶层 ``non_finite`` 里。
  RFC 8259 没有这两个字面量，JS 的 ``JSON.parse`` 与严格解析器会整段拒绝；Python 的 ``json.loads`` 恰好宽松，
  所以此前在 Python 这边看不出来（隐含波动率越界时 stdout 是 ``{"implied_vol": NaN}``）。
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
import traceback
from pathlib import Path
from typing import Any

RECIPES = {
    "market-data": "quantman.lab.marketdata",
    "pricing": "quantman.lab.pricing",
    "asset-pricing": "quantman.lab.assetpricing",
    "portfolio": "quantman.lab.portfolio",
    "volatility": "quantman.lab.volatility",
    "options": "quantman.lab.options",
    "open-data": "quantman.lab.opendata",
    "datasets": "quantman.lab.datasets",
    "attribution": "quantman.lab.attribution",
    "factor": "quantman.lab.factor",
    "performance": "quantman.lab.performance",
    "signals": "quantman.lab.signals",
}


class UnknownParams(ValueError):
    """参数里有这个 action 不认识的键。"""

    def __init__(self, message: str, names: list[str]):
        super().__init__(message)
        self.names = names


def unknown_params(mod, params: dict) -> list[str]:
    """配方不认识的参数名（排序后）。配方模块用 ``KNOWN_PARAMS``（action → 参数名）登记自己认什么；
    没登记的配方、或 action 本身不在表里（交给配方报「action 须是 …」）都不查——不替别的配方猜它的参数面。"""
    table = getattr(mod, "KNOWN_PARAMS", None)
    action = str(params.get("action") or "")
    if not isinstance(table, dict) or action not in table:
        return []
    return sorted(k for k in params if k != "action" and k not in table[action])


def _finite_only(data: Any, lost: list[str], path: str = "") -> Any:
    """把不是有限数的浮点（NaN / ±Infinity）换成 None，并记下位置（``a.b[2]`` 这种路径与它原来的写法）。"""
    if isinstance(data, dict):
        return {str(k): _finite_only(v, lost, f"{path}.{k}" if path else str(k)) for k, v in data.items()}
    if isinstance(data, list):
        return [_finite_only(v, lost, f"{path}[{i}]") for i, v in enumerate(data)]
    if isinstance(data, float) and not math.isfinite(data):
        lost.append(f"{path}={'NaN' if math.isnan(data) else 'Infinity' if data > 0 else '-Infinity'}")
        return None
    return data


def _dump(data: dict) -> str:
    """结果 → 严格 JSON 文本。先按原来的规则落成纯 JSON 类型（numpy 标量、时间戳经 default=str 变字符串），
    再把非有限数换成 null，最后 ``allow_nan=False`` 兜底——真漏了一个也只会在这里抛错，不会吐出 NaN 字面量。"""
    lost: list[str] = []
    plain: dict[str, Any] = _finite_only(json.loads(json.dumps(data, ensure_ascii=False, default=str)), lost)
    if lost:
        plain["non_finite"] = {
            "values": lost,
            "note": "这些位置的值不是有限数（NaN / Infinity）：JSON 里写成 null——不是 0，也不是漏了。"
                    "算不出的原因看同一条结果里的 note / solved（如隐含波动率越出无套利区间、常数序列的夏普）"}
    return json.dumps(plain, ensure_ascii=False, indent=2, allow_nan=False)


def _pin_pandas_numeric_backend() -> None:
    """关掉 pandas 的 bottleneck 加速。

    可选依赖 empyrical-reloaded 会带进 bottleneck，pandas 见到就用它算 nanstd / nanmean——常数序列的样本标准差
    从严格的 0 变成 1e-17 量级（2026-12-15 实测：一条不交易的净值算出夏普 4e15）。配方的数值不能取决于
    「碰巧装没装某个可选库」：入口统一关掉；指标里另对近零波动判零（``portfolio._sd``）。
    """
    try:
        import pandas as pd
    except ImportError:  # pragma: no cover — 没有 pandas 时配方自己会报不可用
        return
    if pd.get_option("compute.use_bottleneck"):
        pd.set_option("compute.use_bottleneck", False)


def main(argv: list[str] | None = None) -> int:
    _pin_pandas_numeric_backend()
    ap = argparse.ArgumentParser(prog="python -m quantman.lab", description="QuantMan 数值栈配方入口")
    ap.add_argument("recipe", choices=sorted(RECIPES))
    ap.add_argument("--params", required=True, help="参数 JSON 文件")
    ap.add_argument("--out", required=True, help="结果 JSON 文件")
    args = ap.parse_args(argv)
    out = Path(args.out)
    try:
        params = json.loads(Path(args.params).read_text(encoding="utf-8"))
        if not isinstance(params, dict):
            raise ValueError("参数须是 JSON 对象")
    except (OSError, ValueError) as e:  # 参数文件读不了 / 不是对象：用法错误，退出码 2
        out.write_text(json.dumps({"error": f"参数文件不对：{e}", "type": "UsageError"}, ensure_ascii=False), encoding="utf-8")
        return 2
    try:
        mod = importlib.import_module(RECIPES[args.recipe])
        bad = unknown_params(mod, params)
        if bad:
            action = str(params.get("action") or "")
            raise UnknownParams(f"不认识的参数：{'、'.join(bad)}；action {action!r} 认的是："
                                f"{'、'.join(mod.KNOWN_PARAMS[action])}", bad)
        data = mod.run(params, Path.cwd())
        if not isinstance(data, dict):
            raise ValueError(f"配方 {args.recipe} 没有返回对象")
    except Exception as e:  # noqa: BLE001 — 入口把一切错误收敛成 JSON
        from . import LabError

        data = {"error": str(e) or type(e).__name__, "type": "UsageError" if isinstance(e, UnknownParams) else type(e).__name__}
        if isinstance(e, UnknownParams):
            data["unknown_params"] = e.names
        if not isinstance(e, (LabError, ValueError, KeyError, FileNotFoundError)):
            data["trace"] = traceback.format_exc()[-2000:]
    out.write_text(_dump(data), encoding="utf-8")
    return 1 if "error" in data else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
