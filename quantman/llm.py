"""模型端点配置：QuantMan 的 LLM 配置唯一入口（命令行与 dashboard 共用）。

为什么要有这个模块
------------------
QuantMan 是开源项目，别人拿到手的第一件事是「填上我的模型 API key」。在这之前，
配置只存在于两处都不好找的地方：``config.yaml`` 的引擎段（``engines.helmopc``，``quantman init``
生成的模板里根本没有这一段），或四个 ``HELMOPC_*`` 环境变量（没写进快速开始）。更要命的是
**命令行 ``quantman research`` 根本不读 config.yaml 的端点**——只有 dashboard 那条路读。
结果就是：改了配置文件，命令行研究还是打不到自己的端点。

本模块把三件事收拢：

1. **解析**（:func:`resolve`）：环境变量 ``HELMOPC_*``（旧名 ``LOADN_*`` 也认）> ``config.yaml`` 的
   ``engines.helmopc``（旧配置的 ``engines.loadn`` 也读）> ``~/.claude/settings.json`` 的兜底
   （只报告、不合并——那不是 QuantMan 的配置）。
2. **写入**（:func:`set_config`）：定点改写 ``config.yaml`` 的 ``engines.helmopc`` 段（旧配置里的
   ``engines.loadn`` 在这一步搬成新名），**保留文件里其余内容与注释**，写完 ``chmod 600``。
3. **验证**（:func:`test_endpoint`）：真打一次端点——先 ``GET /models``（零 token），再发一条输出上限很小
   （:data:`PROBE_MAX_TOKENS`）的对话；把 401 / 404 / 连接拒绝 / 超时 / 域名解析不到翻译成人话。

预设（:data:`PRESETS`）覆盖国内常用的几家兼容网关与本地推理（Ollama / vLLM），
``quantman model set --preset deepseek --api-key …`` 一条命令搞定。
"""
from __future__ import annotations

import json
import os
import re
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .bootstrap import CONFIG_NAME, _write_atomic, config_lock, read_config
from .paths import data_root

# 引擎 provider_config 认的三种形态；openai / openai-compatible 是同义词
OPENAI_COMPAT = "openai_compat"
ANTHROPIC = "anthropic"
PROVIDER_ALIASES = {
    "openai": OPENAI_COMPAT,
    "openai_compat": OPENAI_COMPAT,
    "openai-compatible": OPENAI_COMPAT,
    "openaicompat": OPENAI_COMPAT,
    "anthropic": ANTHROPIC,
    "claude": ANTHROPIC,
}
PROVIDERS = (OPENAI_COMPAT, ANTHROPIC)
# 引擎的零 token 冒烟 provider（``quantman research --provider fake``；测试套件全程强制它）：不是模型端点的形态，但引擎认得，
# 校验 provider 取值时放行
SMOKE_PROVIDER = "fake"
# 端点四个字段对应的环境变量名后缀；前缀随装的是哪一代引擎（HELMOPC_ / LOADN_），解析见 quantman/engine.py
ENV_SUFFIX = {"provider": "PROVIDER", "base_url": "BASE_URL", "api_key": "API_KEY", "model": "MODEL"}
# 引擎 provider_config 还认这三个环境变量（与 claude CLI 共用）；QuantMan 只在「显式配置」之外
# 把它们当环境层的一部分，命令行与 dashboard 行为一致
ENV_EXTRA = {"base_url": ("ANTHROPIC_BASE_URL",), "api_key": ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"),
             "model": ("ANTHROPIC_MODEL",)}
CLAUDE_SETTINGS = Path.home() / ".claude" / "settings.json"
TEST_TIMEOUT_S = 12.0


@dataclass(frozen=True)
class Preset:
    name: str
    label: str
    provider: str
    base_url: str
    model: str
    note: str = ""


# 国内可达的放前面。base_url 一律写到「版本段」为止（OpenAI 兼容以 /v1 结尾），
# 请求时再拼 /chat/completions 或 /messages——少一层「要不要带 /v1」的歧义。
PRESETS: dict[str, Preset] = {p.name: p for p in [
    Preset("zhipu", "智谱 GLM（open.bigmodel.cn）", OPENAI_COMPAT,
           "https://open.bigmodel.cn/api/paas/v4", "glm-4.6", "国内直连；也可换 glm-4.5-air 等小模型"),
    Preset("deepseek", "DeepSeek", OPENAI_COMPAT,
           "https://api.deepseek.com/v1", "deepseek-chat", "国内直连；reasoner 走 deepseek-reasoner"),
    Preset("qwen", "通义千问（阿里云百炼）", OPENAI_COMPAT,
           "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", "兼容模式；国际站换 dashscope-intl"),
    Preset("moonshot", "Moonshot Kimi", OPENAI_COMPAT,
           "https://api.moonshot.cn/v1", "moonshot-v1-8k", "国内直连"),
    Preset("siliconflow", "硅基流动 SiliconFlow", OPENAI_COMPAT,
           "https://api.siliconflow.cn/v1", "Qwen/Qwen2.5-7B-Instruct", "聚合多家开源模型"),
    Preset("volcengine", "火山方舟（字节）", OPENAI_COMPAT,
           "https://ark.cn-beijing.volces.com/api/v3", "doubao-1-5-pro-32k-250115", "模型名填推理接入点 ID 或模型名"),
    Preset("openai", "OpenAI", OPENAI_COMPAT,
           "https://api.openai.com/v1", "gpt-4o-mini", "国内需代理"),
    Preset("openrouter", "OpenRouter", OPENAI_COMPAT,
           "https://openrouter.ai/api/v1", "openai/gpt-4o-mini", "聚合网关；国内需代理"),
    Preset("anthropic", "Anthropic 官方", ANTHROPIC,
           "https://api.anthropic.com", "claude-sonnet-4-5", "国内需代理"),
    Preset("ollama", "本地 Ollama", OPENAI_COMPAT,
           "http://127.0.0.1:11434/v1", "qwen2.5:7b", "本机推理，key 随便填；先 ollama pull <模型>"),
    Preset("vllm", "本地 vLLM", OPENAI_COMPAT,
           "http://127.0.0.1:8000/v1", "Qwen/Qwen2.5-7B-Instruct", "本机/内网推理，key 随便填"),
]}

DEFAULT_PRESET = "zhipu"
# 「极短对话」的输出上限。此前是 4：思考型模型先把思考写出来，4 个 token 全被思考吃掉、正文恒为空——``model test`` 每次都
# 「回复 ''」，靶面上靠一句括号解释（2026-12-22 文档验证 D3-9：方舟 deepseek-v4-1-flash）。给到几十个正文才轮得到；
# 仍是很小的量，成本可以忽略。
PROBE_MAX_TOKENS = 64


