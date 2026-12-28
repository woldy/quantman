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
import yaml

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
def _assert_parses_both(before: str, after: str) -> dict:
    """改写用例的共同底线（独立评审 R5）：原文件能解析、改写后也能解析——夹具别只在字符串层成立。返回改写后的数据。"""
    assert isinstance(yaml.safe_load(before), dict), "原文件本身要是合法 YAML"
    data = yaml.safe_load(after)
    assert isinstance(data, dict), "改写后还要能解析"
    return data


def test_upsert_appends_when_no_engines_block():
    out = upsert_engine_section("server:\n  port: 1\n", provider=OPENAI_COMPAT,
                               base_url="https://x/v1", api_key="k", model="m")
    data = _assert_parses_both("server:\n  port: 1\n", out)
    assert data["engines"]["default"] == KEY
    assert data["engines"][KEY] == {"provider": OPENAI_COMPAT, "base_url": "https://x/v1",
                                   "api_key": "k", "model": "m"}
    assert data["server"]["port"] == 1


def test_upsert_inserts_when_engines_has_no_loadn():
    out = upsert_engine_section(BASE, provider="", base_url="", api_key="", model="")
    data = _assert_parses_both(BASE, out)
    assert data["engines"]["default"] == KEY
    assert data["engines"][KEY]["api_key"] == ""
    assert data["quantman"]["finhack_bin"] == "/x/finhack"
    assert data["security"]["sandbox"] is False   # YAML 1.1 把裸 off 读成布尔


def test_upsert_replaces_existing_block_and_keeps_rest():
    text = BASE.replace(f"  default: {KEY}\n", f"  default: {KEY}\n  {KEY}:\n    provider: old\n")
    out = upsert_engine_section(text, provider=ANTHROPIC, base_url="https://a", api_key="sk-1", model="c")
    data = _assert_parses_both(text, out)
    assert data["engines"][KEY] == {"provider": ANTHROPIC, "base_url": "https://a",
                                    "api_key": "sk-1", "model": "c"}
    # 其余段与注释原样保留
    assert "# QuantMan 配置" in out
    assert 'finhack_bin: "/x/finhack"   # 行尾注释要留住' in out


def test_upsert_handles_special_characters_via_json_strings():
    out = upsert_engine_section(BASE, provider=OPENAI_COMPAT, base_url="https://x/v1#frag",
                               api_key="sk-abc:def # not a comment", model="m")
    data = _assert_parses_both(BASE, out)
    assert data["engines"][KEY]["api_key"] == "sk-abc:def # not a comment"


def test_upsert_rejects_unexpected_indent_of_engine_key():
    """用户手工把引擎段缩进改成 4 空格：报错、不写——再插一个两空格的节，轻则文件里留着一份读不到的旧段，
    重则整个文件解析不了（独立评审实测；此前这里断言的是「插一个新节」，等于认可了写坏）。"""
    text = BASE.replace(f"  default: {KEY}\n", f"  default: {KEY}\n    {KEY}:\n      provider: old\n")
    with pytest.raises(ValueError, match="两空格缩进"):
        upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="")


# ---------------------------------------------------------------- 独立评审 B-02 / B-03 / B-04（issue #33）
# 这些用例把 engine 钉成 helmopc：新旧键名是 loadn → helmopc，与跑测试的环境装了哪一代无关
FLOW_ENGINES = "engines: {default: loadn, loadn: {provider: old, task_timeout_s: 2400}}\n"


def test_upsert_rejects_flow_style_engines_and_keeps_file_untouched(tmp_path):
    """B-02：流式 ``engines: {…}`` 此前退出码 0 并在文件尾追加第二个 engines 块——旧块成了读不到的死配置
    （里面的 task_timeout_s / pass_env 就此失效）。现在拒写、一个字节不动。"""
    for text in (FLOW_ENGINES, "engines: {\n  default: loadn,\n  loadn: {provider: old}\n}\n"):
        with pytest.raises(ValueError, match="流式"):
            upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="", engine="helmopc")
    root = _init_home(tmp_path)
    (root / "config.yaml").write_text(FLOW_ENGINES, encoding="utf-8")
    with pytest.raises(ValueError, match="流式"):
        set_config(root, model="m2")
    assert (root / "config.yaml").read_text(encoding="utf-8") == FLOW_ENGINES, "拒写时文件一个字节不动"
    assert not (root / "config.yaml.tmp").exists()


def test_model_set_reports_flow_style_engines_as_a_usage_error(tmp_path, monkeypatch, capsys):
    """B-02 的命令行面：退出码 2、stderr 点名流式写法并声明没有改动、文件一个字节不动（此前退出码 0 还报「已写入」）。"""
    root = _init_home(tmp_path)
    (root / "config.yaml").write_text(FLOW_ENGINES, encoding="utf-8")
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["model", "set", "--home", str(root), "--model", "m2"]) == 2
    err = capsys.readouterr().err
    assert "流式" in err and "没有改动" in err
    assert (root / "config.yaml").read_text(encoding="utf-8") == FLOW_ENGINES


# ------------------------------------------- 合并前补修（#80）：独立评审 R1 / R2——engines 键的另外几种写法
# 都是合法 YAML、都写着 engines；此前要么没拦（键带引号：退出码 0 + 文件尾多出第二份 engines），要么报错误导人（换行后的流式）
_ODD_ENGINES_FORMS = {
    "键带引号-双引号-流式": ('"engines": {default: loadn, loadn: {provider: old, task_timeout_s: 2400}}\n', "键带引号"),
    "键带引号-单引号-流式": ("'engines': {default: loadn, loadn: {provider: old, task_timeout_s: 2400}}\n", "键带引号"),
    "键带引号-两空格块": ('"engines":\n  default: loadn\n  loadn:\n    provider: old\n    task_timeout_s: 2400\n', "键带引号"),
    "换行后的流式": ("engines:\n  {loadn: {provider: old, task_timeout_s: 2400}}\nsecurity:\n  sandbox: off\n", "换行后的流式"),
    "块头带备注-换行后的流式": ("engines:   # 备注\n  {loadn: {provider: old, task_timeout_s: 2400}}\n", "换行后的流式"),
    # 独立复核 L3：冒号前有空格的 engines : 后接两空格块——是块写法，此前拒写归到「流式写法」，归因不准
    "冒号前有空格-两空格块": ("engines :\n  default: loadn\n  loadn:\n    provider: old\n    task_timeout_s: 2400\n", "冒号前多了空格"),
    "冒号前有空格-带备注": ("engines :   # 备注\n  default: loadn\n  loadn:\n    provider: old\n    task_timeout_s: 2400\n", "冒号前多了空格"),
}
_ODD_FORM_IDS = list(_ODD_ENGINES_FORMS)


