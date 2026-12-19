"""QuantMan 量化工具（引擎扩展）：以 finhack 为量化投研底座。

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
QuantReport         否      研报 markdown → 自包含 html / docx（复用控制面的导出器）
QuantTrade          是      unitrader 只读查询（行情/账户/持仓/委托/成交）；下单未实现
QuantQlib           否      用 qlib 自己的解释器跑 qrun 等命令（可选工具，未装则如实报）
QuantMarketData …   否      数值栈系（QuantMan 自己的配方，JSON 进 JSON 出）
QuantFactor         否      因子诊断：IC / 分层 / 换手 / 衰减，口径显式（lag、持有期）
QuantPerformance    否      绩效指标 + 独立对拍（empyrical / quantstats）+ 自包含 tearsheet
QuantSignals        否      技术指标与信号：warm-up 长度与敏感性、金叉死叉
==================  ======  =============================================================

硬规则（与仓库宪法一致）：不采集数据进共享行情目录（collector / kline cache 一律拒绝）；
回测默认 ``FINHACK_RULE_MODE=versioned``；交易一期只读。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from quantman import finhack as fh
from quantman import trade as tr
from quantman.engine import tools_base
from quantman.lab.paths import panel_path as _lab_panel_path
from quantman.paths import data_root, engine_data_root

# 引擎的工具基类：helmopc.tools.base（只装了旧 loadn 的环境是 loadn.tools.base），解析见 quantman/engine.py
_ToolBase: Any = tools_base()
Tool: Any = _ToolBase.Tool
ToolContext: Any = _ToolBase.ToolContext

TAIL = 1500


def _root() -> Path:
    """工具层的数据根：``QUANTMAN_HOME`` > 引擎数据根的上一级 > ``~/.quantman``。

    控制面起引擎时环境是白名单，``QUANTMAN_HOME`` 靠引擎包装（``quantman-engine``）补齐；包装不在时
    引擎数据根变量（``$HELMOPC_HOME``，旧名 ``$LOADN_HOME``；``<数据根>/engine_home``）一定在，从它反推——
    不靠数据根恰好是 ``~/.quantman``。
    """
    explicit = os.environ.get("QUANTMAN_HOME")
    if explicit:
        return Path(explicit).expanduser()
    return engine_data_root() or data_root()


def _finhack_server() -> str:
    return os.environ.get("QUANTMAN_FINHACK_SERVER", "http://127.0.0.1:5000")


def _panel_path() -> str | None:
    """面板文件的位置；本机没配置返回 None（不猜任何机器上的示例路径）。"""
    return os.environ.get("QUANTMAN_PANEL") or (str(p) if (p := _lab_panel_path()) is not None else None)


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
            panel = _panel_path()
            if panel is None:
                return _fail("本机未配置面板：面板是私有数据，不属于开源发布——"
                             "需要时 quantman init --panel <parquet> 或设 QUANTMAN_PANEL；"
                             "开源行情用 QuantMarketData（先 quantman data fetch-open）")
            if args.get("action") == "info":
                return _preview(fh.panel_info(panel))
            out = args.get("out")
            out_p = str(Path(ctx.cwd) / out) if out else None
            return _preview(fh.panel_slice(
                panel, str(args.get("start") or ""), str(args.get("end") or ""),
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
        from quantman.engine import exporter

        md_to_docx, md_to_html = exporter("md_to_docx"), exporter("md_to_html")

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


def _lab_call(recipe: str, args: dict, ctx: ToolContext, *, timeout_s: float = 900.0, preview: int = 3500) -> str:
    """在数值解释器里执行一个 lab 配方：参数原样透传，结果 JSON 回给模型（长的截断并提示落盘）。"""
    from quantman.lab import LabUnavailable, runtime

    params = {k: v for k, v in args.items() if k != "timeout_s"}  # 各工具已把 action 与 params 摊平
    try:
        res = runtime.run(recipe, params, cwd=Path(ctx.cwd), timeout=float(args.get("timeout_s") or timeout_s),
                          home=_root())
    except LabUnavailable as e:
        return _fail(str(e), "数值栈是可选依赖（源码检出：在仓库目录 pip install -e \".[lab]\"；发布页的 wheel：带上 [lab] 重新安装同一个 wheel）；"
                             "`quantman tools doctor` 可核对")
    if not res.ok:
        err = res.data.get("error", "未知错误")
        tail = (res.data.get("output_tail") or res.output_tail or "")[-800:]
        return _fail(f"{recipe}：{err}", ("解释器输出：" + tail) if tail else "")
    return _preview(res.data, n=preview)


class QuantMarketDataTool(Tool):
    name = "QuantMarketData"
    description = (
        "多资产数据（只读）：期货 cn_future、可转债 cn_cb、场内基金 / ETF cn_fund、指数 cn_index、A 股 cn_stock、"
        "港股 hk_stock、美股 us_stock、外汇与全球品种 global_fx、加密现货 / 永续 global_cryptospot / global_cryptoswap。"
        "params.action=catalog 看数据地图（各市场年份与行数、sqlite 表）；kline 读 K 线（params：market、codes、start、end、"
        "freq=1d、out=工作区相对路径落盘 csv/parquet）；table 查 sqlite 基础表（params：table、where=[\"ts_code='AU2512.SHF'\"…]"
        "只接受「列 运算符 字面量」、columns、order_by、limit、out）——合约乘数 futures_basic、转债条款 cb_basic、基金净值 fund_nav、"
        "财务 astock_finance_*、宏观 econo_* 都在；contracts 速查合约 / 转债 / 基金条款（params：kind=futures|cb|fund、code）。"
        "K 线读取会按 (time, code) 去重并把时间戳归一成交易所本地时间；日线带 date 列。"
        "A 股个股收益必须复权：params 加 adjusted=true 会多给 adj_close 与 ret（close × 复权因子，因子表坏点已抹平）——"
        "行情目录与面板的 close 都是未复权价，直接相减会把送转 / 除权当成亏损。"
        "没有数据中枢的机器用开源数据（akshare）：先 `quantman data fetch-open --market cn_index --codes 000300.SH` 拉到数据根，"
        "kline 自动读取（params.source=open 可强制只用开源数据；返回里的 source 说明用的是哪边）。"
        "audit 是**开工前的体检**：重复入库、整段缺口、复权因子坏点、幸存者偏差——这四类不会报错，"
        "只会让回测悄悄错掉；params：source=panel（面板现取）或 file=工作区里的长表 CSV/parquet（含 time、code）。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string",
                                              "enum": ["catalog", "kline", "table", "contracts", "audit"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 900"}},
                    "required": ["action", "params"]}
    timeout_s = 960

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("market-data", {"action": args.get("action"), **(args.get("params") or {}),
                                         "timeout_s": args.get("timeout_s")}, ctx)


class QuantPricingTool(Tool):
    name = "QuantPricing"
    description = (
        "衍生品与固收定价（JSON 进 JSON 出；口径都显式写出）。params.action："
        "price（期权定价：kind=call|put、style=european|american、S、K、T 年化或 valuation+expiry 日期、r、q、sigma；"
        "model=bs|binomial|heston|mc；engine=auto|python|quantlib（Heston 与美式近似需要 QuantLib））；"
        "implied_vol（price、S、K、T、r、q、kind → 隐含波动率，价格越出无套利区间会如实报）；"
        "surface（期权链文件 → 逐合约 iv：file、date_col、expiry_col、cp_col、strike_col、price_col、underlying_col、r、q、out）；"
        "sabr（F、K 列表、T、iv 列表 → 标定 alpha/beta/rho/nu）；"
        "bond（settlement、maturity、coupon、frequency、face，ytm 与 price 二选一 → 价格 / 到期收益率 / 久期 / 凸性）；"
        "curve（points=[[年限,利率]…]、model=nelson_siegel|svensson|bootstrap|linear、tenors → 零息 / 远期 / 贴现因子）；"
        "payoff（legs=[{kind,K,qty,premium}] → 到期损益表、盈亏平衡点）。利率与波动率都是小数。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string",
                                              "enum": ["price", "implied_vol", "surface", "sabr", "bond", "curve", "payoff"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 900"}},
                    "required": ["action", "params"]}
    timeout_s = 960

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("pricing", {"action": args.get("action"), **(args.get("params") or {}),
                                     "timeout_s": args.get("timeout_s")}, ctx)


class QuantAssetPricingTool(Tool):
    name = "QuantAssetPricing"
    description = (
        "资产定价（收益都是逐期简单收益的小数，年化 252）。收益数据给 params.file（宽表：日期索引 + 资产/因子列；或长表 "
        "date,code,ret[,mv,bm,op,inv,mom]），或 params.panel={start,end} 从面板现取（含退市股、自动算 mv / bm / 12-1 动量）。"
        "params.action：factors_build（specs=[SMB,HML,MOM,RMW,CMA]、rebalance=M|J、weight=vw|ew、pct=[30,70]、out → 因子日收益 "
        "与年化均值 / t 值）；regress（factors、assets、lags → alpha、beta、Newey-West t、R²）；"
        "rolling_beta（asset、factors、window、step、out）；fama_macbeth（factors、window、step → 风险溢价与 t 值）；"
        "event_study（market、events=[{code,date}]、window、est_window → AR / CAR）；replicate（target、assets → 约束最小二乘权重）；"
        "pairs（协整配对：y 与 x 两列价格，或 basket 在形成窗上选 p 值最小的一对 → Engle-Granger 检验、对冲比率、半衰期、阈值进出的回测）。"
        "财务特征必须已按公告日对齐——本工具不做前视检查，attestations 里要写清。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string", "enum": ["factors_build", "regress", "rolling_beta",
                                                                          "fama_macbeth", "event_study", "replicate", "pairs"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 1800"}},
                    "required": ["action", "params"]}
    timeout_s = 1860

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("asset-pricing", {"action": args.get("action"), **(args.get("params") or {}),
                                           "timeout_s": args.get("timeout_s")}, ctx, timeout_s=1800)


class QuantPortfolioTool(Tool):
    name = "QuantPortfolio"
    description = (
        "组合构建与风险（收益为逐期简单收益的小数，periods_per_year 缺省 252，rf 年化小数）。收益数据给 params.file（宽表）"
        "或 cov / mu 直接给矩阵。params.action：optimize（method=equal|min_variance|mean_variance|max_sharpe|risk_parity|"
        "max_diversification|hrp|black_litterman，另有尾部风险类 cvar|cdar|mdd 与鲁棒均值方差 robust（这几个必须要 file 的"
        "每期收益历史；beta 缺省 0.95、robust 的 kappa 是均值错几个标准差、mdd 是启发式）；lb / ub 权重上下限；risk_aversion；"
        "lookback；bl={P,Q,tau,delta,q_annual}；max_assets=k → 最多持有 k 只（子集少时穷举，多时按权重裁剪重解）"
        "→ 权重、风险贡献、分散化比、样本内指标、尾部风险 cvar / cdar / max_drawdown）；"
        "backtest（method、lookback、rebalance=M|Q|Y|天数、cost_bps、out、out_weights → 走样本外净值、与等权 / 最佳单资产"
        "对比、换手）；metrics（assets → 年化收益 / 波动 / 夏普 / 索提诺 / 最大回撤 / VaR / CVaR）；"
        "nested_cv（method、grid=[{参数:值}…]、train、test、inner → 嵌套走样本外：外层测试窗不参与选参数，"
        "并排给出 inner_score_of_picked_mean（偏高）与 optimism_gap）。样本内指标不等于预测，要看样本外用 backtest / nested_cv。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string", "enum": ["optimize", "backtest", "metrics"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 900"}},
                    "required": ["action", "params"]}
    timeout_s = 960

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("portfolio", {"action": args.get("action"), **(args.get("params") or {}),
                                       "timeout_s": args.get("timeout_s")}, ctx)


class QuantVolTool(Tool):
    name = "QuantVol"
    description = (
        "波动率建模（输出一律年化、小数）。数据给 params.file（含 close，可带 open/high/low）与 asset（列名）。"
        "params.action：realized（window → 收盘对收盘 / Parkinson / Garman-Klass / Rogers-Satchell / Yang-Zhang）；"
        "ewma（lam 缺省 0.94 → 条件波动率序列与一步预测评价）；har（HAR-RV：日 / 周 / 月均值，样本内 t 值 + 样本外评价）；"
        "garch（engine=auto 优先 arch 包、dist=normal|t、horizon → omega/alpha/beta、持续性、半衰期、 Term 预测）；"
        "evaluate（realized、forecasts=[列…] → MSE / QLIKE / Mincer-Zarnowitz，两两 DM 检验）；"
        "target_vol（target、cap、lam → 波动率目标策略与未管理对比）。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string",
                                              "enum": ["realized", "ewma", "har", "garch", "evaluate", "target_vol"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 900"}},
                    "required": ["action", "params"]}
    timeout_s = 960

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("volatility", {"action": args.get("action"), **(args.get("params") or {}),
                                        "timeout_s": args.get("timeout_s")}, ctx)


class QuantOptionsTool(Tool):
    name = "QuantOptions"
    description = (
        "期权（行情在 QuantMan 数据根 data/options/，不在共享行情目录）。params.action："
        "status（已采集的交易所 / 日期范围 / 合约数）；fetch（exchanges=[SSE,SZSE,CFFEX…]、start、end → 增量采集 tushare 期权日线，"
        "需要 TUSHARE_TOKEN 或 QUANTMAN_TUSHARE_CONF；慢，一次别超过一年）；import（file、kind=daily|basic、exchange → 导入同口径 CSV）；"
        "chain（exchange=SSE、underlying=510050、start、end、out → 期权链：标的收盘价、剩余期限 T、隐含波动率 iv、iv_status）；"
        "greeks（file → 逐合约 delta/gamma/vega/theta/rho）；"
        "strategy（file、strategy=covered_call|protective_put|collar|long_call|long_put|long_straddle|short_straddle|"
        "bull_call_spread|bear_put_spread|risk_reversal、target_dte、min_dte、per_unit=10000、fee_per_contract、capital、out → "
        "逐日盯市的权益、逐笔交易、年化指标与标的买入持有对比）。定价与曲线分析用 QuantPricing。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string",
                                              "enum": ["status", "fetch", "import", "chain", "greeks", "strategy"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 3600"}},
                    "required": ["action", "params"]}
    timeout_s = 3700

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("options", {"action": args.get("action"), **(args.get("params") or {}),
                                     "timeout_s": args.get("timeout_s")}, ctx, timeout_s=3600)


class QuantAttributionTool(Tool):
    name = "QuantAttribution"
    description = (
        "归因：把「赚了多少」拆成「从哪赚的」。params.action："
        "brinson（weights_p / weights_b / returns_p / returns_b 四个「类别→数值」对象，或 table=长表 + "
        "category/weight_p/weight_b/return_p/return_b 列名 → 配置 / 选股 / 交互三效应，逐类别明细，"
        "三效应之和恒等于超额收益，残差显式给出）；"
        "factor（returns、factors={因子:序列}、periods_per_year → 每个因子的年化贡献 beta×均值、alpha、R²；"
        "因子完全共线会直接报错，不返回任意解）；"
        "pnl（trades=[{code,qty,price,date}]、prices（长表或宽表）、as_of → 逐标的已实现 / 未实现盈亏，"
        "移动加权平均成本配对，不把浮盈当已赚）。收益一律逐期简单收益的小数。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string", "enum": ["brinson", "factor", "pnl"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 600"}},
                    "required": ["action", "params"]}
    timeout_s = 660

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("attribution", {"action": args.get("action"), **(args.get("params") or {}),
                                         "timeout_s": args.get("timeout_s")}, ctx)


class QuantFactorTool(Tool):
    name = "QuantFactor"
    description = (
        "因子诊断（自研实现，口径显式写回）：信号日 t 收盘才有因子，缺省 lag=1（t+1 日收盘建仓；lag=0 是 alphalens 的缺省，"
        "用 t 日收盘算的因子在 lag=0 下是前视），持有 h 期收益 = P(t+lag+h)/P(t+lag)−1（逐期复利；持有期里缺行情即记缺失，不跳过缺口）。数据给 params.prices（宽表价格）"
        "+ params.factor（date/code/factor 长表），或 params.file 长表含 close；只给 ret 时必须写 ret_convention=prev|next。"
        "params.action：summary（先看这个：IC、分层、换手、衰减，外加 lag=0 与给定 lag 的对照——差一个量级就提示前视）；"
        "ic（periods=[1,5,10,20]、method=spearman|pearson、min_obs → 均值 / ICIR / t 值 / 胜率）；"
        "quantile（quantiles=5、binning=value|rank → 各组平均收益、单调性、多空）；turnover（因子秩自相关、头尾组换手）；"
        "decay（max_shift → 因子往前挪 k 期的 IC，看信息半衰期）；"
        "cross_check（装了 alphalens-reloaded 才可用：同一份数据两边算，逐项给最大差）。out 可落 IC / 分层 / 换手序列。"
        "多期收益相邻信号日重叠，t 值未做重叠修正——研报里要写。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string",
                                              "enum": ["summary", "ic", "quantile", "turnover", "decay", "cross_check"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 900"}},
                    "required": ["action", "params"]}
    timeout_s = 960

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("factor", {"action": args.get("action"), **(args.get("params") or {}),
                                    "timeout_s": args.get("timeout_s")}, ctx)


class QuantPerformanceTool(Tool):
    name = "QuantPerformance"
    description = (
        "绩效分析与独立对拍：params.file（日期 + 一列或多列每期收益；nav=true 表示输入是净值 / 价格水平）。"
        "params.action：stats（自有指标 + cross_check：装了 empyrical-reloaded 时夏普 / 年化 / 波动 / 最大回撤 / 卡玛 / "
        "标准索提诺逐项对拍并列出差异；sortino 是旧口径「负收益子集标准差」，sortino_ddr 才是标准下行偏差——新研报用后者；"
        "benchmark=列名 → 超额指标）；tearsheet（out=工作区内 .html → 自包含的绩效报告：指标表、净值、回撤、月度热力图；"
        "engine=quantstats 时改由 quantstats 在它自己的解释器里出报表，口径以它为准）。"
        "年化因子按日期频率推断，不指定也不会把月度收益按 252 年化。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string", "enum": ["stats", "tearsheet"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 900"}},
                    "required": ["action", "params"]}
    timeout_s = 960

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("performance", {"action": args.get("action"), **(args.get("params") or {}),
                                         "timeout_s": args.get("timeout_s")}, ctx)


class QuantSignalsTool(Tool):
    name = "QuantSignals"
    description = (
        "技术指标与信号（单标的 OHLCV：params.file，列 date / close，可带 open / high / low / volume）。"
        "indicators 是规格列表：sma(n)、ema(n)、wma(n)、rsi(n)、roc(n)、vol(n)、macd(f,s,sig)、boll(n,k)、atr(n)、kdj(n,m1,m2)、obv；"
        "EMA 缺省 SMA 种子（TA-Lib 口径，ema_seed=first 换口径），ROC 是小数，KDJ 初值 50。"
        "params.action：indicators（→ 每个指标的 warmup 与末值，out 可落 parquet / csv）；"
        "events（fast / slow 是算出来的列名，slow 也可以是数值如 0 → 金叉 / 死叉：今天严格在上（下）、昨天在不高于（不低于），"
        "相等不算穿越；最早次日才能照此交易）；warmup（→ 把历史逐段截短重算，量末尾几行的差，给出 stable_history："
        "递推型指标要远多于 warmup 的历史才稳定——回测的 warm-up 不够，样本开头的指标值就与实盘不一致）。")
    input_schema = {"type": "object",
                    "properties": {"action": {"type": "string", "enum": ["indicators", "events", "warmup"]},
                                   "params": {"type": "object", "description": "该 action 的参数（见工具说明）"},
                                   "timeout_s": {"type": "integer", "description": "超时秒数，缺省 600"}},
                    "required": ["action", "params"]}
    timeout_s = 660

    async def execute(self, args: dict, ctx: ToolContext) -> str:
        return _lab_call("signals", {"action": args.get("action"), **(args.get("params") or {}),
                                     "timeout_s": args.get("timeout_s")}, ctx)


TOOLS = (FinhackCLITool, FinhackAPITool, QuantPanelTool, QuantBacktestTool, QuantReportTool, QuantTradeTool,
         QuantQlibTool, QuantMarketDataTool, QuantPricingTool, QuantAssetPricingTool, QuantPortfolioTool, QuantVolTool,
         QuantOptionsTool, QuantAttributionTool, QuantFactorTool, QuantPerformanceTool, QuantSignalsTool)


def load(ext) -> None:
    """引擎扩展入口：注册全部量化工具（与内置工具无重名，不做替换），再挂上数据根 tools.d 里的声明式自定义工具。"""
    for cls in TOOLS:
        ext.register_tool(cls())
    from quantman import customtools

    customtools.register(ext, _root())      # 坏的说明不阻塞引擎：原因用 `quantman tools custom` 看
