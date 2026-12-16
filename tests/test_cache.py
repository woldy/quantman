"""有上限的缓存的对赌用例：满了淘汰最久没用的那一条，而不是整体清空（代码评审 P4：一千个工作区时命中率曾是 0%）。"""
from __future__ import annotations

import builtins
import json

from quantman import runs as rw
from quantman import sessions as ss
from quantman._cache import BoundedCache


def test_bounded_cache_evicts_the_least_recently_used_not_everything():
    c: BoundedCache = BoundedCache(3)
    for k in ("a", "b", "c"):
        c[k] = k
    assert c.get("a") == "a" and c["b"] == "b", "读一次刷新位置：a、b 刚被用过"
    c["d"] = "d"                                   # 满了：淘汰最久没用的 c（a、b 刚被读过，d 是新写的）
    assert sorted(c) == ["a", "b", "d"] and c.evicted == 1
    c["e"] = "e"                                   # 再满一次：a 比 b 早被读、比 d 早被写——淘汰 a
    assert sorted(c) == ["b", "d", "e"] and c.evicted == 2
    c["a"] = "a2"                                  # 新键：淘汰 b
    assert c["a"] == "a2" and sorted(c) == ["a", "d", "e"] and c.evicted == 3 and len(c) == 3
    c["a"] = "a3"                                  # 重写已存在的键：不增加条数、不算淘汰
    assert c["a"] == "a3" and c.evicted == 3 and len(c) == 3
    assert c.get("nope") is None and c.get("nope", 7) == 7
    try:
        c["nope"]
    except KeyError:
        pass
    else:
        raise AssertionError("没有的键要照常抛 KeyError")
    assert BoundedCache(0).maxsize == 1


def test_a_thousand_workspaces_are_read_from_disk_only_once(tmp_path, monkeypatch):
    """评审的实测场景（P4）：1,000 个工作区只有事件流（没有结果摘要）。修复前连续三次加载，事件流被真实打开
    1000 / 1000 / 1000 次——缓存上限 500、超过就整体清空，等于没有缓存。修复后 1000 / 0 / 0。"""
    root = tmp_path / "root"
    result = json.dumps({"type": "result", "subtype": "success", "num_turns": 1, "duration_ms": 10,
                         "usage": {"input_tokens": 5, "output_tokens": 2}}) + "\n"
    for i in range(1000):
        ws = root / "research" / f"2026{1 + i % 12:02d}{1 + i % 28:02d}-{i % 86400:06d}-t-{i:04d}"
        (ws / "work").mkdir(parents=True)
        (ws / "work" / "stream.jsonl").write_text(result, encoding="utf-8")
        (ws / "work" / "session.json").write_text(json.dumps({"session_id": f"s{i}"}), encoding="utf-8")
    ss._RESULTS_CACHE.clear()
    opened = []
    real_open = builtins.open

    def counting_open(file, *a, **k):
        if str(file).endswith("stream.jsonl"):
            opened.append(str(file))
        return real_open(file, *a, **k)

    monkeypatch.setattr(builtins, "open", counting_open)
    monkeypatch.setattr(ss, "data_root", lambda: root)
    first = ss.load_runs()
    assert len(first) == 1000 and first[0].turns == 1, "结果要从事件流里还原出来（各轮的轮次）"
    n = [len(opened)]
    ss.load_runs()
    n.append(len(opened) - n[0])
    ss.load_runs()
    n.append(len(opened) - n[0] - n[1])
    assert n == [1000, 0, 0], f"事件流真实打开次数应为 1000 / 0 / 0，实际 {n[0]} / {n[1]} / {n[2]}"
    assert ss._RESULTS_CACHE.evicted == 0, "一千个工作区在上限之内：不该淘汰"


def test_runs_cache_stops_clearing_itself():
    """研报头条等读文件的缓存同样不再整体清空：旧上限（4000）条之后早先的条目还在。
    用独立的缓存实例量行为（模块级缓存里可能有别的用例留下的条目），再核对模块级缓存是同一种、上限够一千个工作区。"""
    fresh: BoundedCache = BoundedCache(rw._CACHE_MAX)
    for i in range(4100):
        fresh[("k", i)] = i
    assert len(fresh) == 4100 and fresh[("k", 0)] == 0 and fresh.evicted == 0, "上限一万个：四千条不该被清掉"
    for cache in (rw._CACHE, ss._RESULTS_CACHE):
        assert isinstance(cache, BoundedCache) and cache.maxsize >= 10_000, "模块级缓存：按最近使用淘汰，上限放到一万个工作区"
