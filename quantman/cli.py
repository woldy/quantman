"""quantman 命令行入口。

已实现：``--version``、``doctor``（只读环境体检）、``init``（建数据根并安装工具包）、
``serve``（启动 dashboard 与控制面）、``research``（以 loadn 引擎跑一次研究）。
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
from .paths import DEFAULT_FINHACK_MARKET_SRC, DEFAULT_PORT

# 子命令 → 落地它的计划步骤（提示用，保持诚实：没实现就说没实现）
PLANNED = {
    "status": 7,
    "sessions": 7,
    "cost": 7,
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

    p = sub.add_parser("init", help="建数据根、写配置、安装工具包、自建 finhack 项目（幂等）")
    p.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="dashboard 端口（缺省 %(default)s）")
    p.add_argument("--finhack-bin", help="finhack 可执行文件路径（缺省自动探测）")
    p.add_argument("--finhack-server", default=DEFAULT_FINHACK_SERVER)
    p.add_argument("--finhack-market", default=DEFAULT_FINHACK_MARKET_SRC,
                   help="只读挂接的行情目录（缺省 %(default)s）")
    p.add_argument("--force", action="store_true", help="重写 config.yaml")
    p.add_argument("--skip-finhack", action="store_true", help="不创建 finhack 项目")

    p = sub.add_parser("serve", help="启动 dashboard 与控制面（阻塞）")
    p.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）")
    p.add_argument("--host", help="监听地址（缺省取 config.yaml）")
    p.add_argument("--port", type=int, help="端口（缺省取 config.yaml）")

    p = sub.add_parser("research", help="以 loadn 引擎跑一次研究（终端流式输出）")
    p.add_argument("idea", help='研究想法，例如 "检验低波动因子在 A 股 2023 年的表现"')
    p.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）")
    p.add_argument("--provider", help="LOADN_PROVIDER（测试用 fake；缺省沿用环境）")
    p.add_argument("--model", help="模型（可填档位别名 sonnet/opus/haiku）")
    p.add_argument("--max-turns", type=int, help="最大轮次")
    p.add_argument("--session-id", help="指定会话 id（缺省新建）")
    p.add_argument("--resume", help="续跑已有会话")
    p.add_argument("--workspace", help="指定工作区目录（缺省 <数据根>/research/<时间戳-slug>）")
    p.add_argument("--yolo", action="store_true",
                   help="跳过引擎权限确认（没有平台策略层兜底，后果自负）")

    for name, step in PLANNED.items():
        sub.add_parser(name, help=f"尚未实现（计划步骤 {step}）")
    return ap


def _home(args: argparse.Namespace):
    if getattr(args, "home", None):
        from pathlib import Path

        return Path(args.home).expanduser()
    return None


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd is None:
        build_parser().print_help()
        return 2
    if args.cmd == "doctor":
        probes = run_all(finhack_bin=args.finhack_bin, finhack_server=args.finhack_server)
        print(render_json(probes) if args.json else render_text(probes))
        return exit_code(probes)
    if args.cmd == "init":
        from .bootstrap import init

        rep = init(_home(args), port=args.port, finhack_bin=args.finhack_bin,
                   finhack_server=args.finhack_server, market_src=args.finhack_market,
                   force=args.force, skip_finhack=args.skip_finhack)
        print(rep.summary())
        return 1 if any("失败" in w for w in rep.warnings) else 0
    if args.cmd == "serve":
        from .server import serve

        return serve(_home(args), host=args.host, port=args.port)
    if args.cmd == "research":
        from pathlib import Path

        from .agent import research

        ws = Path(args.workspace).expanduser() if args.workspace else None
        try:
            rc, _ = research(args.idea, root=_home(args), workspace=ws, provider=args.provider,
                             yolo=args.yolo, model=args.model, max_turns=args.max_turns,
                             session_id=args.session_id, resume=args.resume)
        except ValueError as e:
            print(f"quantman research：{e}", file=sys.stderr)
            return 2
        return rc
    print(f"quantman {args.cmd}：尚未实现（计划步骤 {PLANNED[args.cmd]}）", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