@pytest.mark.parametrize("form", _ODD_FORM_IDS)
def test_upsert_rejects_quoted_key_and_next_line_flow_engines(tmp_path, form):
    """R1 / R2：键带引号、换行后的流式——函数面。拒写：ValueError 点名形态、文件一个字节不动、没有残留 .tmp。"""
    text, named = _ODD_ENGINES_FORMS[form]
    assert yaml.safe_load(text)["engines"]["loadn"]["task_timeout_s"] == 2400, "夹具本身是合法 YAML"
    with pytest.raises(ValueError, match=named) as e:
        upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="", engine="helmopc")
    msg = str(e.value)
    assert "没有改动" in msg, "报错要说明怎么整理回模板形态，并声明没有改动"
    assert "不是两空格缩进的行" not in msg and "不是 quantman init 的两空格缩进形态" not in msg, "归因要准"
    root = tmp_path
    cfg = root / "config.yaml"
    cfg.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=named):
        set_config(root, model="m2")
    assert cfg.read_text(encoding="utf-8") == text, "拒写时文件一个字节不动"
    assert not list(root.rglob("*.tmp")), "没有残留 .tmp"


@pytest.mark.parametrize("form", _ODD_FORM_IDS)
def test_model_set_reports_quoted_key_and_next_line_flow_engines_as_a_usage_error(tmp_path, monkeypatch, capsys, form):
    """R1 / R2 的命令行面：退出码 2、stderr 点名形态并声明没有改动（不是「已写入」）、文件字节不变、没有残留 .tmp；
    ``yaml.safe_load`` 读出来还是原来那一份 engines——文件根本没被改。"""
    text, named = _ODD_ENGINES_FORMS[form]
    root = tmp_path
    cfg = root / "config.yaml"
    cfg.write_text(text, encoding="utf-8")
    before = cfg.read_bytes()
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["model", "set", "--home", str(root), "--model", "m2"]) == 2
    err = capsys.readouterr().err
    assert named in err and "没有改动" in err and "已写入" not in err
    assert cfg.read_bytes() == before
    assert not list(root.rglob("*.tmp"))
    after = cfg.read_text(encoding="utf-8")
    assert after.count("engines") == text.count("engines"), "文件里没有第二份 engines"
    engines = yaml.safe_load(after)["engines"]
    assert engines["loadn"]["task_timeout_s"] == 2400 and "helmopc" not in engines


@pytest.mark.parametrize("form", ["冒号前有空格-两空格块", "冒号前有空格-带备注"])
def test_model_set_names_the_space_before_the_colon_instead_of_flow_style(tmp_path, monkeypatch, capsys, form):
    """独立复核 L3：``engines :``（冒号前有空格）+ 两空格块是块写法——拒写照旧，但报错此前说成「流式写法（engines: {…}）」，
    把人引向流式去找问题。现在点名「冒号前多了空格」，stderr 里不出现「流式」。"""
    text, _ = _ODD_ENGINES_FORMS[form]
    root = tmp_path
    cfg = root / "config.yaml"
    cfg.write_text(text, encoding="utf-8")
    before = cfg.read_bytes()
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["model", "set", "--home", str(root), "--model", "m2"]) == 2
    err = capsys.readouterr().err
    assert "冒号前多了空格" in err and "没有改动" in err, "归因要准：点名冒号前的空格，不往流式上引"
    assert "流式" not in err
    assert cfg.read_bytes() == before and not list(root.rglob("*.tmp"))


# ------------------------------------------- 合并前补修（三）：独立复核 A 部分 L2——UTF-8 BOM 开头的 config.yaml
# Windows 上的编辑器常把 UTF-8 存成带 BOM 的；PyYAML 读得出，但块头的正则认不出带 BOM 的第一行
BOM = "\ufeff"
_BOM_BLOCK = (f"engines:\n  default: {KEY}\n  {KEY}:\n    provider: {OPENAI_COMPAT}\n"
              "    base_url: https://old.example/v1\n    api_key: sk-test-000000000000\n    model: m1\n"
              "    task_timeout_s: 2400\n    pass_env: [A, B]\nsecurity:\n  sandbox: off\n")
# 夹具里的 provider 换成合法值：旧代码在 BOM 后面认不出这些形态、照样改写并追加第二份——用例要让它一路写到磁盘、退出 0，
# 而不是被后面「provider 不认识」那道守卫碰巧拦下（那样红只落在措辞上，证明不了「退出 0 + 第二份 engines」的害处）
_BOM_REJECT_FORMS = {k: (text.replace("provider: old", f"provider: {OPENAI_COMPAT}"), named)
                     for k, (text, named) in {"单行流式": (FLOW_ENGINES, "流式"), **_ODD_ENGINES_FORMS}.items()}


def _block_heads(text: str) -> list[str]:
    """顶层 ``engines:`` 块头的行（BOM 之后；逐行只认顶格、冒号紧贴键名的块头）。"""
    return [ln for ln in text.removeprefix(BOM).splitlines() if ln.rstrip() == "engines:"]


def test_upsert_rewrites_a_bom_prefixed_config_and_puts_the_bom_back():
    """L2：文件以 UTF-8 BOM 开头时，块头的正则认不出第一行——改写被当成「没有 engines 段」，在文件尾追加第二份 engines，
    旧块成了读不到的死配置（task_timeout_s / pass_env 就此失效）。现在匹配与改写在去掉 BOM 的文本上做、写回时 BOM 原样放回
    （不替用户改编码标记）。"""
    text = BOM + _BOM_BLOCK
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="https://new.example/v1",
                                api_key="sk-test-000000000000", model="m9")
    assert out.startswith(BOM) and out[len(BOM):].startswith("engines:\n"), "BOM 原样放回去，块头在第一行"
    assert _block_heads(out) == ["engines:"], "顶层 engines 键只有一个"
    data = _assert_parses_both(text, out)
    assert data["engines"][KEY] == {"provider": OPENAI_COMPAT, "base_url": "https://new.example/v1",
                                    "api_key": "sk-test-000000000000", "model": "m9",
                                    "task_timeout_s": 2400, "pass_env": ["A", "B"]}
    assert data["security"]["sandbox"] is False


def test_model_set_rewrites_a_bom_prefixed_config_and_keeps_the_bom(tmp_path, monkeypatch, capsys):
    """L2 的命令行面：``model set`` 退出码 0、文件里顶层 engines 键只有一个、``yaml.safe_load`` 读到新端点与原块里的其他键、
    文件仍以 BOM 开头、没有残留 .tmp（此前退出码 0 却追加了第二份 engines，用户以为写成功了）。"""
    root = tmp_path
    cfg = root / "config.yaml"
    cfg.write_bytes((BOM + _BOM_BLOCK).encode("utf-8"))
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["model", "set", "--home", str(root), "--model", "m9"]) == 0
    raw = cfg.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "文件仍以 BOM 开头"
    after = raw.decode("utf-8")
    assert _block_heads(after) == ["engines:"], "文件里没有第二份 engines"
    sec = yaml.safe_load(after)["engines"][KEY]
    assert (sec["model"], sec["task_timeout_s"], sec["pass_env"]) == ("m9", 2400, ["A", "B"])
    assert sec["api_key"] == "sk-test-000000000000"
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600 and not list(root.rglob("*.tmp"))


