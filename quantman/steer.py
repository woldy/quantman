"""运行中插话：把用户的一句话追加到研究工作区的 steer 文件，引擎在下一轮 LLM 调用前消费。

协议来自引擎（HelmOPC 文档 docs/PROTOCOL.md §5）：环境变量 ``HELMOPC_STEER_FILE``（曾用名 ``LOADN_STEER_FILE``）
指向一个 NDJSON 文件，每行 ``{"ts","text"}``；
引擎启动时记下文件大小作为偏移（启动前写的内容不重放），之后每轮调用前增量读取；每消费一条向事件流回发
``{"type": "steer", "text": …}``。所以「已消费几条」= 事件流里 steer 事件的条数；多出来的是「没赶上这一轮」的。

为什么要它：研究在跑时以前只能看着——要改口径、补一句「注意用复权价」，只能等它跑完再带补充要求续跑。
（ARTEX 有 ask_operator 与人工介入聊天；引擎的插话通道现成，研究任务此前没接。）
"""
from __future__ import annotations

import json
import time
from pathlib import Path

FILE = "work/steer.jsonl"
STREAM = "work/stream.jsonl"
MAX_CHARS = 4000


def path(ws: Path) -> Path:
    return Path(ws) / FILE


def ensure(ws: Path) -> Path:
    """确保文件存在（引擎启动时取它的大小当偏移；文件不存在时之后追加的第一条就是从头读，语义相同）。"""
    p = path(ws)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        try:
            p.touch()
        except OSError:
            pass
    return p


def append(ws: Path, text: str) -> dict:
    """追加一条插话；返回写下去的那一行。空的不要；超长截断（引擎那头也有上限，别让它吃半句）。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("插话不能为空")
    item = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "text": text[:MAX_CHARS]}
    p = ensure(ws)
    n = len(items(ws))
    # 追加一行（O_APPEND 的单次小写不会与引擎的读交错；就算引擎读到半行，它会把半行留到下一轮再读）
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    return {**item, "n": n + 1}


def items(ws: Path) -> list[dict]:
    p = path(ws)
    if not p.is_file():
        return []
    out: list[dict] = []
    try:
        with p.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and str(d.get("text") or "").strip():
                    out.append({"ts": str(d.get("ts") or ""), "text": str(d["text"])})
    except OSError:
        return out
    return out


def consumed(ws: Path) -> int:
    """事件流里被消费的条数（每消费一条引擎回发一个 steer 事件）。"""
    p = Path(ws) / STREAM
    n = 0
    if not p.is_file():
        return 0
    try:
        with p.open("rb") as fh:
            for line in fh:
                if line.startswith(b'{"type": "steer"'):
                    n += 1
        # 兼容键序不同的写法：只扫行首没命中的短行再解析一次
        if n == 0:
            with p.open(encoding="utf-8", errors="replace") as fh2:
                for line in fh2:
                    if '"steer"' in line[:200]:
                        try:
                            if json.loads(line).get("type") == "steer":
                                n += 1
                        except ValueError:
                            continue
    except OSError:
        return n
    return n


def pending(ws: Path) -> list[dict]:
    """写了但还没被消费的插话（那一轮已结束的话，续跑时要把它们带回任务里，不能丢）。"""
    its = items(ws)
    return its[consumed(ws):]
