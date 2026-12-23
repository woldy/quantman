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
    """没建 finhack 项目 / 找不到 finhack：环境没到位，退出码 2（守卫拒绝执行才是 1），并给出真实原因与做法。"""
    assert cli.main(["finhack", "--home", str(tmp_path / "nope"), "--", "check"]) == 2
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


# ---------------------------------------------------------------- 命令行健壮性（2026-12-22 按文档逐项验证查出的一簇）
def test_parent_command_without_subcommand_is_a_usage_error(capsys, tmp_path):
    """D6-02：data / files 不带子命令此前一路 AttributeError（退出码 1 + 一段回溯）。"""
    for argv in (["data"], ["files"]):
        assert cli.main(list(argv)) == 2, argv
        err = capsys.readouterr().err
        assert f"用法：quantman {argv[0]} " in err and "Traceback" not in err


def test_bench_run_rejects_an_unknown_case_before_starting(capsys, tmp_path, monkeypatch):
    """D6-02：--case 点名了不存在的用例，此前 KeyError 一段回溯；必须起跑前就拒绝、什么都不落。"""
    from quantman.bench import runner as R

    def boom(*a, **k):
        raise AssertionError("不该起跑")

    monkeypatch.setattr(R, "run", boom)
    monkeypatch.setattr(R, "start", boom)
    home = tmp_path / "h"
    assert cli.main(["bench", "run", "--case", "no-such-case", "--home", str(home)]) == 2
    err = capsys.readouterr().err
    assert "no-such-case" in err and "quantman bench list" in err
    assert not home.exists()


def test_gate_seal_and_verify_refuse_a_missing_research_dir(capsys, tmp_path):
    """D6-04：gate seal 对不存在的目录此前「已封存」、退出码 0，还把目录建了出来（check 是退出码 2）。"""
    ws = tmp_path / "no-such-ws"
    assert cli.main(["gate", "seal", str(ws)]) == 2
    assert "研究目录不存在" in capsys.readouterr().err
    assert cli.main(["gate", "verify", str(ws)]) == 2
    assert not ws.exists(), "不存在的目录不许被建出来"


def test_task_run_without_id_is_a_usage_error_not_task_none(capsys, tmp_path):
    """D6-12：task run 不给 id 此前报「没有任务 None」。"""
    assert cli.main(["task", "run", "--home", str(tmp_path / "h")]) == 2
    err = capsys.readouterr().err
    assert "用法：quantman task run" in err and "None" not in err


def test_tools_usage_line_names_every_subcommand(capsys):
    """D6-12：tools 用法行此前漏了 custom。"""
    assert cli.main(["tools"]) == 2
    assert "list | doctor | custom" in capsys.readouterr().err


def test_finhack_without_finhack_says_so_instead_of_sending_the_user_to_init(capsys, tmp_path, monkeypatch):
    """D6-08：没装 finhack 时 init 只是 skip（退出码 0）；finhack 子命令此前仍说「先执行 quantman init」，照做原地打转。"""
    from quantman import finhack as fh

    monkeypatch.setattr(fh, "resolve_finhack_bin", lambda *a, **k: None)
    assert cli.main(["finhack", "--home", str(tmp_path / "h"), "--", "version"]) == 2
    err = capsys.readouterr().err
    assert "未找到 finhack 可执行文件" in err and "docs/finhack-environment.md" in err
    assert "init --finhack-bin" in err and "不是 finhack 项目" not in err
    monkeypatch.setattr(fh, "resolve_finhack_bin", lambda *a, **k: "/opt/finhack/bin/finhack")
    assert cli.main(["finhack", "--home", str(tmp_path / "h"), "--", "version"]) == 2
    assert "先执行 `quantman init`" in capsys.readouterr().err, "finhack 找得到、只是没建项目：才让人去 init"


def test_research_reusing_a_session_id_brings_the_engine_stderr_to_the_terminal(tmp_path, capsys):
    """D6-07：复用已有的 --session-id（不带 --resume）此前只报「引擎退出码 1」，真实原因只躺在 work/stderr.log。"""
    home = tmp_path / "h"
    assert cli.main(["research", "a", "--session-id", "cli-reuse", "--provider", "fake", "--yolo",
                     "--home", str(home)]) == 0
    capsys.readouterr()
    rc = cli.main(["research", "b", "--session-id", "cli-reuse", "--provider", "fake", "--yolo", "--home", str(home)])
    assert rc == 1, "引擎拒绝重复的会话 id：退出码 1、没有 result 事件"
    err = capsys.readouterr().err
    assert "already in use" in err.lower() and "cli-reuse" in err and "stderr.log" in err