@pytest.mark.parametrize("form", list(_BOM_REJECT_FORMS))
def test_model_set_still_rejects_odd_engines_forms_behind_a_bom(tmp_path, monkeypatch, capsys, form):
    """带 BOM 的流式 / 键带引号配置照旧拒写：退出码 2、stderr 点名形态并声明没有改动、字节不变、没有残留 .tmp——
    剥 BOM 只为认出块头，不放松别的守卫。此前 BOM 让这些守卫全都认不出第一行：夹具的 provider 是合法值，旧代码一路写盘、
    退出 0 + 追加第二份 engines（夹具若用表外的 provider，会被后面那道守卫碰巧拦下，红就证明不了害处）。"""
    text, named = _BOM_REJECT_FORMS[form]
    assert yaml.safe_load(text)["engines"], "夹具本身是合法 YAML（BOM 是写入时才拼上的）"
    root = tmp_path
    cfg = root / "config.yaml"
    cfg.write_bytes((BOM + text).encode("utf-8"))
    before = cfg.read_bytes()
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["model", "set", "--home", str(root), "--model", "m2"]) == 2
    err = capsys.readouterr().err
    assert named in err and "没有改动" in err and "已写入" not in err
    assert cfg.read_bytes() == before, "拒写时文件一个字节不动"
    assert not list(root.rglob("*.tmp"))


def test_rewrite_keeps_trailing_comments_on_endpoint_lines():
    """B-03：端点四行上的行尾备注随值一起留着；引号里的 ``#`` 不是注释起点。
    夹具只用 PyYAML 读得了的写法（独立评审 R5：制表符贴在值后面不是合法 YAML，旧夹具只在字符串层成立）——
    对齐取三种：3 空格 / 1 空格 / 备注正文紧贴 ``#``。"""
    text = ("engines:\n"
            "  default: helmopc\n"
            "  helmopc:\n"
            '    provider: "old"   # GLM 网关\n'
            '    base_url: "https://old.example/v1"   #行尾备注\n'
            '    api_key: "sk-old # 不是注释"   # 密钥备注\n'
            '    model: "m1" # 模型备注\n'
            "    task_timeout_s: 2400\n")
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="https://new.example/v1",
                                api_key="sk-new-1234567890", model="m9", engine="helmopc")
    lines = out.splitlines()
    assert '    provider: "openai_compat"   # GLM 网关' in lines
    assert '    base_url: "https://new.example/v1"   #行尾备注' in lines
    assert '    api_key: "sk-new-1234567890"   # 密钥备注' in lines
    assert '    model: "m9" # 模型备注' in lines
    assert "    task_timeout_s: 2400" in lines, "段里别的键不动"
    data = _assert_parses_both(text, out)
    assert data["engines"]["helmopc"] == {"provider": OPENAI_COMPAT, "base_url": "https://new.example/v1",
                                          "api_key": "sk-new-1234567890", "model": "m9", "task_timeout_s": 2400}


def test_rename_default_keeps_alignment_and_leaves_user_notes_alone():
    """B-03：``default:`` 行注释前的对齐空白原样保留；注释里的旧名只在「这句话是在说引擎身份」时跟着改——
    用户自己写的「loadn 是旧名，v1.0 后删除」一个字不动。改前改后都放进 YAML 文档核一遍能解析、值对。"""
    doc = "engines:\n{}\n"
    for line, want in (("  default: loadn        # loadn 是旧名，v1.0 后删除", "  default: helmopc        # loadn 是旧名，v1.0 后删除"),
                       ("  default: loadn           # loadn 是唯一的 agent 引擎",
                        "  default: helmopc           # helmopc 是唯一的 agent 引擎")):
        assert yaml.safe_load(doc.format(line))["engines"]["default"] == "loadn"
        assert llm._rename_default_line(line, "loadn", "helmopc") == want
        assert yaml.safe_load(doc.format(want))["engines"]["default"] == "helmopc"


@pytest.mark.parametrize("quoted", ['"loadn"', "'loadn'"])
def test_migrating_legacy_config_renames_quoted_default(quoted):
    """B-04：带引号的 ``default: "loadn"`` / ``'loadn'`` 也要改名——节搬成新名后 default 不能指向一个不存在的节。"""
    text = ("engines:\n"
            f"  default: {quoted}    # loadn 是唯一的 agent 引擎\n"
            "  loadn:\n"
            '    provider: "openai_compat"\n'
            '    base_url: "https://old.example/v1"\n'
            '    api_key: "sk-old-1234567890"\n'
            '    model: "m1"\n')
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="https://new.example/v1",
                                api_key="sk-new-1234567890", model="m9", engine="helmopc")
    data = _assert_parses_both(text, out)
    assert yaml.safe_load(text)["engines"]["default"] == "loadn", "夹具：改名前 default 指向旧节"
    assert data["engines"]["default"] == "helmopc"
    assert "loadn" not in data["engines"], "搬完文件里只留新名字"
    assert f"  default: {quoted.replace('loadn', 'helmopc')}    # helmopc 是唯一的 agent 引擎" in out, "引号形态保留"
    assert "default: " + quoted not in out


# ------------------------------------------- 合并前补修（#80）：独立评审 R3 / R4——注释起点按 YAML 规则认
@pytest.mark.parametrize("line, want", [
    ("    model: gpt#4   # 备注", ("    model: gpt#4   ", "#", " 备注")),
    ("    model: gpt#4", ("    model: gpt#4", "", "")),
    ("# 顶格注释", ("", "#", " 顶格注释")),
    ("\t# 制表符之后也是注释起点", ("\t", "#", " 制表符之后也是注释起点")),
    ('    api_key: "sk-old # 不是注释"   # 密钥备注', ('    api_key: "sk-old # 不是注释"   ', "#", " 密钥备注")),
    ("    base_url: https://old.example/it's   # 备注", ("    base_url: https://old.example/it's   ", "#", " 备注")),
    # 引号只在 token 起点才算开引号（合并前补修 G1）：值与备注里各有一个撇号时，旧代码把两个撇号配成一对、重扫不触发
    ("    base_url: https://a/it's   # it's a note", ("    base_url: https://a/it's   ", "#", " it's a note")),
    ('    model: "a # b"   # 备注', ('    model: "a # b"   ', "#", " 备注")),
    ("    x: [1,'a # b']   # 备注", ("    x: [1,'a # b']   ", "#", " 备注")),
])
def test_split_comment_follows_yaml_rules(line, want):
    """引号外，``#`` 只在行首或空白（空格 / 制表符）之后才是注释起点；引号里的 ``#`` 不算；引号只在 token 起点
    （行首，或前一个字符是空白 / ``[`` / ``{`` / ``,``）才算开引号；引号开了到行尾没闭合当作没有引号重扫。"""
    assert llm._split_comment(line) == want


