"""quantman 命令行入口。

子命令按用途分组（逐条的帮助与选项见 docs/cli.md——它由 scripts/gen_cli_reference.py 从本文件生成，不手抄）：

- 环境：``doctor`` / ``init`` / ``serve``（``web`` 只等于不带参数的 ``serve``）/ ``status``
- 模型：``model``（端点 show / set / test / presets；端点池 endpoints / endpoint-*）
- 研究：``research`` / ``task`` / ``gate`` / ``sessions`` / ``cost`` / ``ctx`` / ``archive`` / ``lesson`` / ``bench``
- 数据与扩展：``data`` / ``lab`` / ``tools`` / ``mcp`` / ``demo`` / ``finhack -- …`` / ``helmopc -- …``

没有实现的子命令显式报「未实现」并以退出码 2 结束，不做任何半成品动作。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .bootstrap import ConfigLockBusy
from .doctor import (
    DEFAULT_FINHACK_SERVER,
    exit_code,
    render_json,
    render_text,
    resolve_engine_bin,
    run_all,
)
from .llm import DEFAULT_PRESET
from .paths import DEFAULT_PORT, data_root

# 尚未落地的子命令 → 计划步骤（提示用，保持诚实：没实现就说没实现）。目前计划内的命令都已实现。
PLANNED: dict[str, int] = {}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="quantman",
        description="QuantMan：以 HelmOPC（曾用名 loadn）为底层 agent 框架、以 finhack 为量化投研框架的量化研究智能体")
    ap.add_argument("--version", action="version", version=f"quantman {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("doctor", help="环境体检（只读：模型端点 / 引擎 / 白标缝 / finhack / finhack server）")
    p.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）：finhack 路径与服务地址读它的 config.yaml")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--online", action="store_true",
                   help="顺带真打一次模型端点（GET /models，6 秒超时；缺省只查配置，离线可跑）")
    p.add_argument("--finhack-bin", help="finhack 可执行文件路径（缺省读数据根配置，再缺省自动探测）")
    p.add_argument("--finhack-server", default=None,
                   help="finhack HTTP 服务地址（这个选项 > 环境变量 QUANTMAN_FINHACK_SERVER > 数据根 config.yaml 的 quantman.finhack_server "
                        "> 缺省 127.0.0.1:5000；体检只探测，不发请求以外的任何东西）")

    p = sub.add_parser("init", help="建数据根、写配置、安装工具包、自建 finhack 项目（幂等）")
    p.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="dashboard 端口（缺省 %(default)s）")
    p.add_argument("--finhack-bin", help="finhack 可执行文件路径（缺省自动探测）")
    p.add_argument("--finhack-server", default=None,
                   help="finhack HTTP 服务地址（写进 config.yaml 的 quantman.finhack_server；不给就用缺省 127.0.0.1:5000）")
    p.add_argument("--finhack-market",
                   help="只读挂接的行情目录（不传就不挂；没有数据中枢时行情走开源数据 fetch-open）")
    p.add_argument("--force", action="store_true", help="重写 config.yaml")
    p.add_argument("--skip-finhack", action="store_true", help="不创建 finhack 项目")
    p.add_argument("--panel", help="A 股面板 parquet（只读挂进数据根 data/panel.parquet；不传就不挂）")
    p.add_argument("--private-dir", action="append",
                   help="别人的研究目录：agent 不读其脚本与笔记（引擎拒绝规则，--yolo 也不豁免；可重复传）")

    p = sub.add_parser("serve", help="启动 dashboard 与控制面（阻塞）")
    p.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）")
    p.add_argument("--host", help="监听地址（不给取 config.yaml 的 server.host）；设 0.0.0.0 可从别的机器访问，非回环来源要访问令牌")
    p.add_argument("--port", type=int, help="端口（缺省取 config.yaml）")

    p = sub.add_parser("research", help="以 HelmOPC 引擎跑一次研究（终端流式输出）")
    p.add_argument("idea", help='研究想法，例如 "检验低波动因子在 A 股 2023 年的表现"')
    p.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）")
    p.add_argument("--provider", help="HELMOPC_PROVIDER（测试用 fake；缺省沿用环境）")
    p.add_argument("--model", help="模型（可填档位别名 sonnet/opus/haiku）")
    p.add_argument("--max-turns", type=int, help="最大轮次")
    p.add_argument("--session-id", help="指定会话 id（缺省新建）")
    p.add_argument("--resume", help="续跑已有会话：<会话 id>。想法仍要给（这一轮接着做什么）；缺省另起一个工作区，"
                                    "要回到原来的目录加 --workspace <原工作区>")
    p.add_argument("--workspace", help="指定工作区目录（缺省 <数据根>/research/<时间戳-slug>）")
    p.add_argument("--yolo", action="store_true",
                   help="跳过引擎权限确认（没有平台策略层兜底，后果自负）")
    p.add_argument("--no-grind", action="store_true",
                   help="关闭引擎完工自检（缺省开：模型以纯文本收工前核对任务里提到的产物是否真的存在）")
    p.add_argument("--timeout", type=float, help="墙钟上限（秒）：超时终止引擎进程组，退出码 124，可 --resume 续跑")
    p.add_argument("--task-timeout", type=float, help="研究员派出的单个子代理（审稿人 / 风控官 / 调研员）的上限（秒）：到点被掐、成果不回传；不给走引擎缺省（3600 或环境变量 HELMOPC_TASK_TIMEOUT_S）")

    p = sub.add_parser("task", help="内置的量化投研任务库：list / show / run")
    ksub = p.add_subparsers(dest="kcmd")
    k = ksub.add_parser("list", help="列出任务库里的任务")
    k.add_argument("--track", default="", help="按路径筛：beginner = 新手精选（五个任务，从数据体检到一次完整回测）")
    k.add_argument("--no-finhack", action="store_true",
                   help="只列不需要外部 finhack 环境的任务（能不能跑还看数据：面板 / 期权库要自备，见 --data open）")
    k.add_argument("--data", default="",
                   help="按数据依赖筛：open = 只列有开源行情就能跑的任务（quantman data fetch-open 拉日线即可，不需要面板 / 期权库 / 账户网关 / finhack）")
    k.add_argument("--home", help="数据根（任务库在其 tasks/ 下，可自行增删改）")
    k = ksub.add_parser("show", help="打印任务正文（即任务书；不含运行时按领域附进去的已采纳教训——那些看 quantman lesson list）")
    k.add_argument("id", help="任务 id")
    k.add_argument("--home", help="数据根")
    k = ksub.add_parser("run", help="下发任务：以任务正文跑一次研究（旗标同 research）")
    k.add_argument("id", nargs="?", help="任务 id（给了 --request 时可省：id 在请求文件里）")
    k.add_argument("--request", nargs="?", const="", default=None,
                   help="下发端写的请求文件（JSON）：任务 id 与参数都在里面——网页 / MCP 下发时用。"
                        "不带值时路径取自环境变量 QUANTMAN_LAUNCH_REQUEST；用户写的补充要求不进命令行参数。"
                        "文件里的键：task_id（必填）、yolo / resume / max_turns / attempts / timeout / provider / note（可选）")
    k.add_argument("--home", help="数据根")
    k.add_argument("--provider", help="HELMOPC_PROVIDER（测试用 fake；缺省沿用环境）")
    k.add_argument("--model", help="模型（可填档位别名 sonnet/opus/haiku）")
    k.add_argument("--max-turns", type=int, help="最大轮次")
    k.add_argument("--workspace", help="指定工作区目录（缺省 <数据根>/research/<时间戳-slug>）")
    k.add_argument("--yolo", action="store_true",
                   help="跳过引擎权限确认（会写文件的任务必须加；没有平台策略层兜底，后果自负）")
    k.add_argument("--no-grind", action="store_true", help="关闭引擎完工自检（缺省开）")
    k.add_argument("--attempts", type=int,
                   help="最多跑几轮（缺省：任务书 budget.max_resumes + 1；任务书没写就 2 轮——未通过就把逐门结果回灌给同一个会话续跑）")
    k.add_argument("--resume", action="store_true",
                   help="接着这个任务最近一次的工作区与会话继续（required 任务先跑门禁，不过就把结果回灌；"
                        "研究员停下来问人时，用它带上 --note 回答）")
    k.add_argument("--note", help="给研究员的补充要求：续跑时这一轮按它来；首次下发时追加在任务书后面")
    k.add_argument("--timeout", type=float, help="每轮的墙钟上限（秒）：超时终止引擎进程组并按未完成处理")
    k.add_argument("--task-timeout", type=float,
                   help="单个子代理的上限（秒）：到点被掐、成果不回传；不给走引擎缺省（3600 或环境变量 "
                        "HELMOPC_TASK_TIMEOUT_S）。缺省取任务书 budget.task_timeout_s")
    k.add_argument("--no-wait-endpoints", action="store_true",
                   help="端点池里的端点都在限流冷却时不等待，直接以退出码 4 停下（缺省等到最早恢复再续跑）")

    p = sub.add_parser("finhack", help="在自建 finhack 项目里执行一条 finhack 命令（带守卫，透传输出）")
    p.add_argument("--home", help="数据根")
    p.add_argument("--finhack-bin", help="finhack 可执行文件路径")
    p.add_argument("rest", nargs=argparse.REMAINDER, help="-- 之后是 finhack 子命令与参数")

    p = sub.add_parser("helmopc", help="透传给 HelmOPC 引擎（引擎数据根用 QuantMan 自己的）")
    p.add_argument("--home", help="数据根")
    p.add_argument("rest", nargs=argparse.REMAINDER, help="-- 之后是引擎的参数")
    p = sub.add_parser("loadn", help="helmopc 的别名（引擎的曾用名；v0.1.0 的写法）")
    p.add_argument("--home", help="数据根")
    p.add_argument("rest", nargs=argparse.REMAINDER, help="-- 之后是引擎的参数")

    p = sub.add_parser("gate", help="确定性研究门禁：check 裁决 / verify 复核证据有没有被动过 / seal 现在封存证据")
    gsub = p.add_subparsers(dest="gcmd")
    g = gsub.add_parser("check", help="检查一个研究工作区（退出码即裁决）")
    g.add_argument("--diagnostics", action="store_true",
                   help="附上警告级诊断（非因果写法 / warm-up 敏感性 / 研究声明：尝试次数、模型、知识截止日）——不参与裁决，但把「已检查过什么」显出来")
    g.add_argument("research_dir", help="研究工作区目录（数据根 research/ 下的那个目录，或路径）")
    g.add_argument("--json", action="store_true", help="输出 JSON")
    g.add_argument("--no-numbers", action="store_true", help="跳过数字溯源门")
    gv = gsub.add_parser("verify", help="对照裁决时封存的哈希复核证据：改了、缺了、数据变过逐个点名（退出码 0 = 一致）")
    gv.add_argument("research_dir", help="研究工作区目录（数据根 research/ 下的那个目录，或路径）")
    gv.add_argument("--json", action="store_true", help="输出 JSON")
    gs = gsub.add_parser("seal", help="现在封存证据（哈希写进 work/verdict.json）；门禁通过时会自动封存，这是补封")
    gs.add_argument("research_dir", help="研究工作区目录（数据根 research/ 下的那个目录，或路径；不存在退出码 2）")
    gs.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("tools", help="外部工具注册表：list / doctor 逐条体检 / custom（声明式自定义工具，数据根 tools.d/*.yaml）")
    tsub = p.add_subparsers(dest="tcmd")
    tsub.add_parser("list", help="列出登记的外部工具")
    d = tsub.add_parser("doctor", help="逐条只读探测")
    d.add_argument("--json", action="store_true", help="输出 JSON")
    tc = tsub.add_parser("custom", help="声明式自定义工具：数据根 tools.d/*.yaml 里写了什么、哪些能用、哪些写错了")
    tc.add_argument("--home", help="数据根")
    tc.add_argument("--json", action="store_true", help="输出 JSON")
    d.add_argument("--finhack-bin", help="按这个 finhack 可执行文件体检（不给读数据根配置，再缺省自动探测）")

    sub.add_parser("web", help="不带参数的 serve：不认 serve 的 --home / --host / --port，要传参数用 quantman serve")

    p = sub.add_parser("sessions", help="跑过哪些研究：结果、轮次、token、工作区（只读）")
    p.add_argument("--home", help="数据根")
    p.add_argument("--limit", type=int, default=10, help="列最近几次（缺省 10）")
    p = sub.add_parser("cost", help="研究花了多少 token（按运行与合计；只读）")
    p.add_argument("--home", help="数据根")
    p.add_argument("--limit", type=int, default=10, help="统计最近几次（缺省 10）")
    p = sub.add_parser("status", help="一屏概览：环境体检 + 最近几次研究 + 门禁结论（只读）")
    p.add_argument("--home", help="数据根")
    p.add_argument("--limit", type=int, default=5, help="列最近几次（缺省 5）")
    p.add_argument("--finhack-bin", help="finhack 可执行文件路径（缺省自动探测）")
    p.add_argument("--finhack-server", default=DEFAULT_FINHACK_SERVER,
                   help="finhack HTTP 服务地址（这个选项 > 环境变量 QUANTMAN_FINHACK_SERVER > 数据根 config.yaml 的 quantman.finhack_server "
                        "> 缺省 %(default)s；体检只探测，不发请求以外的任何东西）")

    p = sub.add_parser("lab", help="数值栈配方：market-data / pricing / asset-pricing / portfolio / volatility / options / attribution /"
                                   " factor / performance / signals / open-data / datasets"
                                   "（数字员工与脚本走这个入口；研究员侧是同名 Quant* 工具）")
    p.add_argument("recipe", help="配方名")
    p.add_argument("--json", dest="params_json", help='参数 JSON 对象（这是参数，不是输出开关；lab 的输出本来就是 JSON）——'
                                                   '各配方的参数不同，如 pricing 配方的 \'{"action":"price","kind":"call",'
                                                   '"S":2.6,"K":2.7,"T":0.25,"r":0.02,"q":0,"sigma":0.2}\'')
    p.add_argument("--params-file", help="参数 JSON 文件（与 --json 二选一）")
    p.add_argument("--cwd", help="工作目录（配方的 out / file 相对它；缺省当前目录）")
    p.add_argument("--home", help="数据根")
    p.add_argument("--timeout", type=float, default=600.0, help="墙钟上限（秒），缺省 %(default)s")
    p.add_argument("--lab-python", help="数值解释器（缺省 QUANTMAN_LAB_PYTHON 或自动探测）")

    p = sub.add_parser("data", help="数据管理：期权行情的采集 / 导入 / 现状（fetch-options / import-options / options-status）、"
                                   "开源日线（fetch-open / open-status）、数据体检（audit）、下载任务（job：存成任务，能定时跑）、"
                                   "数据集总目录（catalog / inspect / remove / restore / trash）；"
                                   "多资产 K 线与基础表用 quantman lab market-data")
    dsub = p.add_subparsers(dest="dcmd")
    f = dsub.add_parser("fetch-options", help="从 tushare 增量采集期权日线与合约表到 QuantMan 数据根（不进共享行情目录）")
    f.add_argument("--exchanges", default="SSE", help="逗号分隔：SSE,SZSE,CFFEX,SHFE,DCE,CZCE,INE,GFEX（缺省 %(default)s）")
    f.add_argument("--start", default="2015-02-09", help="起始交易日（缺省 %(default)s，50ETF 期权上市日）")
    f.add_argument("--end", help="结束交易日（缺省今天）")
    f.add_argument("--pause", type=float, default=0.15, help="两次请求之间的间隔秒数（缺省 %(default)s）")
    f.add_argument("--home", help="数据根")
    f.add_argument("--tushare-conf", help="含 [ts] token=… 的 ini 路径（缺省读数据根 config.yaml 的 tushare_conf，"
                                          "或环境变量 TUSHARE_TOKEN / QUANTMAN_TUSHARE_CONF；令牌不落盘不打印）")
    f.add_argument("--timeout", type=float, default=6 * 3600.0, help="墙钟上限（秒），缺省 %(default)s")
    i = dsub.add_parser("import-options", help="导入 tushare 口径的期权 CSV / parquet 到 QuantMan 数据根")
    i.add_argument("--file", required=True, help="tushare opt_daily / opt_basic 口径的文件")
    i.add_argument("--kind", default="daily", choices=["daily", "basic"], help="缺省 %(default)s")
    i.add_argument("--exchange", default="SSE", help="缺省 %(default)s")
    i.add_argument("--home", help="数据根")
    st = dsub.add_parser("options-status", help="已采集的期权行情：交易所、日期范围、合约数")
    st.add_argument("--home", help="数据根")
    o = dsub.add_parser("fetch-open", help="用 akshare 拉开源日线到 QuantMan 数据根（不需要私有数据中枢）")
    o.add_argument("--market", required=True, help="cn_stock / cn_index / cn_fund / cn_future / hk_stock / us_stock")
    o.add_argument("--codes", required=True, help="逗号分隔，如 000300.SH,510300.SH 或 RB.SHF")
    o.add_argument("--start", default="2015-01-01", help="起始日期（缺省 %(default)s）")
    o.add_argument("--end", help="结束日期（缺省今天）")
    o.add_argument("--adjust", default=None, help="qfq / hfq / none（个股与基金缺省前复权，指数与期货缺省不复权）")
    o.add_argument("--home", help="数据根")
    ost = dsub.add_parser("open-status", help="已拉到的开源数据：市场、代码、行数、年份")
    ost.add_argument("--home", help="数据根")
    au = dsub.add_parser("audit", help="数据体检：重复入库 / 缺口 / 复权因子坏点 / 幸存者偏差（开工前先看这一眼）")
    au.add_argument("--file", help="长表 CSV / parquet（含 time、code 两列，可选 close / adj_factor）")
    au.add_argument("--source", default="panel", help="panel（面板现取）| file（给 --file）")
    au.add_argument("--home", help="数据根")
    au.add_argument("--start", help="体检区间的起点（YYYY-MM-DD；不给就整段）")
    au.add_argument("--end", help="体检区间的终点（YYYY-MM-DD；不给就到数据最后一天）")
    au.add_argument("--dataset", help="体检数据集总目录里的一个（quantman data catalog 的 id，如 open:cn_index、hub:cn_stock），不用再给 --file")
    dc = dsub.add_parser("catalog", help="数据集总目录：开源日线 / 期权 / 数据根 data 下的用户文件 / finhack 数据中枢（只读），"
                                          "外加下载任务与回收站")
    dc.add_argument("--json", action="store_true", help="输出 JSON")
    dc.add_argument("--home", help="数据根")
    di = dsub.add_parser("inspect", help="一个数据集：有哪些列、前几行长什么样、逐代码覆盖到哪一天")
    di.add_argument("id", help="数据集 id（quantman data catalog 里的那一个）")
    di.add_argument("--rows", type=int, default=20, help="看前多少行（缺省 %(default)s）")
    di.add_argument("--json", action="store_true", help="输出 JSON")
    di.add_argument("--home", help="数据根")
    drm = dsub.add_parser("remove", help="数据集移进回收站（能恢复；正被下载任务写着的不删）")
    drm.add_argument("id", help="数据集 id")
    drm.add_argument("--home", help="数据根")
    drs = dsub.add_parser("restore", help="从回收站恢复到原处（原处已有东西时不覆盖）")
    drs.add_argument("id", help="回收站条目：quantman data trash 里的编号")
    drs.add_argument("--home", help="数据根")
    dtr = dsub.add_parser("trash", help="数据区的回收站：从哪删的、什么时候、多大")
    dtr.add_argument("--json", action="store_true", help="输出 JSON")
    dtr.add_argument("--home", help="数据根")

    j = dsub.add_parser("job", help="数据下载任务：把要下的数据存成任务（数据根 data/jobs/<名字>.yaml），能改、能手动跑、"
                                   "能定时跑、能看每次的结果（add / list / show / edit / enable / disable / remove / run / history）")
    jsub = j.add_subparsers(dest="jcmd")      # 不带子命令时的用法提示由 _data_job_cmd 说（argparse 的原文是 the following arguments are required: jcmd）
    ja = jsub.add_parser("add", help="新建任务")
    _job_flags(ja, new=True)
    jl = jsub.add_parser("list", help="全部任务与最近一次运行")
    jl.add_argument("--home", help="数据根")
    jl.add_argument("--json", action="store_true", help="输出 JSON")
    jsh = jsub.add_parser("show", help="一个任务的定义与最近几次运行")
    jsh.add_argument("id", help="任务名（quantman data job list 里的名字）")
    jsh.add_argument("--home", help="数据根")
    jsh.add_argument("--json", action="store_true", help="输出 JSON")
    je = jsub.add_parser("edit", help="改任务（只改给了的项；--end today 表示每次跑到当天）")
    je.add_argument("id", help="任务名（quantman data job list 里的名字）")
    _job_flags(je, new=False)
    jen = jsub.add_parser("enable", help="打开定时")
    jen.add_argument("id", help="任务名（quantman data job list 里的名字）")
    jen.add_argument("--home", help="数据根")
    jdi = jsub.add_parser("disable", help="停掉定时（还能手动跑）")
    jdi.add_argument("id", help="任务名（quantman data job list 里的名字）")
    jdi.add_argument("--home", help="数据根")
    jrm = jsub.add_parser("remove", help="删掉任务与它的运行记录（不动已下载的数据）")
    jrm.add_argument("id", help="任务名（quantman data job list 里的名字）")
    jrm.add_argument("--home", help="数据根")
    jrun = jsub.add_parser("run", help="跑一个任务（缺省增量：库里已有的日子不重拉）；--due 跑所有到期的")
    jrun.add_argument("id", nargs="?", help="任务名；与 --due 二选一")
    jrun.add_argument("--due", action="store_true", help="跑所有到期的任务（给外部调度器用）")
    jrun.add_argument("--full", action="store_true", help="从头重拉（不增量）")
    jrun.add_argument("--json", action="store_true", help="输出 JSON")
    jrun.add_argument("--timeout", type=float, default=6 * 3600.0, help="墙钟上限（秒），缺省 %(default)s")
    jrun.add_argument("--home", help="数据根")
    jh = jsub.add_parser("history", help="最近的运行记录（新的在前）")
    jh.add_argument("id", help="任务名（quantman data job list 里的名字）")
    jh.add_argument("--limit", type=int, default=20, help="看最近多少次（缺省 %(default)s）")
    jh.add_argument("--home", help="数据根")
    jh.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("files", help="全局文件管理：跨研究运行、会话、数据区、任务书检索文件（list / usage），"
                                   "下载以外的操作：删除进回收站（delete）、恢复（restore）、看回收站（trash）、"
                                   "真的清掉一个回收站条目（purge，要 --yes）、把文件放进数据区（import）")
    fsub = p.add_subparsers(dest="fcmd")
    fl = fsub.add_parser("list", help="检索：关键字、区域、工作区 / 会话、扩展名；按时间 / 大小 / 名字排")
    fl.add_argument("--area", choices=["research", "sessions", "data", "tasks"], help="只看一个区域（缺省全部）")
    fl.add_argument("--q", default="", help="路径里的关键字（不分大小写）")
    fl.add_argument("--ws", default="", help="只看某个研究工作区 / 会话（给 research/ 或 workspace/ 下的完整目录名，不支持前缀）")
    fl.add_argument("--ext", default="", help="扩展名，如 csv")
    fl.add_argument("--limit", type=int, default=100, help="最多列多少条（缺省 %(default)s；须为正整数）")
    fl.add_argument("--offset", type=int, default=0, help="跳过前面多少条（翻页用）")
    fl.add_argument("--sort", choices=["mtime", "size", "name"], default="mtime",
                    help="排序：mtime 按修改时间（新的在前）/ size 按大小（大的在前）/ name 按文件名（A→Z）")
    fl.add_argument("--json", action="store_true", help="输出 JSON")
    fl.add_argument("--home", help="数据根")
    fu = fsub.add_parser("usage", help="各区域占多少、最大的几个工作区 / 会话与文件")
    fu.add_argument("--top", type=int, default=10, help="最大的列几个（缺省 %(default)s）")
    fu.add_argument("--json", action="store_true", help="输出 JSON")
    fu.add_argument("--home", help="数据根")
    fd = fsub.add_parser("delete", help="把文件移进回收站（能恢复）；在跑的研究、只读区域、系统文件不删")
    fd.add_argument("--item", action="append", nargs=2, metavar=("AREA", "PATH"), required=True,
                    help="要删的：区域 + 路径（quantman files list 里的 path），可以给多组")
    fd.add_argument("--json", action="store_true", help="输出 JSON")
    fd.add_argument("--home", help="数据根")
    fr = fsub.add_parser("restore", help="从回收站恢复到原处（原处已有东西时不覆盖）")
    fr.add_argument("id", help="回收站条目编号（quantman files trash 里的）")
    fr.add_argument("--home", help="数据根")
    fp = fsub.add_parser("purge", help="真的删掉回收站里的一个条目（不可恢复）；只给命令行，界面里没有这个按钮")
    fp.add_argument("id", help="回收站条目编号（quantman files trash 里的）")
    fp.add_argument("--yes", action="store_true", help="确认不可恢复（不带只预演）")
    fp.add_argument("--home", help="数据根")
    ft = fsub.add_parser("trash", help="回收站：从哪删的、什么时候、多大")
    ft.add_argument("--json", action="store_true", help="输出 JSON")
    ft.add_argument("--home", help="数据根")
    fi = fsub.add_parser("import", help="把一个文件放进数据区（data/uploads/）：CSV / parquet 会出现在数据集总目录里；不覆盖同名文件")
    fi.add_argument("file", help="要放进去的文件")
    fi.add_argument("--name", help="放进去以后叫什么（缺省沿用原文件名）")
    fi.add_argument("--json", action="store_true", help="输出 JSON")
    fi.add_argument("--home", help="数据根")

    p = sub.add_parser("archive", help="研究工作区的归档与清理：list 看现状 / prune 按规则归档（默认只预演）/ "
                                   "export 导出 / purge 删掉有导出且逐文件核对一致的归档")
    asub = p.add_subparsers(dest="acmd")
    al = asub.add_parser("list", help="列出研究工作区：时间、有没有研报、门禁结论、占多少地方")
    al.add_argument("--home", help="数据根")
    al.add_argument("--json", action="store_true", help="输出 JSON")
    # 变量名不能叫 ap：它在这个函数里是顶层解析器，遮蔽了会把 --keep 加到顶层去
    apn = asub.add_parser("prune", help="把「排名在 keep 之外」且「超过 older-than 天」的工作区归档")
    apn.add_argument("--home", help="数据根")
    apn.add_argument("--keep", type=int, default=20, help="保留最近多少个工作区（缺省 %(default)s）")
    apn.add_argument("--older-than", type=int, default=30, help="只动超过多少天没跑过的（缺省 %(default)s）")
    apn.add_argument("--apply", action="store_true", help="真的动文件（不带只预演）")
    apn.add_argument("--json", action="store_true", help="输出 JSON")
    ae = asub.add_parser("export", help="把已归档的工作区逐个打包（tar.gz + 逐文件 sha256 清单）到一个目录")
    ae.add_argument("--home", help="数据根")
    ae.add_argument("--out", required=True, help="导出目录（放冷盘 / 备份盘上）")
    ae.add_argument("--all", action="store_true", help="连未归档的工作区一起导出（缺省只导已归档的）")
    ae.add_argument("--include-secrets", action="store_true", help="连各工作区的 secrets.yaml 一起打包（缺省不带）")
    apu = asub.add_parser("purge", help="真的删掉「有导出且逐文件核对一致」的归档目录：产品里唯一会真删研究产物的操作")
    apu.add_argument("--home", help="数据根")
    apu.add_argument("--out", required=True, help="导出目录（与 export 的 --out 同一个）")
    apu.add_argument("--apply", action="store_true", help="真的删（不带只预演）")
    apu.add_argument("--yes", action="store_true", help="与 --apply 同时给才生效：我确认过导出包在")

    p = sub.add_parser("model", help="模型端点：show / set / test / presets；端点池：endpoints / endpoint-add / endpoint-remove / "
                                   "endpoint-test（LLM 配置的唯一入口）")
    msub = p.add_subparsers(dest="model_cmd")
    ms = msub.add_parser("show", help="当前生效的模型端点与来源（不显示明文密钥）")
    ms.add_argument("--home", help="数据根")
    ms.add_argument("--json", action="store_true", help="输出 JSON")
    mp = msub.add_parser("presets", help="列出内置的模型网关预设")
    mp.add_argument("--json", action="store_true", help="输出 JSON")
    mset = msub.add_parser("set", help="写入模型端点（落 config.yaml 的 engines.helmopc，0600）")
    mset.add_argument("--home", help="数据根")
    mset.add_argument("--preset", help=f"预设名（见 quantman model presets）：带了它，没给的三项取预设的值；不带时没给的项保留"
                                        f"配置里现有的值，配置里一项都没有才用缺省预设 {DEFAULT_PRESET}（输出里会说明）")
    mset.add_argument("--provider", help="openai_compat（多数网关）| anthropic；别的值报错退出")
    mset.add_argument("--base-url", help="端点地址，OpenAI 兼容一般以 /v1 结尾")
    mset.add_argument("--model", help="模型名，如 glm-4.6 / deepseek-chat")
    _key_flags(mset)
    mt = msub.add_parser("test", help="真打一次端点：列模型 + 发一条极短对话（零成本级）")
    mt.add_argument("--home", help="数据根")
    mt.add_argument("--timeout", type=float, default=12.0, help="单请求超时秒（缺省 %(default)s）")
    mt.add_argument("--no-chat", action="store_true", help="只探 /models，不发对话")
    mt.add_argument("--json", action="store_true", help="输出 JSON")

    me = msub.add_parser("endpoints", help="端点池：多个模型端点按优先级排队，被限流的冷却、换下一个续跑")
    me.add_argument("--home", help="数据根")
    me.add_argument("--json", action="store_true", help="输出 JSON")
    mea = msub.add_parser("endpoint-add", help="往池里新增或更新一个端点（按 name；没给密钥或 --priority 就保留原值）")
    mea.add_argument("--home", help="数据根")
    mea.add_argument("--name", required=True, help="端点名（英文、数字、连字符）")
    mea.add_argument("--preset", help="用预设的 provider / base_url / model（见 quantman model presets）")
    mea.add_argument("--provider", help="openai_compat | anthropic")
    mea.add_argument("--base-url", help="端点地址")
    mea.add_argument("--model", help="模型名")
    mea.add_argument("--priority", type=int, default=None,
                     help="数字小的先用（新增的端点缺省 100；更新已有端点而没给时保留原值；缺省端点是 1000）")
    _key_flags(mea)
    mer = msub.add_parser("endpoint-remove", help="从池里删掉一个端点")
    mer.add_argument("--home", help="数据根")
    mer.add_argument("--name", required=True, help="端点名")
    met = msub.add_parser("endpoint-test", help="只测池里的某一个端点（真打一次：列模型 + 一条极短对话）")
    met.add_argument("--home", help="数据根")
    met.add_argument("--name", required=True, help="端点名")
    met.add_argument("--timeout", type=float, default=12.0, help="单请求超时秒（缺省 %(default)s）")
    met.add_argument("--no-chat", action="store_true", help="只探 /models，不发对话")
    met.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("lesson", help="教训库（跨任务）：list / show / add / adopt / reject——只有 adopt 过的才附进任务书")
    lsub = p.add_subparsers(dest="lcmd")
    ll = lsub.add_parser("list", help="列教训（可按状态 / 领域筛）")
    ll.add_argument("--home", help="数据根")
    ll.add_argument("--status", help="proposed / adopted / rejected")
    ll.add_argument("--domain", help="领域（与任务书的 domain 一致，如 rates / equity）")
    ll.add_argument("--json", action="store_true", help="输出 JSON")
    ls = lsub.add_parser("show", help="看一条教训的全文")
    ls.add_argument("lesson_id", help="教训 id")
    ls.add_argument("--home", help="数据根")
    la = lsub.add_parser("add", help="新增一条教训（缺省 proposed：只展示，采纳后才注入任务书）")
    la.add_argument("lesson", help="一句话教训")
    la.add_argument("--domain", required=True, help="领域（与任务书的 domain 一致）")
    la.add_argument("--trigger", help="什么时候该想起它（一句话）")
    la.add_argument("--source-run", help="来源研究工作区的目录名（给了才能登记证据文件）")
    la.add_argument("--evidence", action="append", help="证据文件（来源工作区内的相对路径，可重复）")
    la.add_argument("--body", help="正文：为什么、怎么发现的、复核命令")
    la.add_argument("--home", help="数据根")
    for st_, label in (("adopt", "采纳：从此附进同领域的任务书"), ("reject", "驳回：不再展示为待办")):
        x = lsub.add_parser(st_, help=label)
        x.add_argument("lesson_id", help="教训 id")
        x.add_argument("--home", help="数据根")

    p = sub.add_parser("demo", help="示例数据：一条命令让新装的数据根里有东西可看——示例行情、三份标明「示例」的研究、两条待采纳的教训")
    dsub = p.add_subparsers(dest="demo_cmd")
    ds = dsub.add_parser("seed", help="落示例数据与研究（幂等；--force 重建）")
    ds.add_argument("--home", help="数据根")
    ds.add_argument("--force", action="store_true", help="重建示例工作区")
    ds.add_argument("--json", action="store_true", help="输出 JSON")

    # ``quantman mcp --help`` 由这个子解析器接管：mcp_server.main 里带缺省值的那句帮助显示不到终端，
    # 这里要自己写全（2026-12-22 文档验证 D7-4）——这条命令是干什么的、数据根缺省在哪
    p = sub.add_parser("mcp", help="作为 MCP stdio 服务运行（给 Claude Code / Cursor / 自己的 agent 用）：只读 + 下发任务，不暴露取消 / 删除 / 审批",
                       description="把 QuantMan 作为 MCP stdio 服务暴露给外部客户端与 IDE：只读 + 下发任务，不暴露取消 / 删除 / 审批。"
                                   "接法见 docs/mcp.md")
    p.add_argument("--home", help="数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）")

    p = sub.add_parser("bench", help="研究基准：七个带已知真值的合成数据用例，量「研究员的结论对不对」——list / run / report")
    bsub = p.add_subparsers(dest="bcmd")
    bl = bsub.add_parser("list", help="有哪些用例、各考什么")
    bl.add_argument("--json", action="store_true", help="输出 JSON")
    br = bsub.add_parser("run", help="跑一轮（逐题：沙盒数据根 → 真实研究流程 → 逐键判分）；用的是你配的模型端点")
    br.add_argument("--home", help="数据根（结果落 <数据根>/bench/last.json，研究工作区落 research/）")
    br.add_argument("--case", action="append", help="只跑点名的用例（可重复）；缺省全部")
    br.add_argument("--provider", help="研究用的 provider；fake = 零 token 冒烟：不连模型端点，只确认链路通不通"
                                            "（fake 不写 answers.json，得分不作数）。数据根里配了模型端点时以端点为准——"
                                            "只设环境变量 HELMOPC_PROVIDER=fake 不算，要写在这里")
    br.add_argument("--max-turns", type=int, default=40, help="每题最多多少轮（缺省 %(default)s）")
    br.add_argument("--timeout", type=float, default=1800, help="每题的墙钟上限秒（缺省 %(default)s）")
    br.add_argument("--force", action="store_true", help="重建沙盒数据（缺省复用已生成的——数据是确定性的）")
    br.add_argument("--background", action="store_true", help="后台跑：日志落 var/bench.log，状态在 var/bench_state.json")
    bp = bsub.add_parser("report", help="看最近一轮的结果（或历史上每一轮的得分）")
    bp.add_argument("--home", help="数据根")
    bp.add_argument("--history", action="store_true", help="列历史上每一轮的得分")
    bp.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("ctx", help="一次研究的上下文构成：按轮次看工具结果 / 助手输出 / 思考各占多少（只有长度，没有内容）")
    p.add_argument("target", help="研究工作区的目录名（在数据根 research/ 下）或路径")
    p.add_argument("--home", help="数据根")
    p.add_argument("--json", action="store_true", help="输出 JSON")

    for name, step in PLANNED.items():
        sub.add_parser(name, help=f"尚未实现（计划步骤 {step}）")
    return ap


def _key_flags(p: argparse.ArgumentParser) -> None:
    """密钥入参的三条路：命令行（会进 shell 历史，不推荐）/ 标准输入 / 环境变量名。"""
    g = p.add_mutually_exclusive_group()
    g.add_argument("--api-key", help="密钥（会留在 shell 历史里；更稳妥用 --api-key-stdin）；空白值报错退出")
    g.add_argument("--api-key-stdin", action="store_true",
                   help="从标准输入读一行密钥（echo 'sk-…' | quantman model set …；交互终端里会提示粘贴，不回显）；"
                        "读到空行报错退出")
    g.add_argument("--api-key-env", help="从该环境变量读密钥（如 DEEPSEEK_API_KEY），密钥不进命令行")


def _hidden_input(prompt: str) -> str:
    """终端里不回显地读一行。Ctrl-D（EOF）当作空行交给调用方按「没给」处理——不给用户看一段回溯。"""
    import getpass
    try:
        return getpass.getpass(prompt)
    except EOFError:
        print(file=sys.stderr)      # 提示后面补一个换行，别让后面的输出接在提示后面
        return ""


def _read_key(args: argparse.Namespace, *, prompt: bool = True) -> str | None:
    """按 --api-key / --api-key-stdin / --api-key-env 取密钥；交互终端没给就现场问（不回显）。

    `--api-key-stdin` 是「密钥在标准输入」的明确约定：读到空行或已经结束一律报 ValueError（调用方按用法错误
    退出 2），配置不动。此前空输入被当成「没给密钥」——命令打印「已写入」并返回 0，密钥却没写进去。
    要保留原密钥就不带任何 `--api-key*`。交互终端里经 getpass 读（有提示、不回显），不用 readline（会回显）。
    `--api-key` 显式给了却只有空白（`--api-key "$VAR"` 而 VAR 是空的）同样报错——此前它会悄悄清掉原密钥并报成功。
    """
    explicit = getattr(args, "api_key", None)
    if explicit is not None:
        key = explicit.strip()
        if not key:
            raise ValueError("--api-key 是空的（只有空白）——配置没有改动；要保留原密钥就不要带 --api-key")
        return key
    if getattr(args, "api_key_stdin", False):
        line = _hidden_input("模型 API key（输入不回显）: ") if sys.stdin.isatty() else sys.stdin.readline()
        key = line.strip()
        if not key:
            raise ValueError("--api-key-stdin 没有读到密钥（标准输入是空行或已经结束）——配置没有改动；"
                             "要保留原密钥就不要带 --api-key-stdin")
        return key
    name = getattr(args, "api_key_env", None)
    if name:
        val = os.environ.get(name, "").strip()
        if not val:
            raise ValueError(f"环境变量 {name} 不存在或为空")
        return val
    if prompt and sys.stdin.isatty():
        return _hidden_input("模型 API key（输入不回显；留空跳过）: ").strip() or None
    return None


def _archive_cmd(args: argparse.Namespace) -> int:
    """quantman archive list | prune | export | purge：归档只搬不删；要释放磁盘走 export → purge（逐文件核对一致才删）。"""
    from . import archive as arch
    from .paths import data_root

    if args.acmd == "list":
        its = arch.items((Path(_home(args) or data_root())) / "research")
        if args.json:
            print(json.dumps([asdict(x) for x in its], ensure_ascii=False, indent=2))
            return 0
        print(arch.render([arch.Item(**{**asdict(x), "action": "keep"}) for x in its]))
        return 0
    if args.acmd == "prune":
        research = (Path(_home(args) or data_root())) / "research"
        planned = arch.plan(research, keep=args.keep, older_than_days=args.older_than)
        res = arch.apply(research, planned, dry_run=not args.apply)
        if args.json:
            print(json.dumps({"plan": [asdict(x) for x in planned], "result": res}, ensure_ascii=False, indent=2))
        else:
            print(arch.render(planned, res))
        return 0
    if args.acmd == "export":
        research = (Path(_home(args) or data_root())) / "research"
        out = Path(args.out).expanduser()
        res = arch.export_all(research, out, only_archived=not args.all, include_secrets=args.include_secrets)
        if not res:
            print("没有可导出的已归档工作区（先 quantman archive prune --apply 归档，或 --all 连未归档的一起导）")
        else:
            for x in res:
                print(f"导出 {Path(x['archive']).name}  {x['files']} 个文件  {x['size_mb']} MB")
            print(f"共 {len(res)} 个 → {out}（每个包配 .manifest.json 与 .sha256）")
            if any(x.get("excluded") for x in res):
                print("没打包各工作区的 secrets.yaml（密钥文件不随导出包走）；确实要带上加 --include-secrets")
        return 0
    if args.acmd == "purge":
        research = (Path(_home(args) or data_root())) / "research"
        out = Path(args.out).expanduser()
        plan = arch.purge_plan(research, out)
        apply = bool(args.apply and args.yes)
        if args.apply and not args.yes:
            print("quantman archive purge：--apply 必须与 --yes 同时给（我确认过导出包在）——这次只预演。", file=sys.stderr)
        res = arch.purge(research, out, plan, apply=apply)
        print(arch.render_purge(plan, res))
        return 0
    print("用法：quantman archive list | prune | export --out DIR | purge --out DIR [--apply --yes]", file=sys.stderr)
    return 2


def _config_problem(home: Path) -> str:
    """config.yaml 语法坏了时的一句说明（点名文件与哪一行）；没坏、或还没有这个文件时返回空串。

    与 ``serve`` / ``doctor`` 同一个口径（``bootstrap.load_config_strict``）。``model show`` 只经 ``llm.resolve`` 读配置，
    而那里「坏了当没配」——此前只说「✗ 未配置模型端点」，把人引去重配端点，其实是配置文件被手改坏了
    （2026-12-22 文档验证 D8-03）。
    """
    from .bootstrap import CONFIG_NAME, ConfigError, load_config_strict

    if not (home / CONFIG_NAME).is_file():
        return ""
    try:
        load_config_strict(home)
    except ConfigError as e:
        return str(e)
    return ""


def _pad(s: str, width: int) -> str:
    """按终端显示宽度补空格（汉字与全角标点占两格）：``width`` 为正在右侧补（左对齐），为负在左侧补（右对齐）。

    f-string 的 ``:<14`` / ``:>6`` 数的是字符数：「端点」「协议」这类表头比同列的数据窄、``优先级`` 右对齐又少补三个空格；
    ``openai_compat`` 正好 13 个字符、一个空格都不补——「协议」与「模型」两列粘在一起（2026-12-22 文档验证 D3-5）。
    """
    import unicodedata

    shown = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)
    gap = " " * max(0, abs(width) - shown)
    return s + gap if width >= 0 else gap + s


def _model_cmd(args: argparse.Namespace) -> int:
    """quantman model <show|set|test|presets|endpoints|endpoint-add|endpoint-remove|endpoint-test>：模型端点与端点池的查看 / 写入 / 验证。"""
    from .llm import PRESETS, plan_set, provider_problem, render, resolve, set_config, test_endpoint

    home = _home(args) or data_root()
    if args.model_cmd == "presets":
        if args.json:
            print(json.dumps([p.__dict__ for p in PRESETS.values()], ensure_ascii=False, indent=2))
        else:
            print(f"内置预设（{len(PRESETS)}）——`quantman model set --preset <名> --api-key-stdin`：\n")
            for p in PRESETS.values():
                print(f"  {p.name:<12} {p.label:<24} {p.provider:<13} {p.base_url}  [{p.model}]")
                if p.note:
                    print(f"  {'':<12} └ {p.note}")
        return 0
    if args.model_cmd == "show":
        broken = _config_problem(home)
        if broken:
            print(f"quantman model show：{broken}", file=sys.stderr)
            return 2
        cfg = resolve(home)
        # 打印的是密钥指纹（首尾各 4 位，见 mask_key），不是明文——让人认得出配的是哪把钥匙，
        # 又不至于把钥匙抄进终端记录。（注记必须独占一行、紧贴落点的上一行才生效。）
        # codeql[py/clear-text-logging-sensitive-data]
        print(json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2) if args.json else render(cfg))
        return 0 if cfg.configured else 1
    if args.model_cmd == "set":
        # 带了 --preset 是明确要换网关（没给的三项取预设的值）；不带时没给的项保留配置里现有的值（见 llm.plan_set）
        preset = PRESETS.get(args.preset.strip().lower()) if args.preset else None
        if args.preset and preset is None:
            print(f"quantman model set：没有预设 {args.preset!r}（`quantman model presets` 看清单）",
                  file=sys.stderr)
            return 2
        # 「配置里现有的」只看 config.yaml：环境变量里的值不是配置文件里的东西，set_config 写的也只是文件
        vals, filled = plan_set(resolve(home, environ={}), preset=preset, provider=args.provider,
                                base_url=args.base_url, model=args.model)
        bad = provider_problem(vals["provider"]) if args.provider else ""     # 预设里的 provider 一定是合法值
        if bad:
            # 显式给了 --provider：先于读密钥拦下——交互终端里不然已经让人粘了一次密钥才报错。
            # 没给时配置里原有的表外取值由 set_config 拦（文件形态的问题那里会先报）
            print(f"quantman model set：{bad}——配置没有改动", file=sys.stderr)
            return 2
        try:
            key = _read_key(args)
        except ValueError as e:
            print(f"quantman model set：{e}", file=sys.stderr)
            return 2
        try:
            cfg = set_config(home, provider=vals["provider"], base_url=vals["base_url"],
                             api_key=key, model=vals["model"])
        except FileNotFoundError as e:
            print(f"quantman model set：{e}", file=sys.stderr)
            return 2
        except ValueError as e:      # 配置不是标准形态、改写会写坏——没有改动（见 llm.upsert_engine_section）
            print(f"quantman model set：{e}", file=sys.stderr)
            return 2
        except ConfigLockBusy as e:  # 别的操作正在改配置（或锁被占着），30 秒内没拿到——没有改动
            print(f"quantman model set：{e}", file=sys.stderr)
            return 2
        print(f"已写入 {cfg.config_path}（权限 0600）")
        if filled:
            # 这几项既没给、配置里也没有原值：是拿缺省预设补的，必须说出来——不然用户以为地址还是自己那个
            print(f"  {'、'.join(filled)} 没给、配置里也没有：按缺省预设 {DEFAULT_PRESET} 补的"
                  "（要换网关：--preset <预设名>，见 quantman model presets）")
        print(render(cfg))
        print("\n下一步：quantman model test   # 真打一次端点确认能通")
        return 0
    if args.model_cmd == "test":
        cfg = resolve(home)
        res = test_endpoint(cfg, timeout=args.timeout, chat=not args.no_chat)
        if args.json:
            # to_dict 里只有 api_key_masked（指纹），没有明文。
            # codeql[py/clear-text-logging-sensitive-data]
            print(json.dumps({"endpoint": cfg.to_dict(), **res.to_dict()}, ensure_ascii=False, indent=2))
        else:
            print(render(cfg))
            print()
            # 成功行的耗时只在这里拼一处（detail 里不再写「对话 N ms」）；带对话与不带对话是同一个格式
            print(("✓ " if res.ok else "✗ ") + res.detail + (f"（{res.latency_ms} ms）" if res.latency_ms else ""))
            if res.models:
                shown = ", ".join(res.models[:8]) + (" …" if len(res.models) > 8 else "")
                print(f"  可用模型（{len(res.models)}）：{shown}")
            if res.hint:
                print(f"  提示：{res.hint}")
        return 0 if res.ok else 1
    if args.model_cmd in ("endpoints", "endpoint-add", "endpoint-remove", "endpoint-test"):
        return _model_pool_cmd(args)
    print("用法：quantman model show | set | test | presets | endpoints | endpoint-add | endpoint-remove | endpoint-test",
          file=sys.stderr)
    return 2


def _model_pool_cmd(args: argparse.Namespace) -> int:
    """端点池：endpoints 看现状 / endpoint-add 增改 / endpoint-remove 删 / endpoint-test 单测。"""
    from . import pool as pool_mod
    from .llm import PRESETS, LLMConfig, mask_url, test_endpoint

    home = _home(args) or data_root()
    cmd, name = args.model_cmd, getattr(args, "name", "")
    if cmd == "endpoints":
        st = pool_mod.state(home)
        active = pool_mod.pick(home)
        if args.json:
            print(json.dumps({"endpoints": st, "active": active.name if active else None,
                              "wait_s": round(pool_mod.wait_seconds(home))}, ensure_ascii=False, indent=2))
            # 空池时与文本形态、与 model show 未配置时同一个退出码（文档的约定：「还没配置」是 1）；
            # 此前 --json 回 0、文本回 1（2026-12-24 终验复验 F2-cli-N5）。JSON 照常打印，脚本仍能解析
            return 0 if st else 1
        if not st:
            print("端点池是空的，也没有可用的缺省端点——先 quantman model set 配一个")
            return 1
        # 列宽按「终端显示宽度」算（汉字占两格，见 _pad）：端点 16（▶ / 空格两格 + 名字 14）、来源 9、状态 14、协议 15。
        # 此前按字符数补：表头「端点」「协议」比数据行窄，openai_compat 又正好填满 13 格——协议与模型两列粘在一起。
        print(f"{_pad('端点', 16)}{_pad('来源', 9)}{_pad('优先级', -6)}  {_pad('状态', 14)}{_pad('协议', 15)}模型")
        for x in st:
            mark = "▶ " if active and x["name"] == active.name else "  "
            state = f"冷却 {max(1, x['cooldown_left_s'] // 60)} 分钟" if x["cooling"] else "可用"
            ep_name = x["name"] if len(x["name"]) <= 14 else x["name"][:13] + "…"
            print(f"{mark}{_pad(ep_name, 14)}{_pad(x['source'], 9)}{x['priority']:>6}  "
                  f"{_pad(state, 14)}{_pad(x['provider'], 15)}{x['model']}")
            # 端点池给的密钥是 mask_key 的指纹（与 model show 同一个：首尾各 4 位，过短的全遮），不是明文。
            # 抑制注释要写在出现密钥的那一行上：单独成行的一句扫描器不认（#65 上这条告警就是这样漏出来的）
            shown_key = x["api_key"] or "（无）"
            print(f"  {' ' * 14}{x['base_url']}  密钥 {shown_key}")  # codeql[py/clear-text-logging-sensitive-data] 指纹，不是明文
        if len(st) == 1:
            print("\n只有一个端点：被网关限流时只能等它冷却。加一个备用——quantman model endpoint-add --name spare --preset <预设> --model <模型> --api-key-stdin")
        return 0
    if cmd == "endpoint-add":
        preset = PRESETS.get((args.preset or "").strip().lower())
        if args.preset and preset is None:
            print(f"quantman model endpoint-add：没有预设 {args.preset!r}", file=sys.stderr)
            return 2
        vals = {k: (getattr(args, k) or "").strip() for k in ("provider", "base_url", "model")}
        if preset is not None:
            for k in vals:
                vals[k] = vals[k] or getattr(preset, k)
        if not vals["model"] or not vals["provider"]:
            print("quantman model endpoint-add：至少要有 --model 与 --provider（或用 --preset）", file=sys.stderr)
            return 2
        # 锁外只看一眼这个名字在不在，为的是决定要不要追问密钥；密钥本身不在这里取——
        # 取了就是锁外读到的旧值，并发轮换时会被写回去（独立评审 F1）。没给密钥就交空串，由 upsert_endpoint 在锁里保留原值。
        # --priority 同理：没给就交 None，由它在锁里决定「更新保留原值、新增 100」。
        old = next((x for x in pool_mod.endpoints(home) if x.source == "pool" and x.name == args.name), None)
        try:
            key = _read_key(args, prompt=old is None)        # 更新已有端点时不追问密钥：没给就保留原值
        except ValueError as e:
            print(f"quantman model endpoint-add：{e}", file=sys.stderr)
            return 2
        item = {"name": args.name, **vals, "api_key": key if key is not None else "", "priority": args.priority}
        try:
            saved, existed = pool_mod.upsert_endpoint(home, item)
        except (pool_mod.PoolError, FileNotFoundError, ConfigLockBusy) as e:
            print(f"quantman model endpoint-add：{e}", file=sys.stderr)
            return 2
        prio = next(x.priority for x in saved if x.name == args.name)
        kept = "，没给 --priority：保留原值" if existed and args.priority is None else ""
        print(f"已{'更新' if existed else '新增'}端点 {args.name}（优先级 {prio}{kept}）——quantman model endpoints 看全池，"
              f"quantman model endpoint-test --name {args.name} 真打一次")
        return 0
    if cmd == "endpoint-remove":
        try:
            _rest, removed = pool_mod.remove_endpoint(home, name)
        except (pool_mod.PoolError, FileNotFoundError, ConfigLockBusy) as e:
            print(f"quantman model endpoint-remove：{e}", file=sys.stderr)
            return 2
        if not removed:
            print(f"quantman model endpoint-remove：池里没有端点 {name!r}", file=sys.stderr)
            return 2
        print(f"已删除端点 {name}")
        return 0
    ep = next((x for x in pool_mod.endpoints(home) if x.name == name), None)
    if ep is None:
        print(f"quantman model endpoint-test：池里没有端点 {name!r}", file=sys.stderr)
        return 2
    res = test_endpoint(LLMConfig(provider=ep.provider, base_url=ep.base_url, api_key=ep.api_key, model=ep.model),
                        timeout=args.timeout, chat=not args.no_chat)
    if args.json:
        print(json.dumps({"endpoint": ep.masked(), **res.to_dict()}, ensure_ascii=False, indent=2))
    else:
        print(f"{name}（{ep.provider} {ep.model} @ {mask_url(ep.base_url)}）")
        print(("✓ " if res.ok else "✗ ") + res.detail + (f"（{res.latency_ms} ms）" if res.latency_ms else ""))
        if res.hint:
            print(f"  提示：{res.hint}")
    return 0 if res.ok else 1


def _lesson_cmd(args: argparse.Namespace) -> int:
    """quantman lesson <list|show|add|adopt|reject>：跨任务教训库（影子模式）。"""
    from dataclasses import asdict

    from . import lessons as L

    home = _home(args) or data_root()
    if args.lcmd is None:
        print("用法：quantman lesson list | show <id> | add \"<教训>\" --domain <领域> | adopt <id> | reject <id>", file=sys.stderr)
        return 2
    try:
        if args.lcmd == "list":
            items = L.list_lessons(home, status=args.status, domain=args.domain)
            if args.json:
                print(json.dumps([asdict(x) for x in items], ensure_ascii=False, indent=2))
                return 0
            if not items:
                print("教训库是空的。研究结题后把「下次还会踩的坑」记下来：quantman lesson add \"<教训>\" --domain <领域>")
                return 0
            for x in items:
                tag = {"proposed": "待采纳", "adopted": "已采纳", "rejected": "已驳回"}[x.status]
                print(f"[{tag}] {x.id}  领域 {x.domain}  来源 {x.source_run or '手工'}")
                print(f"    {x.lesson}")
                if x.status == "proposed":
                    print(f"    → 看过觉得对就 quantman lesson adopt {x.id}（采纳后才会附进任务书）")
            return 0
        if args.lcmd == "show":
            x = L.get_lesson(args.lesson_id, home)
            print(json.dumps(asdict(x), ensure_ascii=False, indent=2))
            return 0
        if args.lcmd == "add":
            x = L.add_lesson(home, lesson=args.lesson, domain=args.domain, trigger=args.trigger or "",
                             evidence=args.evidence, source_run=args.source_run or "", body=args.body or "")
            print(f"已记下（待采纳）：{x.id}\n看过觉得对就 quantman lesson adopt {x.id}——采纳后才会附进同领域的任务书")
            return 0
        x = L.set_status(args.lesson_id, {"adopt": "adopted", "reject": "rejected"}[args.lcmd], home)
        print(("已采纳：" if args.lcmd == "adopt" else "已驳回：") + x.id)
        return 0
    except L.LessonError as e:
        print(f"quantman lesson：{e}", file=sys.stderr)
        # 取值不对是用法错误（退出码 2，与「找不到对象」同一档）；找不到教训那一处仍按文档说的 1（2026-12-24 终验复验 G-85）
        return 2 if str(e).startswith("status 须是") else 1


def _tools_custom_cmd(args: argparse.Namespace) -> int:
    """quantman tools custom：数据根 tools.d/ 里的声明式工具——能用几个、写错了哪几个（写错的不注册，原因在这里看）。"""
    from . import customtools as ct

    specs, problems = ct.load_specs(_home(args) or data_root())
    if args.json:
        # exe / exe_real 是说明里登记的可执行文件解析结果（调用时核对用），不是给人配的：不进 JSON
        print(json.dumps({"tools": [{k: v for k, v in s.items() if k not in ("script", "exe", "exe_real")}
                                    for s in specs], "problems": problems},
                         ensure_ascii=False, indent=2))
        return 1 if problems else 0
    print(ct.render_cli(specs, problems))
    return 1 if problems else 0


_STACK_NEEDS = {"numpy", "pandas", "pyarrow"}    # 示例行情与研究基准的合成数据都由数值栈生成；只装核心的环境没有这几个


def _stack_missing(what: str, e: ModuleNotFoundError) -> str | None:
    """数值栈没装时给用户的一句话（demo seed 与 bench 共用，两处不会各说各的）；与数值栈无关的缺模块回 None——照旧抛出。

    2026-12-22 净室实测：安装页写着「最省事：pip install quantman」，照做的人在 demo seed 上吃到一段回溯。
    2026-12-23 文档验证（D15-01）：bench 的三个子命令（list / run / report）同样一段回溯、退出码 1——用例清单在模块
    导入处就要 numpy。说清缺什么、按安装形态给命令（源码检出是 pip install -e ".[lab]"，pip 安装是 pip install "quantman[lab]"）。
    """
    if e.name not in _STACK_NEEDS:
        return None
    from .extras import install_hint

    return (f"{what}要数值栈（numpy / pandas / pyarrow），当前环境没有（缺 {e.name}）。\n"
            f"  装上再试：{install_hint('lab')}\n"
            "  只装核心也能用 QuantMan：先 quantman model set 配模型端点，再 quantman research \"你的问题\"；"
            "开源行情另装可选组 open-data（见 docs/data.md）")


def _demo_cmd(args: argparse.Namespace) -> int:
    """quantman demo seed：示例行情 + 示例研究 + 示例教训。"""
    if args.demo_cmd != "seed":
        print("用法：quantman demo seed [--force]", file=sys.stderr)
        return 2
    try:
        from . import demo

        res = demo.seed(_home(args) or data_root(), force=args.force)
    except RuntimeError as e:
        # demo.DemoRefused（数据根里已是真实行情，示例不覆盖）/ demo.DemoFailed（示例的计算脚本没跑成）。
        # 不写 except demo.DemoRefused：上面那句 import 失败时名字 demo 根本没绑上，异常匹配本身就会再抛一个
        # UnboundLocalError（第一版就这样，缺 numpy 的用例当场抓到）
        if type(e).__name__ not in ("DemoRefused", "DemoFailed"):
            raise
        print(str(e), file=sys.stderr)
        return 2
    except ModuleNotFoundError as e:
        why = _stack_missing("示例数据", e)
        if why is None:
            raise
        print(why, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"示例数据：{res['data']}")
    print(f"示例研究：{'新增 ' + str(len(res['studies'])) + ' 份' if res['studies'] else '已存在，未动'}（都在 research/ 下，名字以 demo- 结尾，研报顶部标明是示例）")
    print(f"示例教训：{'新增 ' + str(res['lessons']) + ' 条（待采纳）' if res['lessons'] else '已存在，未动'}")
    if res["studies"]:
        g = res["gate"]
        print(f"示例门禁：通过 {g['pass']} 份、不通过 {g['fail']} 份——由 quantman gate check 的同一套门禁当场算出"
              "（声明在 attestations.json，数字登记在 work/demo.json，裁决见各工作区 work/verdict.json）")
    print(f"打开 dashboard 看看：quantman serve   # 数据根 {res['root']}")
    return 0


def _bench_cmd(args: argparse.Namespace) -> int:
    """quantman bench <list|run|report>：研究基准。"""
    if args.bcmd is None:
        print("用法：quantman bench list | run [--case id …] [--background] | report [--history]", file=sys.stderr)
        return 2
    # 用例清单在模块导入处就要数值栈（合成数据模块 import numpy）：三个子命令都在这里拦——起跑前就点名，
    # 不留半截沙盒，也不让 --background 起一个马上死于回溯的子进程
    try:
        from .bench import cases as C
    except ModuleNotFoundError as e:
        why = _stack_missing("研究基准", e)
        if why is None:
            raise
        print(why, file=sys.stderr)
        return 2
    from .bench import runner as R

    home = _home(args) or data_root()
    if args.bcmd == "list":
        if args.json:
            print(json.dumps([{"id": c.id, "title": c.title, "tests": c.tests, "domain": c.domain, "keys": list(c.schema)}
                              for c in C.CASES], ensure_ascii=False, indent=2))
            return 0
        last = (R.last(home) or {}).get("cases") or []
        got = {x["case"]: x for x in last}
        for c in C.CASES:
            r = got.get(c.id)
            tag = "—" if r is None else ("✓ 全对" if r["all_pass"] else f"✗ {r['passed']}/{r['required']} 键")
            print(f"{tag:<10} {c.id:<22} {c.title}")
            print(f"{'':<10} {'':<22} 考：{c.tests}；答案键：{'、'.join(c.schema)}")
        print("\n跑一轮：quantman bench run（约 7 题 × 几十轮工具调用，用的是你配的模型端点）")
        return 0
    if args.bcmd == "run":
        ids = args.case or []
        unknown = [i for i in ids if i not in {c.id for c in C.CASES}]
        if unknown:        # 起跑前就点名：此前 KeyError 直接一段回溯、退出码 1
            print(f"quantman bench：没有这个用例：{'、'.join(unknown)}（quantman bench list 看有哪些）", file=sys.stderr)
            return 2
        if args.background:
            st = R.start(ids, root=home, max_turns=args.max_turns, timeout_s=args.timeout, provider=args.provider)
            print(f"已在后台启动（pid {st['pid']}）：日志 {st['log']}；进度看 quantman bench report，或 dashboard 的「基准」页")
            return 0
        R.run(ids, root=home, provider=args.provider, max_turns=args.max_turns, timeout_s=args.timeout, force=args.force)
        return 0
    if args.history:
        rows = R.history(home)
        if not rows:
            # 与不带 --history 时同一句话、同一个退出码（文档的约定：bench report「还没有结果」是 1）；
            # 此前带 --history 时什么都不打印、退出码 0（2026-12-24 终验复验 F2-cli-N4）
            if args.json:
                print("[]")
            else:
                print("还没跑过：quantman bench run")
            return 1
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        for r in rows:
            print(f"{r['at']}  {r['passed_cases']}/{r['total_cases']} 题全对  逐键 {r['passed_keys']}/{r['total_keys']}（{r['score_text']}）")
        return 0
    s = R.last(home)
    if s is None:
        print("还没跑过：quantman bench run")
        return 1
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return 0
    print(f"{s['at']}  {s['passed_cases']}/{s['total_cases']} 题全对  逐键 {s['passed_keys']}/{s['total_keys']}（{s['score_text']}）")
    for r in s["cases"]:
        print(f"  {'✓' if r['all_pass'] else '✗'} {r['case']:<22} {r['passed']}/{r['required']} 键  {r['turns'] or '—'} 轮 / {r['seconds']}s"
              + (f"  ⚠ 被{r['rate_limited']}打断" if r.get("rate_limited") else "")
              + ("  ⚠ 模型输出退化（乱码 / 空转收工）" if r.get("degenerate") else "")
              + ("" if r["has_answers"] else "  （没有 answers.json）"))
        for k in r["keys"]:
            if not k["ok"]:
                print(f"      {k['key']}：期望 {k['expected']}，得到 {k['got']}")
        print(f"      {r['workspace']}")
    return 0


def _ctx_cmd(args: argparse.Namespace) -> int:
    """quantman ctx <工作区>：上下文构成（只有长度与次数，没有内容）。"""
    from .ctxstats import render, summarize

    base = _home(args) or data_root()
    t = Path(args.target).expanduser()
    ws = t if t.is_dir() else (base / "research" / args.target)
    if not ws.is_dir() and not t.is_absolute():
        # 工作区名里的 slug 会被截短，按完整任务 id 找会找不到：按前缀匹配，取最近的一个
        cands = sorted(p for p in (base / "research").glob(f"{args.target}*")
                       if p.is_dir() and not p.name.startswith(".")) if (base / "research").is_dir() else []
        ws = cands[-1] if cands else ws
    if not ws.is_dir():
        print(f"quantman ctx：没有这个工作区 {args.target!r}（给 research/ 下的目录名、目录名前缀或路径）", file=sys.stderr)
        return 2
    s = summarize(ws)
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        print(f"{ws}\n{render(s)}")
    return 0


def _lab_cmd(args: argparse.Namespace) -> int:
    """quantman lab <recipe>：在数值解释器里执行配方，结果 JSON 打到 stdout；失败时错误打到 stderr、退出码 1。"""
    from pathlib import Path

    from .lab import LabUnavailable, runtime
    from .lab.__main__ import RECIPES

    if args.recipe not in RECIPES:
        print(f"quantman lab：配方须是 {sorted(RECIPES)} 之一", file=sys.stderr)
        return 2
    try:
        if bool(args.params_json) == bool(args.params_file):
            raise ValueError("--json 与 --params-file 二选一")
        text = Path(args.params_file).read_text(encoding="utf-8") if args.params_file else args.params_json
        params = json.loads(text)
        if not isinstance(params, dict):
            raise ValueError("参数须是 JSON 对象")
    except (ValueError, OSError) as e:
        print(f"quantman lab：参数不对——{e}", file=sys.stderr)
        return 2
    home = _home(args)
    try:
        res = runtime.run(args.recipe, params, cwd=Path(args.cwd or "."), python=args.lab_python,
                          timeout=args.timeout, home=home if home is not None else data_root())
    except LabUnavailable as e:
        print(f"quantman lab：{e}", file=sys.stderr)
        return 1
    print(json.dumps(res.data, ensure_ascii=False, indent=2, default=str))
    if not res.ok:
        # 数值解释器的 124 是「超时被掐」，不是本命令的退出码（本命令恒为 1）——此前写「退出码 124」，与真实退出码对不上
        why = (f"超过 {args.timeout:g}s 没有出结果，数值解释器已终止" if res.returncode == 124
               else f"{res.data.get('error', '未知错误')}（数值解释器退出码 {res.returncode}）")
        print(f"quantman lab：{why}（{res.duration_s}s）；本命令以退出码 1 结束", file=sys.stderr)
        return 1
    return 0


def _lab_via_cli(recipe: str, params: dict, home: Path, *, needs: tuple[str, ...] = (), human_error: bool = False) -> int:
    """命令行里直接跑一个 lab 配方（数据管理用；与 quantman lab 同一条路）。

    ``needs``：配方在数值栈之外还要的库（开源日线的 akshare）——自己的环境没有、finhack 的环境有，就借用 finhack 的。
    ``human_error``：配方因为定义上的问题失败（没有这个数据集、不在数据根里）时，像 ``inspect`` 那样回一句人话与
    退出码 2，不甩一段 ``{"error": …, "type": "LabError"}``——净室实测：空库上 ``data audit --dataset`` 就是这个样子。
    """
    from .lab import LabUnavailable, runtime

    try:
        res = runtime.run(recipe, params, cwd=Path.cwd(), home=home, timeout=3600, needs=needs)
    except LabUnavailable as e:
        print(f"quantman data：{e}", file=sys.stderr)
        return 1
    if getattr(res, "borrowed", False):
        print("quantman data：本环境没有数据源库，这次借用 finhack 的解释器（配置里的 finhack_bin）", file=sys.stderr)
    # 配方抛的是「定义上的问题」（LabError / 参数错；数值解释器只在意外异常时才附 trace）才是人话出口，其余照旧给 JSON
    if (not res.ok and human_error and isinstance(res.data, dict) and res.data.get("error")
            and res.data.get("type") in {"LabError", "UsageError", "ValueError", "KeyError", "FileNotFoundError"}
            and not res.data.get("trace")):
        print(f"quantman data：{res.data['error']}", file=sys.stderr)
        return 2
    print(json.dumps(res.data, ensure_ascii=False, indent=2, default=str))
    return 0 if res.ok else 1


def _job_flags(p: argparse.ArgumentParser, *, new: bool) -> None:
    """quantman data job add / edit 的任务字段。edit 只改给了的项。"""
    from . import datajobs

    if new:
        p.add_argument("--id", required=True, help="任务名：小写字母、数字、连字符（字母或数字开头），如 cn-index-daily")
        p.add_argument("--source", required=True, choices=list(datajobs.SOURCES), help="open 开源日线 / options tushare 期权")
        p.add_argument("--start", required=True, help="起始日期 YYYY-MM-DD（须是真实存在的日期，如 2024-13-40 当场拒绝）")
    else:
        p.add_argument("--source", choices=list(datajobs.SOURCES), help="open 开源日线 / options tushare 期权")
        p.add_argument("--start", help="起始日期 YYYY-MM-DD（须是真实存在的日期）")
    p.add_argument("--title", help="一句话说明")
    p.add_argument("--market", choices=list(datajobs.MARKETS), help="开源日线必填：cn_stock / cn_index / cn_fund / cn_future / hk_stock / us_stock")
    p.add_argument("--codes", help="开源日线必填：逗号分隔，如 000300.SH,000905.SH")
    p.add_argument("--exchanges", help="期权必填：逗号分隔，如 SSE,SZSE")
    p.add_argument("--end", help="YYYY-MM-DD 或 today（缺省 today：每次跑到当天；日期须是真实存在的）")
    p.add_argument("--adjust", choices=list(datajobs.ADJUSTS), help="开源日线可选：qfq / hfq / none（不给按市场缺省）")
    p.add_argument("--cadence", choices=list(datajobs.CADENCES), help="manual 只手动 / daily 每天 / weekly 每周一（缺省 manual）")
    p.add_argument("--at", help="定时任务几点之后算到期（HH:MM，本地时区），如 18:30")
    p.add_argument("--notes", help="备注")
    p.add_argument("--disabled", dest="enabled", action="store_false", default=None,
                   help="建出来就是停用的（或把定时停掉）")
    p.add_argument("--home", help="数据根")
    p.add_argument("--json", action="store_true", help="输出 JSON")


def _job_changes(args: argparse.Namespace) -> dict[str, object]:
    """命令行给了的任务字段（没给的不出现在结果里，edit 才知道哪些不改）。"""
    out: dict[str, object] = {}
    for key in ("title", "source", "market", "start", "end", "adjust", "cadence", "at", "notes"):
        value = getattr(args, key, None)
        if value is not None:
            out[key] = value
    for key in ("codes", "exchanges"):
        value = getattr(args, key, None)
        if value:
            out[key] = [x.strip() for x in str(value).replace("，", ",").split(",") if x.strip()]
    if getattr(args, "enabled", None) is not None:
        out["enabled"] = bool(args.enabled)
    return out


def _job_summary(job: dict) -> str:
    """一个任务的概况：下什么、下到哪、多久下一次、开着没有、最近一次怎么样。"""
    what = (f"开源日线 {job.get('market')}：{'、'.join(job.get('codes') or [])}" if job.get("source") == "open"
            else f"tushare 期权：{'、'.join(job.get('exchanges') or [])}")
    when = "只在手动时跑" if job.get("cadence", "manual") == "manual" else f"{job['cadence']} {job['at']} 之后"
    state = "开着" if job.get("enabled", True) else "停用"
    lines = [f"{job['id']}  {job.get('title') or ''}".rstrip(),
             f"  {what}  {job.get('start')} → {job.get('end', 'today')}  ｜ {when} ｜ {state}"]
    if job.get("next_due"):
        lines.append(f"  下次到期：{job['next_due']}")
    last = job.get("last")
    if last:
        lines.append(f"  最近一次：{last.get('status')}  结束于 {last.get('finished')}  {_rows_text(last)}"
                     f"  已是最新 {last.get('up_to_date', 0)} 个  {last.get('trigger')}{_run_notes(last)}")
        if last.get("error"):
            lines.append(f"  原因：{str(last['error'])[:200]}")
    else:
        lines.append("  还没跑过")
    return "\n".join(lines)


def _rows_text(rec: dict, width: int = 0) -> str:
    """运行记录里的行数怎么说：「新增」是落盘去重后库里真实多出来的行数；整段重拉（--full / 补历史）分清「重拉 N 行，新增 M 行」——
    此前记的、说的都是拉到的行数，`--full` 重拉报「新增 4353 行」而库里一行没多。"""
    if rec.get("refetch"):
        return f"重拉 {rec.get('fetched', rec.get('rows', 0))} 行，新增 {rec.get('rows', 0)} 行"
    return f"新增 {rec.get('rows', 0):>{width}} 行"


def _run_notes(rec: dict) -> str:
    """补历史的代码、整库替换了示例行情：文本里带一句（此前前者不显示、后者整个数据根里没有一个字）。"""
    out = ""
    backfilled = [str(p.get("code")) for p in rec.get("per_code") or [] if isinstance(p, dict) and p.get("backfill")]
    if backfilled:
        out += f"  补历史 {len(backfilled)} 个代码（{'、'.join(backfilled[:5])}{'…' if len(backfilled) > 5 else ''}）"
    replaced = rec.get("replaced_synthetic")
    if isinstance(replaced, dict):
        out += f"  库里原是示例行情，已整库替换（{replaced.get('files', 0)} 个分片）"
    return out


def _run_line(rec: dict) -> str:
    line = (f"{rec.get('finished', '?')}  {str(rec.get('status')):<8} {str(rec.get('trigger')):<9} "
            f"{_rows_text(rec, width=7)}  用时 {rec.get('seconds', 0)} 秒{_run_notes(rec)}")
    return line + (f"  {str(rec['error'])[:160]}" if rec.get("error") else "")


def _data_job_cmd(args: argparse.Namespace) -> int:
    """quantman data job：数据下载任务的增删改查与运行。任何定义上的问题都报原因、退出码 2，不动文件。"""
    if getattr(args, "jcmd", None) is None:
        # 不带子命令时 argparse 的原文是「the following arguments are required: jcmd」——与 quantman data / files 同一句人话
        # （2026-12-24 终验复验 G-88）
        print("用法：quantman data job <子命令>：add / list / show / edit / enable / disable / remove / run / history"
              "（quantman data job --help 看各个的参数）", file=sys.stderr)
        return 2
    from . import datajobs

    home = _home(args) or data_root()

    def one(job_id: str) -> dict:
        return next(j for j in datajobs.list_jobs(home) if j.get("id") == job_id)

    def emit(rec: object) -> None:
        print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))

    try:
        if args.jcmd == "add":
            job = datajobs.add(home, {"id": args.id, **_job_changes(args)})
            if args.json:
                emit(one(job["id"]))
            else:
                print(f"已建任务\n{_job_summary(one(job['id']))}")
        elif args.jcmd == "list":
            jobs = datajobs.list_jobs(home)
            if args.json:
                emit(jobs)
            else:
                print("\n\n".join(_job_summary(j) if not j.get("broken") else f"{j['id']}  任务文件坏了：{j['broken']}"
                                  for j in jobs) or "还没有任务：quantman data job add …")
        elif args.jcmd == "show":
            job = next((j for j in datajobs.list_jobs(home) if j.get("id") == args.id), {})
            if args.json:
                emit({"job": job or datajobs.load(home, args.id), "history": datajobs.history(home, args.id, limit=10)})
            else:
                print(_job_summary(job or {**datajobs.load(home, args.id), "last": datajobs.last_record(home, args.id)}))
                for rec in datajobs.history(home, args.id, limit=10):
                    print("  " + _run_line(rec))
        elif args.jcmd == "edit":
            job = datajobs.edit(home, args.id, _job_changes(args))
            print(f"已改\n{_job_summary(one(job['id']))}")
        elif args.jcmd in ("enable", "disable"):
            datajobs.edit(home, args.id, {"enabled": args.jcmd == "enable"})
            print(f"{args.id}：定时已{'打开' if args.jcmd == 'enable' else '停掉（还能手动跑）'}")
        elif args.jcmd == "remove":
            datajobs.remove(home, args.id)
            print(f"已删任务 {args.id}（已下载的数据没动）")
        elif args.jcmd == "run":
            if bool(args.due) == bool(args.id):
                print("quantman data job run：给一个任务名，或用 --due 跑所有到期的（二选一）", file=sys.stderr)
                return 2
            if args.due and args.full:
                print("quantman data job run：--full（从头重拉）只对一个任务有意义，不能和 --due 一起用", file=sys.stderr)
                return 2
            if args.due:
                done = datajobs.run_due(home, trigger="cli", timeout=args.timeout)
                if args.json:
                    emit(done)
                else:
                    for rec in done:
                        print(_run_line(rec))
                    print(f"跑了 {len(done)} 个到期的任务")
                return 1 if any(r["status"] == "failed" for r in done) else 0
            rec = datajobs.run(home, str(args.id), trigger="manual", full=args.full, timeout=args.timeout)
            if args.json:
                emit(rec)
            else:
                print(f"{args.id}：{rec['status']}  {_rows_text(rec)}  已是最新 {rec.get('up_to_date', 0)} 个  "
                      f"用时 {rec.get('seconds')} 秒{_run_notes(rec)}")
                for err in rec.get("errors") or []:
                    print(f"  {err.get('code', '?')}：{str(err.get('error'))[:200]}")
                if rec.get("error"):
                    print(f"  原因：{str(rec['error'])[:300]}")
            return 1 if rec["status"] == "failed" else 0
        else:  # history
            rows = datajobs.history(home, args.id, limit=max(1, args.limit))
            if args.json:
                emit(rows)
            else:
                print("\n".join(_run_line(rec) for rec in rows) or "还没跑过")
        return 0
    except StopIteration:
        print(f"quantman data job：没有任务 {getattr(args, 'id', '')}", file=sys.stderr)
        return 2
    except datajobs.JobError as e:
        print(f"quantman data job：{e}", file=sys.stderr)
        return 2


def _human(n: object) -> str:
    try:
        size = float(n)            # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


KIND_NAMES = {"open": "开源日线", "options": "期权行情", "file": "用户文件", "cache": "缓存", "hub": "数据中枢（只读）"}
# 这几条只读命令在数据根不存在时必须报错而不是把目录建出来（数值栈那边的配方会 mkdir）
_DATA_READ_ONLY = ("catalog", "inspect", "open-status", "options-status")   # inspect 也会经数值栈把目录建出来（2026-12-24 终验复验 F2-cli-N3）



def _dataset_line(d: dict) -> list[str]:
    rng = d.get("range")
    kind_name = "示例行情（合成数据）" if d.get("synthetic") else KIND_NAMES.get(str(d.get('kind')), str(d.get('kind')))
    lines = [f"{d['id']}  {kind_name}"
             f"  {str(d.get('rows') if d.get('rows') is not None else '—'):>10} 行"
             + (f"  {d.get('codes')} 个代码" if d.get("codes") is not None else "")
             + (f"  {rng[0]} ~ {rng[1]}" if rng else "")
             + (f"  {_human(d.get('size'))}" if d.get("size") is not None else "")
             + (f"  更新 {str(d.get('updated'))[:16].replace('T', ' ')}" if d.get("updated") else "")]
    if d.get("stale_codes"):
        lines.append(f"    掉队 {d['stale_codes']} 个代码（{d.get('stale_rule')}）：{'、'.join(d.get('stale_examples') or [])}")
    if d.get("by_exchange"):
        lines.append("    按交易所：" + "、".join(f"{k} {v}" for k, v in d["by_exchange"].items()))
    parts = []
    for freq, label in (("1d", "日线"), ("1m", "分钟线")):
        m = (d.get("freqs") or {}).get(freq) or {}
        years = m.get("years")
        if not m:
            continue
        csv_years = m.get("per_code_csv_years")
        parts.append(f"{label} {years[0]}–{years[1]}（{m.get('files')} 片）" if years
                     else (f"{label} 按代码的目录 {m.get('per_code_csv')} 个（{csv_years[0]}–{csv_years[1]}）" if csv_years
                           else f"{label} 没有分片"))
    if parts:
        lines.append("    " + "；".join(parts))
    if d.get("tables") is not None:
        lines.append(f"    {d['tables']} 张基础表（行数在 quantman data inspect hub:tables 时现数）")
    if d.get("sample_note"):
        lines.append(f"    {d['sample_note']}")
    if d.get("audit_note"):
        lines.append(f"    体检不了：{d['audit_note']}")
    if d.get("note"):
        lines.append(f"    {d['note']}")
    return lines


def _data_catalog_cmd(args: argparse.Namespace) -> int:
    """quantman data catalog / inspect / remove / restore / trash。"""
    from . import datasets

    home = _home(args) or data_root()

    def emit(rec: object) -> None:
        print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))

    try:
        if args.dcmd == "catalog":
            rec = datasets.catalog(home)
            if args.json:
                emit(rec)
            else:
                if not rec.get("available", True):
                    print(f"数据集这一段看不了：{rec.get('reason')}")
                ds = rec.get("datasets") or []
                print(f"数据集 {len(ds)} 个（{rec.get('data_root', '')}）：")
                for d in ds:
                    print("\n".join(_dataset_line(d)))
                if not ds:
                    print("  （还没有数据：quantman data job add 建一个下载任务，或把 CSV / parquet 放进数据根的 data/）")
                for err in rec.get("errors") or []:
                    print(f"  读不了：{err.get('path')} — {err.get('error')}")
                jobs = rec.get("jobs") or []
                print(f"\n下载任务 {len(jobs)} 个：")
                for j in jobs:
                    print("  " + (f"{j['id']}  任务文件坏了：{j['broken']}" if j.get("broken") else _job_summary(j).replace("\n", "\n  ")))
                if not jobs:
                    print("  （还没有）")
                items = rec.get("trash") or []
                print(f"\n回收站 {len(items)} 条（quantman data trash 看）：")
                for it in items[:5]:
                    print(f"  {it['id']}  {it['original']}  {_human(it.get('size'))}  {it.get('deleted_at')}")
            return 0
        if args.dcmd == "inspect":
            rec = datasets.detail(home, args.id, rows=args.rows)
            if args.json:
                emit(rec)
            else:
                d = rec["dataset"]
                print("\n".join(_dataset_line(d)))
                if rec.get("note"):
                    print(rec["note"])
                if rec.get("tables") is not None:
                    tables = rec["tables"]
                    print(f"基础表 {len(tables)} 张（行数留空＝这次没数出来，不是 0 行）：")
                    for t in tables:
                        print(f"  {t['name']}  {t['rows'] if t.get('rows') is not None else '—'} 行  {t['cols']} 列  {t.get('desc') or ''}")
                if d.get("columns"):
                    print(f"列：{'、'.join(d.get('columns') or [])}")
                nulls = rec.get("nulls") or {}
                if nulls:
                    print("空值比例：" + "、".join(f"{k} {v:.0%}" for k, v in nulls.items()))
                head = rec.get("head") or []
                cols = [c for c in (head[0].keys() if head else [])][:10]
                if head:
                    print(f"前 {len(head)} 行（最多显示 10 列）：")
                    # 单元格不再截到 18 个字符：零点的时间戳在样例里已只留日期，带时分秒的 19 位完整显示，不再少一位
                    for row in head:
                        print("  " + " | ".join(str(row.get(c))[:26] for c in cols))
                per = rec.get("per_code") or []
                if per:
                    scope = "最新一年，掉队的在前，最多列 300 个" if d.get("kind") == "hub" else f"共 {len(per)} 个，掉队的在前，最多列 12 个"
                    print(f"逐代码覆盖（{scope}）：")
                    for r in per[:12]:
                        print(f"  {r['code']}  {r['first']} ~ {r['last']}  {r['rows']} 行")
            return 0
        if args.dcmd == "remove":

            rec = datasets.remove(home, args.id)
            print(f"已把 {args.id} 移进回收站（{_human(rec.get('size'))}）。恢复：quantman data restore {rec['id']}")
            return 0
        if args.dcmd == "restore":
            back = datasets.restore(home, args.id)
            print(f"已恢复到 {back}")
            return 0
        items = datasets.trash_items(home)
        if args.json:
            emit(items)
        else:
            for it in items:
                print(f"{it['id']}  {it['original']}  {_human(it.get('size'))}  {it.get('deleted_at')}")
            if not items:
                print("回收站是空的")
        return 0
    except datasets.DatasetError as e:
        print(f"quantman data：{e}", file=sys.stderr)
        return 2


def _files_cmd(args: argparse.Namespace) -> int:
    """quantman files：全局文件的检索、占用、删除（进回收站）、恢复、导入数据区。"""
    from . import fileindex

    home = _home(args) or data_root()
    if args.fcmd is None:      # 此前一路落到取 args.json 的分支，AttributeError 一段回溯
        print("用法：quantman files list | usage | delete --item <区域> <路径> | restore <编号> | purge <编号> | trash |"
              " import <文件>（quantman files --help 看各个的参数）", file=sys.stderr)
        return 2

    def emit(rec: object) -> None:
        print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))

    try:
        if args.fcmd == "list":
            if args.limit < 1:
                print(f"quantman files：--limit 要是正整数（给了 {args.limit}）", file=sys.stderr)
                return 2
            rec = fileindex.list_files(home, area=args.area, q=args.q, ext=args.ext, ws=args.ws, limit=args.limit,
                                       offset=args.offset, sort=args.sort)
            if args.json:
                emit(rec)
            else:
                for e in rec["items"]:
                    tag = "" if e["deletable"] else f"（不可删：{e['why']}）"
                    print(f"[{fileindex.AREAS[e['area']]['label']}] {e['path']}  {_human(e['size'])}  "
                          f"{e['mtime'][:16].replace('T', ' ')}{tag}")
                tail = f"共 {rec['total']} 条，显示 {len(rec['items'])} 条（从第 {rec['offset'] + 1} 条起）"
                if rec["truncated"]:
                    tail += f"；这些区域文件太多没列全：{'、'.join(rec['truncated'])}"
                print(tail)
            return 0
        if args.fcmd == "usage":
            rec = fileindex.usage(home, top=args.top)
            if args.json:
                emit(rec)
            else:
                for a in rec["areas"].values():
                    print(f"{a['label']:<6} {a['files']:>6} 个文件  {_human(a['bytes']):>10}" + ("（没列全）" if a["truncated"] else ""))
                if rec["biggest_workspaces"]:
                    print("最大的工作区 / 会话：" + "、".join(f"{w['ws'][:40]}（{_human(w['bytes'])}）" for w in rec["biggest_workspaces"][:5]))
                if rec["biggest_files"]:
                    print("最大的文件：" + "、".join(f"{f['path'][-60:]}（{_human(f['size'])}）" for f in rec["biggest_files"][:5]))
            return 0
        if args.fcmd == "delete":
            rec = fileindex.delete(home, [{"area": a, "path": p} for a, p in args.item])
            if args.json:
                emit(rec)
            else:
                for m in rec["moved"]:
                    print(f"已移进回收站：[{m['area']}] {m['path']}  恢复：quantman files restore {m['trash']}")
                for r in rec["refused"]:
                    print(f"没删：[{r['area']}] {r['path']} — {r['reason']}")
            return 1 if rec["refused"] else 0
        if args.fcmd == "restore":
            print(f"已恢复到 {fileindex.restore(home, args.id)}")
            return 0
        if args.fcmd == "purge":
            # 条目不存在就直说：此前不存在的条目也「预演会真的删掉」，exit 0
            row = next((it for it in fileindex.trash_list(home) if it["id"] == args.id), None)
            if row is None:
                print(f"quantman files：回收站里没有这个条目：{args.id}（quantman files trash 看有哪些）", file=sys.stderr)
                return 2
            if not args.yes and not row.get("legacy"):     # 旧式条目本来就清不掉：交给 purge 报错，别预演
                print(f"（预演）会真的删掉回收站条目 {args.id}（{row.get('original')}，{_human(row.get('size'))}），不可恢复；"
                      "确认就加 --yes")
                return 0
            print(f"已删掉 {args.id}，腾出 {_human(fileindex.purge(home, args.id))}")
            return 0
        if args.fcmd == "import":
            src = Path(args.file).expanduser()
            if not src.is_file():
                print(f"quantman files：没有这个文件：{args.file}", file=sys.stderr)
                return 2
            rec = fileindex.upload(home, args.name or src.name, src.read_bytes())
            if args.json:
                emit(rec)
            else:
                ext = Path(rec["path"]).suffix.lower()
                tail = (f"；数据集目录里会多一条 file:{rec['path']}" if ext in fileindex.CATALOG_FORMATS
                        else f"；{ext or '无扩展名'} 不是 CSV / TSV / parquet，不会出现在数据集总目录里"
                             "（要能 inspect / audit，转成 CSV 或 parquet 再 import）")
                print(f"已放进数据区：data/{rec['path']}（{_human(rec['size'])}）{tail}")
            return 0
        rows = fileindex.trash_list(home)
        if args.json:
            emit(rows)
        else:
            for it in rows:
                note = "（旧式：整次研究，要捞回就手工挪回 research/）" if it.get("legacy") else ""
                print(f"{it['id']}  {it['original']}  {_human(it.get('size'))}  {it.get('deleted_at') or '—'}{note}")
            if not rows:
                print("回收站是空的")
        return 0
    except fileindex.FileError as e:
        print(f"quantman files：{e}", file=sys.stderr)
        return 2


def _data_cmd(args: argparse.Namespace) -> int:
    """quantman data：期权行情采集 / 导入 / 现状（都经数值解释器执行）。"""
    home = _home(args) or data_root()
    if args.dcmd is None:      # 此前一路落到取 tushare_conf 的分支，AttributeError 一段回溯
        print("用法：quantman data <子命令>：catalog / inspect / audit / remove / restore / trash / fetch-open / open-status /"
              " fetch-options / import-options / options-status / job …（quantman data --help 看各个的参数）", file=sys.stderr)
        return 2
    if args.dcmd == "job":
        return _data_job_cmd(args)
    if args.dcmd in _DATA_READ_ONLY and not home.is_dir():
        # 只读命令不建目录：此前 catalog / open-status / options-status 会顺手把数据根建出来（2026-12-22 净室实测）
        print(f"quantman data：数据根还不存在：{home}——先 quantman init（只读命令不替你建目录）", file=sys.stderr)
        return 2
    if getattr(args, "dataset", None):
        return _lab_via_cli("datasets", {"action": "audit", "id": args.dataset}, home, human_error=True)
    if args.dcmd in ("catalog", "inspect", "remove", "restore", "trash"):
        return _data_catalog_cmd(args)
    if args.dcmd == "open-status":
        return _lab_via_cli("open-data", {"action": "catalog"}, home)
    if args.dcmd == "fetch-open":
        params_open: dict = {"action": "fetch", "market": args.market,
                             "codes": [c.strip() for c in args.codes.split(",") if c.strip()], "start": args.start}
        if args.end:
            params_open["end"] = args.end
        if args.adjust:
            params_open["adjust"] = args.adjust
        return _lab_via_cli("open-data", params_open, home, needs=("akshare",))
    if args.dcmd == "audit":
        params_au: dict = {"action": "audit", "source": args.source or "panel"}
        if args.file:
            params_au["file"] = args.file
        if getattr(args, "start", None):
            params_au["start"] = args.start
        if getattr(args, "end", None):
            params_au["end"] = args.end
        return _lab_via_cli("market-data", params_au, home)
    if args.dcmd == "options-status":
        params: dict = {"action": "status"}
    elif args.dcmd == "import-options":
        params = {"action": "import", "file": args.file, "kind": args.kind, "exchange": args.exchange}
    else:
        conf = args.tushare_conf
        if not conf and not (os.environ.get("TUSHARE_TOKEN") or os.environ.get("QUANTMAN_TUSHARE_CONF")):
            from .bootstrap import read_config

            whole = read_config(home, whole=True)
            conf = str(read_config(home).get("tushare_conf") or (whole.get("tushare_conf") if isinstance(whole, dict) else "")
                        or "").strip()
        env_extra = {"QUANTMAN_TUSHARE_CONF": conf} if conf else {}
        params = {"action": "fetch", "exchanges": [x.strip().upper() for x in args.exchanges.split(",") if x.strip()],
                  "start": args.start, "pause_s": args.pause}
        if args.end:
            params["end"] = args.end
        from pathlib import Path

        from .lab import LabUnavailable, runtime

        try:
            res = runtime.run("options", params, cwd=Path.cwd(), timeout=args.timeout, home=home, env_extra=env_extra)
        except LabUnavailable as e:
            print(f"quantman data：{e}", file=sys.stderr)
            return 1
        print(json.dumps(res.data, ensure_ascii=False, indent=2, default=str))
        return 0 if res.ok else 1
    from pathlib import Path

    from .lab import LabUnavailable, runtime

    try:
        res = runtime.run("options", params, cwd=Path.cwd(), timeout=max(args.timeout, 3600.0) if hasattr(args, "timeout")
                          else 3600.0, home=home)
    except LabUnavailable as e:
        print(f"quantman data：{e}", file=sys.stderr)
        return 1
    print(json.dumps(res.data, ensure_ascii=False, indent=2, default=str))
    return 0 if res.ok else 1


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
        exe = fh.finhack_bin(finhack_bin, root)   # 没显式给就读这个数据根的配置：容器里 finhack 不在 PATH 上
    except fh.FinhackError as e:
        # 找不到 finhack / 没建 finhack 项目是「环境没到位」，按约定退出码 2（守卫拒绝执行才是 1）
        print(f"quantman finhack：{e}", file=sys.stderr)
        return 2
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "FINHACK_RULE_MODE")
           if k in os.environ}
    env.update(fh.NO_BYTECODE_ENV)   # finhack 源码树只读：不落字节码缓存
    env.setdefault("FINHACK_RULE_MODE", fh.DEFAULT_RULE_MODE)
    cmd = [exe, *argv]
    runs = Path.cwd() / fh.RUNS_DIR if (Path.cwd() / "work").is_dir() else None
    if runs is None:
        # 运行记录只落在研究工作区（当前目录下有 work/）；在别处执行此前一声不响地不留记录（文档逐项验证 D9-01）
        print("[QuantMan] 当前目录不是研究工作区（下面没有 work/）：这次执行不留运行记录——"
              "在研究工作区目录下执行才会写 work/finhack_runs/", file=sys.stderr)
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


def _engine_passthrough(root: Path | None, rest: list[str]) -> int:
    """引擎透传：引擎数据根指向 QuantMan 的 engine_home，其余原样。exec 后不返回。"""
    from .engine import pair

    env = dict(os.environ)
    home = Path(root) if root is not None else data_root()
    engine_home = home / "engine_home"
    if engine_home.is_dir():
        env.update(pair("HOME", str(engine_home)))
    cmd = [*resolve_engine_bin(), *_strip_dd(rest)]
    try:
        os.execvpe(cmd[0], cmd, env)
    except OSError as e:  # pragma: no cover — exec 失败才会到这里
        print(f"quantman helmopc：无法执行 {cmd[0]}：{e}", file=sys.stderr)
        return 1
    return 0  # pragma: no cover


def _gate_verdict(rdir: Path, *, numbers: bool = True, as_json: bool = False,
                  diagnostics: bool = False) -> tuple[int, str]:
    """对一个研究工作区跑门禁，返回 (退出码, 裁决文本)。退出码：0 通过 / 1 不通过 / 2 目录不存在。

    ``diagnostics=True``：附上警告级诊断（非因果写法 / warm-up 敏感性 / 研究声明）——不参与裁决，
    只是把「已检查过什么」显出来；记号 ``[!]`` 是提醒、``[‼]`` 是关系不满足的风险（页面上标红）。
    """
    from . import finhack as fh
    from . import gates

    try:
        results: dict[str, dict] = {}
        if numbers:
            for run in gates.load_runs(rdir):
                saved = run.get("saved_result")
                if saved and gates._is_backtest(run) and saved not in results:
                    try:
                        results[saved] = fh.read_backtest_result(saved)
                    except fh.FinhackError:
                        pass  # 留空：数字门会点名「未能读取」，fail-closed
        res = gates.check(rdir, results, numbers=numbers, diagnostics=diagnostics)
    except FileNotFoundError as e:
        return 2, f"quantman gate：{e}"
    return (0 if gates.passed(res) else 1), (gates.to_json(res) if as_json else gates.render(res))


def _gate_dir(rdir: Path, *, as_json: bool, numbers: bool = True, diagnostics: bool = False) -> int:
    """跑门禁并打印；退出码即裁决（目录不存在为用法错误 2）。"""
    code, text = _gate_verdict(rdir, numbers=numbers, as_json=as_json, diagnostics=diagnostics)
    print(text, file=sys.stderr if code == 2 else sys.stdout)
    return code


def _gate_check(args: argparse.Namespace) -> int:
    if args.gcmd in ("verify", "seal"):
        from . import evidence

        ws = Path(args.research_dir).expanduser()
        if not ws.is_dir():      # 与 check 同口径：此前 seal 对不存在的目录也「已封存」、退出码 0，还把目录建了出来
            print(f"quantman gate：研究目录不存在：{ws}", file=sys.stderr)
            return 2
        if args.gcmd == "seal":
            snap = evidence.seal(ws)
            n = len(snap["files"])
            print(json.dumps(snap, ensure_ascii=False, indent=2) if args.json else
                  f"已封存 {n} 个证据文件、{len(snap['data'])} 个数据文件的指纹（{snap['sealed_at']}）→ {ws / 'work' / 'verdict.json'}")
            return 0
        res = evidence.verify(ws)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(evidence.render(res))
        return 2 if res["unsealed"] else (0 if res["ok"] else 1)
    if args.gcmd != "check":
        print("用法：quantman gate check <研究工作区> | verify <研究工作区> | seal <研究工作区>", file=sys.stderr)
        return 2
    return _gate_dir(Path(args.research_dir).expanduser(), as_json=args.json, numbers=not args.no_numbers,
                     diagnostics=getattr(args, "diagnostics", False))


GATE_FEEDBACK = (
    "【研究门禁未通过】`quantman gate check` 的逐门结果如下：\n\n{verdict}\n\n"
    "请逐条处理：缺声明补声明、缺运行记录就经 QuantMan 的工具重跑；数字追不到来源就回查结果文件"
    "（追不到的用反引号包住并写明「未能溯源」），不要改数字凑门禁。处理后重跑 `quantman gate check .`，"
    "直到退出码 0；确实做不到的，如实写明卡在哪道门、为什么，再给出最终结论。")


_LAUNCH_FIELDS = {"yolo": bool, "resume": bool, "max_turns": int, "attempts": int, "timeout": float,
                  "provider": str, "note": str}


def _apply_launch_request(args: argparse.Namespace) -> str | None:
    """``--request``：下发端（网页 / MCP）把任务 id 与参数写成一份请求文件，命令行只带这一个路径。

    用户写的补充要求因此不进命令行参数（同机其他人 ``ps`` 看不到），以连字符开头的值也到不了参数解析那一步。
    文件虽是本机写的，读出来的东西照样按外来数据对待：键与类型逐项核对，不对就拒。
    """
    from pathlib import Path

    try:
        spec = json.loads(Path(args.request).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return f"quantman task：读不出下发请求文件 {args.request}（{type(e).__name__}）"
    if not isinstance(spec, dict) or not isinstance(spec.get("task_id"), str) or not spec["task_id"]:
        return "quantman task：下发请求文件里没有 task_id"
    unknown = sorted(set(spec) - {"task_id", *_LAUNCH_FIELDS})
    if unknown:
        return f"quantman task：下发请求文件里有不认识的键：{'、'.join(unknown)}"
    for key, kind in _LAUNCH_FIELDS.items():
        if key not in spec:
            continue
        v = spec[key]
        ok = (isinstance(v, bool) if kind is bool else
              isinstance(v, int) and not isinstance(v, bool) if kind is int else
              isinstance(v, (int, float)) and not isinstance(v, bool) if kind is float else
              isinstance(v, str))
        if not ok:
            return f"quantman task：下发请求文件里 {key} 的类型不对（应为 {kind.__name__}）"
    if args.id and args.id != spec["task_id"]:
        return f"quantman task：命令行给的任务 id（{args.id!r}）与请求文件里的（{spec['task_id']!r}）不一致"
    args.id = spec["task_id"]
    for key in _LAUNCH_FIELDS:
        if key in spec:
            setattr(args, key, spec[key])
    return None


def _task_cmd(args: argparse.Namespace) -> int:
    """task list / show / run。

    run 的退出码：研究失败取研究退出码；gate=required 的任务以门禁裁决收口——未通过且还有次数时，
    把逐门结果回灌给同一个会话续跑（模型说做完了不算做完）。
    """
    from . import tasks as tk

    if args.kcmd is None:
        print("用法：quantman task list | show <id> | run <id> [--yolo …]", file=sys.stderr)
        return 2
    # 写错的任务书不加载、也不拖垮整个任务库：原因在这里点名（研究列表、下发接口同理）
    tasks = tk.load_tasks(_home(args))
    problems = tk.task_problems(_home(args))
    if args.kcmd == "run" and getattr(args, "request", None) is not None:
        if not args.request:               # 光一个 --request：路径在下发端给的环境变量里
            from .launcher import LAUNCH_REQUEST_ENV

            args.request = (os.environ.get(LAUNCH_REQUEST_ENV) or "").strip()
            if not args.request:
                print(f"quantman task：--request 没带值，环境变量 {LAUNCH_REQUEST_ENV} 也是空的", file=sys.stderr)
                return 2
        wrong = _apply_launch_request(args)
        if wrong is not None:
            print(wrong, file=sys.stderr)
            return 2
        if not args.id:
            print("quantman task：run 要么给任务 id，要么给 --request 文件", file=sys.stderr)
            return 2
    if args.kcmd == "list":
        track = str(getattr(args, "track", "") or "").strip()
        want = str(getattr(args, "data", "") or "").strip()
        if want not in ("", "open"):
            print(f"quantman task：--data 只认 open（有开源行情就能跑的任务），没有 {want!r}", file=sys.stderr)
            return 2
        if getattr(args, "no_finhack", False):
            tasks = [t for t in tasks if not t.needs_finhack]
        if want == "open":
            tasks = [t for t in tasks if t.open_data_ready]
        if track:
            if track != "beginner":
                print(f"quantman task：没有路径 {track!r}（目前只有 beginner）", file=sys.stderr)
                return 2
            tasks = [t for t in tasks if t.beginner]
        filtered = bool(want or track or getattr(args, "no_finhack", False))
        if not tasks:
            # 库里仅有的一份 / 几份任务书都写错了也是「空」：这里不提前收口，下面把写错的文件与原因点名——
            # 只说「任务库为空」会让人去重装内置任务，不知道是自己写的那份没加载（2026-12-22 文档验证 D10-06）
            why = ("没有符合筛选的任务" if filtered
                   else "任务库为空：`quantman init` 会安装内置任务（packs/tasks/），也可在数据根 tasks/ 下自己写。")
            print(why, file=sys.stderr)
        for t in tasks:
            print(t.summary())
        if not filtered and tasks:
            # 没加任何筛选：给全景——几个现在就能跑、其余的卡在什么数据 / 环境上
            print()
            print("\n".join(tk.data_summary(tasks)))
        if problems:
            print(f"\n{len(problems)} 份任务书写错了，没有加载（其余任务不受影响；改好后再跑）：", file=sys.stderr)
            for p in problems:
                print(f"✗ {p}", file=sys.stderr)
            return 1
        return 0 if tasks else 1
    if args.kcmd == "run" and args.id:        # 没有 id 的用法错误交给下面按原样说明（退出码 2）
        # 同一任务同时只许一份：命令行、网页、MCP 三条下发路最后都走到这里，锁加在这里才三条路都管得住。
        # 此前下发器只看得到自己起的记录，命令行 task run 在跑时网页 / MCP 照样能再起一份（2026-12-22 净室实测）。
        from . import tasklock

        try:
            with tasklock.hold(_home(args) or data_root(), args.id):
                return _task_show_or_run(args, tasks, problems)
        except tasklock.Busy as e:
            print(f"quantman task：{e}——等它结束、取消它，或稍后 --resume", file=sys.stderr)
            return 6
    return _task_show_or_run(args, tasks, problems)


def _task_show_or_run(args: argparse.Namespace, tasks: list, problems: list) -> int:
    """task show / run 的主体。run 走到这里时已经持有该任务的运行锁（见 tasklock）。"""
    if args.id is None:      # run 既没给 id 也没给 --request：此前报「没有任务 None」
        print("用法：quantman task run <任务 id> [--yolo] …，或 --request <下发端写的请求文件>（任务 id 在文件里）",
              file=sys.stderr)
        return 2
    task = next((t for t in tasks if t.id == args.id), None)
    if task is None:
        print(f"quantman task：没有任务 {args.id!r}（`quantman task list` 看有哪些"
              + (f"；另有 {len(problems)} 份写错的任务书没有加载，原因见 `quantman task list`" if problems else "")
              + "）", file=sys.stderr)
        return 2
    if args.kcmd == "show":
        print(task.body)
        return 0
    from . import lessons as lessons_mod
    from . import pool as pool_mod
    from . import steer as steer_mod
    from .agent import missing_endpoint, new_workspace, research
    from .ctxstats import usage_so_far

    root = _home(args)
    base = root if root is not None else data_root()

    def _no_endpoint() -> str:
        """没配端点就不起引擎（判法与 quantman research 同一处）。端点池里有端点时按池走，不看缺省端点；fake 引擎不需要。"""
        if (args.provider or "").lower() == "fake" or pool_mod.endpoints(base):
            return ""
        return missing_endpoint(base, args.provider)

    sid = str(uuid.uuid4())
    idea = task.body
    attempt = 1
    resume: str | None = None
    note = (getattr(args, "note", "") or "").strip()
    # 最多跑几轮：命令行给了听命令行；否则任务书的 budget.max_resumes；都没有沿用缺省 2 轮
    attempts = (max(1, args.attempts) if args.attempts
                else (task.max_resumes + 1 if task.max_resumes else 2))
    if args.resume:
        # 接着上一次的会话继续：required 任务先看已有产物过不过门禁，不过就把结果回灌
        cands = ([Path(args.workspace).expanduser()] if args.workspace
                 else [p for p in sorted((base / "research").glob(f"*-{task.id}"))
                       if (p / "work" / "session.json").is_file()]
                 if (base / "research").is_dir() else [])
        if not cands or not (cands[-1] / "work" / "session.json").is_file():
            print(f"quantman task：没有任务 {task.id!r} 的可续跑工作区（先跑一次，或用 --workspace 指定）",
                  file=sys.stderr)
            return 2
        ws = cands[-1]
        sid = json.loads((ws / "work" / "session.json").read_text(encoding="utf-8"))["session_id"]
        resume = sid
        print(f"[续跑] 工作区 {ws}（会话 {sid}）")
        ask = _read_ask(ws)
        verdict = ""
        if task.gate == "required":
            # 带上警告级诊断：研究声明（尝试次数 / 模型 / 知识截止日）缺失时，趁回灌这一轮让研究员补齐
            code, verdict = _gate_verdict(ws, diagnostics=True)
            if code != 2:
                _record_verdict(ws, code, verdict)
            print("[门禁] 先看上一轮的产物过不过门禁：\n" + verdict)
            if code == 0:
                return 0
            if code == 2:
                return 1
            idea = GATE_FEEDBACK.format(verdict=verdict)
        else:
            idea = "继续完成下面的任务（上一轮没有收尾）。先检查工作区里已有的产物，补齐缺的，再给出最终结论：\n\n" + task.body
        if note:
            feedback = GATE_FEEDBACK.format(verdict=verdict) + "\n\n" if task.gate == "required" else ""
            if ask and not ask.get("answered"):
                # 这是在回答研究员上一轮留下的问题（work/ASK.md）：把回答明确交给它，再让它接着做原任务
                _answer_ask(ws, note)
                print("[回答] 已把你的回答交给研究员，接着做原任务")
                idea = feedback + "你上一轮停下来等用户回答（见 work/ASK.md）。回答如下：\n\n" + note + (
                    "\n\n按这个回答继续完成原任务；还有必须由人来定的事，再写 work/ASK.md 并收尾，不要猜。")
            else:
                # 用户有新的要求：这一轮以它为准（门禁结果仍要带着），别再拿上一轮的收尾话术糊过去
                idea = feedback + "用户对你上一轮的研究有新的要求。先核对工作区里已有的产物，再按下面的要求继续：\n\n" + note
        missed = steer_mod.pending(ws)
        if missed:
            # 上一轮运行中插的话没赶上（那一轮已经结束）：带回任务，不能丢
            idea += "\n\n---\n\n用户在上一轮运行中的插话（当时没赶上这一轮）：\n" + "\n".join(
                f"- {x['text']}" for x in missed)
            print(f"[插话] 上一轮有 {len(missed)} 条插话没被消费，已带回这一轮的任务")
    else:
        # 先看端点再建工作区：此前先建一个空工作区、跑两轮门禁，以「门禁结论：不通过」退出码 1 收场，全文没有一句
        # 「没配端点」；同一数据根上 quantman research 是退出码 2 并指路（2026-12-24 终验复验 F2-cli-N2）
        missing = _no_endpoint()
        if missing:
            print(f"quantman task run：{missing}", file=sys.stderr)
            return 2
        ws = (Path(args.workspace).expanduser() if args.workspace else new_workspace(base, task.id))
        if note:
            idea = task.body + "\n\n---\n\n用户对本任务的补充要求：\n\n" + note
        blk = lessons_mod.brief_block(base, task.domain or None)
        if blk:
            idea += "\n\n---\n\n" + blk
            print(f"[教训] 附上 {blk.count(chr(10) + '- [')} 条已采纳的教训（领域：{task.domain or '不限'}）")
    print(f"[任务] {task.id} · {task.title}\n[写入] {task.writes}　[门禁] {task.gate}")
    if task.writes != "read-only" and not args.yolo:
        print("提示：这个任务要写文件，引擎默认会逐次请求权限；无人值守请加 --yolo。")
    # 端点池：fake 引擎不参与。有端点但全在限流冷却 → 等到最早恢复（缺省）或按 --no-wait-endpoints 停下
    fake = (args.provider or "").lower() == "fake"
    if args.resume:                      # 续跑前面没有拦（要先看上一轮的产物过不过门禁）；真要起引擎了才看端点
        missing = _no_endpoint()
        if missing:
            print(f"quantman task run：{missing}", file=sys.stderr)
            return 2
    ep = None if fake else pool_mod.pick(base)
    if not fake and ep is None and pool_mod.endpoints(base):
        w = pool_mod.wait_seconds(base)
        if getattr(args, "no_wait_endpoints", False):
            print(f"[限流] 所有端点都在冷却（最早 {int(w // 60)} 分钟后恢复）——按 --no-wait-endpoints 停在这里；"
                  "稍后 --resume 续跑", file=sys.stderr)
            return 4
        print(f"[限流] 所有端点都在冷却，等 {int(w // 60)} 分钟再起……", flush=True)
        time.sleep(w)
        ep = pool_mod.pick(base)
    if ep is not None:
        print(f"[端点] {ep.name}（{ep.provider} {ep.model}）")
    round_no = 0
    while True:
        round_no += 1
        stderr_p = ws / "work" / "stderr.log"
        try:
            stderr_off = stderr_p.stat().st_size       # stderr 跨轮次追加：只判本轮新增的部分
        except OSError:
            stderr_off = 0
        ask_before = _ask_stamp(ws)                   # 本轮开始前 ASK.md 的样子：变了才算这一轮新提的问题
        try:
            rc, result = research(idea, root=root, workspace=ws, provider=args.provider,
                                  yolo=args.yolo, model=args.model,
                                  max_turns=args.max_turns or (task.max_turns or None),
                                  session_id=sid, resume=resume, grind=not args.no_grind,
                                  timeout_s=args.timeout, tag=task.id,
                                  task_timeout_s=(args.task_timeout or task.task_timeout_s or None),
                                  endpoint=ep.env() if ep else None, endpoint_name=ep.name if ep else "", steer=True)
        except ValueError as e:
            print(f"quantman task：{e}", file=sys.stderr)
            return 2
        _note_limits(ws, base, args, task)
        resume = sid      # 之后每一轮都接着同一个会话
        cut = result.get("subtype") == "error_max_turns" or rc == 124
        broke = rc != 0 and not cut          # 引擎异常中断（网关 429 / 5xx / 配置错…），不是模型说做完了
        note = ""
        if cut or broke:
            made = sorted(str(p.relative_to(ws)) for p in (ws / "artifacts").rglob("*") if p.is_file())
            what = ("撞上墙钟上限被终止" if rc == 124 else "达到轮次上限被截停" if cut
                    else "输出退化（乱码或空转收工：报了成功，其实没做研究）" if rc == 6
                    else f"异常中断（{str(result.get('subtype') or rc)}："
                         f"{str(result.get('error') or result.get('result') or '')[:160]}）")
            note = f"上一轮引擎{what}。"
            print(f"[注意] 引擎{what}——退出码本身不算完成，以下面的门禁 / 续跑为准；工作区里已有的产物："
                  + ("、".join(made[:8]) if made else "（artifacts/ 为空）"), file=sys.stderr)
        # 研究员停下来等人裁决：不跑门禁、不自动续跑——它自己定的口径可能就是错的，等人回答比让它猜着往下做划算
        ask = _detect_ask(ws, ask_before)
        if ask:
            _record_ask(ws, ask, round_no)
            print(f"[等待回答] 研究员停在一个需要你来定的问题上：{ask['excerpt']}\n"
                  f"          全文：{ws / 'work' / 'ASK.md'}\n"
                  f"          回答后继续：quantman task run {task.id} --home {base} --resume --note \"你的回答\"", flush=True)
            return 3
        if task.gate == "required":
            # 裁决归门禁：引擎异常退出（如网关限流）但产物齐全且过门禁 = 完成；不过才回灌续跑
            # 带警告级诊断：研究声明缺了，趁回灌这一轮让研究员补上；过了门禁但带警告的，也落盘给页面看
            code, verdict = _gate_verdict(ws, diagnostics=True)
            if code != 2:
                _record_verdict(ws, code, verdict)
            print("[门禁] 任务要求过研究门禁：\n" + verdict)
            if code == 0:
                return 0
            if code == 2:
                return 1
            if attempt >= attempts:
                return 1
            idea, why = note + GATE_FEEDBACK.format(verdict=verdict), "门禁未通过，把逐门结果回灌给研究员"
        else:
            if rc == 0:
                return 0
            if attempt >= attempts:
                return rc
            idea = (note + "请检查工作区里已有的产物（artifacts/、notes/），从中断处继续，补齐缺的，"
                    "然后给出最终结论。原始任务：\n\n" + task.body)
            why = "上一轮被截停、超时或异常中断，让它收尾"
        # 预算：累计 token 到了任务书上限就不再自动续跑（产物留在工作区，要继续得人工 --resume）
        used = usage_so_far(ws)
        if task.max_tokens and used["total"] >= task.max_tokens:
            _record_budget(ws, "max_tokens", used, task.max_tokens)
            print(f"[预算] 累计 token {used['total']:,} 已达任务书上限 {task.max_tokens:,}——不再自动续跑；"
                  "产物留在工作区，确认要继续就人工 --resume", file=sys.stderr)
            return 5
        wrap = ""
        if task.max_tokens and used["total"] >= 0.8 * task.max_tokens:
            # 临近上限：下一轮只许收尾，不许再开新的分析（参照 ARTEX 的 forced wrap-up）
            wrap = (f"预算临近上限（已用 {used['total']:,} / 上限 {task.max_tokens:,} token）：这一轮只做收尾——"
                    "核对已有产物、补齐声明与证据、给出最终结论，不要再开新的分析。\n\n")
            print(f"[预算] 已用 {used['total']:,} / {task.max_tokens:,} token，下一轮强制收尾", flush=True)
        # 限流：这一轮若是被网关限流打断的，给当前端点记冷却，换下一个健康端点接着同一个会话续跑
        if broke and ep is not None:
            hit = (("degenerate", pool_mod.RATE_COOLDOWN_S) if rc == 6
                   else pool_mod.classify(pool_mod.read_from(stderr_p, stderr_off)))
            if hit:
                kind, secs = hit
                pool_mod.mark(base, ep.name, secs, reason=kind)
                print(f"[限流] 端点 {ep.name} 被{pool_mod.describe(kind)}打断，冷却 {int(secs // 60)} 分钟", flush=True)
                ep = pool_mod.pick(base)
                if ep is None:
                    w = pool_mod.wait_seconds(base)
                    if getattr(args, "no_wait_endpoints", False):
                        print(f"[限流] 所有端点都在冷却（最早 {int(w // 60)} 分钟后恢复）——停在这里；稍后 --resume 续跑",
                              file=sys.stderr)
                        return 4
                    print(f"[限流] 所有端点都在冷却，等 {int(w // 60)} 分钟再续跑……", flush=True)
                    time.sleep(w)
                    ep = pool_mod.pick(base)
                    if ep is None:
                        return 4
                else:
                    print(f"[换端点] 改用 {ep.name} 续跑", flush=True)
        attempt += 1
        idea = wrap + idea
        print(f"[续跑 {attempt}/{attempts}] {why}……", flush=True)


def _engine_constant(name: str, fallback: float | None) -> float | None:
    """引擎自己的缺省值（``<引擎包>.constants``）：记「这一轮生效的上限」时不替引擎猜数；拿不到就退回文档写的那个。"""
    try:
        from importlib import import_module

        from .engine import ENGINE

        return float(getattr(import_module(f"{ENGINE}.constants"), name))
    except Exception:  # noqa: BLE001 — 装的是没有这个常量的旧引擎 / 根本没装引擎：记不全不挡研究
        return fallback


def _effective_task_timeout_s(root: Path, args_timeout: float | None, task_timeout_s: float | None) -> tuple[float | None, str]:
    """这一轮生效的子代理上限，和它来自哪一层（flag / task / env / default）：命令行 > 任务书 > 引擎的环境变量（研究子进程
    实际拿到的那份里读，含 config.yaml ``engines.<引擎>.task_timeout_s`` 带出的）> 引擎缺省——与引擎的 resolve_task_timeout 同序。

    环境变量写坏时引擎告警后回缺省，这里照实记缺省。``agent.research`` 只记它拿到的显式值，环境变量层一直是 null
    （2026-12-22 文档验证 D10-07）。
    """
    from .agent import TASK_TIMEOUT_MAX_S, TASK_TIMEOUT_MIN_S
    from .bootstrap import llm_overrides
    from .engine import both_prefixes, get_env

    if args_timeout is not None:
        return args_timeout, "flag"
    if task_timeout_s:
        return task_timeout_s, "task"
    env = {k: v for k, v in os.environ.items() if k.startswith(both_prefixes())}      # 与 research_env 同一组前缀放行
    env.update(llm_overrides(root, dict(os.environ)))
    raw = get_env("TASK_TIMEOUT_S", env)
    try:
        # 下限与旗标、任务书两层一样是 30 秒：此前环境变量这一层只判 > 0，写 10 也照用（2026-12-24 终验复验 F6d-N2）
        ok = bool(raw) and TASK_TIMEOUT_MIN_S <= float(raw) <= TASK_TIMEOUT_MAX_S
    except ValueError:
        ok = False
    if ok:
        return float(raw), "env"
    return _engine_constant("TASK_TIMEOUT_S", 3600.0), "default"


def _note_limits(ws: Path, root: Path, args: argparse.Namespace, task) -> None:
    """把这一轮生效的上限补进 ``work/session.json``（事后能核对，不必翻命令行历史）：

    - ``max_turns``：命令行 > 任务书 > 引擎缺省；``max_backtests``：任务书的提示值（不拦回测，门禁的回测次数登记靠
      ``attestations.json``）；``task_timeout_s`` 与 ``task_timeout_source``：见 :func:`_effective_task_timeout_s`。
    - ``agent.research`` 落的 session.json 不在（被替身）或读不出：不写，不挡研究。
    """
    import json

    try:
        meta = json.loads((ws / "work" / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(meta, dict):
        return
    limit, origin = _effective_task_timeout_s(root, args.task_timeout, task.task_timeout_s)
    meta.update({"max_turns": args.max_turns or task.max_turns or _engine_constant("MAX_TURNS_DEFAULT", None) or None,
                 "max_backtests": task.max_backtests or None,
                 "task_timeout_s": limit, "task_timeout_source": origin})
    _write_json(ws, "session.json", meta)


def _failing_gates(verdict: str) -> str:
    return ", ".join(line.split()[1] for line in verdict.splitlines() if line.startswith("[✗]"))


def _write_json(ws: Path, name: str, rec: dict) -> None:
    """工作区 work/ 下的一个小状态文件，原子写。落盘失败不影响主流程，如实提示。"""
    import json

    try:
        (ws / "work").mkdir(parents=True, exist_ok=True)
        tmp = ws / "work" / f"{name}.tmp"
        tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, ws / "work" / name)
    except OSError as e:
        print(f"[注意] {name} 落盘失败：{e!r}", file=sys.stderr)


# ------------------------------------------------------------------ 研究员停下来问人（work/ASK.md）
ASK_FILE = "work/ASK.md"
ASK_STATE = "work/ask.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _ask_stamp(ws: Path) -> tuple[int, int] | None:
    """ASK.md 这一轮开始前的样子（mtime_ns, 大小）；没有这个文件返回 None。"""
    try:
        st = (ws / ASK_FILE).stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _detect_ask(ws: Path, before: tuple[int, int] | None) -> dict | None:
    """这一轮里研究员有没有写下（或改写）「需要人来定」的问题。只认本轮改过的：上一轮留下的旧问题不算新问题。

    比「文件时间 vs 轮次开始时刻」可靠：文件时间戳用的是内核的粗粒度时钟，比 ``time.time()`` 慢零点几毫秒，
    刚启动就写的文件会被误判成旧的；留一秒容差又会在紧接着的续跑里把旧问题误判成新的（2026-12-14 两次实测）。
    """
    now = _ask_stamp(ws)
    if now is None or now == before:
        return None
    try:
        text = (ws / ASK_FILE).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text:
        return None
    return {"file": ASK_FILE, "excerpt": " ".join(text.split())[:300], "written_at": _now()}


def _read_ask(ws: Path) -> dict | None:
    import json

    try:
        rec = json.loads((ws / ASK_STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def _record_ask(ws: Path, ask: dict, round_no: int) -> None:
    _write_json(ws, "ask.json", {**ask, "round": round_no, "at": _now(), "answered": False})


def _answer_ask(ws: Path, answer: str) -> None:
    rec = _read_ask(ws) or {"file": ASK_FILE}
    _write_json(ws, "ask.json", {**rec, "answered": True, "answer": answer[:4000], "answered_at": _now()})


def _record_budget(ws: Path, kind: str, used: dict, limit: int) -> None:
    _write_json(ws, "budget.json", {"exceeded": kind, "used": used, "limit": limit, "at": _now(),
                                    "note": "任务书的预算上限到了，自动续跑停在这里；要继续得人工 --resume"})


def _record_verdict(ws: Path, code: int, verdict: str) -> None:
    """门禁裁决落盘（work/verdict.json）：required 任务的最终裁决可能发生在 --resume 的预检里（不启动引擎），
    不落盘的话运行记录只会留下「引擎异常退出」，看不出这个工作区其实已经过了门禁。"""
    import json
    import time as _time

    gates = []
    for line in verdict.splitlines():
        # [✓] 通过 / [✗] 不通过 / [!] 提醒 / [‼] 风险：后两种是警告级诊断，不参与裁决，但要落盘给页面看
        if line.startswith(("[✓]", "[✗]", "[!]", "[‼]")):
            parts = line.split(" ", 2)
            mark = parts[0][1]
            item = {"gate": parts[1], "passed": mark != "✗", "detail": parts[2] if len(parts) > 2 else ""}
            if mark != "✓":
                item["severity"] = "warn" if mark == "!" else ("risk" if mark == "‼" else "")
            gates.append(item)
    rec = {"verdict": "pass" if code == 0 else "fail", "code": code, "gates": gates,
           "at": _time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": "quantman task run"}
    if code == 0:
        # 通过的那一刻封存证据：此后研报 / 结果文件 / 登记的证据被改过，`quantman gate verify` 能点名
        try:
            from . import evidence

            rec["seal"] = evidence.snapshot(ws)       # 每次通过都以当时的状态重新封存：校验对照的是最近一次通过
        except Exception as e:  # noqa: BLE001 — 封存失败不影响裁决，但要留下痕迹
            rec["seal_error"] = repr(e)[:200]
            print(f"[注意] 证据封存失败（裁决仍有效，但事后无法校验证据是否被动过）：{e!r}", file=sys.stderr)
    try:
        (ws / "work").mkdir(parents=True, exist_ok=True)
        tmp = ws / "work" / "verdict.json.tmp"
        tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, ws / "work" / "verdict.json")
    except OSError as e:      # 落盘失败不影响裁决本身，如实提示
        print(f"[注意] 门禁裁决落盘失败：{e!r}", file=sys.stderr)



def _overview_cmd(args: argparse.Namespace) -> int:
    """sessions / cost / status：只读，不调模型。"""
    from . import sessions as ss

    root = _home(args) or data_root()
    if args.cmd == "status":
        probes = run_all(finhack_bin=getattr(args, "finhack_bin", None),
                        finhack_server=getattr(args, "finhack_server", DEFAULT_FINHACK_SERVER))
        runs = ss.load_runs(root, limit=args.limit)

        from .sessions import recorded_verdict

        def gate_of(ws: Path) -> str:
            # 与 sessions 同一判据（sessions.load_runs 的门禁列）：有落盘的裁决先认它，没有才现算，
            # 既没有裁决也没有声明才写「未声明」。此前先看声明：同一个工作区 sessions 写「通过」、这里写「未声明」
            recorded, at = recorded_verdict(ws)
            if recorded:
                return recorded + "*（已落盘）"      # task run / 示例落盘的裁决；现算可另跑 quantman gate check
            if not ss.has_attestations(ws):
                return "—（未声明）"
            code, verdict = _gate_verdict(ws)
            if code == 0:
                return "通过"
            return "不通过（" + (_failing_gates(verdict) or "见 gate check") + "）"

        print(ss.render_status(root, probes, runs, gate_of=gate_of))
        return exit_code(probes)
    runs = ss.load_runs(root, limit=args.limit)
    print(ss.render_sessions(runs) if args.cmd == "sessions" else ss.render_cost(runs))
    return 0


def _tools_cmd(args: argparse.Namespace) -> int:
    if args.tcmd == "custom":
        return _tools_custom_cmd(args)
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
        from .doctor import resolve_finhack_server

        # finhack-server 这一条登记写死的是 5000：体检时按「环境变量 > 配置 > 缺省」换成实际地址，与 `quantman doctor` 同口径
        url, _source = resolve_finhack_server()
        for entry in entries:
            if entry.get("type") == "http" and entry.get("name") == "finhack-server":
                entry["url"] = url
                entry["url_source"] = _source      # 详情里标「地址 ← 来源」，与 `quantman doctor` 同一口径（2026-12-22 文档验证 D13-N1）
        statuses = t.doctor(entries, finhack_bin=getattr(args, "finhack_bin", None))
        print(t.to_json(statuses) if args.json else t.render(statuses, show_version=True))
        return t.exit_code(statuses)
    print("用法：quantman tools list | doctor | custom", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    """命令行入口。用户给的路径 / 文件名不可用（目录建不出来、文件名过长、权限不足……）时一句话报错、退出码 2，
    不吐 Traceback——这类 OSError 是输入的问题，不是程序缺陷（全面测试班 L4–L7）。其余异常照常冒出来。

    输出被下游提前关掉（``quantman task list | head``、``| grep -q``）不是错误：安静退出、退出码 0——
    2026-12-22 净室实测，照文档把列表接 head 看前几行，末尾多一行「[错误] [Errno 32] Broken pipe」，像命令失败了。
    """
    try:
        rc = _dispatch(argv)
        sys.stdout.flush()         # 标准输出接管道时是块缓冲：管道往往在这次刷新时才断，断在这里才处理得到
        return rc
    except BrokenPipeError:
        # 解释器退出时还会刷新标准输出的缓冲，那时再写一次已关闭的管道又会报一遍：先把标准输出指到空设备
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        return 0
    except OSError as e:
        print(f"[错误] {e}", file=sys.stderr)
        return 2


_ENGINE_FAILURE_PATH = "——见 "
_SECRETISH_RE = re.compile(r"[A-Za-z0-9_\-]{24,}")     # 像密钥 / 令牌的长串：带到终端前打码


def _engine_stderr_note(shown: list[str]) -> str:
    """引擎没产生 result 事件时，把它 stderr 的最后几行带到终端（agent 层已翻出人话原因的不重复）。

    只取最后三条非空行、每条至多 200 字符，像密钥的长串打码——原文完整地留在工作区的 ``work/stderr.log`` 里。
    路径取自 agent 层自己打印的「[失败] … ——见 <路径>」那一行；取不到就什么都不说。
    """
    from .agent import stderr_tail

    path = next((ln.rsplit(_ENGINE_FAILURE_PATH, 1)[1].strip() for ln in shown
                 if ln.startswith("[失败]") and _ENGINE_FAILURE_PATH in ln), "")
    if not path:
        return ""
    lines = [_SECRETISH_RE.sub("…", ln)[:200] for ln in stderr_tail(Path(path)).splitlines()]
    lines = [ln.strip() for ln in lines if ln.strip()][-3:]
    if not lines:
        return ""
    note = f"引擎 stderr 的最后几行（原文见 {path}）：\n  " + "\n  ".join(lines)
    if any("already in use" in ln.lower() for ln in lines):
        # 复用已有的 --session-id（不带 --resume）只给出引擎的英文原文；要接着那次研究跑得用 --resume（2026-12-24 终验复验 F2-cli-N6）
        note += ("\n这个会话 id 已经在用：要接着那次研究跑，用 quantman research \"<这一轮要做什么>\" --resume <会话 id>"
                 "（--session-id 是给新会话指定 id，不能复用已有的）")
    return note


def _dispatch(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd is None:
        build_parser().print_help()
        return 2
    if args.cmd == "doctor":
        from .bootstrap import CONFIG_NAME, ConfigError, load_config_strict

        # 这里不要再写 `from .paths import data_root`：模块顶部已经导入过，函数内再导入一次会让 data_root 成为
        # 整个 main() 的局部名——没走到这个分支的命令（如 research）取到的是未赋值的局部变量，直接 Traceback
        # （2026-12-20 复核 N0：不带 --home 的 quantman research 一律 UnboundLocalError）
        # 配置语法坏了：上游自己解析失败时静默按缺省启动，这里必须点出哪一行坏了（探测项照跑，退出码 1）
        broken = ""
        if ((_home(args) or data_root()) / CONFIG_NAME).is_file():
            try:
                load_config_strict(_home(args) or data_root())
            except ConfigError as e:
                broken = str(e)
        if broken and not args.json:
            print(f"[✗] config          必需  {broken}")
        elif broken:
            print(f"quantman doctor：{broken}", file=sys.stderr)
        # finhack 服务地址由 run_all 按「命令行 > 环境变量 > 配置 > 缺省」解析（与 serve 进程里同值；此前只读 config.yaml）——
        # 这里不要再先解析一遍再传下去：传下去的地址会被当成「命令行给的」，来源就标错了
        probes = run_all(finhack_bin=args.finhack_bin, finhack_server=args.finhack_server, root=_home(args),
                         online=getattr(args, "online", False))
        print(render_json(probes) if args.json else render_text(probes))
        return 1 if broken else exit_code(probes)
    if args.cmd == "init":
        from .bootstrap import init

        rep = init(_home(args), port=args.port, finhack_bin=args.finhack_bin,
                   finhack_server=args.finhack_server, market_src=args.finhack_market,
                   force=args.force, skip_finhack=args.skip_finhack, panel=args.panel,
                   private_dirs=args.private_dir)
        print(rep.summary())
        return 1 if (any("失败" in w for w in rep.warnings) or rep.config_broken or rep.finhack_refused) else 0
    if args.cmd in ("serve", "web"):
        from .server import serve

        return serve(_home(args), host=getattr(args, "host", None), port=getattr(args, "port", None))
    if args.cmd == "research":
        from .agent import missing_endpoint, research

        ws = Path(args.workspace).expanduser() if args.workspace else None
        # 没配端点就不起引擎（判法与 doctor 的 llm 必需项同口径）：否则报错的是上游引擎，它把人引向
        # loadn setup / 引擎自己的 config.json——第二处配置，还留下一条失败的研究记录（2026-12-20 独立评审 D2）
        missing = missing_endpoint(_home(args) or data_root(), args.provider)
        if missing:
            print(f"quantman research：{missing}", file=sys.stderr)
            return 2
        shown: list[str] = []

        def out(line: object) -> None:
            shown.append(str(line))
            print(line)

        try:
            rc, result = research(args.idea, root=_home(args), workspace=ws, provider=args.provider,
                                  yolo=args.yolo, model=args.model, max_turns=args.max_turns,
                                  session_id=args.session_id, resume=args.resume, grind=not args.no_grind,
                                  timeout_s=args.timeout, task_timeout_s=args.task_timeout, out=out)
        except ValueError as e:
            print(f"quantman research：{e}", file=sys.stderr)
            return 2
        if rc != 0 and not result and not any(x.startswith("[原因]") for x in shown):
            # 引擎没产生 result 事件、agent 层也没翻出人话原因（端点 401 / 连不上那一类才翻得出）：此前终端上只有
            # 「引擎退出码 1」，真实原因（如会话 id 已被占用）只躺在 work/stderr.log 里（文档逐项验证 D6-07）
            note = _engine_stderr_note(shown)
            if note:
                print(note, file=sys.stderr)
        return rc
    if args.cmd == "finhack":
        return _finhack_passthrough(_home(args), args.finhack_bin, _strip_dd(args.rest))
    if args.cmd in ("helmopc", "loadn"):
        return _engine_passthrough(_home(args), args.rest)
    if args.cmd == "gate":
        return _gate_check(args)
    if args.cmd == "tools":
        return _tools_cmd(args)
    if args.cmd == "task":
        return _task_cmd(args)
    if args.cmd in ("sessions", "cost", "status"):
        return _overview_cmd(args)
    if args.cmd == "lab":
        return _lab_cmd(args)
    if args.cmd == "data":
        return _data_cmd(args)
    if args.cmd == "files":
        return _files_cmd(args)
    if args.cmd == "archive":
        return _archive_cmd(args)
    if args.cmd == "model":
        return _model_cmd(args)
    if args.cmd == "lesson":
        return _lesson_cmd(args)
    if args.cmd == "ctx":
        return _ctx_cmd(args)
    if args.cmd == "bench":
        return _bench_cmd(args)
    if args.cmd == "demo":
        return _demo_cmd(args)
    if args.cmd == "mcp":
        from . import mcp_server

        return mcp_server.main(["--home", str(args.home)] if args.home else [])
    print(f"quantman {args.cmd}：尚未实现（计划步骤 {PLANNED.get(args.cmd, '?')}）", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
