"""给 dashboard 的「能力」视图：QuantMan 会什么、靠什么会、数据在哪、环境是否就绪。

用户的第一印象是「能力黑盒」——所以把工具、技能、数字员工、数据地图、运行环境摆在一页上，每一条都用人话说它干什么。
全部只读。慢的两块（数据地图要数几十张表的行数、环境体检要起子进程）放后台线程算并缓存，首屏先回「加载中」。
"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .engine import ENGINE
from .paths import data_root, packs_dir

TOOL_CATEGORIES: dict[str, str] = {
    "data": "数据", "backtest": "回测与执行", "pricing": "定价", "models": "资产定价与组合", "factor": "因子与信号",
    "delivery": "交付与交易",
}

# 工具矩阵：name → (分类, 一句话, 只读?, 典型用法)。与 packs/extensions/quant_tools.py 的工具面一致（17 个）。
TOOLS: list[tuple[str, str, str, bool, str]] = [
    ("QuantMarketData", "data", "多品种数据：期货 / 可转债 / 基金 / 指数 / 外汇 / 加密 / 港美股的 K 线与数据中枢的基础表（合约乘数、转债条款、净值、财务、宏观）",
     False, "螺纹钢主力 2016 年以来的日线；沪金合约的乘数"),
    ("QuantPanel", "data", "A 股面板（含退市股，2014 起）：概况、按时间切片、算因子", False, "面板有哪些列；切 2023 年的收盘价与市值"),
    ("FinhackAPI", "data", "finhack 自带服务的只读查询：因子覆盖、回测列表、数据覆盖", True, "已经算过哪些因子"),
    ("QuantPricing", "pricing", "期权与固收定价：BS / 二项树 / Heston / 蒙特卡洛、希腊字母、隐含波动率、SABR、债券久期、收益率曲线",
     False, "50ETF 平值认购的 delta；10 年期国债 +100bp 的损失"),
    ("QuantOptions", "pricing", "期权行情与策略：采集期权日线、拼期权链、算希腊字母、备兑 / 领口 / 跨式等策略逐日盯市回测",
     False, "备兑开券相对持有 50ETF 的收益与回撤"),
    ("QuantAssetPricing", "models", "资产定价：三因子五因子构建、时序回归（Newey-West）、Fama-MacBeth、事件研究、收益复制、协整配对",
     False, "A 股 2015 年以来 SMB / HML 的溢价与 t 值"),
    ("QuantPortfolio", "models", "组合优化：均值方差 / 最小方差 / 最大夏普 / 风险平价 / HRP / Black-Litterman；"
     "尾部风险类（最小 CVaR / CDaR、低回撤启发式、鲁棒均值方差）、持仓只数约束、嵌套走样本外验证",
     False, "股债金商四类 ETF 的风险平价样本外表现；最多持有 3 只的最小 CVaR 组合"),
    ("QuantPerformance", "models", "绩效与对拍：年化 / 夏普 / 回撤 / 标准索提诺，与 empyrical、quantstats 两个独立库逐项对拍，"
     "自包含的绩效报告", False, "这条净值曲线的夏普是多少；和 quantstats 算的差在哪"),
    ("QuantFactor", "factor", "因子诊断：IC（逐日截面 Spearman）、分层收益与多空、换手与秩自相关、IC 衰减；建仓滞后 lag 显式"
     "（缺省 t+1 收盘），并对照 lag=0 提示前视", False, "这个因子持有 5 天的 IC 与多空收益；把因子往前挪 3 天还剩多少预测力"),
    ("QuantSignals", "factor", "技术指标与信号：SMA / EMA / RSI / MACD / 布林带 / ATR / KDJ / OBV，每个指标的 warm-up 长度与敏感性，"
     "金叉死叉事件", False, "5 日均线上穿 20 日均线的日子；RSI(14) 要多少根 K 线才稳定"),
    ("QuantVol", "models", "波动率：GARCH / HAR / EWMA、预测评价、目标波动策略", False, "沪深 300ETF 的 GARCH 参数与 10% 目标波动"),
    ("FinhackCLI", "backtest", "在自建 finhack 项目里跑命令：数据体检、因子计算、训练、回测（自动留运行记录）",
     False, "买入持有 600036.SH 的 2023 年回测"),
    ("QuantBacktest", "backtest", "读回测结果：年化收益、夏普、回撤、超额、跟踪误差等结构化指标", True, "这次回测的夏普与最大回撤"),
    ("QuantQlib", "backtest", "用 qlib（微软开源量化框架）自己的解释器跑工作流：Alpha158 + LightGBM 的预测与组合", False,
     "用 LightGBM 预测未来 20 日收益"),
    ("QuantAttribution", "models", "归因：Brinson 配置 / 选股 / 交互三效应、因子贡献、逐标的已实现与未实现盈亏",
     False, "组合相对沪深 300 的超额里，多少来自行业配置"),
    ("QuantReport", "delivery", "把研报导出为自包含的 HTML / Word", False, "把这份研报导出 HTML"),
    ("QuantTrade", "delivery", "只读查账户：资金、持仓、委托、成交、最新价（一期不做下单）", True, "现在各账户的资金与持仓"),
]

WORKFLOW: list[dict[str, str]] = [
    {"title": "任务书", "desc": "内置 33 个任务书（也可以自己写）：研究问题、数据口径、评价方法、要交什么。每个任务是一个可核查的问题，不是一句话。"},
    {"title": "研究员自主研究", "desc": "loadn 引擎驱动的研究员调 17 个工具：查数据、写脚本、算因子、定价、回测、出图；每一步都有事件留痕，每个数字都落盘。"},
    {"title": "独立复核", "desc": "审稿人与风控官两个数字员工各复核一遍：结论是否被证据支持、方法是否成立、费用敏感性够不够；问题要么修、要么如实写分歧。"},
    {"title": "确定性门禁", "desc": "五道门由代码裁决，不由模型说了算——引擎说做完了不算做完。"},
]
GATES: list[dict[str, str]] = [
    {"gate": "attestations", "label": "声明齐全", "desc": "前视偏差、幸存者偏差、规则模式三项声明必须写"},
    {"gate": "rule_mode", "label": "规则模式", "desc": "回测必须按模拟当日有效的规则版本撮合；没回测的要明写「未回测」"},
    {"gate": "universe", "label": "股票池含退市", "desc": "研究个股必须用含退市股的股票池"},
    {"gate": "lookahead", "label": "前视偏差扫描", "desc": "静态扫描脚本里 shift(-n) 这类把未来写进信号的写法"},
    {"gate": "numbers", "label": "数字可溯源", "desc": "研报里每个带小数 / 百分号的数字都要能回溯到回测结果或登记的证据文件"},
]

_FM = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)


def _front(path: Path) -> dict[str, str]:
    try:
        m = _FM.match(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}
    out: dict[str, str] = {}
    for ln in (m.group(1) if m else "").splitlines():
        k, _, v = ln.partition(":")
        if k.strip() in ("name", "description", "tools"):
            out[k.strip()] = v.strip()
    return out


def skills() -> list[dict[str, str]]:
    root = packs_dir()
    if root is None:
        return []
    out = []
    for p in sorted((root / "skills").glob("*/SKILL.md")):
        fm = _front(p)
        out.append({"id": p.parent.name, "name": fm.get("name") or p.parent.name, "description": fm.get("description", "")})
    return out


def agents() -> list[dict[str, str]]:
    root = packs_dir()
    if root is None:
        return []
    out = []
    for p in sorted((root / "agents").glob("*.md")):
        fm = _front(p)
        out.append({"id": fm.get("name") or p.stem, "description": fm.get("description", ""), "tools": fm.get("tools", "")})
    return out


# ------------------------------------------------------------------ 慢的两块：后台算 + 缓存
_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()
_RUNNING: set[str] = set()
_STARTED: dict[str, float] = {}      # 后台线程起来的时刻：算太久就不再回「加载中」
DEADLINE_S = 60.0                    # 慢的一块最多让人看 60 秒「加载中」，之后如实回 error 与原因


def _error(why: str) -> dict[str, str]:
    """算不出来的一块：``status: error`` 与原因。原因同时放三处——``reason`` 是接口说的名字，``note`` 给现有界面
    （能力页的数据地图读它），``error`` 给旧界面；值相同，谁读都说得出为什么。"""
    return {"status": "error", "reason": why, "note": why, "error": why}


def _background(key: str, ttl: float, fn: Callable[[], Any], now: float | None = None) -> tuple[bool, Any]:
    """(是否就绪, 值)。没缓存或过期就在后台线程里算（同一键不重复起线程），这次先回未就绪。

    线程起了超过 ``DEADLINE_S`` 秒还没算完：回 ``{"status": "error", "reason": …}``，不再回「加载中」——
    净室实测（2026-12-22）：pip 安装、没配引擎的机器上，data / env 两块起服 15 分钟、多次请求后仍是「加载中」，连 error 都没有。
    后台真算完了，下一次请求照常给结果；后台抛异常也如实写 error 与原因（此前写成 ready 外挂一个 error 字段）。
    """
    t = now or time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and t - hit[0] < ttl:
            return True, hit[1]
        if key in _RUNNING:
            if hit:
                return False, hit[1]            # 过期重算期间：先回旧值
            if t - _STARTED.get(key, t) > DEADLINE_S:
                why = f"后台算了超过 {DEADLINE_S:.0f} 秒还没出结果（可能卡在子进程 / 网络探测上）——稍后再试"
                return False, _error(why)
            return False, None
        _RUNNING.add(key)
        _STARTED[key] = t

    def work() -> None:
        try:
            val = fn()
        except (Exception, SystemExit) as e:  # noqa: BLE001 — 展示用的缓存失败不该炸请求
            # SystemExit 必须单独接：threading 会把它静默吞掉、except Exception 也接不住——旧代码里这条线程无声退掉，
            # 缓存没写、占位没放，表现就是一直 loading、连 error 都没有（与净室现场同一种表现；现场本身没能复现确认）
            why = (f"后台计算中途退出（SystemExit {e.code}）" if isinstance(e, SystemExit)
                   else (str(e) or type(e).__name__))[:200]
            val = _error(why)
        finally:
            with _LOCK:
                _RUNNING.discard(key)
                _STARTED.pop(key, None)
        with _LOCK:
            _CACHE[key] = (time.time(), val)

    threading.Thread(target=work, name=f"qm-cap-{key}", daemon=True).start()
    return False, (hit[1] if hit else None)


def _data_catalog() -> dict[str, Any]:
    """数据地图：市场（行数与年份）、期权行情库、基础表数量。数值栈不可用时如实写。"""
    from .lab import LabUnavailable, runtime

    try:
        res = runtime.run("market-data", {"action": "catalog"}, cwd=str(data_root()), home=data_root(), timeout=180)
    except LabUnavailable as e:
        return {"status": "unavailable", "note": str(e)}
    if not res.ok:
        return {"status": "error", "note": str(res.data.get("error") or "")[:200]}
    cat = res.data
    markets = []
    for m in cat.get("markets") or []:
        f = (m.get("freqs") or {}).get("1d") or {}
        markets.append({"name": m.get("name"), "desc": m.get("desc"), "rows": f.get("rows"),
                        "years": f.get("yearly_parquet"), "minute": "1m" in (m.get("freqs") or {})})
    tables = cat.get("tables") or []
    return {"status": "ready", "markets": markets, "tables": len(tables),
            "tables_with_desc": [t for t in tables if t.get("desc")][:80],
            "options": {k: v for k, v in (cat.get("options") or {}).items() if k != "dir"},
            "open": cat.get("open_data") or {},
            "open_sources": list(SOURCES) if (SOURCES := __import__("quantman.lab.opendata", fromlist=["SOURCES"]).SOURCES) else [],
            "hub_note": "本机数据中枢（私有数据，只读挂接）——不属于 QuantMan 的开源发布；没有它的机器用开源数据"
                        "（akshare：A 股 / 指数 / ETF / 期货；港美股另有 yfinance 这条非官方的路）"}


def _environment() -> dict[str, Any]:
    """运行环境：版本、工具注册表逐条体检。起几个子进程，几秒钟。"""
    from . import __version__ as ver
    from . import tools as t
    from .doctor import run_all

    probes = []
    for p in run_all():
        probes.append({"name": p.name, "status": p.status, "required": p.required, "detail": p.detail})
    try:
        reg = t.doctor()
    except t.RegistryError as e:
        reg = []
        probes.append({"name": "tools.yaml", "status": "fail", "required": False, "detail": str(e)})
    for s in reg:
        probes.append({"name": s.name, "status": s.status, "required": s.required, "detail": s.detail})
    try:
        from importlib.metadata import PackageNotFoundError, version

        engine_ver = version(ENGINE)
    except PackageNotFoundError:
        engine_ver = "?"
    # ``engine`` / ``engine_version`` 是正式字段；``loadn`` 给旧界面留一版（值同 engine_version）
    return {"version": ver, "engine": ENGINE, "engine_version": engine_ver,
            "loadn": engine_ver, "probes": probes}


def _block(ready: bool, val: Any) -> dict[str, Any]:
    """慢的一块：就绪就把值摊开（status 取值里的，没有就是 ready）；过期重算中先回「加载中」；
    后台给了 error（超时 / 抛异常）原样回——绝不负责任地一直说「加载中」。"""
    if ready:
        return {"status": "ready", **val} if isinstance(val, dict) else {"status": "ready", "value": val}
    if isinstance(val, dict) and val.get("status") == "error":
        return dict(val)
    return {"status": "loading"}


def capabilities() -> dict[str, Any]:
    ready_env, env = _background("env", 300, _environment)
    ready_data, data = _background("data", 1800, _data_catalog)
    return {
        "version": __version__,
        "tools": [{"name": n, "category": c, "category_label": TOOL_CATEGORIES[c], "desc": d, "read_only": ro, "example": ex}
                  for n, c, d, ro, ex in TOOLS],
        "categories": TOOL_CATEGORIES,
        "workflow": WORKFLOW,
        "gates": GATES,
        "skills": skills(),
        "agents": agents(),
        "data": _block(ready_data, data),
        "env": _block(ready_env, env),
    }
