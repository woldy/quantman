"""quantman 命令行入口。

已实现：``--version``、``doctor``（只读环境体检）。
其余子命令按批准的计划逐步落地；未实现的子命令显式报「未实现」并以退出码 2 结束，
不做任何半成品动作。
"""
from __future__ import annotations

import argparse
import sys

from . import __version__
from .doctor import (
    DEFAULT_FINHACK_SERVER,
    exit_code,
    render_json,
    render_text,
    run_all,
)

# 子命令 → 落地它的计划步骤（提示用，保持诚实：没实现就说没实现）
PLANNED = {
    "init": 5,
    "serve": 6,
    "status": 7,
    "sessions": 7,
    "cost": 7,
    "research": 7,
    "finhack": 7,
    "loadn": 7,
    "web": 7,
    "gate": 9,
    "tools": 11,
}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="quantman",
        description="QuantMan：以 loadn 为底层 agent 框架、以 finhack 为量化投研框架的量化研究智能体")
    ap.add_argument("--version", action="version", version=f"quantman {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("doctor", help="环境体检（只读：loadn 引擎 / 白标缝 / finhack / finhack server）")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--finhack-bin", help="finhack 可执行文件路径（缺省自动探测）")
    p.add_argument("--finhack-server", default=DEFAULT_FINHACK_SERVER,
                   help="finhack HTTP 服务地址（缺省 %(default)s）")
    for name, step in PLANNED.items():
        sub.add_parser(name, help=f"尚未实现（计划步骤 {step}）")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd is None:
        build_parser().print_help()
        return 2
    if args.cmd == "doctor":
        probes = run_all(finhack_bin=args.finhack_bin, finhack_server=args.finhack_server)
        print(render_json(probes) if args.json else render_text(probes))
        return exit_code(probes)
    print(f"quantman {args.cmd}：尚未实现（计划步骤 {PLANNED[args.cmd]}）", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
