"""数值栈适配器：体检时回答「数值解释器在哪、装了什么」，执行在 :mod:`quantman.lab.runtime`。"""
from __future__ import annotations

from ..lab.runtime import describe
from ..lab.runtime import resolved as _resolved

__all__ = ["describe", "resolved"]


def resolved() -> tuple[bool, str]:
    return _resolved()


def available() -> bool:
    ok, _ = _resolved()
    return ok
