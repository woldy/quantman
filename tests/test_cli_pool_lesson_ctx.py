"""命令行新子命令的对赌用例：model endpoints / endpoint-add / endpoint-remove、lesson、ctx。零 token。"""
from __future__ import annotations

import json
import stat
from pathlib import Path

from quantman.cli import main


def _home(tmp_path: Path) -> Path:
    (tmp_path / "config.yaml").write_text(
        "# 配置\nengines:\n  helmopc: {provider: \"\", base_url: \"\", api_key: \"\", model: \"\"}\n", encoding="utf-8")
    return tmp_path


def test_model_pool_cli_roundtrip(tmp_path, capsys, monkeypatch):
    home = _home(tmp_path)
    assert main(["model", "endpoints", "--home", str(home)]) == 1, "空池：没有可用端点"
    monkeypatch.setattr("sys.stdin", open("/dev/null"))
    rc = main(["model", "endpoint-add", "--home", str(home), "--name", "main", "--provider", "openai_compat",
               "--base-url", "https://a.example/v1", "--model", "ma", "--api-key", "sk-main-1234567890", "--priority", "10"])  # gitleaks:allow 测试用假密钥
    assert rc == 0
    rc = main(["model", "endpoint-add", "--home", str(home), "--name", "spare", "--provider", "openai_compat",
               "--base-url", "https://b.example/v1", "--model", "mb", "--priority", "20"])       # 新端点没给密钥：允许（本地推理）
    assert rc == 0
    capsys.readouterr()
    assert main(["model", "endpoints", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "▶ main" in out and "spare" in out and "sk-main-1234567890" not in out, "命令行输出不回完整密钥"
    assert stat.S_IMODE((home / "config.yaml").stat().st_mode) == 0o600 and "# 配置" in (home / "config.yaml").read_text(encoding="utf-8")
    assert main(["model", "endpoints", "--home", str(home), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [x["name"] for x in data["endpoints"]] == ["main", "spare"] and data["active"] == "main"
    # 更新：没给密钥保留原值；缺模型拒绝
    assert main(["model", "endpoint-add", "--home", str(home), "--name", "main", "--provider", "openai_compat",
                 "--base-url", "https://a.example/v1", "--model", "ma2", "--priority", "10"]) == 0   # 不带 --api-key*：保留原密钥
    assert "sk-main-1234567890" in (home / "config.yaml").read_text(encoding="utf-8")
    capsys.readouterr()
    # 带了 --api-key-stdin 却什么都没喂（这里 stdin 是 /dev/null）：报错退出，池不动
    before = (home / "config.yaml").read_text(encoding="utf-8")
    assert main(["model", "endpoint-add", "--home", str(home), "--name", "main", "--provider", "openai_compat",
                 "--base-url", "https://a.example/v1", "--model", "ma3", "--priority", "10",
                 "--api-key-stdin"]) == 2
    assert (home / "config.yaml").read_text(encoding="utf-8") == before and "ma3" not in before
    capsys.readouterr()
    # 显式给了 --api-key 却只有空白（`--api-key "$VAR"` 而 VAR 是空的）：报错退出，池不动——
    # 此前会新增一个密钥为空的端点并报成功（第 7 轮独立评审查出）。必须带全 --provider / --model：缺了会先死在参数校验上，
    # 那个退出码 2 不是密钥校验给的。
    assert main(["model", "endpoint-add", "--home", str(home), "--name", "blank", "--provider", "openai_compat",
                 "--base-url", "https://c.example/v1", "--model", "mc", "--api-key", "   "]) == 2
    assert (home / "config.yaml").read_text(encoding="utf-8") == before and "blank" not in before
    capsys.readouterr()
    assert main(["model", "endpoint-add", "--home", str(home), "--name", "bad", "--provider", "p"]) == 2
    assert main(["model", "endpoint-remove", "--home", str(home), "--name", "ghost"]) == 2
    assert main(["model", "endpoint-remove", "--home", str(home), "--name", "spare"]) == 0
    assert [x.name for x in __import__("quantman.pool", fromlist=["x"]).endpoints(home)] == ["main"]


def test_lesson_cli(tmp_path, capsys):
    home = _home(tmp_path)
    assert main(["lesson", "list", "--home", str(home)]) == 0
    assert "教训库是空的" in capsys.readouterr().out
    assert main(["lesson", "add", "--home", str(home), "--domain", "rates", "--trigger", "要用收益率曲线时",
                 "econo_us_trycr 是 TIPS 实际利率曲线"]) == 0
    out = capsys.readouterr().out
    lid = out.split("：")[1].splitlines()[0].strip()
    assert "待采纳" in out
    assert main(["lesson", "list", "--home", str(home)]) == 0
    assert "[待采纳]" in capsys.readouterr().out
    assert main(["lesson", "adopt", "--home", str(home), lid]) == 0
    assert main(["lesson", "list", "--home", str(home), "--status", "proposed"]) == 0
    assert "[待采纳]" not in capsys.readouterr().out
    assert main(["lesson", "show", "--home", str(home), lid]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "adopted"
    assert main(["lesson", "adopt", "--home", str(home), "nope"]) == 1
    assert main(["lesson"]) == 2                        # 不带子命令：打印用法
    assert main(["lesson", "add", "--home", str(home), "--domain", "rates", "   "]) == 1


def test_ctx_cli_prefix_match_and_json(tmp_path, capsys):
    home = _home(tmp_path)
    ws = home / "research" / "20260101-000000-a-very-long-task-id"
    (ws / "work").mkdir(parents=True)
    (ws / "work" / "stream.jsonl").write_text(
        '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {}}]}}\n'
        '{"type": "user", "message": {"content": [{"type": "tool_result", "content": "abc"}]}}\n', encoding="utf-8")
    assert main(["ctx", "20260101-000000-a-very-long", "--home", str(home), "--json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["totals"]["tool_result_bytes"] == 3 and d["top_tools"][0]["name"] == "Bash"
    assert main(["ctx", "20260101-000000-a-very-long", "--home", str(home)]) == 0
    assert "合计" in capsys.readouterr().out
    assert main(["ctx", "nope", "--home", str(home)]) == 2


def _shown(s: str) -> int:
    """终端显示宽度（汉字占两格）——与 cli._pad 同一个算法，这里独立再写一遍当对拍。"""
    import unicodedata

    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def test_model_endpoints_table_columns_line_up(tmp_path, capsys, monkeypatch):
    """表头与每一行的「协议」「模型」列起点是同一个显示宽度。此前按字符数补空格：openai_compat 正好 13 个字符、
    一个空格都不补，「协议」与「模型」两列粘在一起（2026-12-22 文档验证 D3-5）。"""
    home = _home(tmp_path)
    monkeypatch.setattr("sys.stdin", open("/dev/null"))
    assert main(["model", "endpoint-add", "--home", str(home), "--name", "spare", "--preset", "deepseek",
                 "--model", "deepseek-chat", "--priority", "20", "--api-key", "sk-main-1234567890"]) == 0  # gitleaks:allow 测试用假密钥
    assert main(["model", "endpoint-add", "--home", str(home), "--name", "acme", "--provider", "anthropic",
                 "--base-url", "https://a.example", "--model", "claude-x"]) == 0
    capsys.readouterr()
    assert main(["model", "endpoints", "--home", str(home)]) == 0
    lines = capsys.readouterr().out.splitlines()
    head = next(ln for ln in lines if ln.startswith("端点"))
    col = {name: _shown(head[:head.index(name)]) for name in ("端点", "来源", "优先级", "状态", "协议", "模型")}
    rows = [ln for ln in lines if ln[:2] in ("▶ ", "  ") and ("可用" in ln or "冷却" in ln)]
    assert len(rows) == 2, lines
    for ln in rows:
        model = ln.split()[-1]
        proto = next(p for p in ("openai_compat", "anthropic") if p in ln[col["状态"]:])
        assert _shown(ln[:ln.index(proto, col["状态"])]) == col["协议"], ln
        assert _shown(ln[:ln.index(model)]) == col["模型"], ln
    assert "openai_compatdeepseek-chat" not in "\n".join(lines)


def test_endpoint_add_keeps_the_priority_when_it_is_not_given(tmp_path, capsys, monkeypatch):
    """更新已有端点没给 --priority：保留原优先级（与密钥同口径）；新增的才是 100。此前一律写回 100——
    只想改个模型，--priority 5 设好的顺序被打回（2026-12-22 文档验证 D6-06）。"""
    from quantman import pool as pool_mod

    home = _home(tmp_path)
    monkeypatch.setattr("sys.stdin", open("/dev/null"))
    add = ["model", "endpoint-add", "--home", str(home), "--name", "s", "--preset", "zhipu", "--api-key", "x"]
    assert main([*add, "--priority", "5"]) == 0
    assert main([*add, "--model", "glm-4.6-flash"]) == 0
    assert "已更新端点 s（优先级 5，没给 --priority：保留原值）" in capsys.readouterr().out
    assert [(e.name, e.priority, e.model) for e in pool_mod.endpoints(home)] == [("s", 5, "glm-4.6-flash")]
    assert main(["model", "endpoint-add", "--home", str(home), "--name", "t", "--preset", "zhipu", "--api-key", "x"]) == 0
    assert [e.priority for e in pool_mod.endpoints(home) if e.name == "t"] == [100]
    assert main([*add, "--priority", "7"]) == 0                # 显式给了才改
    assert [e.priority for e in pool_mod.endpoints(home) if e.name == "s"] == [7]
