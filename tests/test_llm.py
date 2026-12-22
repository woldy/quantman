"""模型端点配置的对赌用例：每个判定门至少一个「不该通过」的反向用例。零 token。

真实网络一概不打：端点验证走本地 http.server 起的假网关（openai_compat 与 anthropic 两种形态）。
"""
from __future__ import annotations

import getpass
import io
import json
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from quantman import llm
from quantman.cli import main
from quantman.engine import config_key
from quantman.llm import (
    ANTHROPIC,
    OPENAI_COMPAT,
    PRESETS,
    LLMConfig,
    mask_key,
    resolve,
    set_config,
    upsert_engine_section,
)
from quantman.llm import test_endpoint as endpoint_test

# 引擎段的正式名字随装的是哪一代（helmopc / loadn）：期望值不手写
KEY = config_key()

BASE = f"""\
# QuantMan 配置
server:
  host: 127.0.0.1
  port: 8793
engines:
  default: {KEY}
security:
  sandbox: off
quantman:
  finhack_bin: "/x/finhack"   # 行尾注释要留住
"""


# ---------------------------------------------------------------- YAML 定点改写
def test_upsert_appends_when_no_engines_block():
    out = upsert_engine_section("server:\n  port: 1\n", provider=OPENAI_COMPAT,
                               base_url="https://x/v1", api_key="k", model="m")
    data = __import__("yaml").safe_load(out)
    assert data["engines"]["default"] == KEY
    assert data["engines"][KEY] == {"provider": OPENAI_COMPAT, "base_url": "https://x/v1",
                                   "api_key": "k", "model": "m"}
    assert data["server"]["port"] == 1


def test_upsert_inserts_when_engines_has_no_loadn():
    out = upsert_engine_section(BASE, provider="", base_url="", api_key="", model="")
    data = __import__("yaml").safe_load(out)
    assert data["engines"]["default"] == KEY
    assert data["engines"][KEY]["api_key"] == ""
    assert data["quantman"]["finhack_bin"] == "/x/finhack"
    assert data["security"]["sandbox"] is False   # YAML 1.1 把裸 off 读成布尔


def test_upsert_replaces_existing_block_and_keeps_rest():
    text = BASE.replace(f"  default: {KEY}\n", f"  default: {KEY}\n  {KEY}:\n    provider: old\n")
    out = upsert_engine_section(text, provider=ANTHROPIC, base_url="https://a", api_key="sk-1", model="c")
    data = __import__("yaml").safe_load(out)
    assert data["engines"][KEY] == {"provider": ANTHROPIC, "base_url": "https://a",
                                    "api_key": "sk-1", "model": "c"}
    # 其余段与注释原样保留
    assert "# QuantMan 配置" in out
    assert 'finhack_bin: "/x/finhack"   # 行尾注释要留住' in out


def test_upsert_handles_special_characters_via_json_strings():
    out = upsert_engine_section(BASE, provider=OPENAI_COMPAT, base_url="https://x/v1#frag",
                               api_key="sk-abc:def # not a comment", model="m")
    data = __import__("yaml").safe_load(out)
    assert data["engines"][KEY]["api_key"] == "sk-abc:def # not a comment"


def test_upsert_rejects_unexpected_indent_of_engine_key():
    """用户手工把引擎段缩进改成 4 空格：报错、不写——再插一个两空格的节，轻则文件里留着一份读不到的旧段，
    重则整个文件解析不了（独立评审实测；此前这里断言的是「插一个新节」，等于认可了写坏）。"""
    text = BASE.replace(f"  default: {KEY}\n", f"  default: {KEY}\n    {KEY}:\n      provider: old\n")
    with pytest.raises(ValueError, match="两空格缩进"):
        upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="")


# ---------------------------------------------------------------- 写入与解析
def _init_home(tmp_path: Path) -> Path:
    (tmp_path / "config.yaml").write_text(BASE, encoding="utf-8")
    return tmp_path


def test_set_config_writes_0600_and_keeps_other_sections(tmp_path):
    root = _init_home(tmp_path)
    cfg = set_config(root, provider=OPENAI_COMPAT, base_url="https://api.deepseek.com/v1",
                     api_key="sk-test-1234567890", model="deepseek-chat")  # gitleaks:allow 测试用假密钥
    assert cfg.base_url == "https://api.deepseek.com/v1"
    assert cfg.sources["api_key"] == "config.yaml"
    mode = stat.S_IMODE((root / "config.yaml").stat().st_mode)
    assert mode == 0o600
    text = (root / "config.yaml").read_text(encoding="utf-8")
    assert 'finhack_bin: "/x/finhack"' in text and "sandbox: off" in text
    assert not (root / "config.yaml.tmp").exists()