def test_rewrite_treats_hash_glued_to_the_value_as_part_of_it():
    """R3：紧贴值的 ``#`` 是值的一部分。此前 ``model: gpt#4   # 备注`` 改写成 ``model: "m2"   #4   # 备注``
    （旧值尾巴漏进备注），没有备注的 ``model: gpt#4`` 改完凭空多出 ``#4``。"""
    for old_line, want in (("    model: gpt#4   # 备注", '    model: "m2"   # 备注'),
                           ("    model: gpt#4", '    model: "m2"')):
        text = "engines:\n  default: helmopc\n  helmopc:\n" + old_line + "\n"
        assert yaml.safe_load(text)["engines"]["helmopc"]["model"] == "gpt#4", "夹具：PyYAML 自己也把 gpt#4 读成值"
        out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="m2", engine="helmopc")
        assert want in out.splitlines()
        assert "#4" not in out, "旧值的尾巴不漏进备注，也不凭空多出备注"
        assert _assert_parses_both(text, out)["engines"]["helmopc"]["model"] == "m2"


def test_renaming_default_keeps_hash_glued_to_the_old_name():
    """R3：``default: loadn#x   # 备注``——``#x`` 是值的一部分：改名后值是 ``helmopc#x``、备注还在。"""
    line = "  default: loadn#x   # 备注"
    doc = "engines:\n{}\n"
    assert yaml.safe_load(doc.format(line))["engines"]["default"] == "loadn#x", "夹具：PyYAML 把 #x 读进值"
    got = llm._rename_default_line(line, "loadn", "helmopc")
    assert got == "  default: helmopc#x   # 备注"
    assert yaml.safe_load(doc.format(got))["engines"]["default"] == "helmopc#x"
    text = "engines:\n" + line + "\n  loadn:\n    provider: old\n"
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="m", engine="helmopc")
    assert "  default: helmopc#x   # 备注" in out.splitlines()
    engines = _assert_parses_both(text, out)["engines"]
    assert engines["default"] == "helmopc#x" and "loadn" not in engines


def test_rewrite_keeps_the_trailing_comment_after_a_lone_apostrophe():
    """R4：值里有落单的撇号（``…/it's``）——引号开了到行尾没闭合，当作没有引号重扫：行尾备注逐字保留（此前被静默丢掉）。"""
    text = ("engines:\n  default: helmopc\n  helmopc:\n"
            "    base_url: https://old.example/it's   # 备注\n"
            '    model: "m1"\n')
    assert yaml.safe_load(text)["engines"]["helmopc"]["base_url"] == "https://old.example/it's"
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="https://new.example/v1",
                                api_key="", model="m9", engine="helmopc")
    assert '    base_url: "https://new.example/v1"   # 备注' in out.splitlines()
    assert _assert_parses_both(text, out)["engines"]["helmopc"]["base_url"] == "https://new.example/v1"


# ------------------------------------------- 合并前补修（#80）：G1 / G2——引号的 token 起点、备注前的制表符
@pytest.mark.parametrize("line, want_line, want_data", [
    ("    base_url: https://a/it's   # it's a note",
     '    base_url: "https://new.example/v1"   # it\'s a note', {"base_url": "https://new.example/v1"}),
    ('    model: "a # b"   # 备注', '    model: "m9"   # 备注', {"model": "m9"}),
    ("    x: [1,'a # b']   # 备注", "    x: [1,'a # b']   # 备注", {"x": [1, "a # b"]}),
])
def test_rewrite_keeps_the_comment_when_the_value_and_the_comment_each_have_an_apostrophe(line, want_line, want_data):
    """G1：引号只在 token 起点才算开引号。``base_url: https://a/it's   # it's a note`` 此前被值里的撇号「开」、
    被备注里的撇号「合」，重扫不触发，行尾备注被丢；引号包着的 ``#`` 与 ``[1,'a # b']``（``,`` 后的引号是 token 起点）
    照旧不算注释起点（后两行是防回归）。每行同时断言改写后的文本与 ``yaml.safe_load`` 读出来的值。"""
    text = "engines:\n  default: helmopc\n  helmopc:\n" + line + "\n"
    assert isinstance(yaml.safe_load(text), dict), "原行本身是合法 YAML"
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="https://new.example/v1",
                                api_key="", model="m9", engine="helmopc")
    assert want_line in out.splitlines()
    sec = _assert_parses_both(text, out)["engines"]["helmopc"]
    for k, v in want_data.items():
        assert sec[k] == v


# ------------------------------------------- 合并前补修（三）：独立复核 B 部分——YAML 单引号里的 '' 是转义的撇号
@pytest.mark.parametrize("line, want", [
    ("    model: 'it''s # x'   # 备注", ("    model: 'it''s # x'   ", "#", " 备注")),
    ("    model: 'it''s # x'", ("    model: 'it''s # x'", "", "")),
    ("    model: 'a'' # b' # c", ("    model: 'a'' # b' ", "#", " c")),
])
def test_split_comment_treats_doubled_apostrophes_as_escaped_inside_single_quotes(line, want):
    """``''`` 是 YAML 单引号里的撇号转义（``'it''s # x'`` 的值是 ``it's # x``）：引号不在 ``''`` 处闭合，里面的 ``#``
    照旧不是注释起点，行尾备注从真正的 ``#`` 起切。G1 之后引号只在 token 起点才开，上一轮的 scan 把 ``''`` 当成了闭合，
    切成 head ``'it''s `` / 备注 `` x'   # 备注``。"""
    assert llm._split_comment(line) == want


def test_rewrite_keeps_the_comment_after_a_single_quoted_value_with_an_escaped_apostrophe():
    """同上的改写面：``model: 'it''s # x'   # 备注`` 改写后值是新值、备注逐字保留——上一轮补修改写成
    ``model: "m9" # x'   # 备注``（值对、文件可解析，但备注被旧值的尾巴污染）。"""
    line = "    model: 'it''s # x'   # 备注"
    text = "engines:\n  default: helmopc\n  helmopc:\n" + line + "\n"
    assert yaml.safe_load(text)["engines"]["helmopc"]["model"] == "it's # x", "夹具：PyYAML 把 '' 读成一个撇号"
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="m9", engine="helmopc")
    assert '    model: "m9"   # 备注' in out.splitlines()
    assert "# x'" not in out, "旧值的尾巴不漏进备注"
    assert _assert_parses_both(text, out)["engines"]["helmopc"]["model"] == "m9"