def test_engine_stderr_note_takes_the_last_lines_and_masks_secretish_tokens(tmp_path):
    note = cli._engine_stderr_note(["[完成] success"])
    assert note == "", "没有「[失败] … 见 <路径>」那一行就什么都不说"
    log = tmp_path / "stderr.log"
    log.write_text("第一行\n第二行\n第三行\n\nprovider error: bad key sk-abcdefghijklmnopqrstuvwxyz0123456789 rejected\n"
                   "Session ID already in use: s1\n", encoding="utf-8")
    note = cli._engine_stderr_note(["[失败] 引擎退出码 1，未产生 result 事件——见 " + str(log)])
    assert "already in use: s1" in note and "第一行" not in note and "第二行" not in note and "第三行" in note
    assert "…" in note and "abcdefghijklmnopqrstuvwxyz" not in note, "像密钥的长串不带到终端（原文在 work/stderr.log）"


def test_read_only_data_commands_do_not_create_the_data_root(capsys, tmp_path):
    """D6-11：标称只读的 catalog / options-status / open-status 在数据根不存在时此前顺手把目录建出来。"""
    for sub in ("catalog", "open-status", "options-status"):
        home = tmp_path / sub
        assert cli.main(["data", sub, "--home", str(home)]) == 2, sub
        err = capsys.readouterr().err
        assert "数据根还不存在" in err and "quantman init" in err
        assert not home.exists(), f"{sub} 是只读命令，不许建目录"


def test_catalog_reads_tushare_style_trade_date_as_a_date(capsys, tmp_path):
    """D6-11：trade_date=20240102 的用户文件此前在总目录里显示 1970-01-01。"""
    pytest.importorskip("pyarrow")
    home = tmp_path / "h"
    (home / "data").mkdir(parents=True)
    (home / "data" / "ts.csv").write_text("trade_date,code,close\n20240102,000001.SZ,10.5\n20240103,000001.SZ,10.6\n",
                                          encoding="utf-8")
    assert cli.main(["data", "catalog", "--home", str(home), "--json"]) == 0
    entry = next(d for d in json.loads(capsys.readouterr().out)["datasets"] if d["id"] == "file:ts.csv")
    assert entry["range"] == ["2024-01-02", "2024-01-03"] and entry["rows"] == 2


def test_lab_timeout_message_names_the_real_exit_code(capsys, tmp_path, monkeypatch):
    """D6-12：lab 超时写「退出码 124」，而 quantman lab 自己的退出码是 1（124 是数值解释器那一层的）。"""
    from quantman import lab

    class _Res:
        ok = False
        returncode = 124
        duration_s = 0.0
        data = {"error": "数值解释器没有产出结果（退出码 124）"}

    monkeypatch.setattr(lab.runtime, "run", lambda *a, **k: _Res())
    rc = cli.main(["lab", "pricing", "--json", "{}", "--timeout", "0.0001", "--home", str(tmp_path / "h")])
    err = capsys.readouterr().err
    assert rc == 1 and "超过 0.0001s 没有出结果" in err and "退出码 1" in err and "退出码 124" not in err


def test_web_only_equals_serve_without_arguments(capsys):
    """D6-03：web 不是 serve 的完整别名——不认 serve 的任何参数；帮助里必须这么说。"""
    with pytest.raises(SystemExit) as e:
        cli.main(["web", "--port", "8799", "--home", "/tmp/qm-nope"])
    assert e.value.code == 2 and "unrecognized arguments" in capsys.readouterr().err
    with pytest.raises(SystemExit) as e:
        cli.main(["web", "--help"])
    assert e.value.code == 0 and "--port" not in capsys.readouterr().out, "web 的 --help 里没有 serve 的参数"
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "不带参数的 serve" in capsys.readouterr().out, "顶层帮助里把 web 的真实身份说清楚"