# ---------------------------------------------------------------- 解析
@dataclass
class LLMConfig:
    provider: str = ""
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    sources: dict[str, str] = field(default_factory=dict)   # 字段 → env | config | claude-settings | ""
    fallback: bool = False                                  # 没有显式配置，引擎会回落到 ~/.claude/settings.json
    explicit: bool = False                                  # 用户是否显式配置过（环境变量或 config.yaml）
    config_path: str = ""

    @property
    def configured(self) -> bool:
        """是否显式配置过端点（回落到 claude settings 不算——那是别的工具的设置）。"""
        return self.explicit

    @property
    def usable(self) -> bool:
        """能真打出去的最低条件：地址 + 密钥 + 模型（本地推理也建议填 key，哪怕占位）。"""
        return bool(self.base_url and self.model)

    @property
    def key_is_placeholder(self) -> bool:
        """填的「密钥」是模板里的占位值（``REPLACE_ME`` 一类）：不算配了密钥。

        2026-12-22 净室实测：照安装页 ``cp .env.example .env`` 没改密钥，``doctor`` 的 llm 一项照样打 ✓——九个 ✓ 让人以为全配好了，
        第一条研究任务才 401。
        """
        return is_placeholder_key(self.api_key)

    def masked_key(self) -> str:
        return mask_key(self.api_key)

    def to_dict(self) -> dict:
        return {"provider": self.provider, "base_url": mask_url(self.base_url), "model": self.model,
                "api_key_set": bool(self.api_key), "api_key_masked": self.masked_key(),
                "sources": dict(self.sources), "fallback": self.fallback,
                "configured": self.configured, "usable": self.usable,
                "config_path": self.config_path}


def api_model_name(model: str) -> str:
    """API 侧模型名：剥掉 ``[...]`` 变体后缀。

    ``glm-5.4[1m]`` 是 claude CLI 的客户端标记（1M 上下文），网关只认裸名 ``glm-5.4``——
    带 ``[1m]`` 直发会 400「模型不存在」。引擎的 provider_config 也是这么处理的。
    """
    n = (model or "").split("[", 1)[0].strip()
    return n or model


# 模板里的占位值：填了它不等于配了密钥（.env.example 用 REPLACE_ME；别人的模板里常见的写法一并认）
PLACEHOLDER_KEYS = frozenset({"replace_me", "replace-me", "your_api_key", "your-api-key", "your_key", "your-key", "yourkey",
                              "changeme", "change_me", "change-me", "xxx", "xxxx", "sk-xxx", "sk-your-key", "sk-xxxx",
                              "填你的密钥", "在这里填密钥", "your token"})


# 尖括号包住、里面是「你的 / 密钥 / key / token」一类说明字样的：文档示例与各家模板的占位符都这么写（``<你的密钥>``、``<API_KEY>``）
_PLACEHOLDER_WORDS = ("你的", "密钥", "key", "token")


def is_placeholder_key(key: str) -> bool:
    raw = (key or "").strip().strip("\"'")
    # 2026-12-22 文档验证 D8-07：配置示例里的 ``<你的密钥>`` 此前不算占位值——照抄示例的人 doctor 照样 ✓，
    # ``--online`` / ``model test`` 才报 latin-1 编码错。裸的 key / token 字样（monkey…、token-v1-…）是真密钥里常见的片段，不认；
    # 中文只会出现在说明文字里，真密钥是 ASCII
    if raw.startswith("<") and raw.endswith(">") and any(w in raw[1:-1].lower() for w in _PLACEHOLDER_WORDS):
        return True
    if "你的" in raw or "密钥" in raw:
        return True
    k = raw.strip("<>").strip().strip("\"'").lower().replace(" ", "_")
    if k in PLACEHOLDER_KEYS:
        return True
    # sk-xxx / sk-xxxx 一类（至少三个占位字符）；sk-x 这种测试里随手写的短密钥不算
    return len(k) >= 6 and k.startswith("sk-") and set(k[3:]) <= {"x", ".", "…"}


def is_private_endpoint(base_url: str) -> bool:
    """本机或内网的推理服务（Ollama / vLLM …）：没有密钥、密钥是占位值都正常。"""
    from urllib.parse import urlsplit

    host = (urlsplit((base_url or "").strip()).hostname or "").lower()
    if host in {"127.0.0.1", "localhost", "::1", "0.0.0.0", "host.docker.internal"} or host.endswith(".local"):
        return True
    parts = host.split(".")
    if len(parts) == 4 and all(x.isdigit() for x in parts):
        a, b = int(parts[0]), int(parts[1])
        return a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)
    return False


def mask_key(key: str) -> str:
    """密钥指纹：只露首尾各 4 位；短密钥一律全遮。"""
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 12:
        return "*" * 8
    return f"{k[:4]}…{k[-4:]}"


_URL_USERINFO = re.compile(r"(?<=://)[^/@\s:]+:[^/@\s]+@")
_URL_SECRET_PARAM = re.compile(r"(?i)([?&][^&=#\s]*(?:key|token|secret|passw|sig|auth)[^&=#\s]*=)([^&\s]+)")


def mask_url(url: str) -> str:
    """给人看的端点地址：地址里嵌的凭证只留指纹，主机 / 端口 / 路径 / 其余查询参数原样保留。

    两种常见写法——``https://user:pass@host/v1``（网关的 basic auth）与 ``https://host/v1?api_key=…``（把密钥放进
    查询参数的代理）。它们和 ``api_key`` 字段一样是密钥，但 ``mask_key`` 管不到：2026-12-21 金丝雀实测，地址里带
    口令时，设置页接口、端点池、``model show`` / ``model test`` / ``doctor`` 都整段显示，旁边却写着「密钥只给指纹」。
    路径段里的密钥（个别云厂商的写法）不在处理范围。真正发请求用的还是原地址，这里只管显示。
    """
    u = (url or "").strip()
    if not u:
        return ""

    def _userinfo(m: re.Match[str]) -> str:
        user, _, password = m.group(0).partition(":")
        return f"{user}:{mask_key(password[:-1])}@"

    return _URL_SECRET_PARAM.sub(lambda m: m.group(1) + mask_key(m.group(2)), _URL_USERINFO.sub(_userinfo, u))


def _norm_provider(p: str | None) -> str:
    s = (p or "").strip().lower()
    if s in PROVIDER_ALIASES:
        return PROVIDER_ALIASES[s]
    s = s.replace("-", "_")
    return PROVIDER_ALIASES.get(s, s)


def provider_problem(p: str) -> str:
    """provider 取值不合法时的一句人话；合法（两个正式值、别名、冒烟用的 ``fake``）或为空返回空串。

    表外取值此前原样写进配置、原样显示，``doctor`` 照样 ✓——失败推迟到起研究的那一刻（引擎不认这个 provider；
    2026-12-22 文档验证 D8-08）。``model set``（退出码 2）、设置接口（400）与 ``doctor`` 共用这一处判断。
    """
    if not p or p == SMOKE_PROVIDER or _norm_provider(p) in PROVIDERS:
        return ""
    return (f"provider {p.strip()!r} 不认识——只认 openai_compat（多数网关：GLM / DeepSeek / Qwen / OpenAI / Ollama / vLLM）"
            "与 anthropic（Anthropic 形态）；别名 openai / openai-compatible / claude 也认")


def _claude_layer() -> dict[str, str]:
    """~/.claude/settings.json 的 env 段——只用于如实报告「引擎会回落到哪」，不参与合并。"""
    try:
        env = json.loads(CLAUDE_SETTINGS.read_text(encoding="utf-8")).get("env") or {}
    except (OSError, ValueError):
        return {}
    if not isinstance(env, dict):
        return {}
    return {"base_url": str(env.get("ANTHROPIC_BASE_URL") or "").strip(),
            "api_key": str(env.get("ANTHROPIC_AUTH_TOKEN") or env.get("ANTHROPIC_API_KEY") or "").strip(),
            "model": str(env.get("ANTHROPIC_DEFAULT_SONNET_MODEL") or env.get("ANTHROPIC_MODEL") or "").strip()}


