"""给 dashboard 的「运行 / 案例 / 能力」视图：把研究工作区、下发记录、任务库拼成一眼能看懂的东西。

用户看 dashboard 要回答三个问题：这是什么、它正在做什么、做出来了什么。所以这里不只给「会话列表 + 日志」，
而是给每次研究一个有标题、有领域、有头条结论、有门禁结论、有过程时间线的对象。全部只读、不调模型。

- ``runs()``：最近的研究运行（ enriched：任务标题 / 领域 / 头条结论 / 是否作废 / 在跑的下发信息 ）
- ``run_detail()``：一次研究的过程时间线（事件流里的工具调用与文字）、声明与证据、各道门的结果、产物清单
- ``headline()``：研报里「结论先行」那一节的前几条（卡片上直接看结论，不用点开）
"""
from __future__ import annotations

import calendar
import json
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import research_files as rf
from ._cache import BoundedCache
from .paths import data_root
from .sessions import RunInfo, load_runs

# 领域：任务书 front-matter 的 domain；dashboard 的分组与筛选用
DOMAINS: dict[str, tuple[str, str]] = {
    "options": ("期权", "定价、隐含波动率、备兑 / 领口等策略"),
    "futures": ("期货与 CTA", "时序动量、期限结构、协整配对"),
    "equity-factor": ("股票因子", "因子模型、异象、IC 与分层"),
    "equity-timing": ("择时与市场", "均线择时、日历效应、回撤、指数与定投"),
    "portfolio": ("组合与配置", "风险平价、均值方差、Black-Litterman"),
    "volatility": ("波动率", "GARCH / HAR / EWMA、目标波动"),
    "funds": ("基金与可转债", "风格归因、双低策略"),
    "macro": ("宏观与固收", "收益率曲线、久期"),
    "cross-asset": ("跨资产", "股 / 债 / 金 / 比特币的相关性"),
    "ops": ("数据与复核", "数据体检、独立复核、账户快照"),
}
GATE_LABELS = {
    "attestations": "声明齐全", "rule_mode": "规则模式", "universe": "股票池含退市",
    "lookahead": "前视偏差扫描", "numbers": "数字可溯源",
    # 警告级诊断（不参与裁决）：记号 [!] 提醒 / [‼] 风险
    "diag:non_causal": "诊断·非因果写法", "diag:warmup_sensitivity": "诊断·起点敏感性",
    "diag:decl:attempts_missing": "声明·试验台账", "diag:decl:backtests_understated": "声明·累计回测次数",
    "diag:decl:multiple_testing": "声明·多重检验", "diag:decl:model_missing": "声明·所用模型",
    "diag:decl:cutoff_unknown": "声明·知识截止日", "diag:decl:backtest_start_missing": "声明·回测起点",
    "diag:decl:cutoff_violation": "声明·参数化前视", "diag:decl:model_mismatch": "声明·模型与会话记录不一致",
    "diag:decl:report_section_missing": "声明·研报缺「研究声明」一节",
}
_INVALID_MARK = "【作废"
_HEADLINE_MAX = 420

# 读文件的缓存：键带 (路径, 大小, 修改时间)，文件变了自然失效。dashboard 每 10 秒轮询一次运行列表，
# 不缓存的话每次都要重读几十份研报与在跑研究的事件流（每次 2–5 秒）。满了淘汰最久没用的（不是整体清空）。
_CACHE_MAX = 10_000
_CACHE = BoundedCache(_CACHE_MAX)


def _cached(key: tuple, fn: Callable[[], Any]) -> Any:
    if key not in _CACHE:
        _CACHE[key] = fn()
    return _CACHE[key]


def _stamp(p: Path) -> tuple:
    try:
        st = p.stat()
        return (str(p), st.st_size, int(st.st_mtime))
    except OSError:
        return (str(p), -1, -1)


