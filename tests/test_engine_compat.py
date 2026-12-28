"""引擎身份与两代名字的解析（quantman/engine.py）。

QuantMan 建在 HelmOPC 上（2026-12 由 loadn 更名）。上游 v1.0 之前保留兼容层，之后移除——所以这里钉住三件事：
装的是哪一代就按哪一代的正式名字走；读环境变量与配置一律「新名 > 旧名」；过渡期写出去的引擎变量两套名字都给。
「只装了旧 loadn」的环境在本机不能真装（与 helmopc 同处一个环境会互相遮蔽），用 ``ENGINE`` 模拟。
"""
from __future__ import annotations

import pytest
import yaml

from quantman import engine as E

V010_CONFIG = """\
# QuantMan 配置（`quantman init` 生成）
server:
  host: 127.0.0.1
  port: 8793
engines:
  default: loadn           # loadn 是唯一的 agent 引擎
  loadn:                   # 模型端点：`quantman model set` 写这一段
    provider: "openai_compat"
    base_url: "https://old.example/v1"
    api_key: "sk-old-1234567890"
    model: "m1"
    task_timeout_s: 2400
    pass_env: [SSH_AUTH_SOCK, MYAPP_]
quantman:
  finhack_bin: "/x/finhack"
"""


def test_prefers_helmopc_and_only_falls_back_to_loadn(monkeypatch):
    """装了 helmopc 就是 helmopc；找不到才认 loadn；都没装按 helmopc 报（提示里让装 helmopc[webui]）。"""
    monkeypatch.setattr(E, "_installed", lambda name: name == "helmopc")
    assert E.detect() == "helmopc"
    monkeypatch.setattr(E, "_installed", lambda name: name == "loadn")
    assert E.detect() == "loadn"
    monkeypatch.setattr(E, "_installed", lambda name: False)
    assert E.detect() == "helmopc"


@pytest.mark.skipif(E.ENGINE != "helmopc", reason="这个环境只装了旧 loadn（兜底验证）")
def test_this_environment_runs_on_helmopc():
    """本仓库的依赖声明只有 helmopc：跑测试的环境必须是它（只装了旧 loadn 的环境会在收集阶段就被依赖用例拦下）。"""
    assert E.ENGINE == "helmopc"
    assert E.version() and E.version()[0].isdigit()


@pytest.mark.parametrize("eng, prefix, legacy, key, old_key, group, exes", [
    ("helmopc", "HELMOPC_", "LOADN_", "helmopc", "loadn", "helmopc.webui.routers", ("helmopc", "loadn")),
    ("loadn", "LOADN_", "HELMOPC_", "loadn", "helmopc", "loadn.webui.routers", ("loadn",)),
])
def test_names_follow_the_installed_generation(monkeypatch, eng, prefix, legacy, key, old_key, group, exes):
    monkeypatch.setattr(E, "ENGINE", eng)
    assert E.prefix() == prefix and E.legacy_prefix() == legacy
    assert E.var("HOME") == prefix + "HOME"
    assert E.pair("HOME", "/x") == {prefix + "HOME": "/x", legacy + "HOME": "/x"}, "过渡期两套名字都给"
    assert E.config_key() == key and E.legacy_config_key() == old_key
    assert E.routers_group() == group and E.legacy_routers_group() == old_key + ".webui.routers"
    assert E.exe_names() == exes, "helmopc 那一代也认旧命令名 loadn；loadn 那一代只认自己"


def test_reading_env_prefers_official_name_then_legacy():
    official, legacy = E.var("PROVIDER"), E.legacy_prefix() + "PROVIDER"
    assert E.get_env("PROVIDER", {official: "a", legacy: "b"}) == "a"
    assert E.get_env("PROVIDER", {legacy: "b"}) == "b", "只设了非正式名（另一代的部署）也认"
    assert E.get_env("PROVIDER", {legacy: "  "}) == ""
    assert E.get_env("PROVIDER", {}) == ""