def resolve(root: Path | None = None, environ: dict[str, str] | None = None) -> LLMConfig:
    """解析当前生效的模型端点。环境变量 > config.yaml 的引擎段 > （报告用）claude settings。

    环境变量与配置都认两代名字（正式名优先、旧名兜底）：只装了旧 loadn 的环境照常工作，升级后也不用改配置。
    """
    from .engine import legacy_prefix, section, var

    root = Path(root) if root is not None else data_root()
    env = dict(os.environ if environ is None else environ)
    cfg = read_config(root, whole=True)
    sub = section(cfg.get("engines") if isinstance(cfg, dict) else None)
    out = LLMConfig(config_path=str(root / CONFIG_NAME))
    for key in ("provider", "base_url", "api_key", "model"):
        val, src = "", ""
        # 1) 环境：HELMOPC_* 优先，其次旧名 LOADN_*（都设了正式名赢）；再是 claude CLI 的同名变量（引擎也认，必须一致）
        for name in (var(ENV_SUFFIX[key]), legacy_prefix() + ENV_SUFFIX[key], *ENV_EXTRA.get(key, ())):
            if (env.get(name) or "").strip():
                val, src = env[name].strip(), name
                break
        # 2) config.yaml
        if not val and str(sub.get(key) or "").strip():
            val, src = str(sub[key]).strip(), "config.yaml"
        setattr(out, key, val)
        out.sources[key] = src
    out.provider = _norm_provider(out.provider)
    if not out.sources["provider"] and any(v.startswith("ANTHROPIC_") for v in out.sources.values()):
        # 只给了 claude CLI 的 ANTHROPIC_*、哪儿都没写 provider：这几个变量本身就是 Anthropic 形态的约定，按 anthropic 协议解析
        # ——与下面 ~/.claude/settings.json 回落那条路同一个判断。此前 provider 留空，探活按 openai_compat 打 {base_url}/models
        # 带 Bearer，真打 Anthropic 端点必 401（2026-12-22 文档验证 D3-4）。环境变量或配置里写了 provider 的不推断：那是明确设置。
        out.provider = ANTHROPIC
        out.sources["provider"] = "由 " + "、".join(sorted({v for v in out.sources.values() if v.startswith("ANTHROPIC_")})) + " 推断"
    out.explicit = any(out.sources.values())
    if out.explicit:
        return out
    # 没有显式配置：如实报告引擎会回落到什么（不合并进配置——那不是用户给 QuantMan 的设置）
    cl = _claude_layer()
    if cl.get("base_url") or cl.get("api_key") or cl.get("model"):
        out.fallback = True
        out.base_url, out.api_key, out.model = cl["base_url"], cl["api_key"], cl["model"]
        out.provider = ANTHROPIC
        for k in ("base_url", "api_key", "model"):
            out.sources[k] = "~/.claude/settings.json"
    return out


# ---------------------------------------------------------------- 写入
def _render_block(provider: str, base_url: str, api_key: str, model: str, p: str | None = None) -> list[str]:
    from .engine import prefix

    p = p or prefix()

    def q(v: str) -> str:
        return json.dumps(v, ensure_ascii=False)      # JSON 字符串是合法 YAML，且能吃掉 # : 等特殊字符
    return [
        f"    # 模型端点：`quantman model set` 会改写这四行；也可留空改用环境变量 {p}*",
        "    # provider: openai_compat（GLM / DeepSeek / Qwen / OpenAI / Ollama / vLLM）| anthropic（Anthropic 形态）",
        f"    provider: {q(provider)}",
        f"    base_url: {q(base_url)}",
        f"    api_key: {q(api_key)}",
        f"    model: {q(model)}",
    ]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _split_comment(line: str) -> tuple[str, str, str]:
    """把一行拆成（``#`` 之前 / ``#`` 或空串 / 注释正文），注释起点按 YAML 的规则认：

    - 引号外，``#`` 只在行首或空白（空格 / 制表符）之后才是注释起点；紧贴值的 ``#`` 是值的一部分
      （``model: gpt#4   # 备注`` 的值是 ``gpt#4``——此前旧值的尾巴 ``#4`` 会漏进备注）；
    - 引号里的 ``#`` 不算（JSON/YAML 字符串里可以有 ``#``）。引号只在 token 起点才算开引号——行首，或前一个字符是
      空白 / ``[`` / ``{`` / ``,``；普通标量内部的撇号不是引号的起点（YAML 里 ``it's`` 是一个普通标量）。
      此前任意位置的引号字符都算开引号：``base_url: https://a/it's   # it's a note`` 被值里的撇号「开」、
      被备注里的撇号「合」，整行算引号内，行尾备注被丢；
      单引号里的 ``''`` 是转义的撇号（``'it''s # x'`` 的值是 ``it's # x``），不当成闭合——否则引号提前合上，
      里面的 ``#`` 暴露成注释起点，行尾备注被旧值的尾巴污染；
    - 引号开了到行尾都没闭合（``…/it's`` 的落单撇号、``"`` 写漏了一半）就当作没有引号，按第一条重扫一遍——
      否则行尾备注会被静默丢掉。
    """
    def scan(track_quotes: bool) -> tuple[str, str, str, bool]:
        quote = ""
        i = 0
        while i < len(line):
            c = line[i]
            if track_quotes and quote:
                if c == "\\" and quote == '"' and i + 1 < len(line):
                    i += 2
                    continue
                if c == quote:
                    if quote == "'" and line[i + 1:i + 2] == "'":   # YAML 单引号里 '' 是转义的撇号，不是闭合
                        i += 2
                        continue
                    quote = ""
            elif track_quotes and c in "\"'" and (i == 0 or line[i - 1] in " \t[,{"):
                quote = c
            elif c == "#" and (i == 0 or line[i - 1] in " \t"):
                return line[:i], "#", line[i + 1:], False
            i += 1
        return line, "", "", bool(quote)

    head, sep, comment, unclosed = scan(track_quotes=True)
    return scan(track_quotes=False)[:3] if unclosed else (head, sep, comment)


def _whole_word_outside_quotes(text: str, old: str, new: str) -> str:
    """把 ``text`` 里第一个「整词且不在引号里」的 ``old`` 换成 ``new``（整词：两侧不是字母数字下划线或点）。"""
    def word(ch: str) -> bool:
        return ch.isalnum() or ch in "_."

    quote = ""
    i = 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"' and i + 1 < len(text):
                i += 2
                continue
            if c == quote:
                quote = ""
        elif c in "\"'":
            quote = c
        elif text.startswith(old, i) and not (i and word(text[i - 1])) \
                and not (i + len(old) < len(text) and word(text[i + len(old)])):
            return text[:i] + new + text[i + len(old):]
        i += 1
    return text


