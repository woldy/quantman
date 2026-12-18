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
3. **验证**（:func:`test_endpoint`）：真打一次端点——先 ``GET /models``（零 token），再发一条
   ``max_tokens=4`` 的对话；把 401 / 404 / 连接拒绝 / 超时翻译成人话。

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
from urllib.request import Request, build_opener

from .bootstrap import CONFIG_NAME, read_config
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

    def masked_key(self) -> str:
        return mask_key(self.api_key)

    def to_dict(self) -> dict:
        return {"provider": self.provider, "base_url": self.base_url, "model": self.model,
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


def mask_key(key: str) -> str:
    """密钥指纹：只露首尾各 4 位；短密钥一律全遮。"""
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 12:
        return "*" * 8
    return f"{k[:4]}…{k[-4:]}"


def _norm_provider(p: str | None) -> str:
    s = (p or "").strip().lower()
    if s in PROVIDER_ALIASES:
        return PROVIDER_ALIASES[s]
    s = s.replace("-", "_")
    return PROVIDER_ALIASES.get(s, s)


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
def _render_block(provider: str, base_url: str, api_key: str, model: str, p: str = "HELMOPC_") -> list[str]:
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


def _keep_other_keys(lines: list[str], sub: int, sub_end: int) -> list[str]:
    """引擎段里端点四个字段与注释以外的行原样留下（task_timeout_s、pass_env、bin……）。

    此前整段替换会把它们一并删掉——一次 ``quantman model set --model x`` 就把部署级配置清空（v0.1.0 的缺陷）。
    """
    kept: list[str] = []
    for ln in lines[sub + 1:sub_end]:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        m = _KEY_RE.match(ln)
        if m and _indent(ln) == 4 and m.group(2) in _ENDPOINT_KEYS:
            continue
        kept.append(ln)
    return kept


def upsert_engine_section(text: str, *, provider: str, base_url: str, api_key: str, model: str,
                          engine: str | None = None) -> str:
    """定点改写 YAML 里的引擎段（``engines.helmopc``），**保留其余内容与注释**。

    三种情形都要正确：①没有 ``engines:`` 段（追加）；②有段没有 ``helmopc:``（插入）；
    ③有 ``helmopc:``（只换端点四个字段，段里别的键原样保留）。只认两个空格缩进——``quantman init`` 的模板就是这个形态，
    用户手工改成别的缩进时宁可报错也不静默写坏配置。

    旧配置（v0.1.0 写的是 ``engines.loadn``）：没有新节而有旧节时，这一步把旧节的键名换成新名（行尾注释留着）、
    ``default: loadn`` 同步改成新名——搬一次之后文件里就只有新名字；新旧两节都有时只动新节。
    """
    from .engine import config_key, legacy_config_key, prefix

    key, old_key, p = config_key(engine), legacy_config_key(engine), prefix(engine)
    lines = text.splitlines()
    body = _render_block(provider, base_url, api_key, model, p)
    idx = next((i for i, ln in enumerate(lines) if re.match(r"^engines:\s*(#.*)?$", ln)), None)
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
    sub = _engine_sub(lines, idx, end, key)
    legacy = None if old_key == key else _engine_sub(lines, idx, end, old_key)
    if sub is None and legacy is not None:
        # 旧节搬成新节：键名那一行换成新名（行尾注释留着）
        stripped = lines[legacy].lstrip()
        after = stripped[stripped.index(":") + 1:] if ":" in stripped else ""
        lines[legacy] = f"  {key}:{after}"
        sub = legacy
    if old_key != key:
        # 引擎缺省那一行还写着旧名时同步改（两代引擎的配置键不同；控制面自己也认旧名，这里只是不让文件里留两套）
        for j in range(idx + 1, end):
            if re.match(rf"^ {{2}}default:\s*{re.escape(old_key)}\s*(#.*)?$", lines[j]):
                lines[j] = lines[j].replace(f"default: {old_key}", f"default: {key}", 1)
                break
    if sub is None:
        out = lines[:end] + [f"  {key}:", *body] + lines[end:]
        return "\n".join(out) + "\n"
    sub_end = _sub_end(lines, sub, end)
    out = lines[:sub + 1] + body + _keep_other_keys(lines, sub, sub_end) + lines[sub_end:]
    return "\n".join(out) + "\n"


upsert_engines_loadn = upsert_engine_section   # 旧名（v0.1.0 的调用方）


def set_config(root: Path | None = None, *, provider: str | None = None, base_url: str | None = None,
               api_key: str | None = None, model: str | None = None,
               keep_existing: bool = True) -> LLMConfig:
    """把端点写进 ``config.yaml``（原子写 + 0600）。没传的项（``None``）保留原值。

    传空串 ``""`` 表示显式清空——``None`` 与 ``""`` 语义不同。回落到 ``~/.claude/settings.json``
    的那部分值不算「原值」，不会被写进 QuantMan 的配置文件。
    """
    root = Path(root) if root is not None else data_root()
    cfg_path = root / CONFIG_NAME
    if not cfg_path.is_file():
        raise FileNotFoundError(f"{cfg_path} 不存在——先跑 `quantman init` 建数据根")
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
    text = upsert_engine_section(cfg_path.read_text(encoding="utf-8"), **merged)
    tmp = cfg_path.with_name(cfg_path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)          # 0600：里面有密钥
    os.replace(tmp, cfg_path)
    return resolve(root, environ={})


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


def _hint_for(err: Exception) -> str:
    if isinstance(err, HTTPError):
        if err.code in (401, 403):
            return "密钥无效或无权限：检查 api_key（注意不要带前缀、不要有多余空格）"
        if err.code == 400:
            return "请求体不被接受：常见是模型名不对（网关列出的模型里没有它），或该模型不支持对话"
        if err.code == 404:
            return "地址不对：OpenAI 兼容网关一般以 /v1 结尾（如 https://api.deepseek.com/v1）；Anthropic 形态不要带 /v1"
        if err.code == 429:
            return "限流或余额不足：检查账户额度与速率限制"
        if err.code >= 500:
            return "网关侧错误（5xx）：稍后重试，或换一个模型"
        return f"HTTP {err.code}"
    if isinstance(err, URLError):
        r = getattr(err, "reason", "")
        if "refused" in str(r).lower():
            return "连接被拒绝：服务没启动，或地址/端口写错（本地 Ollama 默认 11434、vLLM 默认 8000）"
        if "timed out" in str(r).lower():
            return "连接超时：网络不通、需要代理，或端点地址写错"
        if "ssl" in str(r).lower():
            return "TLS 失败：检查证书/代理（公司网关常需要 HTTPS_PROXY）"
        return f"无法连接：{r}"
    if isinstance(err, TimeoutError):
        return "连接超时：网络不通或端点地址写错"
    return ""


def test_endpoint(cfg: LLMConfig | None = None, *, timeout: float = TEST_TIMEOUT_S,
                  chat: bool = True) -> TestResult:
    """真打一次端点。先 ``GET /models``（零 token，能列出模型），再发一条极短对话确认可推理。"""
    cfg = cfg or resolve()
    if not (cfg.base_url or cfg.model or cfg.provider or cfg.api_key):
        return TestResult(False, "fail", "没有配置模型端点",
                          hint="quantman model set --preset deepseek --api-key <你的key>（或 --api-key-stdin）")
    if not cfg.base_url:
        return TestResult(False, "fail", "base_url 为空", hint="quantman model set --base-url https://…/v1")
    if not cfg.model:
        return TestResult(False, "fail", "model 为空", hint="quantman model set --model <模型名>")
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
        return TestResult(False, "fail", f"连接失败：{e}", hint=_hint_for(e))
    if not chat:
        return TestResult(True, "ok", detail, int((time.monotonic() - t0) * 1000), models)
    body: dict = {"max_tokens": 4}
    body.update({"model": api_model_name(cfg.model), "messages": [{"role": "user", "content": "ping"}]})
    t1 = time.monotonic()
    try:
        req = Request(_endpoint_url(cfg.base_url, provider, "chat"), data=json.dumps(body).encode(),
                      headers=headers, method="POST")
        with opener.open(req, timeout=timeout) as resp:                     # noqa: S310
            payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        got = _reply_text(payload)
        ms = int((time.monotonic() - t1) * 1000)
        note = _empty_reply_note(payload) if not got else ""
        return TestResult(True, "ok", f"{detail}；对话 {ms} ms，回复 {got!r}{note}", ms, models)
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
    """回复为空时说清原因：推理模型先输出思考，探测用的 4 个 token 没轮到正文——不是端点故障。"""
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
        return "（回复为空：模型先输出思考，探测用的 4 个 token 没轮到正文——不是端点故障）"
    return "（回复为空）"


def render(cfg: LLMConfig) -> str:
    """``quantman model show`` 的文本渲染（不含明文密钥）。"""
    lines = ["模型端点："]
    for label, key in (("provider", "provider"), ("base_url", "base_url"), ("model", "model")):
        val = getattr(cfg, key) or "（未设置）"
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
                     "先跑 `quantman model set --preset <预设> --api-key <密钥>`。")
    return "\n".join(lines)
