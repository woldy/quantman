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
    assert [d["name"] for d in data] == ["loadn_engine", "loadn_seams", "finhack", "finhack_server"]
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


def test_unimplemented_subcommand_is_explicit(capsys):
    assert cli.main(["gate"]) == 2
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