def _comment_gap(head: str) -> str:
    """值与 ``#`` 之间的空白，制表符换成空格（一个换一个），空格原样。

    ``model: m1<TAB># 备注``：YAML 1.2 允许用制表符分隔值与注释，libyaml 读得了；``yaml.safe_load``（纯 Python 的扫描器）只跳过
    ``#`` 前的空格、不跳制表符，读不了。改写后值带上了引号、制表符原样留着，产物照样读不了——换成空格后对齐的意图还在、
    文件读得出；纯空格的对齐（B-03）一个字节不动。
    """
    return head[len(head.rstrip()):].replace("\t", " ")


def _rename_default_line(line: str, old_key: str, key: str) -> str:
    """``default: loadn   # …`` / ``default: "loadn"   # …`` → 换成新名；引号形态与注释对齐原样保留。

    注释里的旧名只在「这句话是在说引擎身份」时跟着改（init 模板写的是 ``loadn 是唯一的 agent 引擎``）：
    用户自己的备注——比如「loadn 是旧名，v1.0 后删除」——一个字不动；替换本身也只认整词、不在引号里的旧名。
    值与 ``#`` 之间用制表符对齐的，接回去时换成空格（见 :func:`_comment_gap`）。
    """
    head, sep, comment = _split_comment(line)
    gap = _comment_gap(head)
    m = re.match(rf"^(\s*default:\s*)([\"']?){re.escape(old_key)}\2\s*$", head)
    if m:
        q = m.group(2)
        head = f"{m.group(1)}{q}{key}{q}"
    else:
        head = head.replace(f"default: {old_key}", f"default: {key}", 1).rstrip()
    if not sep:
        return head
    if re.match(rf"^\s*{re.escape(old_key)}\s*是唯一的\s*agent\s*引擎", comment):
        comment = _whole_word_outside_quotes(comment, old_key, key)
    return f"{head}{gap}#{comment}"


_ENDPOINT_KEYS = ("provider", "base_url", "api_key", "model")
_KEY_RE = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*):")


def _engine_sub(lines: list[str], start: int, end: int, key: str) -> int | None:
    """``engines:`` 节内缩进为 2 的 ``key:`` 行号；没有返回 None。"""
    return next((j for j in range(start + 1, end) if re.match(rf"^ {{2}}{re.escape(key)}:\s*(#.*)?$", lines[j])), None)


def _sub_end(lines: list[str], sub: int, end: int) -> int:
    for j in range(sub + 1, end):
        if lines[j].strip() and _indent(lines[j]) <= 2:
            return j
    return end


def _odd_indent_lines(lines: list[str], start: int, end: int, names: tuple[str, ...]) -> list[str]:
    """``engines:`` 段里缩进不是两个空格的引擎节 / ``default:`` 行（模板是两空格；别的缩进说明被人手工改过）。"""
    pat = re.compile(r"^(\s+)(" + "|".join(re.escape(n) for n in names) + r"):\s*(#.*)?$")
    out = []
    for j in range(start + 1, end):
        m = pat.match(lines[j])
        if m and _indent(lines[j]) != 2:
            out.append(lines[j].strip())
    return out


def _same_comment(a: str, b: str) -> bool:
    """两句注释是不是同一句（比开头 10 个字符：同一句注释在不同版本里只改过后半句）。"""
    return a.strip()[:10] == b.strip()[:10]


def _rewrite_section(old: list[str], body: list[str]) -> list[str]:
    """引擎段的原地改写：端点四个字段换成新值，段里其余的键与注释留在原位。

    - 旧段里有的端点字段：在原来那一行换成新值，行尾备注随值保留（独立评审 B-03：此前整行替换会把备注丢掉）；
      没有的补在最后一个端点字段之后（一个都没有就补在段首）；
    - 只重写本函数自己生成的那两句注释（同位置重新生成，不重复）；其余注释——用户的手写备注、init 模板里的
      示例说明——原样保留；
    - 段里的其他键（task_timeout_s、pass_env、bin……）不动。
    v0.1.0 是整段替换：一次 ``quantman model set --model x`` 就把部署级配置清空（本分支已修），
    独立评审又查出「段内的独立注释行被删」——这里一并修掉。
    """
    rendered = {ln.split(":", 1)[0].strip(): ln for ln in body if not ln.lstrip().startswith("#")}
    comments = [ln for ln in body if ln.lstrip().startswith("#")]
    out: list[str] = []
    seen: set[str] = set()
    last_ep: int | None = None
    for ln in old:
        hit = next((c for c in comments if _same_comment(ln, c)), None)
        if hit is not None:
            out.append(hit)                      # 本函数生成的注释：在原来那一行换成重新生成的（前缀可能变了）
            continue
        m = _KEY_RE.match(ln)
        k = m.group(2) if m and _indent(ln) == 4 else None
        if k in rendered:
            old_head, sep, comment = _split_comment(ln)
            gap = _comment_gap(old_head) or "   "
            out.append(rendered[k] + (f"{gap}#{comment}" if sep else ""))   # 端点字段：在原来那一行换成新值，行尾备注留着
            seen.add(k)
            last_ep = len(out)
        else:
            out.append(ln)                       # 其余的键、注释、空行：原样留在原位
    missing = [rendered[k] for k in _ENDPOINT_KEYS if k not in seen]
    if last_ep is None:
        # 旧段里没有端点字段：有生成的注释就补在最后一句生成注释之后，否则（注释 + 端点字段）放段首
        pos = max((i for i, ln in enumerate(out) if any(_same_comment(ln, c) for c in comments)), default=-1)
        if pos < 0:
            return comments + missing + out
        out[pos + 1:pos + 1] = missing
        return out
    out[last_ep:last_ep] = missing                # 旧段里缺的端点字段：补在最后一个端点字段之后
    return out


_ENGINES_BLOCK_RE = re.compile(r"^engines:\s*(#.*)?$")
_ENGINES_KEY_RE = re.compile(r"""^(?P<q>["']?)engines(?P=q)(?P<gap>\s*):(?P<rest>.*)$""")
_BOM = "\ufeff"      # UTF-8 BOM：带它的文件 PyYAML 读得出，但上面两条正则认不出第一行——改写前剥掉、写回时放回（见 upsert_engine_section）
_REFUSE_TAIL = ("；为避免写出第二份读不到的 engines 块，这次没有改动。"
                "请先把 engines 段整理回模板形态（端点四个字段可用 quantman model set 重写，别的键先抄下来）")


def _reject_odd_engines_key(lines: list[str]) -> None:
    """顶层写了 ``engines`` 键、却不是模板的块头（顶格的 ``engines:``，冒号后至多一句行尾注释）→ 拒写。

    块写法的定点改写只认块头；别的写法此前被当成「没有 engines 段」，于是在文件尾再追加一份——YAML 读后一份，
    旧块成了读不到的死配置（里面的 task_timeout_s / pass_env 就此失效），而用户以为写成功了（独立评审 B-02 / R1）。
    按形态点名：冒号后带内容（流式等）、键带引号（不论后面是流式还是块）、其余（冒号前有空格的 ``engines :`` 是块写法，
    点名「冒号前多了空格」——此前冒号后为空就落到流式那一句，归因不准，独立评审 L3）。
    """
    for ln in lines:
        if _ENGINES_BLOCK_RE.match(ln):
            continue
        m = _ENGINES_KEY_RE.match(ln)
        if m is None:
            continue
        q = m.group("q")
        if q:
            raise ValueError(f"config.yaml 的 engines 键带引号（{q}engines{q}: …），不是 quantman init 的模板形态"
                             "（键名不带引号）" + _REFUSE_TAIL)
        rest = m.group("rest").strip()
        if rest and not rest.startswith("#"):
            raise ValueError("config.yaml 的 engines 是流式写法（engines: {…}），而 quantman init 的模板是块写法"
                             "（顶格的 engines:，下一行两空格缩进）" + _REFUSE_TAIL)
        where = "冒号前多了空格；" if m.group("gap") else ""
        raise ValueError(f"config.yaml 的 engines 键的写法不是 quantman init 的模板形态（{where}应是顶格的 engines:，"
                         "冒号紧贴键名）" + _REFUSE_TAIL)