@pytest.mark.parametrize("old_line, want_line, want_value", [
    ('    model: m1\t# 备注', '    model: "m9" # 备注', "m9"),
    ('    api_key: "sk-test-000000000000"\t\t# 两格制表符', '    api_key: "sk-test-000000000000"  # 两格制表符',
     "sk-test-000000000000"),
    ('    base_url: https://x/v1 \t# 空格加制表符', '    base_url: "https://new.example/v1"  # 空格加制表符', "https://new.example/v1"),
])
def test_rewrite_turns_a_tab_before_the_comment_into_a_space(old_line, want_line, want_value):
    """G2：值与 ``#`` 之间用制表符对齐的行，改写后值带上了引号、制表符原样留着——``yaml.safe_load``（纯 Python 的扫描器）
    只跳过 ``#`` 前的空格、不跳制表符，改写后的文件读不了。现在这段空白里的制表符换成空格（一个换一个），其余空白原样：
    改写后读得出、值是新值、备注在、值与 ``#`` 之间没有制表符。"""
    key = old_line.split(":", 1)[0].strip()
    text = "engines:\n  default: helmopc\n  helmopc:\n" + old_line + "\n"
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="https://new.example/v1",
                                api_key="sk-test-000000000000", model="m9", engine="helmopc")
    line = next(ln for ln in out.splitlines() if ln.split(":", 1)[0].strip() == key)
    assert line == want_line
    value, sep, comment = line.partition("#")
    assert sep and comment, "备注还在"
    assert "\t" not in value[len(value.rstrip()):], "值与 # 之间没有制表符"
    assert yaml.safe_load(out)["engines"]["helmopc"][key] == want_value, "改写后 PyYAML 读得出、值是新值"


def test_renaming_default_turns_a_tab_before_the_comment_into_a_space():
    """G2 的 ``default:`` 行：``default: loadn<TAB># loadn 是唯一的 agent 引擎`` 搬节改名后读得出、句里的旧名跟着改、
    值与 ``#`` 之间的制表符换成空格。"""
    line = "  default: loadn\t# loadn 是唯一的 agent 引擎"
    doc = "engines:\n{}\n"
    got = llm._rename_default_line(line, "loadn", "helmopc")
    assert got == "  default: helmopc # helmopc 是唯一的 agent 引擎"
    assert yaml.safe_load(doc.format(got))["engines"]["default"] == "helmopc"
    text = "engines:\n" + line + "\n  loadn:\n    provider: old\n    model: m1\n"
    out = upsert_engine_section(text, provider=OPENAI_COMPAT, base_url="", api_key="", model="m", engine="helmopc")
    assert "  default: helmopc # helmopc 是唯一的 agent 引擎" in out.splitlines()
    engines = yaml.safe_load(out)["engines"]
    assert engines["default"] == "helmopc" and "loadn" not in engines


def test_model_set_refuses_a_tab_before_the_comment_before_touching_the_file(tmp_path, monkeypatch, capsys):
    """G2 的命令行边界：``model: m1<TAB># 备注`` 这种原文件 ``yaml.safe_load`` 自己就读不了（纯 Python 的扫描器不跳 ``#`` 前的
    制表符），``model set`` 在改写之前就被「不是合法 YAML」那道守卫拒了——退出码 2、文件一个字节不动、没有残留 ``.tmp``。
    G2 的修法管的是改写产物（函数面，见上面两条）；这里钉住命令行到不了改写、也不会写坏文件。"""
    text = "engines:\n  default: helmopc\n  helmopc:\n    model: m1\t# 备注\n"
    root = tmp_path
    cfg = root / "config.yaml"
    cfg.write_text(text, encoding="utf-8")
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["model", "set", "--home", str(root), "--model", "m9"]) == 2
    err = capsys.readouterr().err
    assert "不是合法 YAML" in err and "没有改动" in err
    assert cfg.read_text(encoding="utf-8") == text
    assert not list(root.rglob("*.tmp"))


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
    assert f"探测只给 {llm.PROBE_MAX_TOKENS} 个 token" in res.detail and "探测用的 4 个" not in res.detail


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


# ---------------------------------------------------------------- 2026-12-22 文档逐项验证：模型端点这一簇
def test_model_set_without_preset_keeps_the_configured_address(tmp_path, monkeypatch, capsys):
    """不带 --preset 只改模型：协议 / 地址 / 密钥都是原来的。此前没给的三项一律拿缺省预设 zhipu 填满——
    DeepSeek 的密钥配着智谱的地址，下一次研究必 401（2026-12-22 文档验证 D3-1 / D8-09）。"""
    root = _init_home(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("dummy-dp-222222\n"))
    assert main(["model", "set", "--home", str(root), "--preset", "deepseek", "--api-key-stdin"]) == 0
    capsys.readouterr()
    assert main(["model", "set", "--home", str(root), "--model", "deepseek-reasoner"]) == 0
    sec = _engine_sec(root)
    assert (sec["provider"], sec["base_url"], sec["api_key"], sec["model"]) == (
        OPENAI_COMPAT, "https://api.deepseek.com/v1", "dummy-dp-222222", "deepseek-reasoner")
    out = capsys.readouterr().out
    assert "bigmodel" not in out and "缺省预设" not in out, "没有拿缺省预设补东西，就别提它"
    # 只给地址：协议与模型保留
    assert main(["model", "set", "--home", str(root), "--base-url", "http://127.0.0.1:18080/v1"]) == 0
    sec = _engine_sec(root)
    assert (sec["provider"], sec["base_url"], sec["model"]) == (OPENAI_COMPAT, "http://127.0.0.1:18080/v1", "deepseek-reasoner")
    # 什么都不给：整体不变
    before = (root / "config.yaml").read_text(encoding="utf-8")
    assert main(["model", "set", "--home", str(root)]) == 0
    assert _engine_sec(root) == sec and (root / "config.yaml").read_text(encoding="utf-8") == before
    # 带 --preset 才是换网关：没给的三项取预设的值，密钥照旧保留
    assert main(["model", "set", "--home", str(root), "--preset", "zhipu"]) == 0
    sec = _engine_sec(root)
    assert (sec["base_url"], sec["model"], sec["api_key"]) == (PRESETS["zhipu"].base_url, "glm-4.6", "dummy-dp-222222")


