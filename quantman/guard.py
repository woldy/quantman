"""命令守卫：别人的研究目录，在 Bash / 代码写入层面按「每一段命令、每一段代码」判。

引擎的权限拒绝规则（``$LOADN_HOME/settings.json``）对 Bash 的语义是「每个子命令都命中才拒」——
直白的单条读取拦得住，``find … | head``、``cd x && cat …``、把路径写进 heredoc 或脚本文件的命令拦不住
（2026-12-12 实跑都见过）。本模块是补那道缝的纯函数核心，由 ``packs/extensions/qm_guard.py`` 以
loadn 进程内 ``PreToolUse`` 钩子调用：命中就整条阻断并说明理由。

判定（都是确定性的）：
1. 命令文本（去引号后）出现私有目录路径 → 拒（数据文件本身除外，见 ``data_ok``）；
2. 递归扫描类命令（grep -r / find / rg / tree / du / ls -R …）的任一路径参数是某个私有目录的祖先或本身 → 拒；
3. 写代码文件（Write / Edit 的 .py / .sh 等内容）时正文里出现私有目录路径 → 拒（笔记类 .md 不拦）。
"""
from __future__ import annotations

import os
import re
import shlex

PRIVATE_DIRS_ENV = "QUANTMAN_PRIVATE_DIRS"
PANEL_ENV = "QUANTMAN_PANEL"
SCAN_CMDS = {"grep", "egrep", "fgrep", "rg", "ag", "find", "tree", "fd", "du"}
CODE_SUFFIXES = (".py", ".sh", ".bash", ".r", ".jl", ".sql", ".ipynb")
_SEGMENT_SPLIT = re.compile(r"\|\||&&|[|;\n\r]")
_BLOCK_HINT = ("别人的脚本、笔记、实验记录不读、不引用；数据只经 QuantMan 的挂接点读"
               "（$QUANTMAN_PANEL、finhack_project/data/market）。口径验证不了就标「待确认」，不要去翻别人的代码。")


def private_dirs_from_env(env: dict | None = None) -> list[str]:
    env = os.environ if env is None else env
    out = []
    for d in str(env.get(PRIVATE_DIRS_ENV, "")).split(os.pathsep):
        d = d.strip()
        if d and d not in out:
            out.append(d)
    return out


def data_files_from_env(env: dict | None = None) -> list[str]:
    """允许直接引用的数据文件：面板挂接点及其解析后的原路径。"""
    env = os.environ if env is None else env
    out = []
    panel = str(env.get(PANEL_ENV, "")).strip()
    if panel:
        out.append(panel)
        try:
            real = os.path.realpath(panel)
        except OSError:
            real = ""
        if real and real != panel:
            out.append(real)
    return out


def _unquote(text: str) -> str:
    return text.replace('"', "").replace("'", "")


def _contains_private(text: str, private: list[str]) -> str:
    for d in private:
        base = d.rstrip("/")
        if base and re.search(re.escape(base) + r"(?![\w.\-])", text):
            return base
    return ""


def _covers_private(token: str, private: list[str]) -> bool:
    t = token.rstrip("/")
    return any(p.rstrip("/") == t or p.startswith(t + "/") for p in private if t)


def split_segments(cmd: str) -> list[str]:
    return [s.strip() for s in _SEGMENT_SPLIT.split(cmd) if s.strip()]


def _tokens(seg: str) -> list[str]:
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def text_violation(text: str, private: list[str], data_ok: list[str] = ()) -> str:
    """文本里出现私有目录路径 → 返回拒绝理由；数据文件本身的引用放行。"""
    norm = _unquote(text)
    for f in sorted((_unquote(x) for x in data_ok), key=len, reverse=True):
        if f:
            norm = norm.replace(f, "< QuantMan 数据挂接点 >")
    hit = _contains_private(norm, private)
    return f"涉及别人的研究目录（{hit}）。{_BLOCK_HINT}" if hit else ""


def bash_violation(cmd: str, private: list[str], data_ok: list[str] = ()) -> str:
    """一条 Bash 命令（可含管道与多段）是否有越界；有则返回理由，无则空串。"""
    if not private or not cmd.strip():
        return ""
    hit = text_violation(cmd, private, data_ok)
    if hit:
        return hit
    for seg in split_segments(cmd):
        toks = _tokens(seg)
        if not toks:
            continue
        name = os.path.basename(toks[0])
        recursive = name in SCAN_CMDS or (name == "ls" and any(
            re.fullmatch(r"-[a-zA-Z]*R[a-zA-Z]*", t) for t in toks[1:]))
        if not recursive:
            continue
        for tok in toks[1:]:
            if tok.startswith("-") or not tok.startswith(("/", "~", ".", "$")):
                continue
            if _covers_private(tok, private):
                return (f"递归扫描 {tok} 会把别人的研究目录一起扫进去。{_BLOCK_HINT}")
    return ""


def code_violation(path: str, content: str, private: list[str], data_ok: list[str] = ()) -> str:
    """写代码文件时正文里出现私有目录路径 → 拒（数据文件本身的引用放行；.md 笔记不在此列）。"""
    if not private or not str(path).endswith(CODE_SUFFIXES):
        return ""
    return text_violation(content or "", private, data_ok)


def guard_decision(tool: str, args: dict, env: dict | None = None) -> dict | None:
    """loadn ``PreToolUse`` 钩子的判定：返回 ``{"decision": "block", "reason": …}`` 或 None。"""
    private = private_dirs_from_env(env)
    if not private:
        return None
    data_ok = data_files_from_env(env)
    args = args if isinstance(args, dict) else {}
    reason = ""
    if tool == "Bash":
        reason = bash_violation(str(args.get("command") or ""), private, data_ok)
    elif tool in ("Write", "Edit", "MultiEdit"):
        body = "\n".join(str(args.get(k) or "") for k in ("content", "new_string", "old_string"))
        reason = code_violation(str(args.get("file_path") or ""), body, private, data_ok)
    return {"decision": "block", "reason": reason} if reason else None


def hook(payload: dict) -> dict | None:
    """进程内 ``PreToolUse`` handler（loadn.ext ``on("PreToolUse", hook)``）。"""
    return guard_decision(str(payload.get("tool") or ""), payload.get("input") or {})


def relative_private_hits(text: str, private: list[str]) -> list[str]:
    """供审计：文本里出现的私有目录（原样列出）。"""
    return [d for d in private if _contains_private(_unquote(text), [d])]