def test_config_section_prefers_new_key_then_legacy():
    new, old = E.config_key(), E.legacy_config_key()
    assert E.section({new: {"model": "new"}, old: {"model": "old"}}) == {"model": "new"}
    assert E.section({old: {"model": "old"}}) == {"model": "old"}
    assert E.section({new: None, old: {"model": "old"}}) == {"model": "old"}, "裸键（子项全注释）不算配置"
    assert E.section(None) == {} and E.section([]) == {} and E.section({}) == {}


def test_resolve_bin_env_override_official_then_legacy(monkeypatch):
    official, legacy = E.var("ENGINE_BIN"), E.legacy_prefix() + "ENGINE_BIN"
    for k in (official, legacy):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(legacy, "/other/engine")
    assert E.resolve_bin() == ["/other/engine"]
    monkeypatch.setenv(official, "/new/engine")
    assert E.resolve_bin() == ["/new/engine"], "两套都设了正式名赢"


@pytest.mark.skipif(E.ENGINE != "helmopc", reason="旧节搬成新节只发生在 helmopc 那一代")
def test_v010_config_reads_before_and_migrates_on_write(tmp_path):
    """v0.1.0 的数据根（engines.loadn）升级后不改配置也能用；`model set` 写一次就把节搬成新名。

    段里的 task_timeout_s / pass_env 必须原样保留——v0.1.0 是整段替换，一次 `model set --model x`
    就把部署级配置清空（既有缺陷，这里补上）。
    """
    from quantman.llm import resolve, set_config

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(V010_CONFIG, encoding="utf-8")
    before = resolve(tmp_path, environ={})
    assert before.model == "m1" and before.base_url == "https://old.example/v1", "旧节照常读"
    assert before.sources["model"] == "config.yaml"

    set_config(tmp_path, model="m2")
    text = cfg_path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert data["engines"]["default"] == "helmopc", "引擎缺省那一行跟着换名"
    sec = data["engines"]["helmopc"]
    assert sec["model"] == "m2" and sec["provider"] == "openai_compat" and sec["api_key"] == "sk-old-1234567890"
    assert sec["task_timeout_s"] == 2400 and sec["pass_env"] == ["SSH_AUTH_SOCK", "MYAPP_"], "段里别的键不许丢"
    assert "loadn" not in data["engines"], "搬完文件里只留新名字"
    assert "  loadn:" not in text and "default: loadn" not in text
    assert "  helmopc:                   # 模型端点：`quantman model set` 写这一段" in text, "键名那一行的行尾注释留着"
    assert data["quantman"]["finhack_bin"] == "/x/finhack" and data["server"]["port"] == 8793, "其余段不动"
    assert resolve(tmp_path, environ={}).model == "m2"


@pytest.mark.skipif(E.ENGINE != "helmopc", reason="新节叫 helmopc 只在 helmopc 那一代")
def test_upsert_keeps_other_keys_when_the_new_section_already_exists(tmp_path):
    """已经是新节的数据根：只换端点四个字段，task_timeout_s / pass_env / bin 原样保留。"""
    from quantman.llm import OPENAI_COMPAT, upsert_engine_section

    text = V010_CONFIG.replace("  default: loadn", "  default: helmopc").replace("  loadn:", "  helmopc:")
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="https://new.example/v1",
                                api_key="sk-new-1234567890", model="m9")
    sec = yaml.safe_load(out)["engines"]["helmopc"]
    assert sec["model"] == "m9" and sec["base_url"] == "https://new.example/v1"
    assert sec["task_timeout_s"] == 2400 and sec["pass_env"] == ["SSH_AUTH_SOCK", "MYAPP_"]


@pytest.mark.skipif(E.ENGINE != "helmopc", reason="新旧两节并存只在 helmopc 那一代")
def test_upsert_leaves_the_legacy_section_when_both_exist(tmp_path):
    """新旧两节都有：只动新节，旧节一个字不碰（控制面加载时自己丢旧节）。"""
    from quantman.llm import upsert_engine_section

    text = V010_CONFIG.replace("  default: loadn", "  default: helmopc").replace(
        "  loadn:                   # 模型端点：`quantman model set` 写这一段\n",
        "  helmopc:\n    provider: \"\"\n    base_url: \"\"\n    api_key: \"\"\n    model: \"\"\n"
        "  loadn:                   # 旧节\n")
    out = upsert_engine_section(text, provider="anthropic", base_url="https://a", api_key="k", model="c")
    data = yaml.safe_load(out)["engines"]
    assert data["helmopc"]["model"] == "c" and data["loadn"] == {"provider": "openai_compat", "base_url": "https://old.example/v1",
                                                                 "api_key": "sk-old-1234567890", "model": "m1",
                                                                 "task_timeout_s": 2400, "pass_env": ["SSH_AUTH_SOCK", "MYAPP_"]}


