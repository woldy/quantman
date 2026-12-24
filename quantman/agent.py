"""quantman research：以 HelmOPC 引擎（曾用名 loadn）跑一次研究（子进程 + stream-json，终端流式渲染）。

- 契约同控制面驱动引擎的方式：``helmopc -p --verbose --output-format stream-json … -- <想法>``；
- 引擎数据根落在 QuantMan 的 ``<root>/engine_home``（ QuantMan 专用，不与机器上其他引擎实例混用）；
- 每次研究一个工作区 ``<root>/research/<时间戳-slug>/``（artifacts/ notes/ work/），原始事件流落
  ``work/stream.jsonl`` 以备审计；新工作区写一份任务书 ``CLAUDE.md``（任务 + 环境指针 + 完成判据 + 角色），
  引擎把它当项目宪法——否则命令行形态的研究员只有工具说明，没有 QuantMan 的工作流；
- 环境经 :func:`engine_env` 统一注入（CLI 研究与 dashboard 会话同一份）：数据根、``quantman`` 命令行、
  config.yaml 里的 finhack 服务地址、带 pandas / pyarrow 的分析解释器 ``$QUANTMAN_PYTHON``；
- 权限：**默认不跳过权限**。需要引擎自主写文件时显式 ``--yolo``（届时没有平台策略层兜底，后果自负）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import finhack as fh
from ._proc import spawn_kwargs
from .bootstrap import (
    config_overrides,
    llm_overrides,
    pass_env_of,
    private_dirs_from_env,
    write_engine_rules,
)
from .doctor import (
    DEFAULT_FINHACK_SERVER,
    NO_BYTECODE_ENV,
    analysis_python,
    resolve_engine_bin,
)
from .engine import both_prefixes, get_env, pair
from .paths import data_root, packs_dir

# 宿主平台（HelmOPC / 曾用名 loadn-web）注入的会话变量：从平台会话里跑 quantman 时必须摘掉，避免与宿主会话串台。
# 两代前缀都摘：平台会话里正式名与旧名镜像同时存在，只摘一套就会把宿主的会话 id / 插话文件带进研究。
HOST_SESSION_ENV = tuple(p + n for p in both_prefixes()
                          for n in ("SESSION_ID", "TURN_ID", "STEER_FILE", "WEBUI_HOME", "STEALTH"))
_STRIP_ENV = HOST_SESSION_ENV   # 旧名


def strip_host_session(env) -> list[str]:
    """从环境里摘掉宿主平台会话的标识变量（两代前缀都摘），返回摘掉的键。

    命令行研究与 serve 两条路用（**引擎包装不能用**：控制面正是用这些名字把本会话交给引擎，包装一摘，
    dashboard 的运行中插话与重启后的收养判活都会失效——2026-12-19 独立评审 B-01）：
    从平台会话里起服务时，宿主的会话 id / 插话文件会经环境传到控制面再传给引擎——研究员就会去读别人的插话文件。
    """
    gone = [k for k in HOST_SESSION_ENV if k in env]
    for k in gone:
        env.pop(k, None)
    return gone
# 研究子进程的环境白名单：引擎与它的工具子进程只拿到这些（外加 engine_env 的显式注入与 config.yaml 点名的透传）。
# 为什么是白名单而不是「全拷贝、再摘掉几个」：从带第三方令牌的终端启动时，--yolo 下的研究员读得到控制面进程里的
# 每一个密钥，与本研究无关的也在内（实证，R12）。前缀项以「_」结尾；Windows 上环境变量名不分大小写（os.environ 已归一为大写）。
PASS_ENV_PREFIXES = (*both_prefixes(), "QUANTMAN_", "WORKDADDY_")
PASS_ENV_NAMES = frozenset({
    "PATH", "HOME", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ", "TERM", "USER", "LOGNAME", "SHELL",
    "TMPDIR", "TMP", "TEMP", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
    # 外部工具的解释器指针与数据令牌（tools doctor / 期权行情采集读它们）
    "QLIB_PYTHON", "ALPHALENS_PYTHON", "QUANTSTATS_PYTHON", "TUSHARE_TOKEN",
    # 代理与证书：出网（模型端点、开源数据）要用
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    # 文本编码：非 UTF-8 区域设置与 Windows 控制台下，中文输出不乱码
    "PYTHONIOENCODING", "PYTHONUTF8",
})
if os.name == "nt":      # Windows：创建子进程与套接字要这些（缺 SYSTEMROOT 时 Python 起子进程会直接报错）
    PASS_ENV_NAMES = PASS_ENV_NAMES | frozenset({
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "PROGRAMDATA",
        "HOMEDRIVE", "HOMEPATH", "USERNAME"})
STREAM_FILE = "work/stream.jsonl"
SESSION_FILE = "work/session.json"
HISTORY_FILE = "work/session.history.jsonl"   # 每一轮研究追加一行（续跑不丢上一轮）
ENGINE_FILES = frozenset({"stream.jsonl", "stderr.log", "steer.jsonl", "session.json", "session.history.jsonl"})   # 引擎自己的记录，不算研究员写的文件
BRIEF_FILE = "CLAUDE.md"                       # 任务书：引擎读作项目宪法
BRIEF_TEMPLATE = "prompts/research-brief.md"   # 数据根 prompts/ 优先，其次仓库 packs/
PROFILE_FILE = "profiles/quant-researcher.md"
# 研究员派出的单个子代理的上限（秒）取值域——与引擎 resolve_task_timeout 一致（那里是 (0, 86400]，
# 这里下限收到 30：再短连一次工具轮都跑不完，没有意义）
TASK_TIMEOUT_MIN_S = 30
TASK_TIMEOUT_MAX_S = 86400


def engine_env(root: Path) -> dict[str, str]:
    """QuantMan 拉起的引擎共用的环境增量（CLI 研究与 dashboard 会话同一份）。

    - ``QUANTMAN_HOME``：工具层数据根（不设则工具层回落到 ~/.quantman，与研究工作区不在一处）；
    - ``PATH``：把 ``quantman`` 命令行所在目录放到最前（引擎与数字员工要能直接调 ``quantman …``）；
    - ``PYTHONDONTWRITEBYTECODE=1``：agent 拉起的一切 Python 都不落字节码缓存（finhack 源码树只读）；
    - config.yaml 的 ``quantman:`` 节 → finhack 服务地址、面板挂接点、别人的研究目录（翻译成引擎拒绝规则）；
    - ``QUANTMAN_PYTHON``：带 pandas / pyarrow 的解释器（面板分析用），找不到就不设。
    """
    env: dict[str, str] = {"QUANTMAN_HOME": str(root), **NO_BYTECODE_ENV}
    bin_dir = Path(sys.executable).parent
    exe = bin_dir / "quantman"
    if not exe.exists():
        found = shutil.which("quantman")
        bin_dir = Path(found).parent if found else None
    if bin_dir is not None:
        env["PATH"] = f'{bin_dir}{os.pathsep}{os.environ.get("PATH", "")}'
    env.update(config_overrides(root))
    env.update(llm_overrides(root, os.environ))
    py = analysis_python()
    if py:
        env["QUANTMAN_PYTHON"] = py
    return env


def research_env(root: Path, provider: str | None = None) -> dict[str, str]:
    """研究子进程的环境：白名单 + :func:`engine_env` 的显式注入 + config.yaml ``engines.helmopc.pass_env`` 点名的透传
    （只装了旧 loadn 的环境读 ``engines.loadn``）。

    实证过的问题（R12）：这里原来是「拷贝全部环境变量、再摘掉 5 个宿主会话变量」——从带密钥的终端启动时，
    研究引擎与它拉起的一切工具子进程都拿得到控制面进程里的每一个密钥，与本研究无关的第三方令牌也在内。
    """
    names, prefixes = pass_env_of(root)
    allowed = (*PASS_ENV_PREFIXES, *prefixes)
    env = {k: v for k, v in os.environ.items()
           if k not in _STRIP_ENV
           and (k in PASS_ENV_NAMES or k in names or any(k.startswith(p) for p in allowed))}
    env.update(pair("HOME", str(root / "engine_home")))
    env.update(engine_env(root))
    if provider:
        env.update(pair("PROVIDER", provider))
    return env


def build_cmd(idea: str, *, session_id: str | None = None, resume: str | None = None,
              model: str | None = None, max_turns: int | None = None, yolo: bool = False,
              grind: bool = True, task_timeout_s: float | None = None) -> list[str]:
    """argv 契约：想法恒为 argv[-1]，全部旗标在 ``--`` 之前（同控制面的 build_argv）。

    ``--grind``（缺省开）：引擎的完工自检——模型想以纯文本收工时，核对任务里提到的产物路径是否真的存在，
    不存在就续战。研究任务的「做完了」不能只凭模型一句话。
    ``--task-timeout``：研究员派出的单个子代理（审稿人 / 风控官 / 调研员）最多跑多少秒；给了才传
    （没给走引擎自己的缺省或环境变量 ``HELMOPC_TASK_TIMEOUT_S``，也保证指到旧引擎时零影响）。
    别人的研究目录的拒绝规则不走 argv，而是写进引擎数据根的全局 ``settings.json``（见 :func:`research`）。
    """
    cmd = [*resolve_engine_bin(), "-p", "--verbose", "--output-format", "stream-json"]
    if yolo:
        cmd.append("--dangerously-skip-permissions")
    if grind:
        cmd.append("--grind")
    if model:
        cmd += ["--model", model]
    if max_turns:
        cmd += ["--max-turns", str(max_turns)]
    if task_timeout_s:
        cmd += ["--task-timeout", str(int(task_timeout_s))]
    if resume:
        cmd += ["--resume", resume]
    else:
        cmd += ["--session-id", session_id or str(uuid.uuid4())]
    cmd += ["--", idea]
    return cmd


def _slug(idea: str, limit: int = 24) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "-", idea).strip("-")
    return (s[:limit] or "research")


def new_workspace(root: Path, idea: str) -> Path:
    ws = root / "research" / f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(idea)}"
    for sub in ("artifacts", "notes", "work"):
        (ws / sub).mkdir(parents=True, exist_ok=True)
    return ws


def _pack_file(rel: str, root: Path) -> Path | None:
    """数据根里的内容包文件优先，其次仓库的 packs/；都没有返回 None。"""
    candidates = [root / rel]
    packs = packs_dir()
    if packs is not None:
        candidates.append(packs / rel)
    return next((p for p in candidates if p.is_file()), None)


def write_brief(ws: Path, idea: str, root: Path, env: dict[str, str], model: str = "") -> Path | None:
    """新工作区写任务书 ``CLAUDE.md``（已存在则不动，续跑与人工修改都不覆盖）。"""
    dst = ws / BRIEF_FILE
    if dst.exists():
        return dst
    tmpl_p = _pack_file(BRIEF_TEMPLATE, root)
    if tmpl_p is None:
        return None
    prof_p = _pack_file(PROFILE_FILE, root)
    repl = {
        "{{IDEA}}": idea.strip(),
        "{{HOME}}": str(root),
        "{{FINHACK_PROJECT}}": str(fh.project_path(root)),
        "{{PYTHON}}": env.get("QUANTMAN_PYTHON")
        or "（未找到：面板分析只能用 QuantPanel 切片，或请用户设 QUANTMAN_PYTHON）",
        # 没配面板就明说——不把任何一台机器上的示例路径写进任务书（研究员会去读一个不存在的文件）
        "{{PANEL}}": env.get("QUANTMAN_PANEL")
        or "本机未配置面板——面板是私有数据，不属于开源发布；面板类切片做不了，研报里如实写明",
        "{{FINHACK_SERVER}}": env.get("QUANTMAN_FINHACK_SERVER") or DEFAULT_FINHACK_SERVER,
        "{{ROLE}}": prof_p.read_text(encoding="utf-8") if prof_p else "",
        # 研究声明里要写「所用模型」：能从配置里知道就先填上，研究员不必猜
        "{{MODEL}}": (get_env("MODEL", env) or model or "").strip()
        or "（配置里未指定模型名：以会话记录里的实际模型为准）",
    }
    text = tmpl_p.read_text(encoding="utf-8")
    for k, v in repl.items():
        text = text.replace(k, v)
    dst.write_text(text, encoding="utf-8")
    return dst


def result_summary(d: dict[str, Any]) -> str:
    """result 事件的收尾行（成功是 ``[完成] …``，其余是 ``[未成功] …``）。

    单独成函数：research 要等进程退出、确定没被墙钟掐掉之后才打印它。引擎自己以 error_during_execution 一类收尾的
    那一轮不叫「完成」——2026-12-20 独立复核的观察项：终端打出「[完成] error_during_execution」措辞别扭。
    """
    usage = d.get("usage") or {}
    mark = "[完成]" if d.get("subtype") == "success" else "[未成功]"
    return (f"{mark} {d.get('subtype')}  轮次 {d.get('num_turns')}  "
            f"tokens 入 {usage.get('input_tokens', '?')} / 出 {usage.get('output_tokens', '?')}  "
            f"耗时 {round((d.get('duration_ms') or 0) / 1000, 1)}s")


def render_event(d: dict[str, Any], out, last_text: str = "", *, summary: bool = True) -> str:
    """把一条 stream-json 事件渲染成终端行（未知事件静默跳过）。

    返回「最近一条 assistant 消息的文本」：result 事件带的是同一段终文，已打印过就不再重复。
    ``summary=False``：result 事件只打印终文、不打印 ``[完成]`` 收尾行——收尾行说的是「这一轮做完了」，
    引擎发了 result 不等于做完（发完还挂着不退时会被墙钟掐掉），由 :func:`research` 在确认之后自己打。
    """
    t = d.get("type")
    if t == "system" and d.get("subtype") == "init":
        out(f"[会话] {d.get('session_id')}  模型 {d.get('model')}")
    elif t == "assistant":
        parts = []
        for b in (d.get("message") or {}).get("content") or []:
            if b.get("type") == "text" and b.get("text", "").strip():
                parts.append(b["text"].strip())
                out(b["text"].rstrip())
            elif b.get("type") == "tool_use":
                args = json.dumps(b.get("input", {}), ensure_ascii=False)
                out(f"⚙ {b.get('name')} {args[:200]}{'…' if len(args) > 200 else ''}")
        last_text = "\n".join(parts)
    elif t == "result":
        text = (d.get("result") or "").rstrip()
        if text and text.strip() != last_text.strip():
            out("")
            out(text)
        if summary:
            out(result_summary(d))
    return last_text


def kill_group(p: subprocess.Popen, grace_s: float = 5.0) -> None:
    """终止子进程所在的整个进程组（它拉起的回测 / 分析子进程一起走）：SIGTERM，宽限后 SIGKILL。已退出则无操作。

    跨平台：没有进程组的平台（Windows）退回 terminate → kill，见 :mod:`quantman._proc`。
    """
    from ._proc import terminate_group
    terminate_group(p, grace_s)


def _fmt_secs(x: float) -> str:
    """墙钟秒数的人话写法：10 秒以上不带小数，1–10 秒一位小数，不足 1 秒两位有效数字
    （此前一律 :.0f，`--timeout 0.2` 的提示写成「超过 0s」——2026-12-24 终验复验 F6d-N5）。"""
    return f"{x:.0f}s" if x >= 10 else (f"{x:.1f}s" if x >= 1 else f"{x:.2g}s")


def _install_cancel_handler(p: subprocess.Popen, grace_s: float = 2.0):
    """取消下发时把引擎一起带走：给主线程装 SIGTERM 处理——先终止引擎所在的进程组，再把信号原样转达。

    引擎是用 ``start_new_session`` 起的，自成一会话 / 进程组：下发器取消时 ``killpg(<这次下发的 pid>)`` 只杀得到
    ``task run`` 这一层，够不着引擎；而 SIGTERM 的缺省处理是进程立刻退出、不走 ``finally`` 里的 kill_group——
    引擎就成了孤儿，继续烧 token、继续往那个工作区里写（2026-12-24 终验复验 F6d-N1：网页取消后四五分钟引擎还在）。
    不在主线程、或平台没有进程组时返回 None（装不了）；返回值是原来的处理函数，引擎收尾后还原。
    """
    from ._proc import HAS_PROCESS_GROUP

    if not HAS_PROCESS_GROUP or threading.current_thread() is not threading.main_thread():
        return None

    def _on_term(signum: int, _frame: object) -> None:
        kill_group(p, grace_s)
        try:
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)        # 原样转达：下发记录里仍是「死于 SIGTERM」
        except (OSError, ValueError):
            raise SystemExit(128 + signum) from None

    try:
        return signal.signal(signal.SIGTERM, _on_term)
    except (OSError, ValueError):                # 有的线程 / 平台不许装
        return None


def detect_degenerate(ws: Path, result: dict[str, Any], last_text: str = "") -> dict[str, Any] | None:
    """引擎报了成功，这一轮到底做没做事：最后一段话是多语种乱码，或只跑了不超过 ``EMPTY_RUN_TURNS`` 轮（现为 3）且一个文件都没写。
    2026-12-14 基准实测七题里五题如此、result 仍是 success——门禁管不了「根本没有研究」。返回原因或 None。"""
    from . import degenerate as dg

    wrote = sum(1 for d in ("artifacts", "notes", "work") for p in (ws / d).rglob("*")
                if p.is_file() and p.name not in ENGINE_FILES)
    deg = dg.score(last_text or str(result.get("result") or ""))
    empty = dg.empty_run(subtype=result.get("subtype"), turns=result.get("num_turns"), wrote_files=wrote)
    if deg["flag"] or empty["flag"]:
        # 只有命中的判定贡献原因：score() 对不足 80 字的文本 flag=False 却带着 why=「太短，不判」——此前取
        # `deg["why"] or empty["why"]`，「空转收工 + 末段太短」的原因显示成「太短，不判」，说不判、却按退化处理
        # （2026-12-24 终验复验 F6a-N1）
        return {"why": deg["why"] if deg["flag"] else empty["why"], "garbled": deg["flag"], "empty_run": empty["flag"]}
    return None


def empty_result(result: dict[str, Any]) -> bool:
    """引擎报了成功，却一轮都没跑、一句话都没有：没打到模型就收工（端点连不上时引擎重试后照样发 success——
    2026-12-20 独立评审 D1）。``empty_run`` 抓不到它（那边只看「跑了不超过 3 轮却没写文件」）。
    fake 引擎的冒烟是 1 轮、有一句话，不会落在这里。"""
    try:
        turns = int(result.get("num_turns") or 0)
    except (TypeError, ValueError):                     # noqa: BLE001 — 引擎给了个坏字段也不能让收尾炸掉
        turns = 0
    return (result.get("subtype") == "success" and turns == 0
            and not str(result.get("result") or "").strip())


# 引擎因模型端点拒绝而退出时留在 stderr 里的那一行（quantman.runs 读的是同一条：dashboard 详情页的「端点拒绝」）
_PROVIDER_ERROR = re.compile(r"^provider error:\s*(.+)$", re.M)
_STDERR_TAIL_BYTES = 65536


def stderr_tail(path: Path, offset: int = 0, size: int = _STDERR_TAIL_BYTES) -> str:
    """``offset`` 之后新增的 stderr（至多末尾 ``size`` 字节）。续跑是追加写：offset 之前是上一轮的。"""
    try:
        with path.open("rb") as fh:
            fh.seek(max(offset, path.stat().st_size - size))
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def failure_hint(stderr_text: str) -> str:
    """把引擎 stderr 里的端点报错翻成一句人话——措辞与 ``doctor --online`` 同一套（:func:`quantman.llm.hint_for_text`）。

    先认 ``provider error:`` 那一行（带状态码就说状态码）；没有它、只有 provider 的重试告警（ConnectError 一类）
    也算连不上。认不出返回空串。**只回人话，不回显原文**：各家网关的报错原文可能带着密钥片段，
    原文留在工作区的 ``work/stderr.log`` 里就够了。
    """
    from . import llm

    text = stderr_text or ""
    hits = _PROVIDER_ERROR.findall(text)
    line = hits[-1].strip() if hits else ""
    m = re.search(r"\b([45]\d\d)\b", line)
    if m:
        return f"模型端点拒绝了请求：HTTP {m.group(1)}——{llm.hint_for_text(line)}"
    why = llm.hint_for_text(line or text)
    return f"连不上模型端点——{why}" if why else ""


def endpoint_guide() -> str:
    """配端点的指路：与 ``doctor`` 的 llm 必需项同一句（tests/test_research_honesty.py 对赌两处不漂移）。"""
    from .engine import var

    return (f"quantman model set --preset <预设> --api-key-stdin；"
            f"或设 {var('BASE_URL')} / {var('API_KEY')} / {var('MODEL')}")


def missing_endpoint(root: Path, provider: str | None = None) -> str:
    """起引擎之前先看端点配没配：没配返回指路（命令行以退出码 2 结束），配好了或 fake 引擎返回空串。

    判法与 ``doctor`` 的 llm 必需项同口径（:func:`quantman.llm.resolve`：环境变量 > config.yaml 的引擎段；
    回落到 ~/.claude/settings.json 不算配好）。不先拦的后果（2026-12-20 独立评审 D2）：引擎自己报
    「未配置模型端点」并把人引向 loadn setup / 引擎的 config.json——那是第二处配置，与「配置只有一处」相悖，
    还留下一条失败的研究记录。``provider``（或环境里的 PROVIDER）是 fake 时不需要端点——零 token 冒烟。
    """
    from . import llm
    from .engine import get_env

    if (provider or get_env("PROVIDER") or "").strip().lower() == "fake":
        return ""
    cfg = llm.resolve(root)
    if not cfg.configured:
        note = "（引擎会回落到 ~/.claude/settings.json——那是别的工具的设置，不算配好）" if cfg.fallback else ""
        return f"未配置模型端点{note}——研究任务打不出去，这次没有起引擎。先跑：\n  {endpoint_guide()}"
    if not cfg.model:
        return "配置里没有模型名（model）——研究任务打不出去，这次没有起引擎。先跑：\n  quantman model set --model <模型名>"
    return ""


def research(idea: str, *, root: Path | None = None, workspace: Path | None = None,
             provider: str | None = None, yolo: bool = False, model: str | None = None,
             max_turns: int | None = None, session_id: str | None = None, resume: str | None = None,
             grind: bool = True, timeout_s: float | None = None, tag: str | None = None,
             endpoint: dict[str, str] | None = None, endpoint_name: str = "", steer: bool = True,
             env_extra: dict[str, str] | None = None, out=print,
             task_timeout_s: float | None = None) -> tuple[int, dict[str, Any]]:
    """跑一次研究。返回 (退出码, result 事件)；没有 result 事件时第二个值为空字典。

    续跑（``resume``）或在一个已有工作区里起新会话时，事件流与 stderr **追加**到同一份文件，每一轮的会话
    元数据追加到 ``work/session.history.jsonl``（``session.json`` 恒为最新一轮）——审计链只增不减。

    ``timeout_s``：墙钟上限。引擎在自己的进程组里跑（连同它拉起的回测与分析子进程）；超时、Ctrl-C 或
    本进程异常退出时整组终止，不留孤儿。超时返回 124——产物留在工作区，可 ``--resume`` 续跑。
    实测需要它：模型网关连续 5 次首响超时后进程会挂着不退，没有墙钟就得人工去杀。
    **引擎发了 result 不等于做完**：端点连不上时它照样发一条 0 轮的 success 然后挂着不退（2026-12-20 独立评审 D1）。
    超时就是 124，不被 success 盖掉；没超时但 0 轮、一句话都没有的，也不当作做完（退出码 6）。
    返回的退出码是 QuantMan 的裁决；``session.json`` 里 ``exit_code`` / ``timed_out`` 与它一致，
    ``result.subtype`` 是引擎的原话（审计用）——``sessions`` / ``status`` 列表以前者为准。

    ``endpoint``：端点池选出的端点（``quantman.pool.Endpoint.env()``），盖过配置里的缺省端点；``endpoint_name``
    只用于落盘记录这一轮用的是谁。``steer``：给引擎设插话文件（``HELMOPC_STEER_FILE``），运行中可经
    ``quantman.steer.append`` 追加；命令行的自由研究关掉它（没有页面往里写）。

    ``task_timeout_s``：研究员派出的单个子代理的上限（秒）→ ``--task-timeout``。到点被掐的子代理成果不回传
    ——写死的 300 秒把两个研究任务的独立复核（审稿人 / 风控官）连掐 6 次就是这么来的；不给则走引擎缺省
    （3600，或环境变量 ``HELMOPC_TASK_TIMEOUT_S``）。
    """
    if not idea or not idea.strip():
        raise ValueError("想法不能为空")
    if task_timeout_s is not None and not TASK_TIMEOUT_MIN_S <= task_timeout_s <= TASK_TIMEOUT_MAX_S:
        raise ValueError(f"task_timeout_s 需在 {TASK_TIMEOUT_MIN_S}-{TASK_TIMEOUT_MAX_S} 秒（收到 {task_timeout_s!r}）")
    root = Path(root) if root is not None else data_root()
    (root / "engine_home").mkdir(parents=True, exist_ok=True)
    ws = Path(workspace) if workspace is not None else new_workspace(root, idea)
    for sub in ("artifacts", "notes", "work"):
        (ws / sub).mkdir(parents=True, exist_ok=True)
    env = research_env(root, provider)
    if env_extra:
        env.update({k: v for k, v in env_extra.items() if v})       # 研究基准用它把工具层的数据指针锁进沙盒数据根
    if endpoint:
        env.update({k: v for k, v in endpoint.items() if v})       # 池里选中的端点优先于配置里的缺省端点
    if steer:
        from . import steer as steer_mod

        env.update(pair("STEER_FILE", str(steer_mod.ensure(ws))))      # research_env 已剔掉宿主会话的；这里给这一份工作区自己的
    if not resume:
        write_brief(ws, idea, root, env, model=model or "")
    # 别人的研究目录 → 引擎数据根的全局拒绝规则（引擎加载它数据根下的 settings.json；bypass 也不豁免）。
    # 每次启动前重写一遍：没跑过 init 的数据根、或配置改过，规则都与 config.yaml 保持一致。
    private = private_dirs_from_env(env)
    if private:
        write_engine_rules(root, private)
    cmd = build_cmd(idea, session_id=session_id, resume=resume, model=model,
                    max_turns=max_turns, yolo=yolo, grind=grind, task_timeout_s=task_timeout_s)
    sid = resume or session_id or cmd[cmd.index("--session-id") + 1]
    meta: dict[str, Any] = {"idea": idea, "session_id": sid, "workspace": str(ws),
                            "provider": get_env("PROVIDER", endpoint or {}) or provider or get_env("PROVIDER", env),
                            "endpoint": endpoint_name, "yolo": yolo, "grind": grind, "resumed": bool(resume),
                            "tag": tag, "steer": bool(steer), "task_timeout_s": task_timeout_s,
                            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    out(f"[工作区] {ws}" + (f"（续跑会话 {sid}）" if resume else ""))
    result: dict[str, Any] = {}
    rc = -1
    last_text = ""
    model_seen = ""        # 引擎在 init 事件里报告的实际模型：研究声明里的 model 以它为准（门禁拿它核对）
    mode = "a" if resume or (ws / STREAM_FILE).exists() else "w"   # 同一工作区的审计流只追加，绝不截断
    err_path = ws / "work" / "stderr.log"
    err_off = err_path.stat().st_size if err_path.is_file() else 0    # stderr 也是追加：失败原因只认本轮新增的部分
    with open(ws / STREAM_FILE, mode, encoding="utf-8") as raw, \
            open(err_path, mode, encoding="utf-8") as err:
        p = subprocess.Popen(cmd, cwd=str(ws), env=env, **spawn_kwargs(),
                             stdout=subprocess.PIPE, stderr=err, text=True)
        assert p.stdout is not None
        # 取消时把引擎也带走（见 _install_cancel_handler）：引擎自成一会话 / 进程组，下发器 cancel 的 killpg 够不着它，
        # 而 SIGTERM 的缺省处理是立刻退出、不走下面的 finally
        prev_term = _install_cancel_handler(p)
        timed_out = threading.Event()

        def _on_timeout() -> None:
            timed_out.set()
            kill_group(p)

        timer = (threading.Timer(float(timeout_s), _on_timeout) if timeout_s else None)
        if timer is not None:
            timer.daemon = True
            timer.start()
        try:
            for line in p.stdout:
                raw.write(line)
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if d.get("type") == "result":
                    result = d
                    last_text = render_event(d, out, last_text, summary=False)   # 收尾行等进程退出、没被墙钟掐掉再打
                else:
                    last_text = render_event(d, out, last_text)
                if d.get("type") == "system" and d.get("subtype") == "init" and d.get("model"):
                    model_seen = str(d["model"])
            rc = p.wait()
        finally:
            if prev_term is not None:
                signal.signal(signal.SIGTERM, prev_term)      # 取消处理只管引擎在跑的这段时间
            if timer is not None:
                timer.cancel()
            kill_group(p)      # 已退出则无操作；Ctrl-C / 异常时不给引擎留孤儿
    # 这一轮没做成时，把引擎 stderr 里的端点报错翻成人话（401 / 404 / 连不上）。原因只在 stderr.log 里的话，
    # 终端上看到的就只有一个 error_during_execution（2026-12-20 独立评审 D3）
    why = failure_hint(stderr_tail(err_path, err_off))
    timed_out_now = timed_out.is_set()
    if timed_out_now:
        # 墙钟超时优先于一切：引擎自报的 success 不算做完。退出码就是 124——不许再被 success 盖成 0
        # （D1：端点连不上时引擎重试后发了一条 0 轮的 success 然后挂着不退，此前命令行以 0 退出）
        rc = 124
        out(f"[超时] 引擎超过 {_fmt_secs(float(timeout_s or 0))} 仍未收工，已终止其进程组——这一轮没做完（退出码 124）；"
            "产物留在工作区，可续跑（--resume）")
        if why:
            out(f"[原因] {why}")
    elif result and not empty_result(result):
        # 进程自己退出了、没被墙钟掐、也不是「0 轮 + 一句话都没有」：这才敢说「完成」（空结果在下面判「未完成」）
        out(result_summary(result))
    # 模型输出退化：引擎报成功，但最后一段话是多语种乱码，或者只跑了不超过 3 轮（EMPTY_RUN_TURNS）、一个文件都没写——不当作做完
    if result.get("subtype") == "success" and not timed_out_now:
        deg = detect_degenerate(ws, result, last_text)
        fake = str(provider or get_env("PROVIDER", env) or "").lower() == "fake"
        if deg and not deg["garbled"] and (not tag or fake):
            deg = None          # 「空转收工」只对无人值守的真实研究（task run / 基准带 tag）判；自由研究一问一答不写文件、
            #                     fake 引擎的冒烟一轮就完，都是正常的
        if deg:
            meta["degenerate"] = deg
            out(f"[退化输出] {deg['why']}——不当作做完：按异常中断处理（续跑 / 换端点）")
            rc = 6
        elif empty_result(result):
            # 0 轮、一句话都没有：没打到模型就收工。自由研究也判——这一轮什么都没发生，谈不上「一问一答」
            meta["degenerate"] = {"why": "引擎报成功，但一轮都没跑、一句话都没有——没打到模型就收工了",
                                  "garbled": False, "empty_run": False, "empty_result": True}
            out(f"[未完成] {meta['degenerate']['why']}——不当作做完（退出码 6）")
            rc = 6
    if why and not timed_out_now and (rc != 0 or not result or result.get("subtype") != "success"):
        out(f"[原因] {why}")
    meta["exit_code"] = rc
    meta["model"] = (model_seen or get_env("MODEL", endpoint or {}) or get_env("MODEL", env) or model or "")
    meta["timed_out"] = timed_out_now
    meta["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if result:
        # 结果摘要随元数据落盘：sessions / cost / status 不必回头解析十几 MB 的事件流
        meta["result"] = {"subtype": result.get("subtype"), "num_turns": result.get("num_turns"),
                          "duration_ms": result.get("duration_ms"), "usage": result.get("usage") or {}}
    (ws / SESSION_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(ws / HISTORY_FILE, "a", encoding="utf-8") as hist:
        hist.write(json.dumps(meta, ensure_ascii=False) + "\n")   # 每一轮一行：续跑也是完整审计链
    if not result:
        out(f"[失败] 引擎退出码 {rc}，未产生 result 事件——见 {err_path}")
        return rc or 1, {}
    if timed_out_now:
        return 124, result
    if rc == 6:
        return 6, result
    return (0 if result.get("subtype") == "success" else 1), result
