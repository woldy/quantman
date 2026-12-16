"""有上限的进程内缓存：满了淘汰最久没用的那一条，而不是整体清空。

为什么要它：读文件的两个缓存（研报头条、事件流里的 result 事件）原来是普通字典、超过上限就整体清空——注释写着
「够用，不做 LRU」。实测不够用：合成 1,000 个工作区时，连续三次加载研究记录，事件流被真实打开 1000 / 1000 / 1000 次，
命中率 0%（代码评审 P4）。这里按最近使用淘汰，命中一次就刷新一次位置。
"""
from __future__ import annotations

from typing import Any


class BoundedCache(dict):
    """按最近使用淘汰的字典：最近使用 = 最近一次写入或读取。``evicted`` 记录累计淘汰的条数（给测试与诊断看）。"""

    def __init__(self, maxsize: int) -> None:
        super().__init__()
        self.maxsize = max(int(maxsize), 1)
        self.evicted = 0

    def _touch(self, key) -> None:
        value = super().pop(key)
        super().__setitem__(key, value)

    def __getitem__(self, key) -> Any:
        value = super().__getitem__(key)        # 没有这个键时 KeyError 照常抛
        self._touch(key)
        return value

    def get(self, key, default=None) -> Any:
        if key in self:
            return self[key]
        return default

    def __setitem__(self, key, value) -> None:
        if key in self:
            self._touch(key)
        super().__setitem__(key, value)
        while len(self) > self.maxsize:
            del self[next(iter(self))]
            self.evicted += 1