def test_set_config_keeps_existing_when_omitted_and_clears_on_empty(tmp_path):
    root = _init_home(tmp_path)
    set_config(root, provider=OPENAI_COMPAT, base_url="https://x/v1", api_key="sk-1", model="m1")
    # 只改 model，其余保留
    cfg = set_config(root, model="m2")
    assert (cfg.base_url, cfg.api_key, cfg.model) == ("https://x/v1", "sk-1", "m2")
    # 显式空串 = 清空
    cfg = set_config(root, api_key="")
    assert cfg.api_key == ""


def test_set_config_requires_init(tmp_path):
    with pytest.raises(FileNotFoundError, match="quantman init"):
        set_config(tmp_path, base_url="https://x/v1")


def test_resolve_env_wins_over_config(tmp_path):
    root = _init_home(tmp_path)
    set_config(root, provider=OPENAI_COMPAT, base_url="https://config/v1", api_key="sk-c", model="cfg-m")
    cfg = resolve(root, environ={"HELMOPC_BASE_URL": "https://env/v1", "HELMOPC_API_KEY": "sk-e"})
    assert cfg.base_url == "https://env/v1" and cfg.api_key == "sk-e"
    assert cfg.sources["base_url"] == "HELMOPC_BASE_URL"
    assert cfg.model == "cfg-m" and cfg.sources["model"] == "config.yaml"


def test_resolve_reports_claude_fallback_without_merging_it(tmp_path, monkeypatch):
    root = _init_home(tmp_path)                      # config 里端点全空
    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "claude.json")
    (tmp_path / "claude.json").write_text(json.dumps(
        {"env": {"ANTHROPIC_BASE_URL": "https://claude.example",
                 "ANTHROPIC_AUTH_TOKEN": "sk-claude-123456"}}), encoding="utf-8")  # gitleaks:allow 测试用假密钥
    cfg = resolve(root, environ={})
    assert cfg.fallback and cfg.configured is False
    assert cfg.base_url == "https://claude.example"
    # 兜底值不能被当成「原值」写进 QuantMan 配置
    set_config(root, provider=OPENAI_COMPAT)
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8").count("claude.example") == 0


def test_resolve_without_any_config_is_unconfigured(tmp_path, monkeypatch):
    root = _init_home(tmp_path)
    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    cfg = resolve(root, environ={})
    assert cfg.configured is False and cfg.fallback is False


def test_mask_key():
    assert mask_key("") == ""
    assert mask_key("short") == "********"
    assert mask_key("sk-abcdefghijklmnop") == "sk-a…mnop"


def test_presets_cover_the_common_gateways():
    names = set(PRESETS)
    assert {"zhipu", "deepseek", "qwen", "ollama", "vllm", "anthropic"} <= names
    for p in PRESETS.values():
        assert p.provider in (OPENAI_COMPAT, ANTHROPIC)
        assert p.base_url.startswith("http") and p.model


# ---------------------------------------------------------------- 引擎环境
def test_llm_overrides_config_to_env_and_env_wins(tmp_path):
    from quantman.bootstrap import llm_overrides

    root = _init_home(tmp_path)
    set_config(root, provider=OPENAI_COMPAT, base_url="https://x/v1", api_key="sk-1", model="m")
    env = llm_overrides(root, {})
    official = {"HELMOPC_PROVIDER": OPENAI_COMPAT, "HELMOPC_BASE_URL": "https://x/v1",
                "HELMOPC_API_KEY": "sk-1", "HELMOPC_MODEL": "m"}
    # 过渡期正式名与旧名镜像各一份：哪一代的引擎都读得到
    assert env == {**official, **{k.replace("HELMOPC_", "LOADN_"): v for k, v in official.items()}}
    # 进程里已有的显式变量不被配置文件覆盖（容器 / CI 走环境变量；旧名镜像设了也算）
    out = llm_overrides(root, {"HELMOPC_API_KEY": "sk-env"})
    assert "HELMOPC_API_KEY" not in out and "LOADN_API_KEY" not in out
    assert out["HELMOPC_BASE_URL"] == "https://x/v1"
    assert "HELMOPC_MODEL" not in llm_overrides(root, {"LOADN_MODEL": "m-env"})


