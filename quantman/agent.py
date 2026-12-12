"""quantman research：以 loadn 引擎跑一次研究（子进程 + stream-json，终端流式渲染）。

- 契约同 loadn-web 驱动引擎的方式：``loadn -p --verbose --output-format stream-json … -- <想法>``；
- 引擎数据根落在 QuantMan 的 ``<root>/engine_home``（ QuantMan 专用，不与机器上其他 loadn 实例混用）；
- 每次研究一个工作区 ``<root>/research/<时间戳-slug>/``（artifacts/ notes/ work/），原始事件流落
  ``work/stream.jsonl`` 以备审计；
- 权限：**默认不跳过权限**。需要引擎自主写文件时显式 ``--yolo``（届时没有平台策略层兜底，后果自负）。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from .doctor import resolve_loadn_bin
from .paths import data_root

# 宿主平台（loadn-web）注入的会话变量：从 loadn 会话里跑 quantman 时必须摘掉，避免与宿主会话串台
_STRIP_ENV = ("LOADN_SESSION_ID", "LOADN_TURN_ID", "LOADN_STEER_FILE", "LOADN_WEBUI_HOME",
              "LOADN_STEALTH")
STREAM_FILE = "work/stream.jsonl"
SESSION_FILE = "work/session.json"


def research_env(root: Path, provider: str | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}
    env["LOADN_HOME"] = str(root / "engine_home")
    if provider:
        env["LOADN_PROVIDER"] = provider
    return env


def build_cmd(idea: str, *, session_id: str | None = None, resume: str | None = None,
              model: str | None = None, max_turns: int | None = None, yolo: bool = False) -> list[str]:
    """argv 契约：想法恒为 argv[-1]，全部旗标在 ``--`` 之前（同 loadn-web 的 build_argv）。"""
    cmd = [*resolve_loadn_bin(), "-p", "--verbose", "--output-format", "stream-json"]
    if yolo:
        cmd.append("--dangerously-skip-permissions")
    if model:
        cmd += ["--model", model]
    if max_turns:
        cmd += ["--max-turns", str(max_turns)]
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


def render_event(d: dict[str, Any], out, last_text: str = "") -> str:
    """把一条 stream-json 事件渲染成终端行（未知事件静默跳过）。

    返回「最近一条 assistant 消息的文本」：result 事件带的是同一段终文，已打印过就不再重复。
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
        usage = d.get("usage") or {}
        out(f"[完成] {d.get('subtype')}  轮次 {d.get('num_turns')}  "
            f"tokens 入 {usage.get('input_tokens', '?')} / 出 {usage.get('output_tokens', '?')}  "
            f"耗时 {round((d.get('duration_ms') or 0) / 1000, 1)}s")
    return last_text


def research(idea: str, *, root: Path | None = None, workspace: Path | None = None,
             provider: str | None = None, yolo: bool = False, model: str | None = None,
             max_turns: int | None = None, session_id: str | None = None, resume: str | None = None,
             out=print) -> tuple[int, dict[str, Any]]:
    """跑一次研究。返回 (退出码, result 事件)；没有 result 事件时第二个值为空字典。"""
    if not idea or not idea.strip():
        raise ValueError("想法不能为空")
    root = Path(root) if root is not None else data_root()
    (root / "engine_home").mkdir(parents=True, exist_ok=True)
    ws = Path(workspace) if workspace is not None else new_workspace(root, idea)
    for sub in ("artifacts", "notes", "work"):
        (ws / sub).mkdir(parents=True, exist_ok=True)
    cmd = build_cmd(idea, session_id=session_id, resume=resume, model=model,
                    max_turns=max_turns, yolo=yolo)
    sid = resume or session_id or cmd[cmd.index("--session-id") + 1]
    meta: dict[str, Any] = {"idea": idea, "session_id": sid, "workspace": str(ws),
                            "provider": provider or os.environ.get("LOADN_PROVIDER"),
                            "yolo": yolo, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    out(f"[工作区] {ws}")
    result: dict[str, Any] = {}
    rc = -1
    last_text = ""
    with open(ws / STREAM_FILE, "w", encoding="utf-8") as raw, \
            open(ws / "work" / "stderr.log", "w", encoding="utf-8") as err:
        p = subprocess.Popen(cmd, cwd=str(ws), env=research_env(root, provider),
                             stdout=subprocess.PIPE, stderr=err, text=True)
        assert p.stdout is not None
        for line in p.stdout:
            raw.write(line)
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            last_text = render_event(d, out, last_text)
            if d.get("type") == "result":
                result = d
        rc = p.wait()
    meta["exit_code"] = rc
    meta["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    (ws / SESSION_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if not result:
        out(f"[失败] 引擎退出码 {rc}，未产生 result 事件——见 {ws / 'work' / 'stderr.log'}")
        return rc or 1, {}
    return 0 if result.get("subtype") == "success" else 1, result
