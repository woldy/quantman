"""研究命令行「说实话」的对赌用例（2026-12-20 第 13 轮独立评审 D1–D4）：终端与退出码、研究记录三方一致。

- D1 端点连不上：引擎发了 success 却 0 轮空结果、进程挂着不退——墙钟超时就是退出码 124，终端不把它当成功收尾，
  ``sessions`` / ``status`` 不列为 success（以 ``timed_out`` / ``exit_code`` 为准）；
- D2 没配端点：起引擎之前就停下（退出码 2），给 QuantMan 自己的指路，不留研究记录；
- D3 401：失败收尾带一句人话，措辞与 ``doctor --online`` 同一套；
- D4 ``model show`` 未配置时的提示推荐 ``--api-key-stdin``（密钥不进 shell 历史）。

全部零 token：引擎用假脚本模拟 stream-json 事件流。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from quantman import agent, llm
from quantman import sessions as ss
from quantman import tasks as tk
from quantman.cli import main
from tests.test_llm import fake_gateway  # noqa: F401 — 夹具：本地假网关，零 token

# 与评审证据同形的两行引擎 stderr（evidence-round13/configure/f03b、f05b）
RETRY_LINE = ("2026-12-20 02:43:29,091 helmopc.providers.retry WARNING provider 调用失败"
              "（第 1/5 次，1.0s 后重试）：ConnectError('All connection attempts failed')")
PROVIDER_401 = ("provider error: HTTPStatusError: HTTP 401: Authentication Fails, Your api key: "
                "sk-live-FAKEsecret1234 is invalid (request_id: 45917c9d-13e5-4a4d-93ea-3a78d5cadc80)")  # gitleaks:allow 测试用假密钥
RESULT_EMPTY = ('{"type": "result", "subtype": "success", "result": "", "session_id": "fake", "total_cost_usd": 0.0, '
                '"usage": {}, "modelUsage": {}, "num_turns": 0, "duration_ms": 29785}')
RESULT_SPOKEN = ('{"type": "result", "subtype": "success", "result": "冒烟完成。", "session_id": "fake", '
                 '"usage": {"input_tokens": 1000, "output_tokens": 200}, "num_turns": 1, "duration_ms": 5}')
RESULT_ERROR = ('{"type": "result", "subtype": "error_during_execution", "result": "", "session_id": "fake", '
                '"usage": {}, "num_turns": 0, "duration_ms": 295}')
INIT = '{"type": "system", "subtype": "init", "session_id": "fake", "model": "m"}'


def _engine(monkeypatch, tmp_path: Path, body: str) -> Path:
    """假引擎：一段 Python 源码当引擎可执行文件（同 test_agent 的写法）。"""
    fake = tmp_path / "fake-engine"
    fake.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(agent, "resolve_engine_bin", lambda: [str(fake)])
    monkeypatch.setattr(agent, "analysis_python", lambda: None)
    return fake


def _py(s: str) -> str:
    return repr(s)


def _no_endpoint(monkeypatch) -> None:
    """干净环境：conftest 把 PROVIDER 设成了 fake，这里要的是「什么都没配」。"""
    for k in ("HELMOPC_PROVIDER", "LOADN_PROVIDER", "HELMOPC_BASE_URL", "HELMOPC_API_KEY", "HELMOPC_MODEL",
              "LOADN_BASE_URL", "LOADN_API_KEY", "LOADN_MODEL",
              "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", Path("/nonexistent/.claude/settings.json"))


def _home(tmp_path: Path, name: str = "home") -> Path:
    home = tmp_path / name
    home.mkdir()
    (home / "config.yaml").write_text("server:\n  port: 8793\n", encoding="utf-8")
    return home


def _metas(ws: Path) -> list[dict]:
    return [json.loads(x) for x in (ws / "work" / "session.history.jsonl").read_text(encoding="utf-8").splitlines()]


# ------------------------------------------------------------------ D1：墙钟超时不是成功
def test_timeout_after_a_success_result_is_124_and_never_rendered_as_done(tmp_path, monkeypatch):
    """评审 D1 的形：端点连不上，引擎重试后照样发 success（0 轮、空结果）然后挂着不退。"""
    _engine(monkeypatch, tmp_path,
            f"import sys, time\n"
            f"sys.stderr.write({_py(RETRY_LINE + chr(10))})\nsys.stderr.flush()\n"
            f"print({_py(INIT)}, flush=True)\n"
            f"print({_py(RESULT_EMPTY)}, flush=True)\n"
            f"time.sleep(60)\n")
    lines: list[str] = []
    rc, result = agent.research("低波动因子在 A 股 2023 年的表现", root=tmp_path, provider="fake",
                                timeout_s=1.5, out=lines.append)
    assert rc == 124, "墙钟超时就是 124——不被引擎自报的 success 盖成 0"
    assert result.get("subtype") == "success", "事件原样返回（审计用），裁决看退出码"
    assert not any("[完成] success" in x for x in lines), lines
    assert any("[超时]" in x and "没做完" in x for x in lines), lines
    assert any("连不上" in x for x in lines), "超时收尾要带一句原因（D3）：" + "\n".join(lines)
    meta = json.loads(next((tmp_path / "research").glob("*/work/session.json")).read_text(encoding="utf-8"))
    assert meta["exit_code"] == 124 and meta["timed_out"] is True


def test_zero_turn_empty_result_is_not_done_even_when_the_engine_exits_cleanly(tmp_path, monkeypatch):
    """引擎没被墙钟掐、自己退出码 0：success + 0 轮 + 一句话都没有 = 没打到模型，不当作做完（退出码 6）。"""
    _engine(monkeypatch, tmp_path,
            f"import sys\n"
            f"sys.stderr.write({_py(PROVIDER_401 + chr(10))})\n"
            f"print({_py(RESULT_EMPTY)}, flush=True)\n")
    lines: list[str] = []
    rc, _ = agent.research("x", root=tmp_path, provider="fake", out=lines.append)
    assert rc == 6, lines
    assert not any("[完成] success" in x for x in lines), lines
    assert any("不当作做完" in x for x in lines), lines
    meta = json.loads(next((tmp_path / "research").glob("*/work/session.json")).read_text(encoding="utf-8"))
    assert meta["exit_code"] == 6 and meta["degenerate"]["why"], "运行记录（dashboard 同源）要记下为什么不算做完"


def test_one_turn_with_a_sentence_is_still_a_success(tmp_path, monkeypatch):
    """不误伤：fake 引擎的冒烟是 1 轮、有一句话——照常成功。"""
    _engine(monkeypatch, tmp_path, f"print({_py(RESULT_SPOKEN)}, flush=True)\n")
    lines: list[str] = []
    rc, _ = agent.research("x", root=tmp_path, provider="fake", out=lines.append)
    assert rc == 0 and any("[完成] success" in x for x in lines), lines
    meta = json.loads(next((tmp_path / "research").glob("*/work/session.json")).read_text(encoding="utf-8"))
    assert meta["exit_code"] == 0 and "degenerate" not in meta


def test_timed_out_round_is_not_listed_as_success_by_sessions_and_status(tmp_path, monkeypatch, capsys):
    """端到端：假引擎发了 success 后挂住 → sessions / status 以 timed_out / exit_code 为准。"""
    home = _home(tmp_path)
    _engine(monkeypatch, tmp_path,
            f"import time\nprint({_py(INIT)}, flush=True)\nprint({_py(RESULT_EMPTY)}, flush=True)\ntime.sleep(60)\n")
    assert main(["research", "低波动因子", "--home", str(home), "--provider", "fake", "--timeout", "1.5"]) == 124
    capsys.readouterr()
    assert main(["sessions", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    assert "超时(124)" in out and "success" not in out, out
    assert main(["status", "--home", str(home), "--finhack-bin", "/nonexistent/finhack",
                 "--finhack-server", "http://127.0.0.1:9"]) == 1
    out = capsys.readouterr().out
    assert "超时(124)" in out and "success" not in out, out
    assert ss.load_runs(home)[0].outcome == "超时(124)"


def test_sessions_judges_each_round_by_its_own_exit_code(tmp_path):
    """纯数据：多轮续跑时逐轮对齐——第一轮超时、第二轮做完 → 列表是 success；引擎 success 但退出码 6 → 退化(6)。"""
    def ws_of(slug: str) -> Path:
        ws = tmp_path / "research" / slug
        (ws / "work").mkdir(parents=True)
        return ws

    def round_meta(i: int, subtype: str, code: int, timed_out: bool = False) -> dict:
        return {"idea": "x", "session_id": "s", "started_at": f"2026-12-20T00:0{i}:00+0800",
                "finished_at": f"2026-12-20T00:0{i}:30+0800", "exit_code": code, "timed_out": timed_out,
                "result": {"subtype": subtype, "num_turns": 0, "duration_ms": 1000, "usage": {}}}

    a = ws_of("20261220-000000-resumed")
    metas = [round_meta(0, "success", 124, True), round_meta(1, "success", 0)]
    (a / "work" / "session.history.jsonl").write_text("".join(json.dumps(m) + "\n" for m in metas), encoding="utf-8")
    (a / "work" / "session.json").write_text(json.dumps(metas[-1]), encoding="utf-8")
    (a / "work" / "stream.jsonl").write_text(
        '{"type": "result", "subtype": "success", "num_turns": 0, "duration_ms": 1000}\n'
        '{"type": "result", "subtype": "success", "num_turns": 3, "duration_ms": 1000}\n', encoding="utf-8")
    b = ws_of("20261220-000001-degenerate")
    deg = {**round_meta(0, "success", 6), "degenerate": {"why": "一轮都没跑", "garbled": False, "empty_run": False}}
    (b / "work" / "session.history.jsonl").write_text(json.dumps(deg) + "\n", encoding="utf-8")
    (b / "work" / "session.json").write_text(json.dumps(deg), encoding="utf-8")
    c = ws_of("20261220-000002-plain")
    (c / "work" / "session.history.jsonl").write_text(json.dumps(round_meta(0, "success", 0)) + "\n", encoding="utf-8")
    (c / "work" / "session.json").write_text(json.dumps(round_meta(0, "success", 0)), encoding="utf-8")
    # 没有事件流的老工作区：只凭元数据也要判得出
    d = ws_of("20261220-000003-timed-out-no-stream")
    (d / "work" / "session.history.jsonl").write_text(json.dumps(round_meta(0, "success", 124, True)) + "\n",
                                                        encoding="utf-8")
    (d / "work" / "session.json").write_text(json.dumps(round_meta(0, "success", 124, True)), encoding="utf-8")
    by = {r.name: r for r in ss.load_runs(tmp_path)}
    assert by["resumed"].subtype == "success", "最后一轮做完就是做完"
    assert by["degenerate"].subtype == "退化(6)" and by["plain"].subtype == "success"
    assert by["timed-out-no-stream"].subtype == "超时(124)"
    text = ss.render_sessions(list(by.values()))
    assert text.count("success") == 2 and "退化(6)" in text and "超时(124)" in text


# ------------------------------------------------------------------ D2：没配端点
def test_research_without_endpoint_stops_before_the_engine_with_quantman_guidance(tmp_path, monkeypatch, capsys):
    _no_endpoint(monkeypatch)
    home = _home(tmp_path)
    marker = tmp_path / "engine-was-started"
    _engine(monkeypatch, tmp_path, f"import pathlib\npathlib.Path({_py(str(marker))}).touch()\nprint({_py(RESULT_SPOKEN)})\n")
    rc = main(["research", "低波动因子", "--home", str(home)])
    err = capsys.readouterr().err
    assert rc == 2
    assert "quantman model set --preset" in err and "--api-key-stdin" in err, err
    assert all(k in err for k in ("HELMOPC_BASE_URL", "HELMOPC_API_KEY", "HELMOPC_MODEL")), err
    assert "loadn" not in err.lower() and "ANTHROPIC_BASE_URL" not in err, "指路不得指向上游引擎的配置入口：" + err
    assert not marker.exists(), "没起引擎"
    assert not (home / "research").exists() and ss.load_runs(home) == [], "不留下失败的研究记录"
    assert capsys.readouterr().out == "", "stdout 不留半截输出"


def test_research_guidance_is_the_same_sentence_doctor_gives(tmp_path, monkeypatch, capsys):
    """与 doctor 的 llm 必需项同一口径、同一句指路（两处漂移由这里对赌）。"""
    from quantman.doctor import probe_llm

    _no_endpoint(monkeypatch)
    home = _home(tmp_path)
    _engine(monkeypatch, tmp_path, "raise SystemExit(9)\n")
    probe = probe_llm(home)
    assert probe.status == "fail" and probe.required, "同口径：doctor 判必需项失败的数据根，research 也不起引擎"
    assert main(["research", "x", "--home", str(home)]) == 2
    err = capsys.readouterr().err
    assert probe.hint in err, (probe.hint, err)


def test_research_with_a_configured_endpoint_starts_the_engine(tmp_path, monkeypatch, capsys):
    _no_endpoint(monkeypatch)
    home = _home(tmp_path)
    llm.set_config(home, provider=llm.OPENAI_COMPAT, base_url="http://127.0.0.1:1/v1", api_key="k", model="m")
    _engine(monkeypatch, tmp_path, f"print({_py(RESULT_SPOKEN)})\n")
    assert main(["research", "x", "--home", str(home)]) == 0
    assert "[完成] success" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["flag", "env"])
def test_fake_provider_needs_no_endpoint(tmp_path, monkeypatch, capsys, how):
    _no_endpoint(monkeypatch)
    home = _home(tmp_path)
    _engine(monkeypatch, tmp_path, f"print({_py(RESULT_SPOKEN)})\n")
    argv = ["research", "x", "--home", str(home)] + (["--provider", "fake"] if how == "flag" else [])
    if how == "env":
        monkeypatch.setenv("HELMOPC_PROVIDER", "fake")
    assert main(argv) == 0, capsys.readouterr()


def test_research_with_address_but_no_model_names_the_fix(tmp_path, monkeypatch, capsys):
    _no_endpoint(monkeypatch)
    home = _home(tmp_path)
    llm.set_config(home, provider=llm.OPENAI_COMPAT, base_url="http://127.0.0.1:1/v1", api_key="k", model="")
    _engine(monkeypatch, tmp_path, "raise SystemExit(9)\n")
    assert main(["research", "x", "--home", str(home)]) == 2
    err = capsys.readouterr().err
    assert "quantman model set --model" in err, err


# ------------------------------------------------------------------ D3：失败要说人话
def test_401_failure_prints_the_same_plain_words_as_doctor_online(tmp_path, monkeypatch, capsys, fake_gateway):  # noqa: F811
    """同一个假网关回 401：doctor --online 的提示句，原样出现在 research 的终端收尾里（fake_gateway 是上面导入的夹具）。"""
    from quantman.doctor import probe_llm

    _no_endpoint(monkeypatch)
    home = _home(tmp_path)
    base, handler = fake_gateway
    handler.status_models = 401
    llm.set_config(home, provider=llm.OPENAI_COMPAT, base_url=base, api_key="sk-x", model="m1")
    doctor_hint = probe_llm(home, online=True).hint
    assert doctor_hint, "假网关回了 401，doctor 应给出提示"
    _engine(monkeypatch, tmp_path,
            f"import sys\nsys.stderr.write({_py(PROVIDER_401 + chr(10))})\nsys.stderr.flush()\n"
            f"print({_py(INIT)}, flush=True)\nprint({_py(RESULT_ERROR)}, flush=True)\nraise SystemExit(1)\n")
    assert main(["research", "x", "--home", str(home), "--provider", "fake"]) == 1
    out = capsys.readouterr().out
    assert "error_during_execution" in out
    assert "[未成功] error_during_execution" in out and "[完成] error_during_execution" not in out, (
        "失败轮的收尾行不叫「完成」：" + out)
    assert "401" in out and doctor_hint in out, "终端要能看懂为什么失败：" + out
    assert "sk-live-FAKEsecret1234" not in out, "不回显引擎的报错原文（可能带密钥片段）"
    assert llm.hint_for_status(401) == doctor_hint


def test_failure_hint_shares_doctor_wording_for_404_and_connection_errors():
    assert "地址不对" in agent.failure_hint("provider error: Error code: 404 - {'error': {'message': 'Model Not Found'}}\n")
    assert "HTTP 404" in agent.failure_hint("provider error: Error code: 404 - Model Not Found\n")
    assert "连不上" in agent.failure_hint(RETRY_LINE + "\n"), "没有 provider error 行、只有重试告警也算连不上"
    assert agent.failure_hint("some unrelated warning\n") == ""
    assert agent.failure_hint("") == ""


def test_only_this_round_s_stderr_explains_the_failure(tmp_path, monkeypatch):
    """续跑是追加写 stderr：上一轮的 401 不能被当成本轮的原因。"""
    home = _home(tmp_path)
    _engine(monkeypatch, tmp_path, f"import sys\nsys.stderr.write({_py(PROVIDER_401 + chr(10))})\n"
                                   f"print({_py(RESULT_ERROR)}, flush=True)\nraise SystemExit(1)\n")
    ws = home / "research" / "20261220-000000-x"
    lines: list[str] = []
    assert agent.research("第一轮", root=home, workspace=ws, provider="fake", out=lines.append)[0] == 1
    assert any("401" in x for x in lines)
    _engine(monkeypatch, tmp_path, f"print({_py(RESULT_SPOKEN)}, flush=True)\n")
    lines = []
    assert agent.research("第二轮", root=home, workspace=ws, provider="fake", resume="fake", out=lines.append)[0] == 0
    # 用「[原因]」行判、不用「401」三个字判：临时目录名里可能就带着 401（如 pytest-13401），拿数字当标记会误判
    assert not any("[原因]" in x for x in lines), lines
    assert not any("密钥无效" in x for x in lines), lines


# ------------------------------------------------------------------ D4：提示口径
def test_model_show_unconfigured_recommends_stdin_not_a_command_line_key(tmp_path, monkeypatch, capsys):
    _no_endpoint(monkeypatch)
    home = _home(tmp_path)
    assert main(["model", "show", "--home", str(home)]) == 1
    out = capsys.readouterr().out
    assert "quantman model set --preset <预设> --api-key-stdin" in out, out
    assert "--api-key <" not in out, "不推荐把密钥写在命令行里（进 shell 历史）：" + out


def test_doctor_finhack_hint_says_pip_install_is_expected_and_how_many_tasks_do_not_need_it(tmp_path, monkeypatch):
    from quantman import doctor

    # 这台开发机上装着 finhack：不把探测钉成「没找到」的话，resolve_finhack_bin 会自动探到宿主那一份
    monkeypatch.setattr(doctor, "resolve_finhack_bin", lambda *args, **kwargs: None)
    hint = doctor.probe_finhack("/nonexistent/finhack", tmp_path).hint
    assert "pip 安装" in hint and "属预期" in hint and "不影响起服务" in hint, hint
    m = re.search(r"(\d+) 个任务里 (\d+) 个不依赖它", hint)
    tasks = tk.load_tasks(tmp_path)                       # 数据根没有 tasks/ → 仓库 packs/ 的内置任务
    assert m and (int(m.group(1)), int(m.group(2))) == (len(tasks), sum(1 for t in tasks if not t.needs_finhack)), hint


# ------------------------------------------------------------------ 复核 N0 / N1（2026-12-20 第三路复核打出）
def test_research_on_the_default_data_root_needs_no_home_flag(tmp_path, monkeypatch, capsys):
    """不带 --home（文档里招人的写法）：缺省数据根在 HOME 下。#38 让 doctor 分支里的函数内导入把 data_root 变成
    main() 的局部名，research 分支取到的是未赋值的局部变量——四种场景全部 Traceback（复核 N0，主路径不可用）。
    仓库里经命令行跑 research 的用例此前全都带 --home，所以没拦住。"""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("QUANTMAN_HOME", raising=False)
    (tmp_path / "home").mkdir()
    default_root = tmp_path / "home" / ".quantman"
    _no_endpoint(monkeypatch)
    assert main(["init", "--skip-finhack"]) == 0, capsys.readouterr()
    assert (default_root / "config.yaml").is_file(), "init 不带 --home 应落在缺省数据根"
    _engine(monkeypatch, tmp_path, f"print({_py(RESULT_SPOKEN)})\n")
    assert main(["research", "x", "--provider", "fake"]) == 0, capsys.readouterr()
    assert "[完成] success" in capsys.readouterr().out
    assert ss.load_runs(default_root), "研究记录落在缺省数据根"
    # 没配端点：起引擎之前就停（退出码 2 + 指路），同样不需要 --home
    marker = tmp_path / "engine-was-started"
    _engine(monkeypatch, tmp_path,
            f"import pathlib\npathlib.Path({_py(str(marker))}).touch()\nprint({_py(RESULT_SPOKEN)})\n")
    assert main(["research", "y"]) == 2
    err = capsys.readouterr().err
    assert "quantman model set" in err and not marker.exists(), err
    # 端点配好（或用环境变量指数据根）时也不需要 --home
    monkeypatch.setenv("QUANTMAN_HOME", str(default_root))
    _engine(monkeypatch, tmp_path, f"print({_py(RESULT_SPOKEN)})\n")
    assert main(["research", "z", "--provider", "fake"]) == 0, capsys.readouterr()


def test_failure_hint_does_not_mistake_log_timestamps_for_http_status_codes():
    """复核 N1：旧正则在整段 stderr 里找任意 4xx / 5xx 样式的数字，时间戳的毫秒位（02:43:29,512）会被当成状态码——
    端点没起时把人引去「网关侧错误（5xx）：换个模型」。"""
    noisy = ("2026-12-20 02:43:29,512 WARNING provider 调用失败（第 1/5 次，1.0s 后重试）："
             "ConnectError('All connection attempts failed')\n")
    hint = agent.failure_hint(noisy)
    assert "5xx" not in hint and "连不上" in hint, hint
    for ms in ("401", "404", "429", "500", "503"):
        stamp = f"2026-12-20 02:43:29,{ms} INFO request_id: 45917c9d-13e5-4a4d-93ea-3a78d5cadc80\n"
        assert llm.hint_for_text(stamp) == "", ms
    assert "密钥无效" in llm.hint_for_text("provider error: HTTPStatusError: HTTP 401: Authentication Fails")
    assert "地址不对" in llm.hint_for_text("provider error: Error code: 404 - Model Not Found")
    assert "限流" in llm.hint_for_text("provider error: 429 Too Many Requests")
    assert "网关侧错误" in llm.hint_for_text("provider error: upstream returned status code: 503")
    assert "密钥无效" in llm.hint_for_text("401\n"), "行首的裸状态码仍然认"