def _reject_next_line_flow(lines: list[str], idx: int, end: int) -> None:
    """块头精确、但其后第一条非空非注释的行以 ``{`` / ``[`` 开头（``engines:`` 换行后的流式）→ 拒写并点名「流式」。

    此前这里认不出流式，改写结果要靠外层的解析守卫兜住——文件是没坏，但报错说的是「不是两空格缩进形态」，
    归因不准（独立评审 R2）。
    """
    nxt = next((lines[j].strip() for j in range(idx + 1, end)
                if lines[j].strip() and not lines[j].lstrip().startswith("#")), "")
    if nxt[:1] in ("{", "["):
        raise ValueError("config.yaml 的 engines 是流式写法（engines: 换行后的流式 {…}），而 quantman init 的模板是块写法"
                         "（engines: 下一行两空格缩进）；为避免写出解析不了的配置，这次没有改动。"
                         "请先把 engines 段整理成块写法（端点四个字段可用 quantman model set 重写，别的键先抄下来）")


def _parseable(text: str) -> bool:
    try:
        import yaml
    except ImportError:  # pragma: no cover — helmopc[webui] 依赖 pyyaml，正常不会缺
        return True                        # 没有解析器就无从核对，不拦
    try:
        yaml.safe_load(text)
    except yaml.YAMLError:
        return False
    return True


def _upsert_raw(text: str, *, provider: str, base_url: str, api_key: str, model: str,
                engine: str | None = None) -> str:
    """定点改写 YAML 里的引擎段（``engines.helmopc``），**保留其余内容与注释**。

    三种情形都要正确：①没有 ``engines:`` 段（追加）；②有段没有 ``helmopc:``（插入）；
    ③有 ``helmopc:``（只换端点四个字段，段里别的键与注释原地保留）。只认两个空格缩进——``quantman init`` 的模板就是这个形态；
    用户手工改成别的缩进时，改写结果往往无法再解析——外层的 :func:`upsert_engine_section` 会拒写（见那里的说明）。

    旧配置（v0.1.0 写的是 ``engines.loadn``）：没有新节而有旧节时，这一步把旧节的键名换成新名（行尾注释留着）、
    ``default: loadn`` 同步改成新名——搬一次之后文件里就只有新名字；新旧两节都有时只动新节。
    ``engines`` 键不是模板的块头时一律报 ValueError、一个字节不改——流式（``engines: {…}``）、``engines:`` 换行后的
    流式、键带引号（``"engines":``）、冒号前有空格：块写法的定点改写对它们无从下手，硬写要么在文件尾多出第二份
    ``engines``，要么写出解析不了的文件（独立评审 B-02 / R1 / R2）。
    """
    from .engine import config_key, legacy_config_key, prefix

    key, old_key, p = config_key(engine), legacy_config_key(engine), prefix(engine)
    lines = text.splitlines()
    body = _render_block(provider, base_url, api_key, model, p)
    _reject_odd_engines_key(lines)
    idx = next((i for i, ln in enumerate(lines) if _ENGINES_BLOCK_RE.match(ln)), None)
    if idx is None:
        out = list(lines)
        if out and out[-1].strip():
            out.append("")
        out += ["engines:", f"  default: {key}", f"  {key}:", *body]
        return "\n".join(out) + "\n"
    end = len(lines)
    for j in range(idx + 1, len(lines)):
        if lines[j].strip() and _indent(lines[j]) == 0:
            end = j
            break
    _reject_next_line_flow(lines, idx, end)
    sub = _engine_sub(lines, idx, end, key)
    legacy = None if old_key == key else _engine_sub(lines, idx, end, old_key)
    if sub is None and legacy is not None:
        # 旧节搬成新节：键名那一行换成新名（行尾注释留着）
        stripped = lines[legacy].lstrip()
        after = stripped[stripped.index(":") + 1:] if ":" in stripped else ""
        lines[legacy] = f"  {key}:{after}"
        sub = legacy
    if old_key != key:
        # 引擎缺省那一行还写着旧名时同步改（两代引擎的配置键不同；控制面自己也认旧名，这里只是不让文件里留两套）。
        # 带引号的 ``default: "loadn"`` / ``'loadn'`` 也认：节搬成新名后 default 不能指向一个不存在的节（独立评审 B-04）。
        # 值后紧贴 ``#`` 的 ``loadn#x`` 也认：按 YAML 规则 ``#x`` 是值的一部分，只把里面的旧名换掉（独立评审 R3）。
        for j in range(idx + 1, end):
            head, _, _ = _split_comment(lines[j])
            if re.match(rf"^ {{2}}default:\s*([\"']?){re.escape(old_key)}\1(?:\s*|#.*)$", head):
                lines[j] = _rename_default_line(lines[j], old_key, key)
                break
    if sub is None:
        odd = _odd_indent_lines(lines, idx, end, (key, old_key, "default"))
        if odd:
            # 引擎段被手工缩进成别的宽度：再插一个两空格的节，轻则文件里留着一份读不到的旧段，重则整个文件解析不了
            raise ValueError(f"config.yaml 的 engines 段里有不是两空格缩进的行（{odd[0]}）——quantman init 的模板是两空格缩进；"
                             "为避免写坏配置，这次没有改动。请先把 engines 段整理回模板形态"
                             "（端点四个字段可用 quantman model set 重写，别的键先抄下来）")
        out = lines[:end] + [f"  {key}:", *body] + lines[end:]
        return "\n".join(out) + "\n"
    sub_end = _sub_end(lines, sub, end)
    out = lines[:sub + 1] + _rewrite_section(lines[sub + 1:sub_end], body) + lines[sub_end:]
    return "\n".join(out) + "\n"


def upsert_engine_section(text: str, *, provider: str, base_url: str, api_key: str, model: str,
                          engine: str | None = None) -> str:
    """定点改写 YAML 里的引擎段（``engines.helmopc``），**保留其余内容与注释**；改写后必须还能解析。

    ``engines:`` 段被手工改成非两空格缩进，或写成流式（``engines: {…}``，含 ``engines:`` 换行后的流式）、或键带引号（``"engines":``）时，
    定点改写要么让整个文件无法解析、
    要么在文件尾多出第二份 ``engines``（旧块成了死配置）——这两种情况都报 ValueError、一个字都不改
    （命令行按用法错误退出 2）。``quantman init`` 生成的模板不会遇到；遇到了就把 ``engines`` 段整理回模板形态，
    或删掉该段让它重建（端点四个字段可用 ``quantman model set`` 重写，别的键先抄下来）。

    文件以 UTF-8 BOM 开头时（Windows 上的编辑器常这么存）：匹配与改写都在去掉 BOM 的文本上做，写回时 BOM 原样放回去
    （不替用户改编码标记）。此前块头的正则认不出带 BOM 的第一行，改写被当成「没有 engines 段」而在文件尾追加第二份，
    旧块成了读不到的死配置（独立评审 L2）；带 BOM 的流式 / 键带引号照旧拒写。
    """
    bom = text.startswith(_BOM)
    body = text[len(_BOM):] if bom else text
    out = _upsert_raw(body, provider=provider, base_url=base_url, api_key=api_key, model=model, engine=engine)
    if _parseable(body) and not _parseable(out):
        raise ValueError("config.yaml 的 engines 段不是 quantman init 的两空格缩进形态，改写后会无法解析——"
                         "为避免写坏配置，这次没有改动；请先把 engines 段整理回 init 模板的形态")
    return _BOM + out if bom else out


