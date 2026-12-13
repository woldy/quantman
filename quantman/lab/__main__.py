"""``python -m quantman.lab <recipe> --params p.json --out o.json``：数值解释器里的配方入口。

正常退出码 0 且 ``--out`` 文件里是结果 JSON；配方抛错退出码 1，``--out`` 里是 ``{"error": …, "type": …}``
（把原因回给模型，不留下半截输出）。任何未预期的异常也收敛成 JSON——调用方只认 JSON。
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import traceback
from pathlib import Path

RECIPES = {
    "market-data": "quantman.lab.marketdata",
    "pricing": "quantman.lab.pricing",
    "asset-pricing": "quantman.lab.assetpricing",
    "portfolio": "quantman.lab.portfolio",
    "volatility": "quantman.lab.volatility",
    "options": "quantman.lab.options",
    "open-data": "quantman.lab.opendata",
    "attribution": "quantman.lab.attribution",
}


def main(argv: list[str] | None = None) -> int:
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
        data = mod.run(params, Path.cwd())
        if not isinstance(data, dict):
            raise ValueError(f"配方 {args.recipe} 没有返回对象")
    except Exception as e:  # noqa: BLE001 — 入口把一切错误收敛成 JSON
        from . import LabError

        data = {"error": str(e) or type(e).__name__, "type": type(e).__name__}
        if not isinstance(e, (LabError, ValueError, KeyError, FileNotFoundError)):
            data["trace"] = traceback.format_exc()[-2000:]
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return 1 if "error" in data else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
