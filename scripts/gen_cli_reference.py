#!/usr/bin/env python3
"""生成 docs/cli.md 里的命令树：从命令行入口（quantman.cli.build_parser()）反射，不靠手抄。

为什么要有它：子命令有二十多个、二级命令近四十个，帮助文案改了文档不会自己跟上。
命令树这一段由本脚本生成，页头的「按用途找命令」与「通用约定」是手写的。

用法：
    .venv/bin/python scripts/gen_cli_reference.py           # 把 docs/cli.md 的自动生成段更新成当前命令树
    .venv/bin/python scripts/gen_cli_reference.py --check   # 只核对：与当前命令树不一致 → 退出码 1（用例用这个）

自动生成段夹在 <!-- cli:auto-start --> 与 <!-- cli:auto-end --> 之间；其余内容原样保留。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "cli.md"
START = "<!-- cli:auto-start -->"
END = "<!-- cli:auto-end -->"
BLOCK_RE = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)

TEMPLATE = """# 命令行参考

`quantman --help` 列出全部子命令，`quantman <命令> --help` 看某个命令的全部参数。这一页把它们摆在一起，方便查找：
先是按用途的索引（手写），后面是完整的命令树（由 `scripts/gen_cli_reference.py` 从命令行入口生成——改了命令就重新生成，不靠手抄）。
参数背后的用法、示例与坑在各专题文档里，索引表的最后一列指向它们。

## 按用途找命令

| 你想做什么 | 命令 | 详见 |
|---|---|---|
| 初始化数据根、体检、启动 | `quantman init`、`quantman doctor`、`quantman serve` | [安装与排错](install.md)、[部署](deploy.md) |
| 配模型端点；多个端点排队、被限流时换端点 | `quantman model …` | [模型端点配置](llm.md) |
| 跑一次研究、下发任务书、看跑过什么与花了多少 | `quantman research`、`quantman task …`、`quantman sessions` / `cost` / `status` | [给它任务](tasks.md) |
| 门禁裁决、复核证据有没有被动过、现在封存 | `quantman gate check` / `verify` / `seal` | [给它任务](tasks.md)、[研究基准](bench.md) |
| 期权与开源行情、数据体检 | `quantman data …` | [多品种研究](multi-asset.md) |
| 定价、资产定价、组合、波动率、期权 | `quantman lab …` | [多品种研究](multi-asset.md) |
| 归档、导出、清理研究工作区 | `quantman archive …` | 下文命令树 |
| 教训库：看、采纳、驳回 | `quantman lesson …` | 下文命令树 |
| 一次研究的上下文构成 | `quantman ctx` | 下文命令树 |
| 接自己的命令行 / 脚本 / HTTP 接口 | `quantman tools list` / `doctor` / `custom` | [自定义工具](custom-tools.md)、[工具接入](tool-integration.md) |
| 给 Claude Code / Cursor / 自己的 agent 用 | `quantman mcp` | [作为 MCP 服务](mcp.md) |
| 换模型、改技能之后看结论有没有变差 | `quantman bench …` | [研究基准](bench.md) |
| 外部工具与许可证体检 | `quantman tools doctor` | [开源金融工具](libraries.md) |
| 示例数据 | `quantman demo seed` | [部署](deploy.md) |
| 带守卫地执行一条 finhack 命令、透传引擎 | `quantman finhack -- …`、`quantman helmopc -- …`（别名 `loadn`） | [finhack 环境](finhack-environment.md) |

## 通用约定

- `--home <数据根>`：多数子命令都接受，缺省 `~/.quantman`（环境变量 `QUANTMAN_HOME`）。下文命令树顶部的统计写着有多少个命令接受它。
- `--json`：带这个开关的命令输出 JSON，便于脚本处理。
- 密钥：模型密钥用 `--api-key-stdin` 或 `--api-key-env <变量名>` 给，不进 shell 历史；交互终端里什么都不给时会问一次（不回显）。带了 `--api-key-stdin` 而标准输入读到空行（或什么都没喂）会报错退出（`2`），配置不动；显式给了 `--api-key` 而只有空白同样报错退出。
- 退出码：`0` 成功；`1` 体检有必需项不过，或门禁不通过；`2` 用法错误。`task run` 另有 `3`（停下来等你回答）、
  `4`（端点都在冷却且指定了 `--no-wait-endpoints`）、`5`（token 预算用完）、`6`（同一任务已有一份在跑）、`124`（墙钟超时）——含义见[给它任务](tasks.md)。