upsert_engines_loadn = upsert_engine_section   # 旧名（v0.1.0 的调用方）


def set_config(root: Path | None = None, *, provider: str | None = None, base_url: str | None = None,
               api_key: str | None = None, model: str | None = None,
               keep_existing: bool = True) -> LLMConfig:
    """把端点写进 ``config.yaml``（原子写 + 0600）。没传的项（``None``）保留原值。

    传空串 ``""`` 表示显式清空——``None`` 与 ``""`` 语义不同。回落到 ``~/.claude/settings.json``
    的那部分值不算「原值」，不会被写进 QuantMan 的配置文件。读—改—写整段在 :func:`config_lock` 里
    （界面可能正在改同一份文件里的端点池）。
    """
    root = Path(root) if root is not None else data_root()
    cfg_path = root / CONFIG_NAME
    if not cfg_path.is_file():
        raise FileNotFoundError(f"{cfg_path} 不存在——先跑 `quantman init` 建数据根")
    with config_lock(root):
        text0 = cfg_path.read_text(encoding="utf-8")
        if not _parseable(text0):
            # 现有配置解析不了就不替用户「修」：此前会把预设缺省写进去并报成功（全面测试班 L3）。原文件一个字节不动。
            raise ValueError(f"{cfg_path} 不是合法 YAML（语法有错；常见原因：引擎段要两空格缩进（收到的是别的缩进））——没有改动；修好再执行 model set")
        cur = resolve(root, environ={})
        # 兜底值（回落到 claude settings 的那部分）不能被当成「原值」写进配置文件
        prev = ({"provider": "", "base_url": "", "api_key": "", "model": ""} if cur.fallback
                else {"provider": cur.provider, "base_url": cur.base_url,
                      "api_key": cur.api_key, "model": cur.model})

        def pick(given: str | None, key: str) -> str:
            if not keep_existing:
                return (given or "").strip()
            return (given if given is not None else prev[key]).strip()

        merged = {"provider": _norm_provider(pick(provider, "provider")),
                  "base_url": pick(base_url, "base_url"),
                  "api_key": pick(api_key, "api_key"),
                  "model": pick(model, "model")}
        text = upsert_engine_section(text0, **merged)
        bad = provider_problem(merged["provider"])
        if bad:
            # 表外取值不写：写了也只是把失败推迟到起研究的那一刻，doctor 此前还照样打 ✓（2026-12-22 文档验证 D8-08）。
            # 命令行与设置接口都从这里拦（退出码 2 / HTTP 400），原文件一个字节不动。放在结构改写之后：
            # 缩进那类形态问题的报错更具体，先说它（两样都不落盘）。
            raise ValueError(f"{bad}——配置没有改动")
        _write_atomic(cfg_path, text)
        os.chmod(cfg_path, stat.S_IRUSR | stat.S_IWUSR)      # 0600：里面有密钥
    return resolve(root, environ={})


_SET_FIELDS = ("provider", "base_url", "model")


def plan_set(cur: LLMConfig, *, preset: Preset | None, provider: str | None = None, base_url: str | None = None,
             model: str | None = None) -> tuple[dict[str, str], list[str]]:
    """``model set`` 的 provider / base_url / model 三项各取什么（密钥不在此列，另走 ``--api-key*``）。

    一项的取值顺序：命令行显式给了的 > ``--preset`` 的 > 配置里现有的 > 缺省预设。最后一档**只在配置里一项端点都没有时**
    才轮到（全新数据根上 ``model set --api-key-stdin`` 照旧一条命令配好）。配置里已经有端点时，没给的就是「保留」：
    此前不带 ``--preset`` 一律拿缺省预设 zhipu 把没给的三项填满——DeepSeek 的密钥配着智谱的地址，下一次研究必 401
    （2026-12-22 文档验证 D3-1 / D8-09）。带了 ``--preset`` 是明确要换网关：没给的三项取预设的值。

    ``cur`` 是只看配置文件解析出来的（环境变量里的值不是「配置里现有的」，不参与；回落到 ~/.claude/settings.json 的同理）。
    返回 (三项的值, 按缺省预设补上的字段名——没补是空列表，命令行据此在输出里说明)。
    """
    vals = {k: (given or "").strip() for k, given in (("provider", provider), ("base_url", base_url), ("model", model))}
    own = {k: ("" if cur.fallback else str(getattr(cur, k))) for k in _SET_FIELDS}
    has_endpoint = any(own.values())
    filled: list[str] = []
    for k in _SET_FIELDS:
        if vals[k]:
            continue
        if preset is not None:
            vals[k] = getattr(preset, k)
        elif own[k]:
            vals[k] = own[k]
        elif not has_endpoint:
            vals[k] = getattr(PRESETS[DEFAULT_PRESET], k)
            filled.append(k)
    return vals, filled


# ---------------------------------------------------------------- 验证
@dataclass
class TestResult:
    ok: bool
    status: str = ""            # ok | fail
    detail: str = ""
    latency_ms: int = 0
    models: list[str] = field(default_factory=list)
    hint: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "status": self.status, "detail": self.detail,
                "latency_ms": self.latency_ms, "models": self.models[:20], "hint": self.hint}


def _endpoint_url(base: str, provider: str, kind: str) -> str:
    """拼请求地址。base 允许带或不带版本段，两种都认。"""
    b = (base or "").strip().rstrip("/")
    if provider == ANTHROPIC:
        if b.endswith("/v1"):
            b = b[:-3]
        return f"{b}/v1/messages" if kind == "chat" else f"{b}/v1/models"
    if not re.search(r"/v\d+$", b):
        b += "/v1"
    return f"{b}/chat/completions" if kind == "chat" else f"{b}/models"


def _chat_hint(err: HTTPError, cfg: LLMConfig, models: list[str]) -> str:
    """对话请求被拒时的提示：模型清单是通的而模型不在清单里——点名模型，别让人去改地址。

    2026-12-18 实测：方舟把 ``deepseek-v4.1-flash-1214`` 换成了 ``deepseek-v4-1-flash-261214``，旧名字对话 404，
    此前的提示只会说「地址不对」（模型清单接口明明是通的）。
    """
    hint = _hint_for(err)
    if err.code in (400, 404) and models:
        want = api_model_name(cfg.model)
        if want not in models:
            shown = "、".join(models[:3]) + (" …" if len(models) > 3 else "")
            return (f"模型名 {want!r} 不在端点的可用模型里（这次列到 {len(models)} 个，如 {shown}）——"
                    "改成清单里的名字；地址没问题（模型清单接口是通的）")
    return hint


