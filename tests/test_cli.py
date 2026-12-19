"""命令行入口用例：版本、体检 JSON 形状、未实现子命令显式报错。"""
from __future__ import annotations

import json

import pytest

from quantman import __version__, cli


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_doctor_json_shape_and_exit_code(capsys):
    rc = cli.main(["doctor", "--json", "--finhack-bin", "/nonexistent/finhack",
                   "--finhack-server", "http://127.0.0.1:9"])
    data = json.loads(capsys.readouterr().out)
    assert [d["name"] for d in data] == [
        "engine", "engine_seams", "task_timeout", "llm", "finhack", "finhack_server",
        "analysis_python", "licenses", "upstream_residue"]
    assert {d["status"] for d in data} <= {"ok", "warn", "fail"}
    # finhack 是必需项，此处显式给了不存在的路径 → 必须以 1 退出
    assert rc == 1


def test_doctor_text_mentions_missing(capsys):
    cli.main(["doctor", "--finhack-bin", "/nonexistent/finhack"])
    out = capsys.readouterr().out
    # 显式给了不存在的路径：报告「找不到可执行文件」并给出安装提示，不是静默通过
    assert "[✗] finhack" in out
    assert "找不到可执行文件：/nonexistent/finhack" in out
    assert "docs/finhack-environment.md" in out