- `web` 是 `serve` 的别名。

## 命令树

"""

AUTO_NOTE = "<!-- 由 scripts/gen_cli_reference.py 从 quantman.cli.build_parser() 生成：不要手改这一段。 -->\n"


def _one_line(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _cell(s: str | None) -> str:
    return _one_line(s).replace("|", "\\|")


def _help_text(row: dict) -> str:
    """帮助原文里的 %(default)s 换成实际缺省值（argparse 在 --help 输出时也是这么做的）。"""
    h = row.get("help") or ""
    if "%(default)s" in h:
        try:
            h = h % {"default": row.get("default")}
        except (KeyError, TypeError, ValueError):
            pass
    return h


def walk(p: argparse.ArgumentParser, path: tuple[str, ...], out: list[dict], help_text: str = "") -> None:
    subs = None
    for a in p._actions:
        if isinstance(a, argparse._SubParsersAction):
            subs = a
    exclusive: dict[int, int] = {}
    for grp in getattr(p, "_mutually_exclusive_groups", []):
        acts = list(getattr(grp, "_group_actions", []))
        for a in acts:
            exclusive[id(a)] = len(acts)
    opts, pos = [], []
    for a in p._actions:
        if a.dest == "help" or isinstance(a, argparse._SubParsersAction):
            continue
        row = {"help": a.help or "", "nargs": a.nargs, "default": a.default}
        if a.option_strings:
            row["flag"] = a.option_strings[0]
            row["takes_value"] = a.nargs != 0
            row["dest"] = a.dest
            row["exclusive_group"] = exclusive.get(id(a), 0)
            opts.append(row)
        else:
            row["name"] = a.metavar or a.dest
            pos.append(row)
    out.append({
        "path": " ".join(path) or "quantman",
        # add_parser(help=…) 的那句说明挂在父节点的子命令列表上，子解析器自己的 description 是空的
        "help": _one_line(help_text) or _one_line(p.description),
        "options": opts,
        "positionals": pos,
        "subcommands": sorted(subs.choices) if subs else [],
    })
    if subs:
        sub_help = {a.dest: (a.help or "") for a in getattr(subs, "_choices_actions", [])}
        for name, sp in subs.choices.items():
            walk(sp, path + (name,), out, sub_help.get(name, ""))


def _load_local_package() -> None:
    """让本仓库的 quantman 源码优先于环境里已安装的同名包。

    可编辑安装的查找器排在 sys.path 之前，光改 sys.path 拦不住它——在另一份检出上跑会拿到那一边的帮助文案。
    做法：清掉已导入的同名模块，按文件位置重新加载本仓库的包；之后 `quantman.<子模块>` 都从本仓库解析。
    运行本脚本的解释器只需要装着 quantman 的依赖，不必安装 quantman 本身。
    """
    import importlib.util

    for name in [n for n in sys.modules if n == "quantman" or n.startswith("quantman.")]:
        del sys.modules[name]
    pkg = REPO / "quantman"
    spec = importlib.util.spec_from_file_location(
        "quantman", pkg / "__init__.py", submodule_search_locations=[str(pkg)])
    if spec is None or spec.loader is None:
        raise RuntimeError(f"加载不了本仓库的包：{pkg}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["quantman"] = mod
    spec.loader.exec_module(mod)


def command_tree() -> list[dict]:
    _load_local_package()
    import quantman
    from quantman.cli import build_parser

    if Path(quantman.__file__).resolve().parent != (REPO / "quantman").resolve():
        raise RuntimeError(f"命令树不是从本仓库加载的：{quantman.__file__}")
    out: list[dict] = []
    walk(build_parser(), (), out)
    return out


def _take_value(row: dict) -> str:
    if not row.get("takes_value"):
        return f"`{row['flag']}`"
    return f"`{row['flag']} <{row['dest']}>`"


def render(tree: list[dict]) -> str:
    top = [n for n in tree if " " not in n["path"] and n["path"] != "quantman"]
    n_home = sum(1 for n in tree if any(o.get("flag") == "--home" for o in n["options"]))
    lines: list[str] = []
    lines.append(AUTO_NOTE.rstrip("\n"))
    lines.append("")
    lines.append(f"{len(top)} 个子命令、{len(tree) - 1} 个命令节点；其中 {n_home} 个接受 `--home <数据根>`。"
                 "每个命令的帮助原文如下，选项只列名字与一句话说明。")
    lines.append("")
    for n in tree:
        if n["path"] == "quantman":
            continue
        level = 3 if " " not in n["path"] else 4
        lines.append(f"{'#' * level} `{n['path']}`")
        lines.append("")
        if n["help"]:
            lines.append(n["help"])
            lines.append("")
        if n["subcommands"]:
            lines.append("子命令：")
            lines.append("")
            lines.append("| 子命令 | 说明 |")
            lines.append("|---|---|")
            for sub in n["subcommands"]:
                child = next(c for c in tree if c["path"] == f"{n['path']} {sub}")
                lines.append(f"| `{sub}` | {_cell(child['help'])} |")
            lines.append("")
        if n["positionals"]:
            parts = []
            for row in n["positionals"]:
                many = "…" if row["nargs"] in ("*", "+") or isinstance(row["nargs"], int) and row["nargs"] > 1 else ""
                parts.append(f"`<{row['name']}>{many}`（{_cell(_help_text(row))}）")
            lines.append("位置参数：" + "、".join(parts))
            lines.append("")
        if n["options"]:
            lines.append("| 选项 | 说明 |")
            lines.append("|---|---|")
            for row in n["options"]:
                note = ""
                size = row.get("exclusive_group", 0)
                if size >= 2:
                    note = "（与同组其它选项互斥）"
                lines.append(f"| {_take_value(row)} | {_cell(_help_text(row))}{note} |")
            lines.append("")
    text = "\n".join(lines).rstrip("\n") + "\n"
    return START + "\n\n" + text + END


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="只核对，不写文件：不一致时退出码 1")
    ap.add_argument("--json", action="store_true", help="把命令树以 JSON 打到标准输出（不写文件）")
    args = ap.parse_args(argv)
    tree = command_tree()
    if args.json:
        print(json.dumps(tree, ensure_ascii=False, indent=1))
        return 0
    block = render(tree)
    if not DOC.is_file():
        if args.check:
            print(f"{DOC.relative_to(REPO)} 不存在：运行 .venv/bin/python scripts/gen_cli_reference.py 生成", file=sys.stderr)
            return 1
        DOC.write_text(TEMPLATE + block + "\n", encoding="utf-8")
        print(f"已生成 {DOC.relative_to(REPO)}")
        return 0
    text = DOC.read_text(encoding="utf-8")
    m = BLOCK_RE.search(text)
    if args.check:
        if m and m.group(0) == block:
            print(f"{DOC.relative_to(REPO)} 的命令树与命令行入口一致")
            return 0
        print(f"{DOC.relative_to(REPO)} 的命令树与命令行入口不一致："
              "运行 .venv/bin/python scripts/gen_cli_reference.py 重新生成", file=sys.stderr)
        return 1
    if m:
        text = text[:m.start()] + block + text[m.end():]
    else:
        text = text.rstrip("\n") + "\n\n" + block + "\n"
    DOC.write_text(text, encoding="utf-8")
    print(f"已更新 {DOC.relative_to(REPO)} 的命令树（{len(tree) - 1} 个命令节点）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