def domain_of(task: Any) -> str:
    """任务的领域键：front-matter 的 domain；没有就按 id 猜一个（老的 / 用户自己写的任务书）。"""
    dom = str(getattr(task, "domain", "") or "")
    if dom in DOMAINS:
        return dom
    tid = str(getattr(task, "id", "") or "")
    for key, words in (("options", ("option",)), ("futures", ("futures", "fut-", "stat-arb", "carry")),
                       ("portfolio", ("portfolio", "allocation")), ("volatility", ("volatility", "garch")),
                       ("funds", ("fund", "convertible")), ("macro", ("yield", "curve", "bond")),
                       ("cross-asset", ("cross-asset", "correlation")), ("ops", ("data-health", "review", "account"))):
        if any(w in tid for w in words):
            return key
    return "equity-factor" if any(w in tid for w in ("factor", "alpha", "momentum", "beta", "survivor", "low-vol", "liquidity")) \
        else "equity-timing"


def task_index(root: Path | None = None) -> dict[str, Any]:
    from . import tasks as tk

    return {t.id: t for t in tk.load_tasks(root)}


def _task_for(r: RunInfo, tasks: dict[str, Any]) -> Any | None:
    """这次研究对应的任务书：按 tag（下发时写的任务 id），否则按工作区名里的那段前缀匹配（slug 会截到 27 字符）。"""
    name = r.name
    if name in tasks:
        return tasks[name]
    stem = r.slug.split("-", 2)[2] if len(r.slug.split("-", 2)) == 3 else r.slug
    cands = [t for k, t in tasks.items() if k.startswith(stem[:24])]
    return cands[0] if len(cands) == 1 else None


# ------------------------------------------------------------------ 研报与头条结论
def _main_report(ws: Path) -> Path | None:
    """主研报：artifacts/ 下最大的那份 markdown（图多表多的那份）；被作废的也算（由调用方标记）。"""
    arts = ws / "artifacts"
    if not arts.is_dir():
        return None
    mds = [p for p in arts.glob("*.md") if p.is_file() and not p.is_symlink()]
    return max(mds, key=lambda p: p.stat().st_size) if mds else None


_HEAD = re.compile(r"^#+\s*.*(结论|摘要|TL;?DR).*?$", re.M)
_BULLET = re.compile(r"^\s*[\\*]*\s*(?:\d+[.、)\]]|[-*•])\s*[\\*]*\s*(.+)$")
_POINT_MAX = 260


def _clean(text: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\*\*([^*]*)\*\*", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("\\.", ".").replace("\\", "")
    return re.sub(r"[*\s]+", " ", text).strip()


def headline(ws: Path) -> dict[str, Any]:
    """研报的头条结论：优先「结论先行」一节的前 2 条，否则开头的非标题段落。带是否作废。"""
    p = _main_report(ws)
    if p is None:
        return {"text": "", "points": [], "report": None, "invalidated": False}
    return _cached(("headline", _stamp(p)), lambda: _headline(p))


def _headline(p: Path) -> dict[str, Any]:
    try:
        txt = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"text": "", "points": [], "report": p.name, "invalidated": False}
    invalidated = _INVALID_MARK in txt[:600]
    m = _HEAD.search(txt)
    body = txt[m.end():] if m else txt
    points: list[str] = []
    # 标题行本身可能带行内说明（「## 结论先行（2026-12-13）」）：m.end() 只切到行内匹配末尾，
    # 残余的「）」或标题正文会被下一条正则当成列表项吃进来——先丢掉标题所在的那一整行。
    for ln in (body.splitlines()[1:] if m else body.splitlines()):
        s = ln.strip()
        if s.startswith("#") and points:
            break
        b = _BULLET.match(s)
        if b:
            pt = _clean(b.group(1))
            if len(pt) >= 8:
                points.append(pt)
        if len(points) >= 2 or (points and len(points[0]) > _HEADLINE_MAX):
            break
    if not points and not m:
        paras = [_clean(x) for x in body.split("\n\n") if len(_clean(x)) > 30 and not _clean(x).startswith(("#", ">", "|", "!", "---"))]
        if paras:
            points = [paras[0]]
    cut = [pt if len(pt) <= _POINT_MAX else pt[:_POINT_MAX - 1] + "…" for pt in points]
    return {"text": cut[0] if cut else "", "points": cut, "report": f"artifacts/{p.name}", "invalidated": invalidated}


# ------------------------------------------------------------------ 过程时间线
def _ts(message: dict) -> str:
    """消息 id 里带时间戳（msg_20261213191615…）→ HH:MM:SS；没有就空。"""
    mid = str(message.get("id") or "")
    m = re.match(r"msg_(\d{14})", mid)
    return f"{m.group(1)[8:10]}:{m.group(1)[10:12]}:{m.group(1)[12:14]}" if m else ""