def test_configured_finhack_bin_is_honoured_by_later_commands(tmp_path, capsys, monkeypatch):
    """init 写进 config.yaml 的 finhack 路径，后续子命令不带参数也认它——容器里 finhack 不在 PATH 上，全靠这一条。"""
    monkeypatch.delenv("QUANTMAN_FINHACK_BIN", raising=False)
    fake = tmp_path / "finhack"
    fake.write_text("#!/bin/sh\necho 'finhack 9.9.9'\n", encoding="utf-8")
    fake.chmod(0o755)
    home = tmp_path / "home"
    cli.main(["init", "--home", str(home), "--finhack-bin", str(fake), "--skip-finhack"])
    capsys.readouterr()
    from quantman import doctor

    assert doctor.resolve_finhack_bin(root=home) == str(fake)
    assert doctor.resolve_finhack_bin(root=tmp_path / "elsewhere") != str(fake), "别的数据根不读这份配置"
    # 模型端点是必需项：这里用环境变量给一套假的，才谈得上「其余全绿 → 退出码 0」
    monkeypatch.setenv("HELMOPC_PROVIDER", "openai_compat")
    monkeypatch.setenv("HELMOPC_BASE_URL", "https://llm.invalid/v1")
    monkeypatch.setenv("HELMOPC_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("HELMOPC_MODEL", "test-model")
    rc = cli.main(["doctor", "--home", str(home), "--json", "--finhack-server", "http://127.0.0.1:9"])
    data = {d["name"]: d for d in json.loads(capsys.readouterr().out)}
    assert rc == 0 and data["finhack"]["status"] == "ok" and "9.9.9" in data["finhack"]["detail"]
    assert data["llm"]["status"] == "ok" and "llm.invalid" in data["llm"]["detail"]
    assert cli.main(["doctor", "--home", str(home), "--json", "--finhack-bin", "/nonexistent/finhack",
                     "--finhack-server", "http://127.0.0.1:9"]) == 1, "命令行显式指定仍最优先"
    # finhack 透传同样读配置
    proj = home / "finhack_project"
    proj.mkdir()
    (proj / ".proj").write_text("", encoding="utf-8")
    assert cli.main(["finhack", "--home", str(home), "--", "version"]) == 0
    assert "9.9.9" in capsys.readouterr().out


def test_unimplemented_subcommand_is_explicit(capsys, monkeypatch):
    """还没实现的子命令显式说没实现（退出码 2），不做半成品动作；计划内的命令现已全部实现。"""
    assert cli.PLANNED == {}, "计划内的子命令都应已实现；新计划项加回来时这里会提醒补用例"
    monkeypatch.setattr(cli, "PLANNED", {"someday": 9})      # build_parser 读模块级 PLANNED
    assert cli.main(["someday"]) == 2
    err = capsys.readouterr().err
    assert "尚未实现" in err and "步骤 9" in err


def test_no_subcommand_prints_help(capsys):
    assert cli.main([]) == 2
    assert "doctor" in capsys.readouterr().out


def test_every_planned_command_has_parser(capsys):
    for name in cli.PLANNED:
        with pytest.raises(SystemExit) as e:
            cli.main([name, "--help"])
        assert e.value.code == 0, name
    # 已实现的子命令不得再标「尚未实现」
    assert not ({"init", "serve", "research", "doctor"} & set(cli.PLANNED))


def test_init_cli_writes_home(capsys, tmp_path):
    home = tmp_path / "h"
    assert cli.main(["init", "--home", str(home), "--skip-finhack"]) == 0
    out = capsys.readouterr().out
    assert "数据根" in out and "已写入" in out
    assert (home / "config.yaml").is_file()


def test_serve_without_init_tells_user_to_init(capsys, tmp_path):
    assert cli.main(["serve", "--home", str(tmp_path / "nope")]) == 2
    assert "quantman init" in capsys.readouterr().out


def test_research_cli_fake_provider(capsys, tmp_path):
    rc = cli.main(["research", "cli smoke", "--home", str(tmp_path / "h"), "--provider", "fake"])
    out = capsys.readouterr().out
    assert rc == 0 and "[完成] success" in out, out


def test_research_cli_rejects_empty_idea(capsys, tmp_path):
    assert cli.main(["research", "  ", "--home", str(tmp_path / "h"), "--provider", "fake"]) == 2
    assert "不能为空" in capsys.readouterr().err


def test_finhack_passthrough_refuses_collector_before_anything_else(capsys, tmp_path):
    rc = cli.main(["finhack", "--home", str(tmp_path / "h"), "--", "collector", "run", "--vendor=tushare"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "已拒绝" in err and "只读挂接" in err


def test_finhack_passthrough_without_args_is_usage_error(capsys):
    assert cli.main(["finhack", "--"]) == 2
    assert "用法" in capsys.readouterr().err


def test_finhack_passthrough_needs_an_initialised_home(capsys, tmp_path):
    assert cli.main(["finhack", "--home", str(tmp_path / "nope"), "--", "check"]) == 1
    assert "quantman init" in capsys.readouterr().err


def test_tools_list_and_doctor(capsys):
    assert cli.main(["tools", "list"]) == 0
    out = capsys.readouterr().out
    assert all(n in out for n in ("finhack", "finhack-server", "panel", "unitrader", "qlib", "quantlab", "quantlib", "tushare",
                                 "empyrical", "quantstats", "alphalens", "skfolio", "ta-lib"))
    # 必需项 finhack 的有无决定退出码（CI 机器上没有 finhack → 1；本机有 → 0）
    from quantman.doctor import resolve_finhack_bin

    rc = cli.main(["tools", "doctor", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert [d["name"] for d in data] == ["finhack", "finhack-server", "panel", "unitrader", "qlib",
                                         "quantlab", "quantlib", "tushare",
                                         "empyrical", "quantstats", "alphalens", "skfolio", "ta-lib"]
    assert (rc == 0) == (resolve_finhack_bin() is not None)
    if resolve_finhack_bin() is not None:
        assert data[0]["status"] == "ok"


def test_tools_without_subcommand_is_usage_error(capsys):
    assert cli.main(["tools"]) == 2
    assert "用法" in capsys.readouterr().err


def test_web_alias_and_gate_have_help(capsys):
    for argv in (["web", "--help"], ["gate", "--help"], ["gate", "check", "--help"], ["finhack", "--help"]):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == 0, argv
    assert cli.main(["gate"]) == 2
