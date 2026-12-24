"""模型输出退化（乱码）的探测：研究员有时会「成功地」吐出一墙随机字符——引擎照样报 success，运行记录看着像做完了。

2026-12-14 第二轮研究基准实测：七题里五题在 1–4 轮后变成多语种词沙拉（中文里混着西里尔字母、阿拉伯数字、随机符号），
引擎的 result 事件仍然是 success。门禁能拦住「数字追不到来源」，拦不住「根本没有研究」。

这里用的是最硬、误报最少的那个信号：**研究文本里出现了不该出现的文字系统**——西里尔、阿拉伯、日文假名、泰文、
天城文、希伯来、韩文等（希腊字母 α β σ 是量化文本的常用符号，不算）。在 693 段真实研报 / 文档上零误报，
多语种乱码样本里两例命中。**抓不住纯中英词沙拉**（全是真词、只是不成句）——那一类靠另一个信号：
`empty_run`（引擎报成功，却只跑了不超过 ``EMPTY_RUN_TURNS`` 轮（现为 3）、一个文件都没写）。两个信号都按「异常中断」处理：续跑 / 换端点，
基准里单独记一笔——不把模型的抽风算成研究方法的错。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

MIN_CHARS = 80
MIN_RARE_SHARE = 0.005      # 罕见文字占全部字母的 0.5% 以上
MIN_RARE_CHARS = 3          # 且至少 3 个不同的字符（排除偶然的一个外来词）
_SCRIPT_NAMES = ("LATIN", "HAN", "HIRAGANA", "KATAKANA", "CYRILLIC", "ARABIC", "HANGUL", "THAI", "DEVANAGARI", "HEBREW", "GREEK",
                 "ARMENIAN", "GEORGIAN", "BENGALI", "TAMIL", "TELUGU")
RARE = frozenset(_SCRIPT_NAMES) - {"LATIN", "HAN", "GREEK"}
EMPTY_RUN_TURNS = 3         # 引擎报成功、轮数不超过它、且没写任何文件 → 空转收工

_CODE_RE = re.compile(r"```.*?```|`[^`\n]+`", re.S)
_URL_RE = re.compile(r"https?://\S+|www\.\S+")


def _script(ch: str) -> str | None:
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return None
    if name.startswith("CJK"):
        return "HAN"
    for s in _SCRIPT_NAMES:
        if name.startswith(s):
            return s
    return None


def strip_noise(text: str) -> str:
    return _URL_RE.sub("", _CODE_RE.sub("", text or ""))


def score(text: str) -> dict[str, Any]:
    """给一段模型输出打分。返回 {flag, rare, rare_share, why, chars}；不抛异常。"""
    body = strip_noise(text)
    out: dict[str, Any] = {"flag": False, "rare": {}, "rare_share": 0.0, "why": "", "chars": len(body)}
    if len(body) < MIN_CHARS:
        out["why"] = "太短，不判"
        return out
    total = 0
    counts: dict[str, dict[str, int]] = {}
    for ch in body:
        if not ch.isalpha():
            continue
        total += 1
        s = _script(ch)
        if s in RARE:
            counts.setdefault(s, {})
            counts[s][ch] = counts[s].get(ch, 0) + 1
    rare_n = sum(sum(c.values()) for c in counts.values())
    share = rare_n / max(1, total)
    out["rare"] = {k: "".join(sorted(v))[:12] for k, v in counts.items()}
    out["rare_share"] = round(share, 4)
    if share >= MIN_RARE_SHARE and sum(len(v) for v in counts.values()) >= MIN_RARE_CHARS:
        out["flag"] = True
        out["why"] = f"正文里出现研究文本不该有的文字：{'、'.join(out['rare'])}（占字母的 {share:.1%}）——模型输出退化"
    return out


def looks_degenerate(text: str) -> bool:
    return bool(score(text)["flag"])


def empty_run(*, subtype: str | None, turns: int | None, wrote_files: int) -> dict[str, Any]:
    """引擎说成功了，却只跑了不超过 ``EMPTY_RUN_TURNS`` 轮（现为 3）、一个文件都没写：另一类退化（词沙拉式收尾）靠它兜。"""
    t = int(turns or 0)
    flag = subtype == "success" and 0 < t <= EMPTY_RUN_TURNS and wrote_files == 0
    return {"flag": flag, "turns": t, "wrote_files": wrote_files,
            "why": f"引擎报成功，但只跑了 {t} 轮、没写任何文件——像是没做研究就收工了" if flag else ""}
