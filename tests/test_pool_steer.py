"""端点池与运行中插话的对赌用例：判定门逐个配反向用例（不该选中的不选、不该判限流的不判、没被消费的不算数）。"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from quantman import pool as P
from quantman import steer as S

CFG = """
engines:
  helmopc:
    provider: openai_compat
    base_url: https://default.example/v1
    api_key: sk-default-1234567890  # gitleaks:allow 测试用假密钥
    model: m-default
  endpoints:
    - {name: spare, provider: openai_compat, base_url: https://spare.example/v1, api_key: sk-spare-1234567890, model: m2, priority: 20}
    - {name: main,  provider: anthropic,    base_url: https://main.example,      api_key: sk-main-1234567890,  model: m1, priority: 10}
    - {name: same,  provider: openai_compat, base_url: https://default.example/v1, api_key: sk-other-1234567890, model: m-default, priority: 30}
"""


def _root(tmp_path: Path, cfg: str = CFG) -> Path:
    (tmp_path / "config.yaml").write_text(cfg, encoding="utf-8")
    return tmp_path


def test_endpoints_order_default_and_dedupe(tmp_path):
    eps = P.endpoints(_root(tmp_path))
    assert [(e.name, e.source) for e in eps] == [("main", "pool"), ("spare", "pool"), ("same", "pool")]
    assert "default" not in [e.name for e in eps], "池里已有同地址同模型的端点时，缺省端点不再重复出现"
    # 过渡期两套名字（正式名 + 旧名镜像）各一份，值相同：哪一代的引擎都读得到
    official = {"HELMOPC_PROVIDER": "anthropic", "HELMOPC_BASE_URL": "https://main.example",
                "HELMOPC_API_KEY": "sk-main-1234567890", "HELMOPC_MODEL": "m1"}  # gitleaks:allow 测试用假密钥
    assert eps[0].env() == {**official, **{k.replace("HELMOPC_", "LOADN_"): v for k, v in official.items()}}
    m = eps[0].masked()["api_key"]
    assert "sk-main-1234567890" not in m and m.startswith("sk-") and "…" in m


def test_legacy_config_section_still_resolves(tmp_path):
    """v0.1.0 写的是 engines.loadn：升级后不改配置也照常读（新节没有才读旧节）。"""
    legacy = _root(tmp_path, CFG.replace("  helmopc:\n    provider: openai_compat", "  loadn:\n    provider: openai_compat"))
    assert [e.name for e in P.endpoints(legacy)] == ["main", "spare", "same"]
    assert "default" not in [e.name for e in P.endpoints(legacy)]


def test_default_only_and_env_fallback(tmp_path):
    only_default = _root(tmp_path, CFG.split("  endpoints:")[0])
    eps = P.endpoints(only_default)
    assert [(e.name, e.source) for e in eps] == [("default", "default")]
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "config.yaml").write_text("engines:\n  helmopc: {provider: '', base_url: '', api_key: '', model: ''}\n", encoding="utf-8")
    assert P.endpoints(empty, base_env={}) == []
    env_ep = P.endpoints(empty, base_env={"HELMOPC_PROVIDER": "openai_compat", "HELMOPC_MODEL": "x",
                                          "HELMOPC_BASE_URL": "http://h/v1", "HELMOPC_API_KEY": "k"})
    assert [(e.name, e.source) for e in env_ep] == [("env", "env")]
    # 只设了旧名 LOADN_*（v0.1.0 的部署、老容器）也算配了端点
    legacy_ep = P.endpoints(empty, base_env={"LOADN_PROVIDER": "openai_compat", "LOADN_MODEL": "x",
                                              "LOADN_BASE_URL": "http://h/v1", "LOADN_API_KEY": "k"})
    assert [(e.name, e.model, e.base_url) for e in legacy_ep] == [("env", "x", "http://h/v1")]


@pytest.mark.parametrize("cfg, needle", [
    ("engines:\n  endpoints:\n    - {provider: openai_compat, base_url: u, model: m}\n", "name"),
    ("engines:\n  endpoints:\n    - {name: a, provider: openai_compat, base_url: u}\n", "model"),
    ("engines:\n  endpoints:\n    - {name: a/b, provider: p, base_url: u, model: m}\n", "分隔符"),
    ("engines:\n  endpoints:\n    - {name: a, provider: p, base_url: u, model: m}\n    - {name: a, provider: p, base_url: u2, model: m}\n", "重复"),
    ("engines:\n  endpoints:\n    - {name: a, provider: p, base_url: u, model: m, priority: high}\n", "priority"),
    ("engines:\n  endpoints:\n    - just-a-string\n", "映射"),
])
def test_bad_pool_config_fails_closed(tmp_path, cfg, needle):
    with pytest.raises(P.PoolError, match=needle):
        P.endpoints(_root(tmp_path, cfg))


def test_pick_skips_cooling_and_state_reports(tmp_path):
    root = _root(tmp_path)
    assert P.pick(root).name == "main"
    now = time.time()
    P.mark(root, "main", 600, reason="test", now=now)
    assert P.pick(root, now=now).name == "spare"
    assert P.pick(root, now=now, exclude=("spare",)).name == "same"
    st = {x["name"]: x for x in P.state(root, now=now)}
    assert st["main"]["cooling"] and 590 <= st["main"]["cooldown_left_s"] <= 600 and not st["spare"]["cooling"]
    assert "sk-" not in json.dumps(st) or "sk-main-1234567890" not in json.dumps(st), "接口状态里不得出现完整密钥"
    # 冷却过期即恢复；被清出状态文件
    assert P.pick(root, now=now + 700).name == "main"
    assert "main" not in P.cooldowns(root, now=now + 700)


def test_wait_seconds_and_events(tmp_path):
    root = _root(tmp_path)
    assert P.wait_seconds(root) == 0.0
    now = time.time()
    P.mark(root, "main", 3600, reason="cap", now=now)
    P.mark(root, "spare", 120, reason="rate", now=now)
    P.mark(root, "same", 7200, reason="cap", now=now)
    w = P.wait_seconds(root, now=now)
    assert 110 <= w <= 120
    assert P.wait_seconds(root, now=now, cap_s=60) == 60.0, "等待要封顶，不能无限等"
    ev = (root / "var/endpoint_events.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(ev) == 3 and json.loads(ev[1])["endpoint"] == "spare" and json.loads(ev[1])["reason"] == "rate"
    assert P.mark(root, "ghost", 1, reason="x", now=now)["seconds"] == 60, "冷却至少一分钟，避免立即重试再撞"
    assert P.wait_seconds(root, now=now) >= 110, "已不存在的端点的冷却不参与等待"


def test_corrupt_cooldown_file_is_ignored(tmp_path):
    root = _root(tmp_path)
    (root / "var").mkdir()
    (root / "var/endpoint_cooldown.json").write_text("{not json", encoding="utf-8")
    assert P.cooldowns(root) == {} and P.pick(root).name == "main"


# ------------------------------------------------------------------ 限流判定
def test_classify_cap_reads_reset_time(tmp_path):
    reset = (datetime.now().astimezone() + timedelta(hours=2)).replace(microsecond=0)
    text = f"API Error: 429 ... [1308] 当前使用已达上限，限额将在 {reset.strftime('%Y-%m-%d %H:%M:%S')} 重置。\n"
    now = time.time()
    kind, secs = P.classify(text, now=now)
    assert kind == "cap" and 7000 <= secs <= 7400            # 2 小时 + 2 分钟余量
    kind2, secs2 = P.classify("x [1308] y 但没有重置时刻", now=now)
    assert (kind2, secs2) == ("cap", P.CAP_FALLBACK_S)
    kind3, secs3 = P.classify(f"[1308] 限额将在 {(datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')} 重置", now=now)
    assert kind3 == "cap" and secs3 == P.RATE_COOLDOWN_S, "重置时刻已过也要冷却一小会儿"


def test_classify_rate_and_negatives(tmp_path):
    assert P.classify("upstream returned HTTP 429 Too Many Requests") == ("rate", P.RATE_COOLDOWN_S)
    assert P.classify("Error [1302]: 账户速率限制") == ("rate", P.RATE_COOLDOWN_S)
    assert P.classify("HTTP 500 Internal Server Error") is None
    assert P.classify("Error: 401 invalid api key") is None, "鉴权失败不是限流，换端点也救不了"
    assert P.classify("") is None
    assert P.describe("rate").startswith("账户速率限制")


def test_read_from_only_new_part(tmp_path):
    p = tmp_path / "stderr.log"
    assert P.read_from(p) == ""
    p.write_text("old HTTP 429 from an earlier round\n", encoding="utf-8")
    size = p.stat().st_size
    with p.open("a", encoding="utf-8") as fh:
        fh.write("new round: all good\n")
    assert "429" not in P.read_from(p, size), "上一轮的限流不能算到这一轮头上"
    assert "all good" in P.read_from(p, size)
    assert "429" in P.read_from(p, 0)


# ------------------------------------------------------------------ 插话
def test_steer_append_pending_consumed(tmp_path):
    assert S.items(tmp_path) == [] and S.pending(tmp_path) == [] and S.consumed(tmp_path) == 0
    S.ensure(tmp_path)
    a = S.append(tmp_path, "  注意用复权价  ")
    b = S.append(tmp_path, "x" * (S.MAX_CHARS + 50))
    assert a["n"] == 1 and a["text"] == "注意用复权价" and len(b["text"]) == S.MAX_CHARS
    with pytest.raises(ValueError):
        S.append(tmp_path, "   ")
    assert [x["text"] for x in S.pending(tmp_path)] == ["注意用复权价", "x" * S.MAX_CHARS]
    (tmp_path / "work").mkdir(exist_ok=True)
    (tmp_path / S.STREAM).write_text(
        '{"type": "assistant", "message": {}}\n{"type": "steer", "text": "注意用复权价"}\n{"type": "user"}\n', encoding="utf-8")
    assert S.consumed(tmp_path) == 1
    assert len(S.pending(tmp_path)) == 1 and S.pending(tmp_path)[0]["text"].startswith("x")
    # 引擎启动时取文件大小当偏移：启动后追加的第一条才被读——与协议一致（ensure 不清空已有内容）
    (tmp_path / S.STREAM).write_text('{"type": "result", "subtype": "success", "steer": "不是事件"}\n', encoding="utf-8")
    assert S.consumed(tmp_path) == 0, "result 事件里恰好有个 steer 字段不算插话事件"