# ---------------------------------------------------------------- 端点验证
class _Handler(BaseHTTPRequestHandler):
    status_models = 200
    status_chat = 200
    calls: list[tuple[str, str]] = []
    # True = 模仿火山方舟：列模型接口只认 Bearer，带 x-api-key 的请求一律 401
    models_need_bearer = False
    get_auth: list[str] = []
    # "text" = 只有正文；"thinking_first" = 思考块在前、正文在后；"thinking_only" = 只有思考块（额度用完）
    chat_shape = "text"

    def log_message(self, *a):  # noqa: D102 — 测试里不要噪声
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        type(self).calls.append(("GET", self.path))
        if self.headers.get("Authorization", "").startswith("Bearer "):
            type(self).get_auth.append("bearer")
        elif self.headers.get("x-api-key"):
            type(self).get_auth.append("x-api-key")
        else:
            type(self).get_auth.append("none")
        if type(self).models_need_bearer and type(self).get_auth[-1] != "bearer":
            self._send(401, {"error": {"code": "AuthenticationError"}})
        elif type(self).status_models == 200:
            self._send(200, {"data": [{"id": "m1"}, {"id": "m2"}]})
        else:
            self._send(type(self).status_models, {"error": "nope"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        type(self).calls.append(("POST", self.path))
        self.rfile.read(n)
        if type(self).status_chat != 200:
            self._send(type(self).status_chat, {"error": "bad key"})
            return
        if self.path.endswith("/messages"):
            shape = type(self).chat_shape
            if shape == "thinking_only":
                self._send(200, {"content": [{"type": "thinking", "thinking": "hmm"}], "stop_reason": "max_tokens"})
            elif shape == "thinking_first":
                self._send(200, {"content": [{"type": "thinking", "thinking": "hmm"},
                                             {"type": "text", "text": "pong"}], "stop_reason": "end_turn"})
            else:
                self._send(200, {"content": [{"type": "text", "text": "pong"}]})
        else:
            self._send(200, {"choices": [{"message": {"content": "pong"}}]})


@pytest.fixture()
def fake_gateway(monkeypatch):
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(k, raising=False)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    _Handler.status_models, _Handler.status_chat, _Handler.calls = 200, 200, []
    _Handler.models_need_bearer, _Handler.get_auth = False, []
    _Handler.chat_shape = "text"
    yield f"http://127.0.0.1:{srv.server_port}/v1", _Handler
    srv.shutdown()
    srv.server_close()


def test_openai_compat_lists_models_and_chats(fake_gateway):
    base, handler = fake_gateway
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="m1",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert res.ok, res.detail
    assert res.models == ["m1", "m2"] and "pong" in res.detail
    assert ("POST", "/v1/chat/completions") in handler.calls


def test_anthropic_form_posts_messages(fake_gateway):
    base, handler = fake_gateway
    cfg = LLMConfig(provider=ANTHROPIC, base_url=base, api_key="sk-x", model="claude-x",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert res.ok, res.detail
    assert ("POST", "/v1/messages") in handler.calls


def test_401_gives_key_hint(fake_gateway):
    base, handler = fake_gateway
    handler.status_models = 401
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="bad", model="m",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert not res.ok and "401" in res.detail and "密钥" in res.hint


def test_404_on_models_still_chats(fake_gateway):
    base, handler = fake_gateway
    handler.status_models = 404
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="m1",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert res.ok and "不提供模型清单" in res.detail


def test_chat_404_names_the_model_when_the_list_is_available(fake_gateway):
    """对话 404 而模型清单是通的：多半是模型名不在清单里——提示要点名模型，别让人去改地址
    （2026-12-18 实测：方舟把 deepseek-v4.1-flash-1214 换成了 deepseek-v4-1-flash-261214，旧名字 404）。"""
    base, handler = fake_gateway
    handler.status_chat = 404
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="no-such-model",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert not res.ok and "'no-such-model'" in res.hint and "可用模型" in res.hint and "m1" in res.hint
    assert "地址不对" not in res.hint


def test_chat_404_keeps_the_address_hint_when_the_model_is_listed(fake_gateway):
    """模型就在清单里、对话还是 404：那是地址 / 形态的问题，保留原来的提示。"""
    base, handler = fake_gateway
    handler.status_chat = 404
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="m1",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert not res.ok and "地址不对" in res.hint and "可用模型里" not in res.hint


def test_anthropic_models_retried_with_bearer(fake_gateway):
    """火山方舟的形态：对话接口认 x-api-key，列模型接口只认 Bearer——密钥有效时不能报「密钥无效」。"""
    base, handler = fake_gateway
    handler.models_need_bearer = True
    cfg = LLMConfig(provider=ANTHROPIC, base_url=base, api_key="sk-x", model="claude-x",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert res.ok, res.detail
    assert res.models == ["m1", "m2"]
    assert handler.get_auth == ["x-api-key", "bearer"]      # 先按 Anthropic 形态，被拒才换带法
    assert ("POST", "/v1/messages") in handler.calls         # 对话请求仍是 Anthropic 形态


def test_anthropic_bad_key_still_fails(fake_gateway):
    """密钥真的不对：换一种带法也只是再被拒一次，结论仍是失败并提示检查密钥。"""
    base, handler = fake_gateway
    handler.status_models = 401
    cfg = LLMConfig(provider=ANTHROPIC, base_url=base, api_key="bad", model="claude-x",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert not res.ok and "401" in res.detail and "密钥" in res.hint
    assert handler.get_auth == ["x-api-key", "bearer"]


def test_openai_compat_never_retries_models(fake_gateway):
    """OpenAI 兼容形态本来就用 Bearer：列模型被拒不重试，也不多打一次。"""
    base, handler = fake_gateway
    handler.models_need_bearer = True
    handler.status_models = 403
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="m1",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert not res.ok and "403" in res.detail
    assert handler.get_auth == ["bearer"]


def test_anthropic_reply_skips_thinking_block(fake_gateway):
    """推理模型把思考块放在正文前面：回复要取正文，不能被第一个块挡成空。"""
    base, handler = fake_gateway
    handler.chat_shape = "thinking_first"
    cfg = LLMConfig(provider=ANTHROPIC, base_url=base, api_key="sk-x", model="reasoner",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert res.ok and "'pong'" in res.detail and "回复为空" not in res.detail


def test_anthropic_thinking_only_reply_is_explained(fake_gateway):
    """只有思考块、额度用完：仍判可达，并说清回复为空不是端点故障。"""
    base, handler = fake_gateway
    handler.chat_shape = "thinking_only"
    cfg = LLMConfig(provider=ANTHROPIC, base_url=base, api_key="sk-x", model="reasoner",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert res.ok and "回复为空：模型先输出思考" in res.detail and "不是端点故障" in res.detail


def test_unconfigured_fails_with_command_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    cfg = LLMConfig(config_path=str(tmp_path / "config.yaml"))
    res = endpoint_test(cfg)
    assert not res.ok and "quantman model set" in res.hint


def test_chat_failure_is_reported_not_swallowed(fake_gateway):
    base, handler = fake_gateway
    handler.status_chat = 500
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="m1",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert not res.ok and "500" in res.detail


# ---------------------------------------------------------------- doctor
def test_doctor_llm_unconfigured_is_required_fail(tmp_path, monkeypatch):
    from quantman.doctor import probe_llm

    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    (tmp_path / "config.yaml").write_text(BASE, encoding="utf-8")
    p = probe_llm(tmp_path)
    assert p.status == "fail" and p.required and "quantman model set" in p.hint


def test_doctor_llm_configured_ok_without_network(tmp_path, monkeypatch):
    from quantman.doctor import probe_llm

    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    root = _init_home(tmp_path)
    set_config(root, provider=OPENAI_COMPAT, base_url="https://x/v1", api_key="sk-1", model="m")
    p = probe_llm(root)
    assert p.status == "ok" and "x/v1" in p.detail and "sk-1" not in p.detail   # 不漏明文密钥


def test_api_model_name_strips_client_variant_suffix():
    from quantman.llm import api_model_name
    assert api_model_name("glm-5.4[1m]") == "glm-5.4"
    assert api_model_name("glm-5.4") == "glm-5.4"
    assert api_model_name("") == ""


def test_endpoint_strips_variant_suffix_before_calling(fake_gateway, monkeypatch):
    base, _handler = fake_gateway
    seen: list[str] = []

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        seen.append(json.loads(self.rfile.read(n) or b"{}").get("model", ""))
        body = json.dumps({"choices": [{"message": {"content": "pong"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    monkeypatch.setattr(_Handler, "do_POST", do_POST)
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="glm-5.4[1m]",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=5)
    assert res.ok and seen == ["glm-5.4"], "带 [1m] 直发会 400，必须先剥掉客户端标记"


# ---------------------------------------------------------------- --api-key-stdin 读到空
class _Tty:
    """交互终端的样子：isatty() 为真。真实输入走 getpass，走到 readline 就说明用错了读法。"""

    def isatty(self) -> bool:
        return True

    def readline(self) -> str:  # pragma: no cover
        raise AssertionError("交互终端里应当用 getpass 读——readline 会把粘贴的密钥回显出来")


def _configured(tmp_path: Path) -> Path:
    root = _init_home(tmp_path)
    set_config(root, provider=OPENAI_COMPAT, base_url="https://x/v1", api_key="sk-old-1234567890", model="m1")
    return root


def _engine_sec(root: Path) -> dict:
    import yaml
    return yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))["engines"][config_key()]


@pytest.mark.parametrize("stdin_text", ["", "\n", "   \n"], ids=["已经结束", "空行", "只有空白"])
def test_api_key_stdin_with_nothing_on_stdin_is_an_error(tmp_path, monkeypatch, capsys, stdin_text):
    """--api-key-stdin 明说「密钥在标准输入」：读到空行或已经结束必须报错退出、配置一个字节不动。

    此前空输入被当成「没给密钥」：打印「已写入」并返回 0，密钥却没写进去（v0.1.0 文档对账的独立评审用探针发现）。
    """
    root = _configured(tmp_path)
    before = (root / "config.yaml").read_text(encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin_text))
    rc = main(["model", "set", "--home", str(root), "--model", "m2", "--api-key-stdin"])
    assert rc == 2, "没读到密钥却返回成功，脚本会带着没配好的端点继续往下走"
    err = capsys.readouterr().err
    assert "没有读到密钥" in err and "--api-key-stdin" in err
    assert (root / "config.yaml").read_text(encoding="utf-8") == before
    assert _engine_sec(root)["api_key"] == "sk-old-1234567890" and _engine_sec(root)["model"] == "m1"


def test_api_key_stdin_reads_one_line_and_strips(tmp_path, monkeypatch):
    root = _configured(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("  sk-new-1234567890  \n多余的第二行\n"))
    assert main(["model", "set", "--home", str(root), "--api-key-stdin"]) == 0
    assert _engine_sec(root)["api_key"] == "sk-new-1234567890"


def test_api_key_stdin_in_a_terminal_prompts_and_reads_without_echo(tmp_path, monkeypatch):
    """交互终端里带 --api-key-stdin：要有提示并经 getpass 读（不回显）——文档一直这么承诺，
    此前却是无提示地 readline：密钥回显在屏幕上，直接回车则「成功」。"""
    root = _configured(tmp_path)
    asked: list[str] = []
    monkeypatch.setattr("sys.stdin", _Tty())

    def answer(prompt: str = "") -> str:
        asked.append(prompt)
        return "sk-new-1234567890"

    monkeypatch.setattr(getpass, "getpass", answer)
    assert main(["model", "set", "--home", str(root), "--api-key-stdin"]) == 0
    assert asked and "不回显" in asked[0], "交互终端里必须有提示"
    assert _engine_sec(root)["api_key"] == "sk-new-1234567890"


def test_api_key_stdin_in_a_terminal_empty_answer_is_an_error(tmp_path, monkeypatch, capsys):
    root = _configured(tmp_path)
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["model", "set", "--home", str(root), "--api-key-stdin"]) == 2
    assert "没有读到密钥" in capsys.readouterr().err
    assert _engine_sec(root)["api_key"] == "sk-old-1234567890" and _engine_sec(root)["model"] == "m1"


def test_model_set_without_any_key_flag_keeps_the_key(tmp_path, monkeypatch):
    """不带任何 --api-key*：仍是「没给就保留原值」——只改模型、不重输密钥这条路不能被上面那条修复误伤。"""
    root = _configured(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert main(["model", "set", "--home", str(root), "--model", "m2"]) == 0
    assert _engine_sec(root)["api_key"] == "sk-old-1234567890" and _engine_sec(root)["model"] == "m2"


@pytest.mark.parametrize("flag", ["--api-key-stdin", None], ids=["带参数", "不带参数"])
def test_ctrl_d_at_the_hidden_prompt_is_not_a_traceback(tmp_path, monkeypatch, capsys, flag):
    """终端里在提示处按 Ctrl-D（getpass 抛 EOFError）：不能给用户看一段回溯。
    带 --api-key-stdin 按「没读到密钥」报错退出；不带参数按「留空跳过」保留原密钥。"""
    root = _configured(tmp_path)
    monkeypatch.setattr("sys.stdin", _Tty())

    def eof(prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr(getpass, "getpass", eof)
    argv = ["model", "set", "--home", str(root), "--model", "m2"] + ([flag] if flag else [])
    rc = main(argv)
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err and "EOFError" not in captured.err
    assert rc == (2 if flag else 0)
    if flag:
        assert "没有读到密钥" in captured.err and _engine_sec(root)["model"] == "m1"
    else:
        assert _engine_sec(root)["api_key"] == "sk-old-1234567890" and _engine_sec(root)["model"] == "m2"


@pytest.mark.parametrize("blank", ["", "   ", "\t "], ids=["空串", "空格", "制表符"])
def test_explicit_blank_api_key_is_an_error_not_a_silent_wipe(tmp_path, monkeypatch, capsys, blank):
    """`--api-key "$VAR"` 而 VAR 是空的：显式给了密钥入参却只有空白，必须报错退出、原密钥不能被悄悄清掉。

    第 7 轮独立评审查出的既有缺陷：此前 `--api-key '   '` 返回成功并把已有密钥清空，而 `--api-key ''`
    却是「保留原密钥」（终端里还会掉进「现场问一次」）——同一个入参的两种空白是相反的语义。
    不要密钥就不带任何 `--api-key*`。
    """
    root = _configured(tmp_path)
    before = (root / "config.yaml").read_text(encoding="utf-8")
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")      # 终端里也不能掉进「现场问一次」
    assert main(["model", "set", "--home", str(root), "--model", "m2", "--api-key", blank]) == 2
    err = capsys.readouterr().err
    assert "--api-key" in err and "配置没有改动" in err
    assert (root / "config.yaml").read_text(encoding="utf-8") == before
    assert _engine_sec(root)["api_key"] == "sk-old-1234567890" and _engine_sec(root)["model"] == "m1"


def test_explicit_api_key_is_stripped_and_accepted(tmp_path):
    root = _configured(tmp_path)
    assert main(["model", "set", "--home", str(root), "--api-key", "  sk-new-1234567890\t"]) == 0
    assert _engine_sec(root)["api_key"] == "sk-new-1234567890"


def test_doctor_llm_treats_the_template_placeholder_as_not_a_key(tmp_path, monkeypatch):
    """照安装页 ``cp .env.example .env`` 没改密钥：公网网关上 doctor 的 llm 是 ✗ 并指路，不再打 ✓ 让人以为全配好了
    （2026-12-22 净室实测：九个 ✓，第一条研究任务才 401）。本机 / 内网的推理服务不校验密钥：占位着也只是提醒。"""
    from quantman.doctor import exit_code, probe_llm

    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    for key in ("REPLACE_ME", "replace-me", "your_api_key", "<YOUR_API_KEY>", "sk-xxx"):
        assert llm.is_placeholder_key(key), key
    for key in ("sk-1", "k", "REPLACE_ME_2", "sk-live-abcd"):
        assert not llm.is_placeholder_key(key), key
    monkeypatch.setenv("HELMOPC_PROVIDER", llm.OPENAI_COMPAT)
    monkeypatch.setenv("HELMOPC_BASE_URL", "https://open.bigmodel.cn/api/paas/v4")
    monkeypatch.setenv("HELMOPC_MODEL", "glm-4.6")
    monkeypatch.setenv("HELMOPC_API_KEY", "REPLACE_ME")
    p = probe_llm(tmp_path)
    assert p.status == "fail" and p.required and "占位值" in p.detail and "REPLACE_ME" in p.detail and ".env" in p.hint
    assert exit_code([p]) == 1
    # 本机的推理服务：密钥随便填，占位也不拦
    monkeypatch.setenv("HELMOPC_BASE_URL", "http://127.0.0.1:11434/v1")
    assert probe_llm(tmp_path).status == "warn"
    monkeypatch.setenv("HELMOPC_BASE_URL", "http://10.0.0.8:8000/v1")
    assert probe_llm(tmp_path).status == "warn", "内网地址同理"
    # 真密钥：照旧 ✓
    monkeypatch.setenv("HELMOPC_BASE_URL", "https://open.bigmodel.cn/api/paas/v4")
    monkeypatch.setenv("HELMOPC_API_KEY", "sk-live-abcd")
    assert probe_llm(tmp_path).status == "ok"
