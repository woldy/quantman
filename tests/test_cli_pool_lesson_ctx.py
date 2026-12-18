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