# 端点报错的人话。doctor --online、model test、research 的失败收尾共用这一套——一处改、处处改。
_HINT_KEY = "密钥无效或无权限：检查 api_key（注意不要带前缀、不要有多余空格）"
_HINT_400 = "请求体不被接受：常见是模型名不对（网关列出的模型里没有它），或该模型不支持对话"
_HINT_404 = "地址不对：OpenAI 兼容网关一般以 /v1 结尾（如 https://api.deepseek.com/v1）；Anthropic 形态不要带 /v1"
_HINT_429 = "限流或余额不足：检查账户额度与速率限制"
_HINT_5XX = "网关侧错误（5xx）：稍后重试，或换一个模型"
_HINT_REFUSED = "连接被拒绝：服务没启动，或地址/端口写错（本地 Ollama 默认 11434、vLLM 默认 8000）"
_HINT_TIMEOUT = "连接超时：网络不通、需要代理，或端点地址写错"
_HINT_SSL = "TLS 失败：检查证书/代理（公司网关常需要 HTTPS_PROXY）"
_HINT_DNS = "域名解析不到：核对 base_url 里的域名拼写；容器 / 内网里确认这台机器的 DNS 能解析它，要走代理的设 HTTPS_PROXY"
_HINT_UNREACHABLE = "服务没启动、地址或端口写错，或需要代理"
_CONNECT_WORDS = ("connection", "connecterror", "connect error", "timed out", "timeout", "getaddrinfo",
                  "name or service", "refused", "unreachable", "远程主机")
# 域名解析失败的几种原文（glibc / macOS / 各家代理的写法）。要先于「无法连接」那句通用提示判——它说的是下一步该怎么办，
# 此前这一类只回显 ``<urlopen error [Errno -2] Name or service not known>``，提示还是同一句原文（2026-12-22 文档验证 D3-7）。
_DNS_WORDS = ("name or service not known", "getaddrinfo", "nodename nor servname", "name resolution")


def hint_for_status(code: int) -> str:
    """HTTP 状态码 → 一句人话（认不出的只报状态码）。"""
    if code in (401, 403):
        return _HINT_KEY
    if code == 400:
        return _HINT_400
    if code == 404:
        return _HINT_404
    if code == 429:
        return _HINT_429
    if code >= 500:
        return _HINT_5XX
    return f"HTTP {code}"


def _is_dns_failure(reason: str) -> bool:
    low = (reason or "").lower()
    return any(w in low for w in _DNS_WORDS)


def _connect_hint(reason: str) -> str:
    low = reason.lower()
    if _is_dns_failure(reason):
        return _HINT_DNS
    if "refused" in low:
        return _HINT_REFUSED
    if "timed out" in low:
        return _HINT_TIMEOUT
    if "ssl" in low:
        return _HINT_SSL
    # 认不出的理由：原文已经写在「连接失败：…」那一行，这里只给下一步，不再把原文重复一遍
    return _HINT_UNREACHABLE


# 状态码只在明确的上下文里认：「HTTP 401」「Error code: 404」「status code: 503」「429 Too Many Requests」、行首的裸状态码。
# 不在整段文本里找「任意一个 4xx / 5xx 样式的数字」——日志时间戳的毫秒位（02:43:29,512）、端口、请求 id 里
# 到处都是这种数字（2026-12-20 复核 N1：端点没起时把人引去「网关侧错误 5xx，换个模型」）。
_STATUS_IN_TEXT = re.compile(
    r"(?:(?:HTTP[ /]?|Error code:?\s*|status(?:[ _]?code)?[:= ]+)(?P<code>[45]\d\d)\b)"
    r"|(?P<phrase>[45]\d\d)\s+(?:Unauthorized|Forbidden|Not Found|Bad Request|Too Many Requests"
    r"|Internal Server Error|Authentication|Client Error|Server Error)"
    r"|(?m:^\s*(?P<bare>[45]\d\d)\b)",
    re.I,
)


def hint_for_text(text: str) -> str:
    """一段报错**文本**（引擎 stderr 里的那一行）→ 同一套人话；认不出返回空串。

    手里只有文本、没有异常对象时用它（research 的失败收尾）。只回人话与状态码，不回显原文——
    各家网关的报错原文可能带着密钥片段，原文留在工作区的 ``work/stderr.log`` 里就够了。
    """
    m = _STATUS_IN_TEXT.search(text or "")
    code = (m.group("code") or m.group("phrase") or m.group("bare")) if m else None
    if code:
        return hint_for_status(int(code))
    if _is_dns_failure(text or ""):
        return _HINT_DNS
    if any(k in (text or "").lower() for k in _CONNECT_WORDS):
        return _HINT_UNREACHABLE
    return ""


def _hint_for(err: Exception) -> str:
    if isinstance(err, HTTPError):
        return hint_for_status(err.code)
    if isinstance(err, URLError):
        return _connect_hint(str(getattr(err, "reason", "")))
    if isinstance(err, TimeoutError):
        return _HINT_TIMEOUT
    return ""


def _reason_text(err: Exception) -> str:
    """连接异常的理由。``URLError`` 的 ``str`` 是 ``<urlopen error [Errno -2] Name or service not known>``——
    去掉 ``<urlopen error …>`` 这层包装，只留理由。"""
    reason = str(getattr(err, "reason", "") or err)
    m = re.fullmatch(r"<urlopen error (.*)>", reason, re.S)
    return m.group(1) if m else reason


def _host_of(base_url: str) -> str:
    """``model test`` 说明文字里的主机名（解析不了地址本身时原样给）。"""
    u = (base_url or "").strip()
    try:
        return urlsplit(u).hostname or u
    except ValueError:                                                      # noqa: BLE001 — 说明文字不该把探活带崩
        return u