def test_model_set_on_a_fresh_config_falls_back_to_the_default_preset_and_says_so(tmp_path, monkeypatch, capsys):
    """配置里一项端点都没有：才按缺省预设 zhipu 补齐，并在输出里说明补了哪几项（全新数据根上一条命令配好照旧成立）。"""
    root = _init_home(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("dummy-key-1234567890\n"))
    assert main(["model", "set", "--home", str(root), "--api-key-stdin"]) == 0
    out = capsys.readouterr().out
    assert _engine_sec(root)["base_url"] == PRESETS["zhipu"].base_url
    assert "provider、base_url、model 没给、配置里也没有：按缺省预设 zhipu 补的" in out
    # 配置里只有一半（地址与模型，没有协议）：不给 --preset 也不拿 zhipu 的协议去补——补了就是替用户猜；
    # 缺什么 model show 会标「（未设置）」，要补就显式给 --provider
    half = tmp_path / "half"
    half.mkdir()
    _init_home(half)
    set_config(half, base_url="http://127.0.0.1:18080/v1", model="local-model", api_key="dummy-key-1234567890")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert main(["model", "set", "--home", str(half), "--model", "local-model-2"]) == 0
    sec = _engine_sec(half)
    assert (sec["provider"], sec["base_url"], sec["model"]) == ("", "http://127.0.0.1:18080/v1", "local-model-2")
    assert "缺省预设" not in capsys.readouterr().out and "bigmodel" not in (half / "config.yaml").read_text(encoding="utf-8")


def test_resolve_infers_anthropic_protocol_from_anthropic_env_alone(tmp_path, monkeypatch, fake_gateway):
    """只设 claude CLI 的 ANTHROPIC_*、没写 provider：按 anthropic 协议解析（打 /v1/messages、带 x-api-key）。
    此前 provider 留空，探活按 openai_compat 打 {base_url}/models 带 Bearer——真打 Anthropic 端点必 401（2026-12-22 文档验证 D3-4）。"""
    base, handler = fake_gateway
    root = _init_home(tmp_path)
    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    env = {"ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": "sk-anthropic-1234", "ANTHROPIC_MODEL": "claude-x"}
    cfg = resolve(root, environ=env)
    assert cfg.provider == ANTHROPIC and cfg.configured and cfg.sources["api_key"] == "ANTHROPIC_AUTH_TOKEN"
    assert "ANTHROPIC_BASE_URL" in cfg.sources["provider"] and "推断" in cfg.sources["provider"]
    assert "ANTHROPIC_" in llm.render(cfg) and "推断" in llm.render(cfg)      # model show 的来源标注写清
    res = endpoint_test(cfg, timeout=5)
    assert res.ok and ("POST", "/v1/messages") in handler.calls and handler.get_auth[0] == "x-api-key"
    # 写了 provider（环境变量或配置）的不推断——那是明确设置
    cfg = resolve(root, environ={**env, "HELMOPC_PROVIDER": OPENAI_COMPAT})
    assert cfg.provider == OPENAI_COMPAT and cfg.sources["provider"] == "HELMOPC_PROVIDER"
    set_config(root, provider=OPENAI_COMPAT, base_url="https://cfg/v1", api_key="sk-cfg-1234", model="m")
    cfg = resolve(root, environ=env)
    assert cfg.provider == OPENAI_COMPAT and cfg.sources["provider"] == "config.yaml"


def _client(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from quantman import api

    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app, base_url="http://127.0.0.1:8793")


def test_settings_api_rejects_a_blank_api_key_without_wiping_the_key(tmp_path, monkeypatch):
    """POST /api/qm/llm 收到只有空白的 api_key：400、文件不动。此前 200 + saved: true 并把原密钥清空——
    同一输入命令行退出码 2、端点池接口 400（2026-12-22 文档验证 D3-3）。"""
    root = _configured(tmp_path)
    before = (root / "config.yaml").read_text(encoding="utf-8")
    with _client(tmp_path, monkeypatch) as c:
        r = c.post("/api/qm/llm", json={"api_key": "   "})
        assert r.status_code == 400 and "保留原密钥" in r.json()["detail"]
        assert c.post("/api/qm/llm", json={"api_key": ""}).status_code == 400
        # provider 是表外取值：同一个口径（命令行退出码 2）
        r = c.post("/api/qm/llm", json={"provider": "not_a_protocol", "model": "m3"})
        assert r.status_code == 400 and "not_a_protocol" in r.json()["detail"]
        assert (root / "config.yaml").read_text(encoding="utf-8") == before
        # 不传 = 保留；非空白才覆盖
        r = c.post("/api/qm/llm", json={"model": "m9"})
        assert r.status_code == 200 and r.json()["saved"] and r.json()["api_key_masked"] == "sk-o…7890"
        r = c.post("/api/qm/llm", json={"api_key": "  sk-new-1234567890 "})
        assert r.status_code == 200 and r.json()["api_key_masked"] == "sk-n…7890"
        assert _engine_sec(root)["api_key"] == "sk-new-1234567890"


@pytest.mark.parametrize("form", ["键带引号-双引号-流式", "换行后的流式", "键带引号-两空格块"])
def test_settings_api_rejects_odd_engines_forms_without_writing(tmp_path, monkeypatch, form):
    """网页「设置 → 模型端点」走同一个 set_config：键带引号 / 换行后的流式 engines 回 400、文件一个字节不动（独立评审 U1）。"""
    text, named = _ODD_ENGINES_FORMS[form]
    root = tmp_path
    (root / "config.yaml").write_text(text, encoding="utf-8")
    with _client(tmp_path, monkeypatch) as c:
        r = c.post("/api/qm/llm", json={"model": "m3"})
        assert r.status_code == 400, r.text
        assert named in r.json()["detail"] and "没有改动" in r.json()["detail"]
    assert (root / "config.yaml").read_text(encoding="utf-8") == text


def test_pool_api_keeps_the_priority_when_it_is_omitted_on_update(tmp_path, monkeypatch):
    """接口同一个口径：不传 priority，更新已有端点保留原优先级，新端点才是 100（2026-12-22 文档验证 D6-06）。"""
    _init_home(tmp_path)
    ep = {"name": "main", "provider": "openai_compat", "base_url": "https://a.example/v1", "model": "m",
          "api_key": "sk-live-1234567890", "priority": 5}  # gitleaks:allow 测试用假密钥
    with _client(tmp_path, monkeypatch) as c:
        assert c.post("/api/qm/llm/endpoints", json=ep).status_code == 200
        r = c.post("/api/qm/llm/endpoints", json={**ep, "api_key": None, "model": "m2", "priority": None})
        saved = next(x for x in r.json()["endpoints"] if x["name"] == "main")
        assert saved["priority"] == 5 and saved["model"] == "m2"
        body = {k: v for k, v in {**ep, "name": "later"}.items() if k != "priority"}
        r = c.post("/api/qm/llm/endpoints", json=body)
        assert next(x for x in r.json()["endpoints"] if x["name"] == "later")["priority"] == 100