def test_env_endpoints_read_legacy_names_and_official_wins(tmp_path):
    from quantman.llm import resolve

    # 期望值写死：装的是哪一代引擎，正式前缀与旧前缀就是哪一套（不用被测函数算期望）
    official, legacy = ("HELMOPC_", "LOADN_") if E.ENGINE == "helmopc" else ("LOADN_", "HELMOPC_")
    (tmp_path / "config.yaml").write_text(
        f"engines:\n  {E.config_key()}: {{provider: '', base_url: '', api_key: '', model: ''}}\n",
        encoding="utf-8")
    cfg = resolve(tmp_path, environ={legacy + "BASE_URL": "https://env/v1", legacy + "API_KEY": "sk-e"})
    assert cfg.base_url == "https://env/v1" and cfg.sources["base_url"] == legacy + "BASE_URL"
    both = resolve(tmp_path, environ={official + "BASE_URL": "https://new/v1", legacy + "BASE_URL": "https://old/v1"})
    assert both.base_url == "https://new/v1" and both.sources["base_url"] == official + "BASE_URL"


def test_code_paths_follow_a_simulated_legacy_install(tmp_path, monkeypatch):
    """只装了旧 loadn 的环境（用 ENGINE 模拟）：配置读写与环境注入都走旧名字，新名只是镜像。"""
    from quantman.bootstrap import llm_overrides
    from quantman.llm import resolve, set_config

    monkeypatch.setattr(E, "ENGINE", "loadn")
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text("engines:\n  default: loadn\n  loadn:\n    provider: openai_compat\n    model: m1\n",
                        encoding="utf-8")
    assert resolve(tmp_path, environ={}).model == "m1"
    set_config(tmp_path, model="m2")
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert data["engines"]["default"] == "loadn" and data["engines"]["loadn"]["model"] == "m2"
    assert "helmopc" not in data["engines"], "旧引擎的环境不给它看不懂的新节"
    out = llm_overrides(tmp_path, {})
    assert out["LOADN_PROVIDER"] == "openai_compat" and out["HELMOPC_PROVIDER"] == "openai_compat"
    assert set(E.pair("HOME", "/x")) == {"LOADN_HOME", "HELMOPC_HOME"}


def test_routers_entry_points_are_declared_for_both_generations():
    """控制面装配期按入口点组找 QuantMan 的路由：helmopc.webui.routers 是正式名，loadn.webui.routers 给旧控制面。"""
    import tomllib
    from pathlib import Path

    pyproject = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    eps = pyproject["project"]["entry-points"]
    assert eps["helmopc.webui.routers"] == {"quantman": "quantman.api:router"}
    assert eps["loadn.webui.routers"] == {"quantman": "quantman.api:router"}


TEMPLATE_BLOCK = """\
engines:
  default: {KEY}           # {KEY} 是唯一的 agent 引擎
  {KEY}:                   # 模型端点：`quantman model set --preset <预设> --api-key-stdin` 写这一段
    # 模型端点：`quantman model set` 会改写这四行；也可留空改用环境变量 XXX_*
    # provider: openai_compat（GLM / DeepSeek / Qwen / OpenAI / Ollama / vLLM）| anthropic（Anthropic 形态）
    # base_url 例：https://open.bigmodel.cn/api/paas/v4 · https://api.deepseek.com/v1
    # 也可留空改用环境变量 XXX_PROVIDER / XXX_API_KEY / XXX_MODEL（容器部署走这条）
    provider: "openai_compat"
    base_url: "https://old.example/v1"
    api_key: "sk-old-1234567890"
    model: "m1"
    # 我的备注：超时别改
    task_timeout_s: 2400
    # pass_env: [SSH_AUTH_SOCK, MYAPP_]   # 研究子进程额外透传的环境变量
    pass_env: [SSH_AUTH_SOCK, MYAPP_]
"""