def test_endpoint(cfg: LLMConfig | None = None, *, timeout: float = TEST_TIMEOUT_S,
                  chat: bool = True) -> TestResult:
    """真打一次端点。先 ``GET /models``（零 token，能列出模型），再发一条极短对话确认可推理。

    成功时 ``detail`` 里不写耗时，耗时只在 ``latency_ms`` 里给一处（带对话 = 对话那一步的毫秒数，不带 = 列模型那一步的），
    调用方拼成 ``detail（N ms）``——带对话与不带对话是同一个格式。此前带对话时 ``detail`` 里已经有一处「对话 672 ms」，
    命令行与设置页再拼一处，同一行打两遍（2026-12-22 文档验证 D3-6）。
    """
    cfg = cfg or resolve()
    if not (cfg.base_url or cfg.model or cfg.provider or cfg.api_key):
        return TestResult(False, "fail", "没有配置模型端点",
                          hint="quantman model set --preset deepseek --api-key <你的key>（或 --api-key-stdin）")
    if not cfg.base_url:
        return TestResult(False, "fail", "base_url 为空", hint="quantman model set --base-url https://…/v1")
    if not cfg.model:
        return TestResult(False, "fail", "model 为空", hint="quantman model set --model <模型名>")
    if cfg.api_key and not cfg.api_key.isascii():
        # 请求头只能放 latin-1：此前回的是「连接失败：'latin-1' codec can't encode … ordinal not in range(256)」——
        # 像网络问题，其实是密钥粘错了 / 占位符没换（2026-12-22 文档验证 D8-07）。不发请求，直接说清
        return TestResult(False, "fail", "密钥里有非 ASCII 字符：多半是粘错了",
                          hint="api_key 只能是网关给的那一串（字母、数字、- 与 _）；示例里的 <你的密钥> 是占位符，"
                               "换成自己的密钥（quantman model set --api-key-stdin）")
    if cfg.key_is_placeholder and not is_private_endpoint(cfg.base_url):
        # 模板里的占位值（REPLACE_ME 一类）此前原样当密钥发出去，回来的是「连接失败 / 鉴权失败」——看着像网络或权限问题，
        # 真相是密钥没换（2026-12-23 终验复验 F6c-N1）。不发请求，直接说清；本机 / 内网的推理服务不校验密钥，照旧放行
        return TestResult(False, "fail", "填的是模板里的占位密钥，不是自己的密钥",
                          hint="换成网关给的那一串（quantman model set --api-key-stdin）；.env.example 里的 REPLACE_ME 要换掉")
    provider = cfg.provider or (ANTHROPIC if "anthropic" in cfg.base_url else OPENAI_COMPAT)
    headers = {"Content-Type": "application/json", "User-Agent": "quantman-model-test"}
    if provider == ANTHROPIC:
        headers.update({"x-api-key": cfg.api_key, "anthropic-version": "2023-06-01"})
    elif cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    opener = build_opener()
    models: list[str] = []
    detail = ""
    t0 = time.monotonic()
    try:
        req = Request(_endpoint_url(cfg.base_url, provider, "models"), headers=headers)
        try:
            with opener.open(req, timeout=timeout) as resp:                 # noqa: S310 — 地址来自本地配置
                payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        except HTTPError as e:
            if not (e.code in (401, 403) and provider == ANTHROPIC and cfg.api_key):
                raise
            # 有的网关（实测：火山方舟）对话接口认 x-api-key，列模型接口只认 Bearer——
            # 不换一种带法再试，密钥其实有效也会被报成「密钥无效」。对话请求仍按 Anthropic 形态发。
            alt = {k: v for k, v in headers.items() if k != "x-api-key"}
            alt["Authorization"] = f"Bearer {cfg.api_key}"
            req = Request(_endpoint_url(cfg.base_url, provider, "models"), headers=alt)
            with opener.open(req, timeout=timeout) as resp:                 # noqa: S310
                payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        items = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(items, list):
            models = [str(x.get("id")) for x in items if isinstance(x, dict) and x.get("id")]
        detail = f"端点可达，列出 {len(models)} 个模型"
    except HTTPError as e:
        if e.code in (404, 405):                                           # 有些网关不提供 /models
            detail = "端点可达（不提供模型清单接口）"
        else:
            return TestResult(False, "fail", f"HTTP {e.code}（GET /models）", hint=_hint_for(e))
    except Exception as e:                                                  # noqa: BLE001 — 探活要把一切异常翻译成人话
        reason = _reason_text(e)
        if _is_dns_failure(reason):
            reason = f"域名解析不到 {_host_of(cfg.base_url)}（{reason}）"
        return TestResult(False, "fail", f"连接失败：{reason}", hint=_hint_for(e))
    if not chat:
        # 不到 1 毫秒也记 1：成功行的「（N ms）」总要有一处，0 会被调用方当成「没有耗时」省掉
        return TestResult(True, "ok", detail, max(1, int((time.monotonic() - t0) * 1000)), models)
    body: dict = {"max_tokens": PROBE_MAX_TOKENS}
    body.update({"model": api_model_name(cfg.model), "messages": [{"role": "user", "content": "ping"}]})
    t1 = time.monotonic()
    try:
        req = Request(_endpoint_url(cfg.base_url, provider, "chat"), data=json.dumps(body).encode(),
                      headers=headers, method="POST")
        with opener.open(req, timeout=timeout) as resp:                     # noqa: S310
            payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        got = _reply_text(payload)
        ms = max(1, int((time.monotonic() - t1) * 1000))
        note = _empty_reply_note(payload) if not got else ""
        return TestResult(True, "ok", f"{detail}；对话回复 {got!r}{note}", ms, models)
    except HTTPError as e:
        return TestResult(False, "fail", f"HTTP {e.code}（POST 对话）", 0, models,
                          _chat_hint(e, cfg, models))
    except Exception as e:                                                  # noqa: BLE001
        return TestResult(False, "fail", f"对话请求失败：{e}", 0, models, _hint_for(e))


def _reply_text(payload: dict) -> str:
    try:
        if isinstance(payload.get("choices"), list) and payload["choices"]:
            msg = payload["choices"][0].get("message") or {}
            return str(msg.get("content") or "")[:40]
        if isinstance(payload.get("content"), list):
            for block in payload["content"]:          # 推理模型的第一个块是 thinking，正文在后面的 text 块
                if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                    return str(block["text"])[:40]
    except (AttributeError, IndexError, TypeError, KeyError):
        pass
    return ""


def _empty_reply_note(payload: dict) -> str:
    """回复为空时说清原因：推理模型先输出思考，探测给的 token 没轮到正文——不是端点故障。"""
    try:
        blocks = payload.get("content") or []
        thinking = any(isinstance(b, dict) and b.get("type") == "thinking" for b in blocks)
        cut = str(payload.get("stop_reason") or "") == "max_tokens"
        choices = payload.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            thinking = thinking or bool(msg.get("reasoning_content"))
            cut = cut or str(choices[0].get("finish_reason") or "") == "length"
    except (AttributeError, TypeError):                                 # noqa: BLE001 — 说明文字不该把探活带崩
        return "（回复为空）"
    if thinking or cut:
        return f"（回复为空：模型先输出思考，探测只给 {PROBE_MAX_TOKENS} 个 token 没轮到正文——不是端点故障）"
    return "（回复为空）"


def render(cfg: LLMConfig) -> str:
    """``quantman model show`` 的文本渲染（不含明文密钥；地址里嵌的凭证同样只留指纹）。"""
    lines = ["模型端点："]
    for label, key in (("provider", "provider"), ("base_url", "base_url"), ("model", "model")):
        val = (mask_url(getattr(cfg, key)) if key == "base_url" else getattr(cfg, key)) or "（未设置）"
        src = cfg.sources.get(key) or ""
        lines.append(f"  {label:<10} {val}" + (f"    ← {src}" if src else ""))
    key = cfg.masked_key() or "（未设置）"
    lines.append(f"  {'api_key':<10} {key}" + (f"    ← {cfg.sources['api_key']}" if cfg.sources.get("api_key") else ""))
    lines.append(f"  {'配置文件':<10} {cfg.config_path or '（无）'}")
    if cfg.fallback:
        lines.append("  ⚠ 没有显式配置：引擎会回落到 ~/.claude/settings.json（那是别的工具的设置，"
                     "换机器/换用户就失效）。建议 `quantman model set` 显式写进 QuantMan 配置。")
    elif not cfg.configured:
        lines.append("  ✗ 未配置模型端点——研究任务会打不出去。"
                     "先跑 `quantman model set --preset <预设> --api-key-stdin`（密钥走标准输入，不进 shell 历史）。")
    return "\n".join(lines)