def test_model_set_rejects_an_unknown_provider_and_doctor_fails_on_one(tmp_path, monkeypatch, capsys):
    """provider 只认两个值（别名与冒烟用的 fake 除外）：model set 退出码 2、文件不动；手改进配置的表外值 doctor 判必需项失败。
    此前原样写入 / 显示，doctor 照样 ✓（2026-12-22 文档验证 D8-08）。"""
    from quantman.doctor import exit_code, probe_llm

    root = _configured(tmp_path)
    before = (root / "config.yaml").read_text(encoding="utf-8")
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["model", "set", "--home", str(root), "--provider", "not_a_protocol", "--model", "m2"]) == 2
    err = capsys.readouterr().err
    assert "not_a_protocol" in err and "openai_compat" in err and "anthropic" in err and "配置没有改动" in err
    assert (root / "config.yaml").read_text(encoding="utf-8") == before
    for alias in ("openai", "openai-compatible", "OpenAI_Compat"):
        assert main(["model", "set", "--home", str(root), "--provider", alias]) == 0, alias
    assert _engine_sec(root)["provider"] == OPENAI_COMPAT
    # 配置里的表外值（没经 model set 写进去的）：doctor 必需项失败并点名
    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    for var in ("HELMOPC_PROVIDER", "LOADN_PROVIDER"):
        monkeypatch.delenv(var)
    (root / "config.yaml").write_text(BASE.replace(
        f"  default: {KEY}\n", f"  default: {KEY}\n  {KEY}:\n    provider: not_a_protocol\n    base_url: https://x/v1\n"
                               "    api_key: sk-live-abcd\n    model: m\n"), encoding="utf-8")
    p = probe_llm(root)
    assert p.status == "fail" and p.required and "not_a_protocol" in p.detail and "openai_compat" in p.hint
    assert exit_code([p]) == 1
    # 冒烟用的 fake（测试与零 token 冒烟）照旧不是错误
    monkeypatch.setenv("HELMOPC_PROVIDER", "fake")
    assert probe_llm(root).status == "ok"


def test_model_show_names_the_broken_config_file_and_line(tmp_path, capsys):
    """config.yaml 语法坏了：model show 点名文件与哪一行、退出码 2——与 serve / doctor 同一个口径。
    此前只说「✗ 未配置模型端点」，把人引去重配端点（2026-12-22 文档验证 D8-03 的另一半）。"""
    root = _configured(tmp_path)
    with (root / "config.yaml").open("a", encoding="utf-8") as fh:
        fh.write("  endpoints:\n    - {name: x}\n    task_timeout_s: 123\n")
    assert main(["model", "show", "--home", str(root)]) == 2
    err = capsys.readouterr().err
    assert "config.yaml" in err and "不是合法的 YAML" in err and "行" in err and "未配置模型端点" not in err


def test_model_test_success_line_prints_the_latency_once_in_both_modes(tmp_path, monkeypatch, capsys, fake_gateway):
    """成功行只打一处耗时，带对话 / 不带对话同一个格式。此前带对话时 detail 里已有「对话 672 ms」，命令行与设置页
    再拼一处「（672 ms）」——同一行打两遍；不带对话又是另一种写法（2026-12-22 文档验证 D3-6）。"""
    base, _handler = fake_gateway
    root = _init_home(tmp_path)
    set_config(root, provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="m1")
    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    lines: dict[bool, str] = {}
    for flag in ([], ["--no-chat"]):
        capsys.readouterr()
        assert main(["model", "test", "--home", str(root), *flag]) == 0
        ok = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("✓ ")]
        assert len(ok) == 1
        lines[bool(flag)] = ok[0]
        assert ok[0].count(" ms") == 1 and ok[0].endswith("ms）"), ok[0]
    assert lines[True].startswith("✓ 端点可达，列出 2 个模型（"), lines[True]
    assert lines[False].startswith("✓ 端点可达，列出 2 个模型；对话回复 'pong'（"), lines[False]
    # 接口 / 设置页拿到的 detail 里不再自带耗时（它们自己拼 latency_ms）
    res = endpoint_test(resolve(root, environ={}), timeout=5)
    assert res.ok and "pong" in res.detail and "ms" not in res.detail