def test_rewrite_keeps_comments_and_other_keys_in_place():
    """引擎段的原地改写：端点四个字段换新值，其余的键与每一行注释都留在原位、次序不变
    （独立评审查出：此前整段重建会删掉段内的独立注释行与 init 模板里的三行说明）。两代引擎环境都跑。"""
    from quantman.llm import OPENAI_COMPAT, upsert_engine_section

    text = ("server:\n  port: 8793\n" + TEMPLATE_BLOCK.replace("{KEY}", E.config_key())
            + "quantman:\n  finhack_bin: \"/x/finhack\"\n")
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="https://new.example/v1",
                                api_key="sk-new-1234567890", model="m9")
    data = yaml.safe_load(out)
    sec = data["engines"][E.config_key()]
    assert (sec["provider"], sec["base_url"], sec["api_key"], sec["model"]) == (
        OPENAI_COMPAT, "https://new.example/v1", "sk-new-1234567890", "m9")
    assert sec["task_timeout_s"] == 2400 and sec["pass_env"] == ["SSH_AUTH_SOCK", "MYAPP_"], "段里别的键不许丢"
    assert data["server"]["port"] == 8793 and data["quantman"]["finhack_bin"] == "/x/finhack"
    lines = out.splitlines()
    # 独立成行的生成注释只有一份（节名那一行的行尾注释是另一句，不算）
    assert sum(1 for ln in lines if ln.strip().startswith("# 模型端点：")) == 1
    assert sum(1 for ln in lines if ln.strip().startswith("# provider: openai_compat")) == 1, "生成的注释不重复"

    def at(needle: str) -> int:
        return next(i for i, ln in enumerate(lines) if ln.strip().startswith(needle))

    order = ["# 模型端点：", "# provider: openai_compat", "# base_url 例", "# 也可留空改用环境变量", "provider:",
             "base_url:", "api_key:", 'model: "m9"', "# 我的备注：超时别改", "task_timeout_s: 2400",
             "# pass_env: [", "pass_env: ["]
    positions = [at(x) for x in order]
    assert positions == sorted(positions), "注释与键留在原位、次序不变"


def test_model_set_refuses_odd_indent_and_leaves_the_file_untouched(tmp_path, capsys):
    """引擎段被手工缩进成 4 空格：报错退出、配置一个字节不动（独立评审实测：此前退出码 0，写完后文件无法解析）。"""
    from quantman.cli import main

    key = E.config_key()
    for variant in (f"engines:\n    default: {key}\n    {key}:\n      provider: old\n",
                    f"engines:\n  default: {key}\n    {key}:\n      provider: old\n"):
        cfg = tmp_path / "config.yaml"
        cfg.write_text("# 配置\nserver:\n  port: 8793\n" + variant + "quantman:\n  finhack_bin: \"/x/finhack\"\n",
                       encoding="utf-8")
        before = cfg.read_bytes()
        assert main(["model", "set", "--home", str(tmp_path), "--model", "m2"]) == 2
        assert "两空格缩进" in capsys.readouterr().err
        assert cfg.read_bytes() == before, "拒写时配置一个字节都不能动"
        assert not (tmp_path / "config.yaml.tmp").exists()


@pytest.mark.skipif(E.ENGINE != "helmopc", reason="旧节搬成新名只发生在 helmopc 那一代")
def test_default_line_comment_follows_the_rename(tmp_path):
    """搬节时 `default:` 那一行的行尾注释里的旧名一并改——别留一句「loadn 是唯一的 agent 引擎」的错话；
    注释前的对齐空白原样保留（独立评审 B-03：此前被规整成 3 个空格）。"""
    from quantman.llm import set_config

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(V010_CONFIG, encoding="utf-8")
    set_config(tmp_path, model="m2")
    text = cfg_path.read_text(encoding="utf-8")
    assert "  default: helmopc           # helmopc 是唯一的 agent 引擎" in text, "对齐空白原样保留"
    assert "loadn 是唯一的" not in text