def test_doctor_help_states_where_the_finhack_server_address_comes_from(capsys):
    """``doctor --finhack-server`` 的帮助此前只写「缺省 127.0.0.1:5000」，漏了实际优先的环境变量那一层——
    照帮助去改配置的人不明白为什么环境变量盖过了它（2026-12-23 终验复验 F6c-N2）。与 resolve_finhack_server 的口径一致。"""
    with pytest.raises(SystemExit) as e:
        cli.main(["doctor", "--help"])
    out = capsys.readouterr().out
    assert e.value.code == 0
    start = out.rindex("--finhack-server")            # 用法行里也有一次；要看的是选项说明里的那一次
    chunk = out[start:start + 500]
    assert chunk.index("QUANTMAN_FINHACK_SERVER") < chunk.index("quantman.finhack_server") < chunk.index("127.0.0.1:5000"), chunk


def test_task_run_without_an_endpoint_refuses_before_creating_a_workspace(capsys, tmp_path, monkeypatch):
    """没配模型端点时 ``task run``：不起引擎、不建工作区、退出码 2 并指路（与 ``quantman research`` 同一处判法）。

    此前先建一个空工作区、跑两轮门禁，以「门禁结论：不通过」退出码 1 收场，全文没有一句「没配端点」——
    同一数据根上 ``research`` 是退出码 2（2026-12-24 终验复验 F2-cli-N2）。"""
    from quantman import bootstrap
    from quantman import tasks as tk

    for key in ("HELMOPC_PROVIDER", "LOADN_PROVIDER", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
                "OPENAI_API_KEY", "OPENAI_BASE_URL", "HELMOPC_API_KEY", "LOADN_API_KEY", "HELMOPC_BASE_URL", "LOADN_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    home = tmp_path / "home"
    bootstrap.init(home, skip_finhack=True)
    task_id = sorted(t.id for t in tk.load_tasks(home))[0]
    rc = cli.main(["task", "run", task_id, "--home", str(home)])
    err = capsys.readouterr().err
    assert rc == 2 and "未配置模型端点" in err and "model set" in err, err
    assert not (home / "research").exists() or not any((home / "research").iterdir()), "没配端点就不该留下空工作区"
    # fake 引擎不需要端点：照旧起（这里只验它不是被「没配端点」拦下的——带上 --max-turns 1，几十秒内跑完）
    monkeypatch.setenv("HELMOPC_TASK_TIMEOUT_S", "120")
    rc = cli.main(["task", "run", task_id, "--home", str(home), "--provider", "fake", "--max-turns", "1", "--attempts", "1"])
    assert "未配置模型端点" not in capsys.readouterr().err
    assert rc in (0, 1), rc       # 门禁过不过另说；这里只看没有被端点拦下、工作区建出来了
    assert (home / "research").is_dir() and any((home / "research").iterdir())


def test_every_option_and_positional_has_a_help_string():
    """命令行参考由入口反射生成：说明为空的选项在文档里是空格子（2026-12-24 终验复验 G-90：从 22 个补到 11 个之后由这里守住）。"""
    ap = cli.build_parser()
    empty: list[str] = []

    def walk(parser, prefix: str) -> None:
        for a in parser._actions:
            if a.__class__.__name__ == "_SubParsersAction":
                for name, sub in a.choices.items():
                    walk(sub, f"{prefix}{name} ")
                continue
            if a.dest == "help":
                continue
            if not (a.help or "").strip():
                empty.append(prefix + (" / ".join(a.option_strings) or f"<{a.dest}>"))

    walk(ap, "")
    assert not empty, empty


def test_bench_report_history_without_runs_says_so_and_exits_1(capsys, tmp_path):
    """没跑过基准时 ``bench report --history`` 与不带 --history 同一句话、同一个退出码（文档的约定：「还没有结果」是 1）；
    此前带 --history 什么都不打印、退出码 0（2026-12-24 终验复验 F2-cli-N4）。"""
    assert cli.main(["bench", "report", "--home", str(tmp_path)]) == 1
    assert "还没跑过" in capsys.readouterr().out
    assert cli.main(["bench", "report", "--history", "--home", str(tmp_path)]) == 1
    assert "还没跑过" in capsys.readouterr().out
    assert cli.main(["bench", "report", "--history", "--json", "--home", str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out) == []


def test_model_endpoints_empty_pool_exits_1_with_and_without_json(capsys, tmp_path):
    """端点池是空的（也没有缺省端点）：文本与 --json 同一个退出码 1（与 model show 未配置时一致）；
    此前 --json 回 0、文本回 1（2026-12-24 终验复验 F2-cli-N5）。JSON 照常打印。"""
    from quantman import bootstrap

    home = tmp_path / "home"
    bootstrap.init(home, skip_finhack=True)
    assert cli.main(["model", "endpoints", "--home", str(home)]) == 1
    assert "端点池是空的" in capsys.readouterr().out
    assert cli.main(["model", "endpoints", "--home", str(home), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["endpoints"] == []


def test_lesson_list_with_an_unknown_status_is_a_usage_error(capsys, tmp_path):
    """取值不对是用法错误（退出码 2）；文档此前只点名了两处遗留，漏了这一处（2026-12-24 终验复验 G-85）。"""
    from quantman import bootstrap

    home = tmp_path / "home"
    bootstrap.init(home, skip_finhack=True)
    assert cli.main(["lesson", "list", "--status", "bogus", "--home", str(home)]) == 2
    assert "status 须是" in capsys.readouterr().err


def test_data_job_without_a_subcommand_gives_the_usage_line(capsys, tmp_path, monkeypatch):
    """不带子命令：一句人话 + 退出码 2，不再是 argparse 的原文「the following arguments are required: jcmd」（F2 组 G-88）。"""
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    assert cli.main(["data", "job"]) == 2
    err = capsys.readouterr().err
    assert "quantman data job <子命令>" in err and "required: jcmd" not in err


def test_data_inspect_does_not_create_a_missing_data_root(capsys, tmp_path):
    """标称只读的 data inspect 在数据根不存在时报错、不把目录建出来（同类的 catalog / open-status 早已如此；F2-cli-N3）。"""
    home = tmp_path / "no-such-root"
    assert cli.main(["data", "inspect", "nope", "--home", str(home)]) == 2
    assert "数据根还不存在" in capsys.readouterr().err
    assert not home.exists()


def test_session_id_in_use_gets_a_resume_hint(tmp_path):
    """复用已有的 --session-id（不带 --resume）：引擎只给英文原文「Session ID already in use」——终端要跟着说清用 --resume（F2-cli-N6）。"""
    log = tmp_path / "stderr.log"
    log.write_text("Some noise\nError: Session ID already in use\n", encoding="utf-8")
    note = cli._engine_stderr_note([f"[失败] 引擎退出码 1 ——见 {log}"])
    assert "already in use" in note and "--resume" in note and "--session-id" in note
    log.write_text("Error: something else\n", encoding="utf-8")
    assert "--resume" not in cli._engine_stderr_note([f"[失败] 引擎退出码 1 ——见 {log}"])


def test_open_status_lists_each_year_once(tmp_path, monkeypatch):
    """开源数据现状里的 years：只有一年的分片时此前给 ['2024', '2024']（2026-12-24 终验复验 G-87）。"""
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    from quantman.lab import opendata

    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    d = tmp_path / "data" / "open" / "cn_index" / "1d"
    d.mkdir(parents=True)
    pd.DataFrame({"time": pd.to_datetime(["2024-01-02", "2024-01-03"]), "code": ["000300.SH", "000300.SH"]}).to_parquet(
        d / "2024.parquet", index=False)
    assert opendata._catalog()["markets"][0]["years"] == ["2024"]
    pd.DataFrame({"time": pd.to_datetime(["2023-01-03", "2023-01-04"]), "code": ["000300.SH", "000300.SH"]}).to_parquet(
        d / "2023.parquet", index=False)
    assert opendata._catalog()["markets"][0]["years"] == ["2023", "2024"]


def test_no_such_task_message_closes_its_parenthesis(capsys, tmp_path):
    """全角左括号配半角右括号（2026-12-24 终验复验 F6d-N4）。"""
    from quantman import bootstrap

    home = tmp_path / "home"
    bootstrap.init(home, skip_finhack=True)
    assert cli.main(["task", "show", "no-such-task", "--home", str(home)]) == 2
    err = capsys.readouterr().err
    assert "no-such-task" in err and err.count("（") == err.count("）") and ")" not in err, err