def _tool_summary(name: str, inp: dict) -> str:
    """工具调用的一句话摘要：让人一眼看出它在干什么（命令取说明、文件取路径、数值工具取 action）。"""
    inp = inp if isinstance(inp, dict) else {}
    n = name
    if n in ("Bash",):
        s = str(inp.get("description") or "")
        if not s:
            cmd = str(inp.get("command") or "").replace("\n", " ")
            s = cmd[:90] + ("…" if len(cmd) > 90 else "")
        return s
    if n in ("Write", "Edit", "MultiEdit", "Read", "NotebookEdit"):
        return str(inp.get("file_path") or inp.get("notebook_path") or "")
    if n in ("QuantMarketData", "QuantPricing", "QuantAssetPricing", "QuantPortfolio", "QuantVol", "QuantOptions"):
        a = str(inp.get("action") or "")
        p = inp.get("params") if isinstance(inp.get("params"), dict) else {}
        bits = [str(p.get(k)) for k in ("market", "underlying", "method", "strategy", "action", "file") if p.get(k)]
        return " ".join([a, *bits]).strip()
    if n == "FinhackCLI":
        return " ".join(str(x) for x in (inp.get("args") or []))[:100]
    if n == "Task":
        return str(inp.get("description") or inp.get("subagent_type") or "")
    if n == "Skill":
        return str(inp.get("command") or "")
    return json.dumps(inp, ensure_ascii=False)[:80] if inp else ""


def steps(ws: Path, cap: int = 600) -> list[dict]:
    """研究过程时间线：工具调用与研究员的文字（去掉逐 token 的流事件）。超过 cap 时保留开头与结尾。"""
    p = ws / "work" / "stream.jsonl"
    if not p.is_file():
        return []
    out: list[dict] = []
    try:
        with p.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"stream_event"' in line[:60] or len(line) > 400_000:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                t = e.get("type")
                msg = e.get("message") if isinstance(e.get("message"), dict) else {}
                content = msg.get("content")
                if t == "assistant" and isinstance(content, list):
                    for it in content:
                        if not isinstance(it, dict):
                            continue
                        if it.get("type") == "tool_use":
                            out.append({"kind": "tool", "name": str(it.get("name")), "summary": _tool_summary(str(it.get("name")), it.get("input")),
                                        "ts": _ts(msg)})
                        elif it.get("type") == "text" and str(it.get("text") or "").strip():
                            out.append({"kind": "text", "name": "研究员", "summary": str(it["text"]).strip()[:240],
                                        "ts": _ts(msg)})
                elif t == "user" and isinstance(content, list):
                    for it in content:
                        if isinstance(it, dict) and it.get("type") == "tool_result" and it.get("is_error"):
                            c = it.get("content")
                            txt = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                            out.append({"kind": "error", "name": "工具报错", "summary": txt.strip()[:200], "ts": ""})
                elif t == "plan":
                    plan = e.get("plan") or e.get("plan_text") or ""
                    txt = json.dumps(plan, ensure_ascii=False)[:200] if not isinstance(plan, str) else plan[:200]
                    if txt.strip().strip('"'):
                        out.append({"kind": "plan", "name": "计划", "summary": txt, "ts": ""})
    except OSError:
        return out
    if len(out) > cap:
        half = cap // 2
        return out[:half] + [{"kind": "marker", "name": f"… 中间省略 {len(out) - cap} 步 …", "summary": "", "ts": ""}] + out[-half:]
    return out


# ------------------------------------------------------------------ 列表与详情
def _attestations(ws: Path) -> dict:
    p = ws / "attestations.json"
    if not p.is_file():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _gates(ws: Path) -> list[dict]:
    p = ws / "work" / "verdict.json"
    if not p.is_file():
        return []
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for g in d.get("gates") or []:
        if isinstance(g, dict):
            name = str(g.get("gate") or "")
            out.append({"gate": name, "label": GATE_LABELS.get(name, name),
                        "passed": bool(g.get("passed")), "detail": str(g.get("detail") or "").strip(),
                        # 警告级诊断的分级：warn 提醒（琥珀）/ risk 关系不满足（红）；裁决类为空串
                        "severity": str(g.get("severity") or ""),
                        "diagnostic": name.startswith("diag:")})
    return out


