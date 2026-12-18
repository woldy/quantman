"""task run 的运行控制：研究员停下来问人、预算上限与强制收尾、端点池换端点续跑、教训注入、没赶上的插话带回。
全部用 monkeypatch 的 research（零 token）；每个判定门配反向用例。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from quantman import agent
from quantman.cli import main

TASK = """---
id: {id}
title: 对照用任务
needs: []
gate: {gate}
writes: read-only{extra}
---
请核对示例数据的口径并给出结论。
"""


def _root(tmp_path: Path, *, budget: str = "", domain: str = "", gate: str = "none", tid: str = "ctrl-demo",
          endpoints: str = "") -> Path:
    (tmp_path / "tasks").mkdir()
    extra = ""
    if budget:
        extra += f"\nbudget: {{{budget}}}"
    if domain:
        extra += f"\ndomain: {domain}"
    (tmp_path / "tasks" / f"{tid}.md").write_text(TASK.format(id=tid, gate=gate, extra=extra), encoding="utf-8")
    if endpoints:
        (tmp_path / "config.yaml").write_text("engines:\n  endpoints:\n" + endpoints, encoding="utf-8")
    return tmp_path


class Fake:
    """替身研究：记录每一轮拿到的参数；行为由 outcome 回调决定。"""

    def __init__(self, outcome):
        self.calls: list[dict] = []
        self.outcome = outcome

    def __call__(self, idea, **kw):
        self.calls.append({"idea": idea, **kw})
        return self.outcome(len(self.calls), idea, kw)


def _ok(n, idea, kw):
    return 0, {"subtype": "success"}


def _session(ws: Path, sid: str = "sid-1") -> None:
    (ws / "work").mkdir(parents=True, exist_ok=True)
    (ws / "work" / "session.json").write_text(json.dumps({"session_id": sid}), encoding="utf-8")


# ------------------------------------------------------------------ 问人
def test_researcher_asking_stops_the_run_and_the_answer_resumes_it(tmp_path, capsys, monkeypatch):
    root = _root(tmp_path)

    def ask_then_finish(n, idea, kw):
        ws = Path(kw["workspace"])
        _session(ws)
        if n == 1:
            (ws / "work" / "ASK.md").write_text("# 需要你定\n\n「名义收益率」用 tycr 还是 trycr？\n", encoding="utf-8")
        return 0, {"subtype": "success"}

    fake = Fake(ask_then_finish)
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "ctrl-demo", "--home", str(root)])
    assert rc == 3, "停下来问人：退出码 3"
    out = capsys.readouterr().out
    assert "[等待回答]" in out and "tycr" in out
    ws = Path(fake.calls[0]["workspace"])
    ask = json.loads((ws / "work" / "ask.json").read_text(encoding="utf-8"))
    assert ask["answered"] is False and ask["round"] == 1
    assert len(fake.calls) == 1, "问人之后不许自己接着跑"

    rc = main(["task", "run", "ctrl-demo", "--home", str(root), "--resume", "--note", "用 tycr，那是名义曲线"])
    assert rc == 0
    assert "[回答] 已把你的回答交给研究员" in capsys.readouterr().out
    assert len(fake.calls) == 2 and fake.calls[1]["resume"] == "sid-1"
    assert "回答如下" in fake.calls[1]["idea"] and "用 tycr，那是名义曲线" in fake.calls[1]["idea"]
    assert "不要猜" in fake.calls[1]["idea"]
    assert json.loads((ws / "work" / "ask.json").read_text(encoding="utf-8"))["answered"] is True


def test_ask_untouched_this_round_is_not_a_new_question(tmp_path, capsys, monkeypatch):
    """续跑时上一轮的旧问题还躺在那儿、这一轮没人改它：不算新问题，也不该再拦一次。"""
    root = _root(tmp_path)
    ws = root / "research" / "20260101-000000-ctrl-demo"
    _session(ws, "sid-old")
    (ws / "work" / "ASK.md").write_text("# 旧问题\n", encoding="utf-8")
    old = time.time() - 3600
    os.utime(ws / "work" / "ASK.md", (old, old))
    monkeypatch.setattr(agent, "research", Fake(_ok))
    rc = main(["task", "run", "ctrl-demo", "--home", str(root), "--resume"])
    assert rc == 0 and "[等待回答]" not in capsys.readouterr().out


def test_ask_written_right_after_launch_is_still_detected(tmp_path, monkeypatch):
    """反向：引擎一启动就写下问题（文件时间戳比启动时刻还早零点几毫秒——内核粗粒度时钟）也必须被认出来。"""
    root = _root(tmp_path)

    def immediate(n, idea, kw):
        ws = Path(kw["workspace"])
        _session(ws)
        (ws / "work" / "ASK.md").write_text("# 一上来就要人定\n", encoding="utf-8")
        return 0, {"subtype": "success"}

    monkeypatch.setattr(agent, "research", Fake(immediate))
    assert main(["task", "run", "ctrl-demo", "--home", str(root)]) == 3


# ------------------------------------------------------------------ 预算
def _history(ws: Path, total_tokens: int) -> None:
    (ws / "work").mkdir(parents=True, exist_ok=True)
    with (ws / "work" / "session.history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"result": {"usage": {"input_tokens": total_tokens}}}) + "\n")


def _broke(tokens: int):
    def outcome(n, idea, kw):
        _history(Path(kw["workspace"]), tokens)
        return 1, {"subtype": "error", "error": "boom"}
    return outcome


def test_token_budget_stops_auto_resume(tmp_path, capsys, monkeypatch):
    root = _root(tmp_path, budget="max_tokens: 1000")
    fake = Fake(_broke(1200))
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "ctrl-demo", "--home", str(root), "--attempts", "4"])
    assert rc == 5 and len(fake.calls) == 1, "累计 1200 token 超过上限 1000：不再续跑"
    cap = capsys.readouterr()
    assert "不再自动续跑" in cap.err
    b = json.loads((Path(fake.calls[0]["workspace"]) / "work" / "budget.json").read_text(encoding="utf-8"))
    assert b["exceeded"] == "max_tokens" and b["used"]["total"] == 1200 and b["limit"] == 1000


def test_wrap_up_prefix_appears_at_eighty_percent(tmp_path, capsys, monkeypatch):
    root = _root(tmp_path, budget="max_tokens: 1000")
    fake = Fake(_broke(850))                # 每轮 850：第一轮后 850 到 80%，第二轮后 1700 超上限
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "ctrl-demo", "--home", str(root), "--attempts", "4"])
    assert rc == 5 and len(fake.calls) == 2
    assert not fake.calls[0]["idea"].startswith("预算临近上限")
    assert fake.calls[1]["idea"].startswith("预算临近上限（已用 850 / 上限 1,000 token）"), "过了 80% 的那一轮必须是强制收尾"
    assert "请检查工作区里已有的产物" in fake.calls[1]["idea"], "强制收尾前缀之后仍是原来的续跑指令"
    assert "下一轮强制收尾" in capsys.readouterr().out


def test_max_resumes_caps_rounds(tmp_path, monkeypatch):
    root = _root(tmp_path, budget="max_resumes: 1, max_tokens: 100000")
    fake = Fake(_broke(10))
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "ctrl-demo", "--home", str(root)])
    assert rc == 1 and len(fake.calls) == 2, "max_resumes: 1 → 最多两轮"
    fake2 = Fake(_broke(10))
    monkeypatch.setattr(agent, "research", fake2)
    assert main(["task", "run", "ctrl-demo", "--home", str(root), "--workspace",
                 str(root / "research" / "w2"), "--attempts", "4"]) == 1 and len(fake2.calls) == 4, "命令行 --attempts 优先"


# ------------------------------------------------------------------ 端点池
POOL = ("    - {name: main,  provider: openai_compat, base_url: https://a.example/v1, api_key: k-main-000000, model: ma, priority: 10}\n"
        "    - {name: spare, provider: openai_compat, base_url: https://b.example/v1, api_key: k-spare-000000, model: mb, priority: 20}\n")


def test_rate_limit_switches_endpoint_and_resumes_same_session(tmp_path, capsys, monkeypatch):
    root = _root(tmp_path, endpoints=POOL)

    def limited(n, idea, kw):
        ws = Path(kw["workspace"])
        _session(ws)
        if n == 1:
            with (ws / "work" / "stderr.log").open("a", encoding="utf-8") as fh:
                fh.write("API Error: HTTP 429 {\"error\":{\"code\":\"1302\"}}\n")
            return 1, {"subtype": "error", "error": "rate limited"}
        return 0, {"subtype": "success"}

    fake = Fake(limited)
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "ctrl-demo", "--home", str(root)])
    assert rc == 0 and [c["endpoint_name"] for c in fake.calls] == ["main", "spare"]
    # 端点环境是两套名字（正式名 + 旧名镜像）：核正式名那四个
    ep = fake.calls[1]["endpoint"]
    assert [ep[k] for k in ("HELMOPC_PROVIDER", "HELMOPC_BASE_URL", "HELMOPC_API_KEY", "HELMOPC_MODEL")] == [
        "openai_compat", "https://b.example/v1", "k-spare-000000", "mb"]
    assert fake.calls[1]["resume"] == fake.calls[0]["session_id"], "换端点也要接着同一个会话"
    out = capsys.readouterr().out
    assert "[限流] 端点 main 被账户速率限制" in out and "[换端点] 改用 spare 续跑" in out
    cd = json.loads((root / "var" / "endpoint_cooldown.json").read_text(encoding="utf-8"))
    assert "main" in cd and cd["main"] > time.time()
    assert all(c["steer"] is True for c in fake.calls), "研究任务要接上插话通道"


def test_plain_error_does_not_cool_the_endpoint(tmp_path, monkeypatch):
    root = _root(tmp_path, endpoints=POOL)

    def broken(n, idea, kw):
        ws = Path(kw["workspace"])
        _session(ws)
        with (ws / "work" / "stderr.log").open("a", encoding="utf-8") as fh:
            fh.write("HTTP 500 Internal Server Error\n")
        return 1, {"subtype": "error", "error": "boom"}

    fake = Fake(broken)
    monkeypatch.setattr(agent, "research", fake)
    main(["task", "run", "ctrl-demo", "--home", str(root)])
    assert [c["endpoint_name"] for c in fake.calls] == ["main", "main"], "服务端 500 不是限流，不该把端点打入冷却"
    assert not (root / "var" / "endpoint_cooldown.json").exists()


def test_all_endpoints_cooling_with_no_wait_exits_4(tmp_path, capsys, monkeypatch):
    from quantman import pool as pool_mod

    root = _root(tmp_path, endpoints=POOL)
    pool_mod.mark(root, "main", 600, reason="test")
    pool_mod.mark(root, "spare", 900, reason="test")
    fake = Fake(_ok)
    monkeypatch.setattr(agent, "research", fake)
    rc = main(["task", "run", "ctrl-demo", "--home", str(root), "--no-wait-endpoints"])
    assert rc == 4 and fake.calls == []
    cap = capsys.readouterr()
    assert "所有端点都在冷却" in cap.err and "--resume 续跑" in cap.err


def test_fake_provider_never_touches_the_pool(tmp_path, monkeypatch):
    root = _root(tmp_path, endpoints=POOL)
    from quantman import pool as pool_mod

    pool_mod.mark(root, "main", 600, reason="test")
    pool_mod.mark(root, "spare", 600, reason="test")
    fake = Fake(_ok)
    monkeypatch.setattr(agent, "research", fake)
    assert main(["task", "run", "ctrl-demo", "--home", str(root), "--provider", "fake"]) == 0
    assert fake.calls[0]["endpoint"] is None


# ------------------------------------------------------------------ 教训注入与没赶上的插话
def test_only_adopted_lessons_of_the_domain_are_attached(tmp_path, capsys, monkeypatch):
    from quantman import lessons as L

    root = _root(tmp_path, domain="rates")
    a = L.add_lesson(root, lesson="表 X 是 TIPS 实际利率曲线，不是名义收益率", domain="rates")
    L.set_status(a.id, "adopted", root)
    L.add_lesson(root, lesson="还没采纳的教训", domain="rates")
    fake = Fake(_ok)
    monkeypatch.setattr(agent, "research", fake)
    assert main(["task", "run", "ctrl-demo", "--home", str(root)]) == 0
    idea = fake.calls[0]["idea"]
    assert "以往研究的教训（已采纳）" in idea and "TIPS" in idea and "还没采纳" not in idea
    assert "[教训] 附上 1 条已采纳的教训" in capsys.readouterr().out


def test_missed_steer_is_carried_into_the_next_round(tmp_path, capsys, monkeypatch):
    from quantman import steer as S

    root = _root(tmp_path)
    ws = root / "research" / "20260101-000000-ctrl-demo"
    _session(ws, "sid-old")
    S.append(ws, "注意用复权价")
    (ws / "work" / "stream.jsonl").write_text('{"type": "result", "subtype": "success"}\n', encoding="utf-8")
    fake = Fake(_ok)
    monkeypatch.setattr(agent, "research", fake)
    assert main(["task", "run", "ctrl-demo", "--home", str(root), "--resume"]) == 0
    assert "插话（当时没赶上这一轮）" in fake.calls[0]["idea"] and "注意用复权价" in fake.calls[0]["idea"]
    assert fake.calls[0]["resume"] == "sid-old"
