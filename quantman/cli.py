"""quantman 命令行入口。

已实现：``--version``、``doctor``、``init``、``serve``（``web`` 为别名）、``research``、
``finhack -- …``（带守卫的 finhack 透传）、``loadn -- …``（引擎透传）、``gate check``、``tools``。
其余子命令按计划逐步落地；未实现的子命令显式报「未实现」并以退出码 2 结束，不做任何半成品动作。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .doctor import (
    DEFAULT_FINHACK_SERVER,
    exit_code,
    render_json,
    render_text,
    resolve_loadn_bin,
    run_all,
)
from .paths import DEFAULT_FINHACK_MARKET_SRC, DEFAULT_PORT, data_root

# 子命令 → 落地它的计划步骤（提示用，保持诚实：没实现就说没实现）
PLANNED = {
    "status": 7,
    "sessions": 7,
    "cost": 7,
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
    for flag in ("--home", "--host"):
        p.add_argument(flag)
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

    p = sub.add_parser("finhack", help="在自建 finhack 项目里执行一条 finhack 命令（带守卫，透传输出）")
    p.add_argument("--home", help="数据根")
    p.add_argument("--finhack-bin", help="finhack 可执行文件路径")
    p.add_argument("rest", nargs=argparse.REMAINDER, help="-- 之后是 finhack 子命令与参数")

    p = sub.add_parser("loadn", help="透传给 loadn 引擎（引擎数据根用 QuantMan 自己的）")
    p.add_argument("--home", help="数据根")
    p.add_argument("rest", nargs=argparse.REMAINDER, help="-- 之后是 loadn 的参数")

    p = sub.add_parser("gate", help="确定性研究门禁")
    gsub = p.add_subparsers(dest="gcmd")
    g = gsub.add_parser("check", help="检查一个研究工作区（退出码即裁决）")
    g.add_argument("research_dir")
    g.add_argument("--json", action="store_true")
    g.add_argument("--no-numbers", action="store_true", help="跳过数字溯源门")

    p = sub.add_parser("tools", help="外部工具注册表（packs/tools.yaml）")
    tsub = p.add_subparsers(dest="tcmd")
    tsub.add_parser("list", help="列出登记的外部工具")
    d = tsub.add_parser("doctor", help="逐条只读探测")
    d.add_argument("--json", action="store_true")
    d.add_argument("--finhack-bin")

    sub.add_parser("web", help="`serve` 的别名")

    for name, step in PLANNED.items():
        sub.add_parser(name, help=f"尚未实现（计划步骤 {step}）")
    return ap


def _home(args: argparse.Namespace) -> Path | None:
    home = getattr(args, "home", None)
    return Path(home).expanduser() if home else None


def _strip_dd(rest: list[str]) -> list[str]:
    return rest[1:] if rest[:1] == ["--"] else rest


def _finhack_passthrough(root: Path | None, finhack_bin: str | None, rest: list[str]) -> int:
    """finhack 透传：先过守卫，再在自建项目里执行并实时回显；当前目录是研究工作区时留运行记录。"""
    from . import finhack as fh

    argv = [str(a) for a in rest]
    reason = fh.refuse_reason(argv)
    if reason:
        print(f"quantman finhack：已拒绝执行 finhack {' '.join(argv)}——{reason}", file=sys.stderr)
        return 1
    if not argv:
        print("用法：quantman finhack -- <finhack 子命令与参数>，例如 quantman finhack -- check --target=data",
              file=sys.stderr)
        return 2
    try:
        proj = fh.ensure_project(root)
        exe = fh.finhack_bin(finhack_bin)
    except fh.FinhackError as e:
        print(f"quantman finhack：{e}", file=sys.stderr)
        return 1
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "FINHACK_RULE_MODE")
           if k in os.environ}
    env.update(fh.NO_BYTECODE_ENV)   # finhack 源码树只读：不落字节码缓存
    env.setdefault("FINHACK_RULE_MODE", fh.DEFAULT_RULE_MODE)
    cmd = [exe, *argv]
    runs = Path.cwd() / fh.RUNS_DIR if (Path.cwd() / "work").is_dir() else None
    t0 = time.monotonic()
    saved = ""
    p = subprocess.Popen(cmd, cwd=str(proj), env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    assert p.stdout is not None
    for line in p.stdout:
        sys.stdout.write(line)
        if fh.SAVED_RE in line:
            saved = line.split(fh.SAVED_RE, 1)[1].strip()
    rc = p.wait()
    sys.stdout.flush()
    if runs is not None:
        runs.mkdir(parents=True, exist_ok=True)
        import json

        rec = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{argv[0]}.json"
        rec.write_text(json.dumps({
            "returncode": rc, "cmd": cmd, "cwd": str(proj), "env": env,
            "duration_s": round(time.monotonic() - t0, 2), "saved_result": saved,
            "record": str(rec)}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[QuantMan] 运行记录：{rec}", file=sys.stderr)
    return rc


def _loadn_passthrough(root: Path | None, rest: list[str]) -> int:
    """loadn 透传：引擎数据根指向 QuantMan 的 engine_home，其余原样。exec 后不返回。"""
    env = dict(os.environ)
    home = Path(root) if root is not None else data_root()
    engine_home = home / "engine_home"
    if engine_home.is_dir():
        env["LOADN_HOME"] = str(engine_home)
    cmd = [*resolve_loadn_bin(), *_strip_dd(rest)]
    try:
        os.execvpe(cmd[0], cmd, env)
    except OSError as e:  # pragma: no cover — exec 失败才会到这里
        print(f"quantman loadn：无法执行 {cmd[0]}：{e}", file=sys.stderr)
        return 1
    return 0  # pragma: no cover


def _gate_check(args: argparse.Namespace) -> int:
    from . import finhack as fh
    from . import gates

    if args.gcmd != "check":
        print("用法：quantman gate check <研究工作区>", file=sys.stderr)
        return 2
    rdir = Path(args.research_dir).expanduser()
    try:
        results: dict[str, dict] = {}
        if not args.no_numbers:
            for run in gates.load_runs(rdir):
                saved = run.get("saved_result")
                if saved and gates._is_backtest(run) and saved not in results:
                    try:
                        results[saved] = fh.read_backtest_result(saved)
                    except fh.FinhackError:
                        pass  # 留空：数字门会点名「未能读取」，fail-closed
        res = gates.check(rdir, results, numbers=not args.no_numbers)
    except FileNotFoundError as e:
        print(f"quantman gate：{e}", file=sys.stderr)
        return 2
    print(gates.to_json(res) if args.json else gates.render(res))
    return 0 if gates.passed(res) else 1


def _tools_cmd(args: argparse.Namespace) -> int:
    from . import tools as t

    try:
        entries = t.load_registry()
    except t.RegistryError as e:
        print(f"quantman tools：{e}", file=sys.stderr)
        return 1
    if args.tcmd == "list":
        for e in entries:
            print(f"{e['name']:15s} {e['type']:7s} {e.get('access', '?'):2s}  {e.get('description', '')}")
        return 0
    if args.tcmd == "doctor":
        statuses = t.doctor(entries, finhack_bin=getattr(args, "finhack_bin", None))
        print(t.to_json(statuses) if args.json else t.render(statuses, show_version=True))
        return t.exit_code(statuses)
    print("用法：quantman tools list | doctor", file=sys.stderr)
    return 2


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
    if args.cmd in ("serve", "web"):
        from .server import serve

        return serve(_home(args), host=getattr(args, "host", None), port=getattr(args, "port", None))
    if args.cmd == "research":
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
    if args.cmd == "finhack":
        return _finhack_passthrough(_home(args), args.finhack_bin, _strip_dd(args.rest))
    if args.cmd == "loadn":
        return _loadn_passthrough(_home(args), args.rest)
    if args.cmd == "gate":
        return _gate_check(args)
    if args.cmd == "tools":
        return _tools_cmd(args)
    print(f"quantman {args.cmd}：尚未实现（计划步骤 {PLANNED[args.cmd]}）", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