def _live_turns(ws: Path) -> int:
    p = ws / "work" / "stream.jsonl"
    if not p.is_file():
        return 0
    return _cached(("turns", _stamp(p)), lambda: _count_turns(p))


def _count_turns(p: Path) -> int:
    n = 0
    try:
        with p.open("rb") as fh:
            for line in fh:
                if line.startswith(b'{"type": "assistant"'):
                    n += 1
    except OSError:
        return n
    return n


def last_step(ws: Path) -> dict[str, str]:
    """在跑的研究最新一步：只读事件流的末尾 512KB（文件可能有几十 MB），取最后一次工具调用的名字与摘要。"""
    p = ws / "work" / "stream.jsonl"
    if not p.is_file():
        return {}
    return _cached(("last", _stamp(p)), lambda: _last_step(p))


def _last_step(p: Path) -> dict[str, str]:
    try:
        size = p.stat().st_size
        with p.open("rb") as fh:
            fh.seek(max(0, size - 524288))  # 末尾 512KB：模型长输出时逐 token 的事件能占满几十 KB
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return {}
    for line in reversed(chunk.split("\n")):
        if '"tool_use"' not in line or not line.startswith("{"):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        # 先取出来再判类型：条件表达式里把同一个取值写两遍，类型检查器（mypy 2.5 起）不把前一半的判定用到后一半上
        content = msg.get("content")
        items = content if isinstance(content, list) else []
        for it in reversed(items):  # 一条消息里可能并排几个工具调用：最后一个才是最新的
            if isinstance(it, dict) and it.get("type") == "tool_use":
                return {"name": str(it.get("name")), "summary": _tool_summary(str(it.get("name")), it.get("input")), "ts": _ts(msg)}
    return {}


def _degenerate(ws: Path) -> dict | None:
    """这一轮引擎报了成功、其实是乱码或空转收工（session.json 的 degenerate）。"""
    rec = _json_file(ws / "work" / "session.json")
    d = (rec or {}).get("degenerate")
    return d if isinstance(d, dict) and d else None


# 引擎因模型端点拒绝而退出时留在 work/stderr.log 里的那一行
_PROVIDER_ERROR = re.compile(r"^provider error:\s*(.+)$", re.M)


def _classify_endpoint_error(text: str) -> dict:
    """把 provider error 那一行翻译成人话：是哪一类、怎么办。先看状态码，再用关键词兜底（各家网关的措辞不同）。"""
    low = text.lower()
    m = re.search(r"\b([45]\d\d)\b", text)
    code = m.group(1) if m else ""
    status = f"HTTP {code}" if code else ""
    key_bad = ("api key" in low or "api_key" in low or "apikey" in low) and any(k in low for k in ("invalid", "incorrect", "无效"))
    if code == "401" or key_bad or any(k in low for k in ("authentication fails", "invalid_api_key", "incorrect api key", "unauthorized")):
        kind, hint = "auth", "密钥无效或没带：到「设置」页核对密钥（先点「测试连接」），改好后带着要求续跑一轮"
    elif code == "403" or any(k in low for k in ("permission", "not allowed", "forbidden")):
        kind, hint = "forbidden", "无权限：模型名不对，或这个账号 / 密钥没有开通该模型"
    elif code == "402" or any(k in low for k in ("insufficient_quota", "quota", "billing", "balance", "余额", "欠费")):
        kind, hint = "quota", "欠费或额度用完：到端点的控制台充值，或等额度重置（设置页的端点池可以加一个备用端点）"
    elif code == "404" or "does not exist" in low or ("not found" in low and "model" in low):
        kind, hint = "not_found", "地址不对：检查 base_url（OpenAI 兼容形态一般以 /v1 结尾）与模型名"
    elif code == "429" or any(k in low for k in ("rate limit", "too many requests", "[1308]", "[1302]")):
        kind, hint = "rate_limited", "被网关限流：等它冷却，或在设置页的端点池加一个备用端点——被限流时会自动换端点续跑"
    elif any(k in low for k in ("connection", "connecterror", "timeout", "timed out", "getaddrinfo", "name or service",
                                "refused", "unreachable", "ssl", "远程主机")):
        kind, hint = "unreachable", "连不上端点：地址不对、需要代理，或本地推理服务没起"
    elif code.startswith("5"):
        kind, hint = "server", "端点返回服务端错误：稍后重试，或在设置页的端点池加一个备用端点"
    else:
        kind, hint = "other", "模型端点报错，原文见「证据」页的运行日志"
    return {"kind": kind, "status": status, "detail": text[:240], "hint": hint}


