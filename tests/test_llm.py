"""模型端点配置的对赌用例：每个判定门至少一个「不该通过」的反向用例。零 token。

真实网络一概不打：端点验证走本地 http.server 起的假网关（openai_compat 与 anthropic 两种形态）。
"""
from __future__ import annotations

import json
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from quantman import llm
from quantman.llm import (
    ANTHROPIC,
    OPENAI_COMPAT,
    PRESETS,
    LLMConfig,
    mask_key,
    resolve,
    set_config,
    upsert_engines_loadn,
)
from quantman.llm import test_endpoint as endpoint_test

BASE = """\
# QuantMan 配置
server:
  host: 127.0.0.1
  port: 8793
engines:
  default: loadn
security:
  sandbox: off
quantman:
  finhack_bin: "/x/finhack"   # 行尾注释要留住
"""


# ---------------------------------------------------------------- YAML 定点改写
def test_upsert_appends_when_no_engines_block():
    out = upsert_engines_loadn("server:\n  port: 1\n", provider=OPENAI_COMPAT,
                               base_url="https://x/v1", api_key="k", model="m")
    data = __import__("yaml").safe_load(out)
    assert data["engines"]["default"] == "loadn"
    assert data["engines"]["loadn"] == {"provider": OPENAI_COMPAT, "base_url": "https://x/v1",
                                        "api_key": "k", "model": "m"}
    assert data["server"]["port"] == 1


def test_upsert_inserts_when_engines_has_no_loadn():
    out = upsert_engines_loadn(BASE, provider="", base_url="", api_key="", model="")
    data = __import__("yaml").safe_load(out)
    assert data["engines"]["default"] == "loadn"
    assert data["engines"]["loadn"]["api_key"] == ""
    assert data["quantman"]["finhack_bin"] == "/x/finhack"
    assert data["security"]["sandbox"] is False   # YAML 1.1 把裸 off 读成布尔


def test_upsert_replaces_existing_block_and_keeps_rest():
    text = BASE.replace("  default: loadn\n", "  default: loadn\n  loadn:\n    provider: old\n")
    out = upsert_engines_loadn(text, provider=ANTHROPIC, base_url="https://a", api_key="sk-1", model="c")
    data = __import__("yaml").safe_load(out)
    assert data["engines"]["loadn"] == {"provider": ANTHROPIC, "base_url": "https://a",
                                        "api_key": "sk-1", "model": "c"}
    # 其余段与注释原样保留
    assert "# QuantMan 配置" in out
    assert 'finhack_bin: "/x/finhack"   # 行尾注释要留住' in out


def test_upsert_handles_special_characters_via_json_strings():
    out = upsert_engines_loadn(BASE, provider=OPENAI_COMPAT, base_url="https://x/v1#frag",
                               api_key="sk-abc:def # not a comment", model="m")
    data = __import__("yaml").safe_load(out)
    assert data["engines"]["loadn"]["api_key"] == "sk-abc:def # not a comment"


def test_upsert_rejects_unexpected_indent_of_loadn_key():
    """用户手工把 loadn 缩进改成 4 空格时，宁可原样保留也不能写坏配置。"""
    text = BASE.replace("  default: loadn\n", "  default: loadn\n    loadn:\n      provider: old\n")
    out = upsert_engines_loadn(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="")
    assert "provider: old" in out          # 旧块没被动
    assert "loadn:" in out                 # 新块被插在段尾（不覆盖、不重复 key）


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
    cfg = resolve(root, environ={"LOADN_BASE_URL": "https://env/v1", "LOADN_API_KEY": "sk-e"})
    assert cfg.base_url == "https://env/v1" and cfg.api_key == "sk-e"
    assert cfg.sources["base_url"] == "LOADN_BASE_URL"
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
    assert env == {"LOADN_PROVIDER": OPENAI_COMPAT, "LOADN_BASE_URL": "https://x/v1",
                   "LOADN_API_KEY": "sk-1", "LOADN_MODEL": "m"}
    # 进程里已有的显式变量不被配置文件覆盖（容器 / CI 走环境变量）
    out = llm_overrides(root, {"LOADN_API_KEY": "sk-env"})
    assert "LOADN_API_KEY" not in out and out["LOADN_BASE_URL"] == "https://x/v1"


# ---------------------------------------------------------------- 端点验证
class _Handler(BaseHTTPRequestHandler):
    status_models = 200
    status_chat = 200
    calls: list[tuple[str, str]] = []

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
        if type(self).status_models == 200:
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