def test_probe_chat_leaves_room_for_a_short_answer(fake_gateway, monkeypatch):
    """「极短对话」的输出上限不能再是 4：思考型模型先写思考，4 个 token 轮不到正文，回复恒为空（2026-12-22 文档验证 D3-9）。"""
    base, _handler = fake_gateway
    seen: list[dict] = []

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        seen.append(json.loads(self.rfile.read(n) or b"{}"))
        body = json.dumps({"choices": [{"message": {"content": "pong"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    monkeypatch.setattr(_Handler, "do_POST", do_POST)
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url=base, api_key="sk-x", model="m1", config_path="/dev/null")
    assert endpoint_test(cfg, timeout=5).ok
    assert seen[0]["max_tokens"] == llm.PROBE_MAX_TOKENS and 32 <= llm.PROBE_MAX_TOKENS <= 64


def test_dns_failure_names_the_host_and_gives_a_hint(monkeypatch):
    """域名解析不到：说清是哪个域名解析不了，提示给下一步——不再只回显 ``<urlopen error [Errno -2] …>``、
    提示还是同一句原文（2026-12-22 文档验证 D3-7）。"""
    import socket
    from urllib.error import URLError

    class _Opener:
        def open(self, *a, **k):
            raise URLError(socket.gaierror(-2, "Name or service not known"))

    monkeypatch.setattr(llm, "build_opener", lambda: _Opener())
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url="https://my-gw.internal/v1", api_key="k", model="m",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=3)
    assert not res.ok
    assert "连接失败：域名解析不到 my-gw.internal" in res.detail and "<urlopen error" not in res.detail
    assert res.hint == llm._HINT_DNS and "HTTPS_PROXY" in res.hint and res.hint not in res.detail
    # 只有报错文本时（研究 stderr 里的一行）也是同一句提示；被 <urlopen error …> 包着的原文同样认得出
    assert llm.hint_for_text("urlopen error [Errno -2] Name or service not known") == llm._HINT_DNS
    assert llm._reason_text(Exception("<urlopen error [Errno -2] Name or service not known>")) == "[Errno -2] Name or service not known"


def test_unknown_connection_error_does_not_repeat_the_raw_reason_in_the_hint(monkeypatch):
    """认不出的连接错误：原文明细只在「连接失败：…」那一行，提示给下一步——此前提示是「无法连接：<同一句原文>」。"""
    from urllib.error import URLError

    class _Opener:
        def open(self, *a, **k):
            raise URLError("some odd transport error")

    monkeypatch.setattr(llm, "build_opener", lambda: _Opener())
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url="https://x.example/v1", api_key="k", model="m", config_path="/dev/null")
    res = endpoint_test(cfg, timeout=3)
    assert res.detail == "连接失败：some odd transport error" and res.hint == llm._HINT_UNREACHABLE


def test_pool_fingerprint_is_the_same_mask_everywhere(tmp_path, monkeypatch, capsys):
    """密钥指纹只有一套：model show、设置接口、端点池的命令行与接口都是 mask_key（首尾各 4 位，过短的全遮）。
    此前池里是首尾各 3 位、短密钥「已设置」——同一把钥匙三种样子（2026-12-22 文档验证 D3-8）。"""
    from quantman import pool as pool_mod

    for key, shown in (("dummy-pool-123123", "dumm…3123"), ("k1", "********"), ("", "")):
        ep = pool_mod.Endpoint(name="x", provider=OPENAI_COMPAT, base_url="https://x/v1", api_key=key, model="m")
        assert ep.masked()["api_key"] == shown == mask_key(key), key
    root = _init_home(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("dummy-pool-123123\n"))
    assert main(["model", "endpoint-add", "--home", str(root), "--name", "spare", "--preset", "deepseek",
                 "--priority", "20", "--api-key-stdin"]) == 0
    set_config(root, api_key="dummy-pool-123123")
    assert resolve(root, environ={}).masked_key() == "dumm…3123"
    capsys.readouterr()
    assert main(["model", "endpoints", "--home", str(root), "--json"]) == 0
    eps = json.loads(capsys.readouterr().out)["endpoints"]
    assert [x["api_key"] for x in eps if x["name"] == "spare"] == ["dumm…3123"]
    assert main(["model", "endpoints", "--home", str(root)]) == 0
    out = capsys.readouterr().out
    assert "密钥 dumm…3123" in out and "已设置" not in out and "dum…123" not in out


def test_placeholder_key_recognizes_angle_bracketed_hints_and_cjk():
    """配置示例里的 ``<你的密钥>`` 这类尖括号占位符也是占位值（此前只认 REPLACE_ME 一类：照抄示例的人 doctor 照样 ✓——
    2026-12-22 文档验证 D8-07 残留）。真密钥不被误伤：只有尖括号包住且带「你的 / 密钥 / key / token」字样的才算，
    裸的 key / token 字样（monkey…、token-v1-…）照旧是密钥。"""
    for key in ("<你的密钥>", "<备用密钥>", "<你的 API key>", " <API_KEY> ", '"<token>"', "你的密钥", "填上你的token"):
        assert llm.is_placeholder_key(key), key
    for key in ("sk-live-abcd", "<sk-live-abcd>", "keyboard-shortcut-0001", "token-v1-9f3a2b7c4d5e", "monkey-123456"):
        assert not llm.is_placeholder_key(key), key


def test_doctor_llm_fails_on_the_angle_bracketed_example_key_for_public_gateways(tmp_path, monkeypatch):
    """占位密钥 ``<你的密钥>`` 配在公网网关上：doctor 的 llm 是 ✗ 并点明还是占位值，不再 ✓。"""
    from quantman.doctor import probe_llm

    monkeypatch.setattr(llm, "CLAUDE_SETTINGS", tmp_path / "nope.json")
    monkeypatch.setenv("HELMOPC_PROVIDER", llm.OPENAI_COMPAT)
    monkeypatch.setenv("HELMOPC_BASE_URL", "https://open.bigmodel.cn/api/paas/v4")
    monkeypatch.setenv("HELMOPC_MODEL", "glm-4.6")
    monkeypatch.setenv("HELMOPC_API_KEY", "<你的密钥>")
    probe = probe_llm(tmp_path)
    assert probe.status == "fail" and "占位值" in probe.detail and "<你的密钥>" in probe.detail, probe.detail


def test_non_ascii_api_key_gets_a_plain_message_not_a_latin1_traceback(monkeypatch):
    """密钥里有非 ASCII 字符（多半是粘错了、或占位符没换）：``model test`` / ``doctor --online`` 此前只回
    ``连接失败：'latin-1' codec can't encode … ordinal not in range(256)``（2026-12-22 文档验证 D8-07）。"""
    sent = []

    class _Opener:
        def open(self, *a, **k):
            sent.append(a)
            raise RuntimeError("替身：请求发出去了")

    monkeypatch.setattr(llm, "build_opener", lambda: _Opener())
    cfg = LLMConfig(provider=OPENAI_COMPAT, base_url="https://api.example.com/v1", api_key="sk-密钥abcd", model="m",
                    config_path="/dev/null")
    res = endpoint_test(cfg, timeout=3)
    assert not res.ok and res.status == "fail"
    assert res.detail == "密钥里有非 ASCII 字符：多半是粘错了"
    assert "占位" in res.hint and "ordinal not in range" not in res.detail + res.hint
    # anthropic 形态的密钥放在 x-api-key 头里，同样发不出去：同一句；不带对话的探活（doctor --online）也是
    cfg2 = LLMConfig(provider=ANTHROPIC, base_url="https://api.example.com", api_key="密钥-é", model="m", config_path="/dev/null")
    assert endpoint_test(cfg2, timeout=3, chat=False).detail == res.detail
    assert sent == []
    # 纯 ASCII 的密钥照旧发请求（这里打到上面那个只会抛 AssertionError 的替身，算「发出去了」）
    ok_cfg = LLMConfig(provider=OPENAI_COMPAT, base_url="https://api.example.com/v1", api_key="sk-live-abcd", model="m",
                       config_path="/dev/null")
    assert "非 ASCII" not in endpoint_test(ok_cfg, timeout=3).detail
    assert len(sent) == 1


def test_model_test_refuses_a_template_placeholder_key_before_sending(monkeypatch):
    """模板里的占位密钥（REPLACE_ME 一类，纯 ASCII）此前原样当密钥发出去，回的是「连接失败 / 鉴权失败」——
    看着像网络或权限问题，真相是密钥没换（2026-12-23 终验复验 F6c-N1）。doctor 对同一份配置早就判 ✗ 占位值，两处口径要一样。"""
    sent = []

    class _Opener:
        def open(self, *a, **k):
            sent.append(a)
            raise RuntimeError("替身：请求发出去了")

    monkeypatch.setattr(llm, "build_opener", lambda: _Opener())
    for provider, url in ((OPENAI_COMPAT, "https://api.example.com/v1"), (ANTHROPIC, "https://api.example.com")):
        cfg = LLMConfig(provider=provider, base_url=url, api_key="REPLACE_ME", model="m", config_path="/dev/null")
        res = endpoint_test(cfg, timeout=3)
        assert not res.ok and res.detail == "填的是模板里的占位密钥，不是自己的密钥", res.detail
        assert "api-key-stdin" in res.hint and "连接失败" not in res.detail
    assert sent == []
    # 本机 / 内网的推理服务不校验密钥：占位值照旧发请求（这里打到只会抛错的替身，算「发出去了」）
    local = LLMConfig(provider=OPENAI_COMPAT, base_url="http://127.0.0.1:11434/v1", api_key="REPLACE_ME", model="m",
                      config_path="/dev/null")
    assert "占位密钥" not in endpoint_test(local, timeout=3).detail
    assert len(sent) == 1
