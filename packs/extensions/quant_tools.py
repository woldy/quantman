"""QuantMan 量化工具（loadn.ext 扩展）：以 finhack 为量化投研底座。

安装位置：``<QuantMan 数据根>/engine_home/extensions/``（``quantman init`` 负责安装，引擎自动加载）。
本文件在引擎进程里作为独立模块被加载，依赖同环境里可 import 的 ``quantman`` 包。

工具面（行为在代码里；面板/配置只能改话术与开关，改不了这里的逻辑）：

==================  ======  =============================================================
工具               只读    用途
==================  ======  =============================================================
FinhackCLI          否      在 QuantMan 自建 finhack 项目里执行一条 finhack 命令（留运行记录）
FinhackAPI          是      finhack 自带 HTTP 服务的只读端点
QuantPanel          否      panel.parquet（含退市股的 A 股面板）概况与切片
QuantBacktest       是      回测结果 pkl → 结构化指标
QuantReport         否      研报 markdown → 自包含 html / docx（复用 loadn 导出器）
QuantTrade          是      unitrader 只读查询（行情/账户/持仓/委托/成交）；下单未实现
QuantQlib           否      用 qlib 自己的解释器跑 qrun 等命令（可选工具，未装则如实报）
==================  ======  =============================================================

硬规则（与仓库宪法一致）：不采集数据进共享行情目录（collector / kline cache 一律拒绝）；
回测默认 ``FINHACK_RULE_MODE=versioned``；交易一期只读。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from loadn.tools.base import Tool, ToolContext

from quantman import finhack as fh
from quantman import trade as tr
from quantman.paths import data_root, engine_data_root

TAIL = 1500


def _root() -> Path:
    """工具层的数据根：``QUANTMAN_HOME`` > 引擎数据根的上一级 > ``~/.quantman``。

    控制面起引擎时环境是白名单，``QUANTMAN_HOME`` 靠引擎包装（``quantman-engine``）补齐；包装不在时
    ``$LOADN_HOME``（``<数据根>/engine_home``）一定在，从它反推——不靠数据根恰好是 ``~/.quantman``。
    """
    explicit = os.environ.get("QUANTMAN_HOME")
    if explicit:
        return Path(explicit).expanduser()
    return engine_data_root() or data_root()


def _finhack_server() -> str:
    return os.environ.get("QUANTMAN_FINHACK_SERVER", "http://127.0.0.1:5000")


def _panel_path() -> str:
    return os.environ.get("QUANTMAN_PANEL", fh.DEFAULT_PANEL)


def _runs_dir(ctx: ToolContext) -> Path:
    return Path(ctx.cwd) / fh.RUNS_DIR


def _tail(text: str, n: int = TAIL) -> str:
    text = text.strip()
    return text[-n:] if len(text) > n else text


def _preview(obj: object, n: int = TAIL) -> str:
    s = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    return s if len(s) <= n else s[:n] + f"\n…（共 {len(s)} 字符，已截断）"


def _fail(msg: str, hint: str = "") -> str:
    return f"[QuantMan] {msg}" + (f"\n提示：{hint}" if hint else "")


class FinhackCLITool(Tool):
    name = "FinhackCLI"
    description = (
        "在 QuantMan 自建的 finhack 项目里执行一条 finhack 命令（数据体检、因子计算、训练、回测）。"
        "常用：[\"check\",\"--target=data\"]；[\"factor\",\"init\",\"market=cn_stock\"]；"
        "[\"trader\",\"run\",\"--vendor=backtest\",\"market=cn_stock\",\"start_time=2024-01-01\","
        "\"end_time=2024-06-30\",\"freq=1d\",\"strategy=buyhold\"]。"
        "回测类命令默认按模拟当日有效的规则版本撮合（FINHACK_RULE_MODE=versioned）。"
        "禁止采集数据（collector）与构建 K 线缓存（kline cache）——行情目录是只读挂接的。"
        "每次执行都会在 <工作区>/work/finhack_runs/ 留运行记录，研究门禁据此裁决。")
    input_schema = {
        "type": "object",
        "properties": {
            "args": {"type": "array", "items": {"type": "string"},
                     "description": "finhack 子命令与参数（不含 finhack 本身）"},
            "rule_mode": {"type": "string", "enum": ["versioned", "anachronistic"],
                          "description": "回测撮合的规则版本口径；缺省 versioned"},
            "timeout_s": {"type": "integer", "description": "超时秒数，缺省 1800"},
        },
        "required": ["args"],
    }
    timeout_s = 3900

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        argv = [str(a) for a in (args.get("args") or [])]
        rule_mode = args.get("rule_mode")
        env_extra = {"FINHACK_RULE_MODE": str(rule_mode)} if rule_mode else None
        try:
            res = fh.run_cli(argv, root=_root(), env_extra=env_extra,
                             timeout=float(args.get("timeout_s") or fh.DEFAULT_TIMEOUT_S),
                             runs_dir=_runs_dir(ctx))
        except fh.FinhackError as e:
            return _fail(str(e), "环境问题见 `quantman doctor`；项目未建见 `quantman init`")
        lines = [f"退出码 {res.returncode} ｜ 耗时 {res.duration_s}s ｜ 项目 {res.cwd}"]
        if res.saved_result:
            lines.append(f"回测结果：{res.saved_result}")
        if res.record:
            lines.append(f"运行记录：{res.record}")
        if rule_mode == "anachronistic":
            lines.append("注意：anachronistic 口径不按模拟当日有效的规则版本撮合，研究门禁会判不通过")
        tail = _tail("\n".join(x for x in (res.stdout_tail, res.stderr_tail) if x))
        if tail:
            lines.append("--- 输出（末尾） ---\n" + tail)
        if res.returncode != 0:
            lines.append(_fail(f"finhack 命令失败（退出码 {res.returncode}）").split("\n")[0])
        return "\n".join(lines)


class FinhackAPITool(Tool):
    name = "FinhackAPI"
    description = (
        "调用 finhack 自带 HTTP 服务的**只读**端点，取因子、回测、策略、数据覆盖等现状。"
        "path 例：/api/vendors、/api/markets、/api/backtests、/api/factor_coverage、/api/data_coverage。"
        "触发类（/api/run/*）与删除类端点一律拒绝——要执行请用 FinhackCLI。")
    input_schema = {"type": "object",
                    "properties": {"path": {"type": "string", "description": "以 /api/ 开头的只读路径"}},
                    "required": ["path"]}
    read_only = True

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        try:
            return _preview(fh.api_get(str(args.get("path", "")), base_url=_finhack_server()))
        except fh.FinhackError as e:
            return _fail(str(e))


class QuantPanelTool(Tool):
    name = "QuantPanel"
    description = (
        "读取 panel.parquet（A 股面板：2014-01 至 2026-08，含退市股，OHLCV + alpha101/alpha191 + 估值 + "
        "标签 label_5/10/20）。action=info 看行列概况；action=slice 按时间区间切子集，"
        "传 out（.parquet/.csv）则落盘到工作区，不传则返回前 8 行样例。横截面/因子类研究首选这份数据。")
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["info", "slice"]},
            "start": {"type": "string", "description": "起始日期，如 2023-01-01"},
            "end": {"type": "string", "description": "结束日期，如 2023-12-31"},
            "columns": {"type": "array", "items": {"type": "string"}},
            "out": {"type": "string", "description": "输出文件（工作区内相对路径，.parquet 或 .csv）"},
        },
        "required": ["action"],
    }
    timeout_s = 660

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        try:
            if args.get("action") == "info":
                return _preview(fh.panel_info(_panel_path()))
            out = args.get("out")
            out_p = str(Path(ctx.cwd) / out) if out else None
            return _preview(fh.panel_slice(
                _panel_path(), str(args.get("start") or ""), str(args.get("end") or ""),
                columns=[str(c) for c in (args.get("columns") or [])], out=out_p))
        except fh.FinhackError as e:
            return _fail(str(e))


class QuantBacktestTool(Tool):
    name = "QuantBacktest"
    description = (
        "读取 finhack 回测结果 pkl（FinhackCLI 回测输出里「回测结果：」后面的路径），"
        "返回结构化指标：total_return / annual_return / annual_volatility / sharpe_ratio / "
        "max_drawdown / excess_return / tracking_error / information_ratio 等。研报里的数字必须取自这里。")
    input_schema = {"type": "object",
                    "properties": {"pkl_path": {"type": "string"}},
                    "required": ["pkl_path"]}
    read_only = True

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        try:
            return _preview(fh.read_backtest_result(str(args.get("pkl_path", ""))), n=2500)
        except fh.FinhackError as e:
            return _fail(str(e))


class QuantReportTool(Tool):
    name = "QuantReport"
    description = (
        "把研报 markdown（artifacts/ 下）导出为自包含 html 和/或 docx。研报里的每个数字都要能在 "
        "QuantBacktest 的结果里找到；写完后应运行 `quantman gate check <工作区>`。")
    input_schema = {
        "type": "object",
        "properties": {
            "markdown_path": {"type": "string"},
            "formats": {"type": "array", "items": {"type": "string", "enum": ["html", "docx"]}},
        },
        "required": ["markdown_path"],
    }
    timeout_s = 300

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        src = Path(args.get("markdown_path", ""))
        if not src.is_absolute():
            src = Path(ctx.cwd) / src
        if not src.is_file():
            return _fail(f"研报不存在：{src}")
        formats = [str(x) for x in (args.get("formats") or ["html"])]
        from loadn_webui.exporter import md_to_docx, md_to_html

        done = []
        try:
            if "html" in formats:
                done.append(str(md_to_html.convert_file(src)))
            if "docx" in formats:
                done.append(str(md_to_docx.convert_file(src)))
        except Exception as e:  # noqa: BLE001 — 导出失败要回给模型看原因
            return _fail(f"导出失败：{e!r}")
        return "已导出：\n" + "\n".join(done)


class QuantTradeTool(Tool):
    name = "QuantTrade"
    description = (
        "只读查询 unitrader：适配器、账户资金、持仓、当日委托与成交、最新价。path 例："
        "/api/health、/api/v1/adapters、/api/v1/accounts/<adapter_id>（资金与盈亏）、"
        "/api/v1/accounts/<adapter_id>/positions、/api/v1/accounts/<adapter_id>/orders、"
        "/api/v1/accounts/<adapter_id>/trades、/api/v1/price/<adapter_id>/<symbol>。"
        "不支持下单、撤单、划转——QuantMan 一期不做交易写入，任何写请求都会被拒绝。")
    input_schema = {"type": "object",
                    "properties": {"path": {"type": "string", "description": "以 /api/ 开头的只读路径"}},
                    "required": ["path"]}
    read_only = True

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        try:
            tr.guard_http("GET", str(args.get("path", "")))
            return _preview(tr.read(str(args.get("path", "")),
                                    base_url=os.environ.get("QUANTMAN_UNITRADER", tr.DEFAULT_BASE)))
        except tr.TradeBlocked as e:
            return _fail(str(e), tr.ORDERS_NOT_IMPLEMENTED)
        except tr.TradeUnavailable as e:
            return _fail(str(e), "确认 unitrader 服务已启动后重试")


class QuantQlibTool(Tool):
    name = "QuantQlib"
    description = (
        "用 qlib（微软开源的量化研究框架，可选工具）跑一条命令，通常是 qrun <工作流 yaml>"
        "（Alpha158 等特征 + LightGBM 等模型 + 组合回测，产物落在当前工作区的 mlruns/）。"
        "qlib 用它自己的解释器（QLIB_PYTHON），QuantMan 不 import qlib，也不换算它的结果口径。"
        "本机没装 qlib 时如实报未安装——因子与回测请改用 FinhackCLI。")
    input_schema = {
        "type": "object",
        "properties": {
            "args": {"type": "array", "items": {"type": "string"},
                     "description": "qlib 命令行参数，例：[\"qrun\",\"work/workflow.yaml\"]"},
            "timeout_s": {"type": "integer", "description": "超时秒数，缺省 3600"},
        },
        "required": ["args"],
    }
    timeout_s = 3900

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        from quantman.adapters import qlib

        try:
            res = qlib.run([str(a) for a in (args.get("args") or [])], cwd=Path(ctx.cwd),
                           timeout=float(args.get("timeout_s") or 3600))
        except FileNotFoundError as e:
            return _fail(str(e), "装 pyqlib 后设 QLIB_PYTHON 指向那个解释器；`quantman tools doctor` 可核对")
        lines = [f"退出码 {res.returncode} ｜ 耗时 {res.duration_s}s ｜ 命令 {' '.join(res.cmd)}"]
        if res.returncode == 0:
            arts = sorted(str(p.relative_to(ctx.cwd)) for p in Path(ctx.cwd).glob("mlruns/*/*/artifacts/*"))[:12]
            if arts:
                lines.append("产物（mlruns/，最多列 12 项）：\n" + "\n".join(arts))
        tail = _tail(res.output_tail)
        if tail:
            lines.append("--- 输出（末尾） ---\n" + tail)
        if res.returncode != 0:
            lines.append(_fail(f"qlib 命令失败（退出码 {res.returncode}）").split("\n")[0])
        return "\n".join(lines)


TOOLS = (FinhackCLITool, FinhackAPITool, QuantPanelTool, QuantBacktestTool, QuantReportTool, QuantTradeTool,
         QuantQlibTool)


def load(ext) -> None:
    """loadn.ext 入口：注册全部量化工具（与内置工具无重名，不做替换）。"""
    for cls in TOOLS:
        ext.register_tool(cls())