def _read_endpoint_error(p: Path) -> dict | None:
    try:
        with p.open("rb") as fh:
            fh.seek(max(0, p.stat().st_size - 65536))    # 尾部 64KB：错误在最后几行
            text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    hits = _PROVIDER_ERROR.findall(text)
    return _classify_endpoint_error(hits[-1].strip()) if hits else None


def endpoint_error(ws: Path, turns: int) -> dict | None:
    """模型端点拒绝了请求（密钥无效 / 无权限 / 欠费 / 地址不对 / 连不上），研究员一步没走就结束。

    净室实测：密钥填错的人下发的任务，详情页只写着「这次研究没有产出研报」——原因（HTTP 401）埋在
    工作区的 stderr.log 里。只在一步没走（``turns == 0``）的研究上判：中途被拒过、后来跑成功的不算。
    """
    if turns:
        return None
    p = ws / "work" / "stderr.log"
    if not p.is_file():
        return None
    return _cached(("endpoint_error", _stamp(p)), lambda: _read_endpoint_error(p))


def _ask_state(ws: Path) -> dict | None:
    """研究员停下来等人回答（work/ask.json，未被回答）。回答之后不再算等待。"""
    try:
        rec = json.loads((ws / "work" / "ask.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("answered"):
        return None
    return {"excerpt": str(rec.get("excerpt") or "")[:300], "at": str(rec.get("at") or ""),
            "round": rec.get("round"), "file": "work/ASK.md"}


def _ask_text(ws: Path) -> str:
    try:
        return (ws / "work" / "ASK.md").read_text(encoding="utf-8", errors="replace").strip()[:6000]
    except OSError:
        return ""


def _steer_pending(ws: Path) -> int:
    """写了但还没被引擎消费的插话条数（已消费数按文件戳缓存：事件流十几 MB，列表页不能每次全读）。"""
    from . import steer as steer_mod

    # 看的是插话文件在不在。此前看的是事件流：刚下发、引擎还没开始写 stream.jsonl 时，写了的插话也算成 0——
    # 详情说「待消费 0 条」而插话接口说 1 条（2026-12-22 净室实测）
    p = ws / steer_mod.FILE
    if not p.is_file():
        return 0
    return len(steer_mod.items(ws)) - _cached(("steer", _stamp(p), _stamp(ws / steer_mod.STREAM)),
                                               lambda: steer_mod.consumed(ws))


def _task_slug(task_id: str) -> str:
    from .agent import _slug

    return _slug(task_id)


def _epoch_s(text15: str) -> int | None:
    """``YYYYMMDD-HHMMSS`` → 秒数（只用来比两个戳差几秒；一律按 UTC 算，时区与夏令时不影响差值）。认不出回 None。"""
    try:
        return calendar.timegm(time.strptime(text15, "%Y%m%d-%H%M%S"))
    except (ValueError, OverflowError):
        return None


def _stamp_from_s(seconds: int) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime(seconds))


_LAUNCH_SKEW_S = 2    # 下发令牌与它的工作区目录名的戳最多差几秒还算同一次下发


def _near_stamps(text15: str) -> list[str]:
    """同一戳与前后两秒（认不出戳就只有它自己）。"""
    sec = _epoch_s(text15)
    if sec is None:
        return [text15]
    return [_stamp_from_s(sec + d) for d in range(-_LAUNCH_SKEW_S, _LAUNCH_SKEW_S + 1)]


def _same_launch(slug: str, rec: Any) -> bool:
    """工作区目录名是不是这个下发起的那一个：任务段对得上，戳相同或只差一两秒。

    令牌是下发器起的（``<YYYYMMDD-HHMMSS>-<任务id>-<随机>``），工作区目录名是子进程起来后自己取的
    （``<YYYYMMDD-HHMMSS>-<任务 slug>``）——下发跨过秒边界时两者差一秒。此前这里只认「同戳」：这种研究详情按任务兜底
    说「在跑」，插话却回 409、DELETE 照样把它挪进回收站，引擎还往被挪走的目录里写（2026-12-23 终验复验 F6b-N1）。
    """
    token = str(getattr(rec, "token", "") or "")
    if not slug[16:].startswith(_task_slug(rec.task_id)):
        return False
    if slug[:15] == token[:15]:
        return True
    a, b = _epoch_s(slug[:15]), _epoch_s(token[:15])
    return a is not None and b is not None and abs(a - b) <= _LAUNCH_SKEW_S


def live_launch(slug: str, task_id: str, launches: list[Any]) -> Any | None:
    """这次研究此刻的下发记录——「在跑」的判据只有这一处，列表 / 详情 / 插话 / 删除共用。

    ① 工作区目录名与下发令牌是同一次下发的戳（``<YYYYMMDD-HHMMSS>-<任务 slug>`` 对 ``<YYYYMMDD-HHMMSS>-<任务id>-<随机>``；
    跨过秒边界时差一秒也算，见 :func:`_same_launch`），且目录名里的任务段与这个下发的任务对得上：控制面新下发的研究——
    它的 ``work/session.json`` 要等这一轮结束才落盘，此前详情只认会话记录，在跑的研究在详情里显示「不在跑」、
    待消费插话恒为 0，与插话接口自相矛盾（2026-12-22 净室实测）；
    ② 同一任务有没收尾的下发：续跑沿用的是上一次的工作区，令牌是新戳、对不上目录名，只能按任务认。
    ``task_id`` 给空串时只认 ①（插话 / 删除要的是「引擎正在往这个目录里写」）。
    认不出的情形如实返回 None：命令行手起的研究、用 ``--workspace`` 指定了自定义目录的下发。
    """
    for x in launches:
        token = str(getattr(x, "token", "") or "")
        if not x.running or len(token) < 16:
            continue
        if _same_launch(slug, x):
            return x
    if task_id:
        return next((x for x in launches if x.task_id == task_id and not x.finished_at), None)
    return None


def enrich(r: RunInfo, tasks: dict[str, Any], launches: list[Any]) -> dict[str, Any]:
    task = _task_for(r, tasks)
    ws = r.workspace
    head = headline(ws)
    rec = live_launch(r.slug, r.name, launches)
    d = {
        "slug": r.slug, "task_id": r.name, "title": task.title if task else (r.idea[:60] or r.name),
        "domain": domain_of(task) if task else "ops",
        "started_at": r.started_at, "finished_at": r.finished_at, "result": r.subtype or "",
        "rounds": r.rounds, "turns": r.turns, "duration_s": r.duration_s,
        "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
        "headline": head["text"], "points": head["points"], "invalidated": head["invalidated"],
        "has_report": head["report"] is not None,
        "verdict": r.gate or "", "verdict_at": r.verdict_at,
        "running": bool(rec), "live_turns": _live_turns(ws) if rec else None,
        "last_step": last_step(ws) if rec else None,
        "waiting": None if rec else _ask_state(ws),
        # 待消费的插话条数：与插话接口（api.steer_items 的 pending）同一个算法，不在跑时也照实报——
        # 研究停了、插话没被消费是常态（假模型一秒内跑完），此前这里直接写 0，详情说 0 条而插话接口说 1 条（2026-12-22 文档验证 D14-03）
        "steer_pending": _steer_pending(ws),
        "degenerate": _degenerate(ws),
        "endpoint_error": endpoint_error(ws, r.turns),
        "launch": {"token": rec.token, "started_at": rec.started_at, "args": list(rec.args or [])} if rec else None,
        "has_attestations": bool(_attestations(ws)),
        "workspace": str(ws),
    }
    return d


def _json_file(p: Path) -> dict | None:
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def _unfinished_workspaces(ls: list[Any], known: set[Path], base: Path) -> list[RunInfo]:
    """在跑但还没写会话记录的研究（work/session.json 要等这一轮结束才落盘）：
    按下发记录的时间戳找它的工作区（工作区名 = <YYYYMMDD-HHMMSS>-<slug>，与下发令牌同戳；跨过秒边界时差一秒，
    所以前后两秒也找，并核对任务段——见 :func:`_same_launch`），补一条进行中的运行。"""
    out: list[RunInfo] = []
    research = base / "research"
    for rec in ls:
        if not rec.running or not rec.started_at:
            continue
        # 2026-12-13T21:18:05+0800 → 20261213-211805（与工作区目录名、下发令牌同一个时间戳）
        try:
            stamp = f"{rec.started_at[:10].replace('-', '')}-{rec.started_at[11:19].replace(':', '')}"
        except (TypeError, ValueError):
            continue
        if len(stamp) != 15:
            continue
        want = _task_slug(rec.task_id)
        cands = sorted({p for s in _near_stamps(stamp) for p in research.glob(f"{s}-*")
                        if p.is_dir() and p.name[16:].startswith(want)}) if research.is_dir() else []
        cands = [p for p in cands if p not in known]
        if not cands:
            continue
        ws = cands[-1]
        out.append(RunInfo(workspace=ws, slug=ws.name, tag=rec.task_id, started_at=rec.started_at))
    return out


def runs(limit: int = 40, root: Path | None = None) -> dict[str, Any]:
    """研究列表。一次请求只把研究目录扫**一遍**：``total``、集合差与分页切片都从同一份结果上取。

    实测过的问题：合成 1,000 个工作区下一次列表请求 552 毫秒，其中「加载研究记录」被调了 3 次（2 次不带 limit
    的全量扫描），只为了算 ``total`` 与在跑研究的集合差。返回内容与重复扫描时逐字段相同。
    """
    base = Path(root) if root is not None else data_root()
    from .launcher import launches as list_launches

    tasks = task_index(base)
    ls = list_launches(base)
    cap = max(1, min(int(limit), 200))
    all_runs = load_runs(root=base)                       # 等价于原先的 load_runs(limit=cap) 的超集：前 cap 条逐字段相同
    rs = all_runs[:cap]
    rs = _unfinished_workspaces(ls, {r.workspace for r in rs}, base) + rs
    return {"total": len(all_runs) + len(_unfinished_workspaces(ls, {r.workspace for r in all_runs}, base)),
            "runs": [enrich(r, tasks, ls) for r in rs[:cap]]}


def run_detail(slug: str, root: Path | None = None) -> dict | None:
    base = Path(root) if root is not None else data_root()
    ws = rf.workspace(base / "research", slug)
    if ws is None:
        return None
    rs = [r for r in load_runs(root=base) if r.workspace == ws]
    from .launcher import launches as list_launches

    tasks = task_index(base)
    ls = list_launches(base)
    if rs:
        d = enrich(rs[0], tasks, ls)
    else:
        # 还没有会话记录的工作区：控制面新下发、此刻在跑的研究也经 enrich 拼（在跑判据与列表 / 插话接口同一处）——
        # 此前这里 running 写死 False，详情说「不在跑」而插话接口说「在跑」（2026-12-22 净室实测）
        live = live_launch(slug, slug.split("-", 2)[-1], ls)
        d = enrich(RunInfo(workspace=ws, slug=slug, tag=live.task_id if live else "", started_at=live.started_at if live else ""),
                   tasks, ls) if live else {
            "slug": slug, "task_id": slug.split("-", 2)[-1], "title": slug, "domain": "ops", "started_at": "", "finished_at": "",
            "result": "", "rounds": 0, "turns": 0, "duration_s": 0, "input_tokens": 0, "output_tokens": 0,
            "headline": headline(ws)["text"], "points": headline(ws)["points"], "invalidated": headline(ws)["invalidated"],
            "has_report": headline(ws)["report"] is not None, "verdict": "", "verdict_at": "", "running": False,
            "live_turns": None, "launch": None, "has_attestations": bool(_attestations(ws)), "workspace": str(ws)}
    task = _task_for(rs[0], tasks) if rs else None
    files = rf.list_files(ws)
    report = headline(ws)["report"]
    d.update({
        "brief": task.body if task else (rs[0].idea if rs else ""),
        "steps": steps(ws),
        "attestations": _attestations(ws),
        "gates": _gates(ws),
        "files": files[:rf.MAX_FILES],
        "data_files": rf.list_data_files(ws)[:40],
        "report": report,
        "figures": [f["path"] for f in files if f.get("kind") == "image" and f["path"].startswith("artifacts/")][:12],
    })
    rec = next((x for x in ls if x.task_id == d["task_id"] and (not x.finished_at or x.token == (d.get("launch") or {}).get("token"))), None)
    d.setdefault("waiting", None)
    # 没有会话记录、也不在跑的工作区（上面那支内联字典）此前在这里被补成 0——写了没被消费的插话照实报，与插话接口同一个数
    d.setdefault("steer_pending", _steer_pending(ws))
    d.setdefault("degenerate", None)
    d.setdefault("endpoint_error", endpoint_error(ws, d.get("turns") or 0))
    d.update({
        "ask": {"state": _ask_state(ws), "text": _ask_text(ws)} if (ws / "work" / "ASK.md").is_file() else None,
        "budget": _json_file(ws / "work" / "budget.json"),
    })
    if rec is not None:
        from .launcher import tail

        d["log_tail"] = tail(rec.log, 6000)
    return d


# ---------------------------------------------------------------- 实验对比
COMPARE_MAX = 6


def _data_files(ws: Path) -> set[str]:
    """工作区里可供对比的数据文件（相对路径）：artifacts/ notes/ 与 work/ 下的 csv / json，一层深。"""
    out: set[str] = set()
    for top in ("artifacts", "notes", "work"):
        base = ws / top
        if not base.is_dir():
            continue
        for p in base.iterdir():
            if p.is_file() and not p.is_symlink() and p.suffix.lower() in (".csv", ".json"):
                out.add(p.relative_to(ws).as_posix())
    return out


def compare(slugs: list[str], root: Path | None = None) -> dict:
    """把 2–6 次研究并排：基本信息、结论、门禁逐关，以及**各工作区里同名的 CSV**（可叠图画）。

    为什么要它：同一个研究问题换参数 / 换窗口跑几次是常态，此前只能一次点开一个工作区，
    靠脑子记数字。对比要回答的只是三件事——谁过了门禁、各自结论是什么、曲线差在哪。
    不猜指标：只搬各自研报里已有的「结论先行」与门禁，数字不二次加工。
    """
    base = Path(root) if root is not None else data_root()
    slugs = [s for s in dict.fromkeys(slugs) if s]
    if len(slugs) > COMPARE_MAX:
        # 超出上限此前被悄悄截掉（全面测试班 L2）：多出来的研究不该在对比里无声消失
        raise ValueError(f"一次最多比较 {COMPARE_MAX} 次（给了 {len(slugs)}）")
    if len(slugs) < 2:
        raise ValueError(f"对比至少要 2 次研究（给了 {len(slugs)}）")
    out, files_by_slug, missing = [], {}, []
    for slug in slugs:
        ws = rf.workspace(base / "research", slug)
        if ws is None:
            missing.append(slug)
            continue
        d = run_detail(slug, root=base) or {}
        # 产物清单只扫 artifacts/ 与 notes/；研究员把中间结果落在 work/ 里的也要能比
        files_by_slug[slug] = {f["path"] for f in d.get("files") or []} | _data_files(ws)
        out.append({k: d.get(k) for k in (
            "slug", "task_id", "title", "domain", "started_at", "finished_at", "verdict", "verdict_at",
            "invalidated", "has_report", "rounds", "turns", "duration_s", "input_tokens", "output_tokens",
            "headline", "points", "running", "workspace")}
            # 对比页的「门禁逐关」只列裁决类：警告级诊断每次研究的条目不同，列出来是一张稀疏表
            | {"gates": [g for g in (d.get("gates") or []) if not str(g.get("gate") or "").startswith("diag:")]})
    common = sorted(set.intersection(*files_by_slug.values())) if len(files_by_slug) >= 2 else []
    common_csv = [p for p in common if p.lower().endswith(".csv")][:12]
    common_img = [p for p in common if Path(p).suffix.lower() in rf._IMAGE_TYPES][:12]
    return {"slugs": slugs, "runs": out, "missing": missing,
            "common_files": {"csv": common_csv, "images": common_img, "all_count": len(common)}}
