"""quantman init：建独立数据根并安装工具包（幂等，可重复执行）。

数据根布局（与本机其他 HelmOPC / loadn 实例完全隔离——控制面读 HELMOPC_WEBUI_HOME，引擎读 HELMOPC_HOME；
过渡期旧名 LOADN_* 镜像同时给）：

    <root>/config.yaml          控制面配置（含白标 frontend_dist 与 quantman: 节）
    <root>/profiles/            角色档案（数据根同名文件覆盖代码根默认值）
    <root>/skills/              平台侧技能库
    <root>/engine_home/         QuantMan 专用引擎数据根（HELMOPC_HOME）：AGENT.md · agents/ · extensions/ · skills/
    <root>/finhack_project/     QuantMan 自建 finhack 项目（策略与回测写这里，不碰 demo_project）
    <root>/research/<ts>/       每次 `quantman research` 的工作区（artifacts/ notes/ work/）

硬规则：不向 finhack-dev 源码树与 demo_project 写任何文件——行情目录只以符号链接只读挂接。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .doctor import DEFAULT_FINHACK_SERVER, _run, resolve_finhack_bin
from .engine import ENGINE
from .paths import (
    DEFAULT_PORT,
    data_root,
    packs_dir,
    web_dist,
)

CONFIG_NAME = "config.yaml"
MANIFEST_NAME = "packs.manifest.json"
FINHACK_CREATE_TIMEOUT_S = 240.0
# 引擎守则：装进引擎数据根的 $HELMOPC_HOME/AGENT.md——引擎把它当「用户级宪法」置顶，任何角色都生效
# （否则引擎会回落到 ~/.claude/CLAUDE.md，那是别的工具的用户宪法，与 QuantMan 无关）
ENGINE_AGENT_SRC = Path("engine") / "AGENT.md"
ENGINE_AGENT_DST = Path("engine_home") / "AGENT.md"
# 引擎的全局权限规则（引擎数据根下的 settings.json）：QuantMan 只往里写自己管理的拒绝规则
ENGINE_SETTINGS_DST = Path("engine_home") / "settings.json"
# config.yaml 的 quantman: 节 → 引擎与工具读的环境变量
CONFIG_ENV_MAP = {
    "finhack_bin": "QUANTMAN_FINHACK_BIN",
    "finhack_server": "QUANTMAN_FINHACK_SERVER",
    "finhack_market_readonly": "QUANTMAN_MARKET_READONLY",
    "panel": "QUANTMAN_PANEL",
}
# 别人的研究目录（agent 不读其脚本与笔记）：环境变量里用 os.pathsep 分隔，启动引擎时翻译成拒绝规则
PRIVATE_DIRS_KEY = "private_dirs"
PRIVATE_DIRS_ENV = "QUANTMAN_PRIVATE_DIRS"
PANEL_LINK = Path("data") / "panel.parquet"                          # 数据根内的只读挂接点

# packs 子目录 → 数据根内的落点
PACK_SUBDIRS = {
    "profiles": "profiles",
    "prompts": "prompts",       # 工作区宪法模板 + 命令行研究的任务书模板
    "skills": "skills",
    "tasks": "tasks",           # 内置的量化投研任务库（quantman task list / run）
    "agents": "engine_home/agents",
    "extensions": "engine_home/extensions",
}
# 引擎只索引自己数据根下的 skills，所以技能在引擎侧再装一份
SKILLS_ENGINE_DIR = "engine_home/skills"

CONFIG_TEMPLATE = """\
# QuantMan 配置（`quantman init` 生成）——由 HelmOPC 控制面读取；编辑后重启生效
# 通用键说明见 HelmOPC 文档 docs/CONFIG.md；`quantman:` 节是 QuantMan 自己的，控制面会忽略
server:
  host: 127.0.0.1          # 远程访问改 0.0.0.0：非回环地址强制要求 token，并把访问域名加入 extra_hosts
  port: {port}
  frontend_dist: "{frontend_dist}"   # 白标缝：显式指定后不回落 HelmOPC 上游界面
engines:
  default: {engine}           # {engine} 是唯一的 agent 引擎（loadn 是它的曾用名；旧配置里的 engines.loadn 仍读）
  {engine}:                   # 模型端点：`quantman model set --preset <预设> --api-key-stdin` 写这一段
    # provider: openai_compat（GLM / DeepSeek / Qwen / OpenAI / Ollama / vLLM）| anthropic（Anthropic 形态）
    # base_url 例：https://open.bigmodel.cn/api/paas/v4 · https://api.deepseek.com/v1 · http://127.0.0.1:11434/v1
    # 也可留空改用环境变量 {env_prefix}PROVIDER / {env_prefix}BASE_URL / {env_prefix}API_KEY / {env_prefix}MODEL（容器部署走这条）
    provider: ""
    base_url: ""
    api_key: ""
    model: ""
    # pass_env: [SSH_AUTH_SOCK, MYAPP_]   # 研究子进程额外透传的环境变量（名字，或以 _ 结尾的前缀）；缺省只给白名单，见 docs/deploy.md
security:
  sandbox: off             # finhack 在宿主环境；要隔离改 bwrap 并为 finhack 目录配 resource_bridges
quantman:
  finhack_bin: "{finhack_bin}"
  finhack_server: "{finhack_server}"
  finhack_market_readonly: "{market_readonly}"   # 只读挂接的行情目录：禁止对其执行 collector / kline cache
  panel: "{panel}"   # A 股面板（只读）：经数据根 data/panel.parquet 挂接，agent 只用 $QUANTMAN_PANEL
  private_dirs: {private_dirs}   # 别人的研究目录：agent 不读其脚本与笔记（引擎拒绝规则，--yolo 也不豁免）
"""

PLACEHOLDER_INDEX = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>QuantMan</title>
<style>
  body{{font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
       background:#0f1115;color:#e6e8ec;display:flex;min-height:100vh;margin:0;align-items:center;justify-content:center}}
  main{{max-width:34rem;padding:2rem;line-height:1.7}}
  code{{background:#1a1d24;padding:.1rem .4rem;border-radius:4px}}
  small{{color:#8b90a0}}
  h1{{margin-top:0}}
</style>
</head>
<body>
<main>
  <h1>QuantMan</h1>
  <p>Dashboard 尚未构建，当前以 API-only 模式运行。<code>quantman doctor</code> 可做环境体检。</p>
  <p><small>powered by HelmOPC</small></p>
</main>
</body>
</html>
"""


@dataclass
class InitReport:
    root: Path
    config_written: bool = False
    config_note: str = ""            # 已存在的配置被定点改了什么（例：前端目录从占位页切到构建产物）
    frontend_dist: str = ""
    packs_installed: int = 0
    packs_unchanged: int = 0
    packs_source: str = ""
    finhack_project: str = ""
    market_mount: str = ""
    panel_mount: str = ""
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            f"数据根        {self.root}",
            f"config.yaml   {self.config_note or ('已写入' if self.config_written else '已存在，未改动')}",
            f"前端目录      {self.frontend_dist}",
            f"packs         安装 {self.packs_installed}，未变 {self.packs_unchanged}"
            + (f"（来源 {self.packs_source}）" if self.packs_source else "（未找到 packs 目录）"),
            f"finhack 项目  {self.finhack_project or '未处理'}",
        ]
        if self.market_mount:
            lines.append(f"行情挂接      {self.market_mount}")
        if self.panel_mount:
            lines.append(f"面板挂接      {self.panel_mount}（只读）")
        # 模型端点是研究能跑起来的前提：init 之后第一件事就是配它
        from .llm import resolve
        cfg = resolve(self.root)
        if not cfg.configured:
            lines.append("模型端点      未配置——研究任务打不出去，先跑：")
            lines.append("              quantman model set --preset deepseek --api-key-stdin")
        elif cfg.fallback:
            lines.append(f"模型端点      沿用 ~/.claude/settings.json（{cfg.base_url}）——"
                         "换机器会失效，建议 `quantman model set` 显式写进配置")
        else:
            lines.append(f"模型端点      {cfg.provider} {cfg.base_url} [{cfg.model}]")
        for w in self.warnings:
            lines.append(f"⚠ {w}")
        return "\n".join(lines)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _install_file(src: Path, dst: Path) -> str:
    """内容相同则不动；不同则覆盖。返回 installed | unchanged。"""
    if dst.exists() and dst.is_file() and _sha(dst) == _sha(src):
        return "unchanged"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return "installed"


def install_packs(root: Path) -> tuple[int, int, str]:
    """把 packs/ 安装进数据根；返回 (安装数, 未变数, 来源)。没有 packs 目录返回 (0, 0, '')。"""
    src_root = packs_dir()
    if src_root is None:
        return 0, 0, ""
    installed = unchanged = 0
    for sub, rel in PACK_SUBDIRS.items():
        s = src_root / sub
        if not s.is_dir():
            continue
        for f in sorted(s.rglob("*")):
            if not f.is_file() or f.name == ".gitkeep":
                continue
            targets = [root / rel / f.relative_to(s)]
            if sub == "skills":
                targets.append(root / SKILLS_ENGINE_DIR / f.relative_to(s))
            for dst in targets:
                if _install_file(f, dst) == "installed":
                    installed += 1
                else:
                    unchanged += 1
    agent_md = src_root / ENGINE_AGENT_SRC
    if agent_md.is_file():
        if _install_file(agent_md, root / ENGINE_AGENT_DST) == "installed":
            installed += 1
        else:
            unchanged += 1
    return installed, unchanged, str(src_root)


def write_manifest(root: Path) -> dict[str, str]:
    """记录已安装文件的 sha256（升级与漂移检查用）。"""
    manifest: dict[str, str] = {}
    for rel in (*PACK_SUBDIRS.values(), SKILLS_ENGINE_DIR):
        d = root / rel
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if f.is_file():
                manifest[str(f.relative_to(root))] = _sha(f)
    agent_md = root / ENGINE_AGENT_DST
    if agent_md.is_file():
        manifest[str(ENGINE_AGENT_DST)] = _sha(agent_md)
    tmp = root / (MANIFEST_NAME + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, root / MANIFEST_NAME)
    return manifest


def read_config(root: Path, *, whole: bool = False) -> dict:
    """读 config.yaml。缺省只返回 ``quantman:`` 节；``whole=True`` 返回整份。
    文件缺失、解析失败、没有该节都返回空字典（不抛）。"""
    cfg = Path(root) / CONFIG_NAME
    if not cfg.is_file():
        return {}
    try:
        import yaml
    except ImportError:  # pragma: no cover — helmopc[webui] 依赖 pyyaml，正常不会缺
        return {}
    try:
        data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    if whole:
        return data if isinstance(data, dict) else {}
    section = data.get("quantman") if isinstance(data, dict) else None
    return section if isinstance(section, dict) else {}


def private_dirs_of(root: Path) -> list[str]:
    """config.yaml 里登记的「别人的研究目录」（去空、保序去重）。"""
    raw = read_config(root).get(PRIVATE_DIRS_KEY) or []
    out: list[str] = []
    for x in (raw if isinstance(raw, list) else [raw]):
        s = str(x).strip()
        if s and s not in out:
            out.append(s)
    return out


def private_dirs_from_env(env: dict[str, str]) -> list[str]:
    return [x.strip() for x in env.get(PRIVATE_DIRS_ENV, "").split(os.pathsep) if x.strip()]


def _fn_escape(s: str) -> str:
    """转义 fnmatch 元字符：路径里的 [ ] * ? 不被当通配。"""
    return s.replace("[", "[[]").replace("]", "[]]").replace("*", "[*]").replace("?", "[?]")


def _path_aliases(d: str) -> list[str]:
    """原样 + 解析符号链接后的别名（同一处数据经两条路径可达时，两个都要拦）。"""
    out = [d]
    try:
        resolved = str(Path(d).resolve())
    except OSError:
        return out
    if resolved != d:
        out.append(resolved)
    return out


# 递归扫描类命令：以「私有目录的上一级」为根的扫描会把私有目录一起扫进去（2026-12-12 实跑见过研究员对私有目录的
# 上一级执行 `grep -rln "panel.parquet" <上一级>` 与 `find <上一级> …`）
_SCAN_WORDS = ("grep", "egrep", "fgrep", "rg", "ag", "find", "tree", "fd", "ls -R", "ls -r", "du ")


def _scan_rules(root: str) -> list[str]:
    """以 root 为目标的递归扫描 → 拒绝。root 后面必须是结尾、空白或引号（不误伤它下面的 finhack 源码目录）。"""
    e = _fn_escape(root.rstrip("/"))
    out: list[str] = []
    for w in _SCAN_WORDS:
        # root 之后只允许：结尾 / 空白 / 引号 / 结尾斜杠——不能是别的字符，否则会误伤它下面的 finhack 源码目录
        for tail in ("", " *", ' *" *', " *' *", ' "', " '", " ", "/"):
            out.append(f"Bash:*{w}* {e}{tail}")
    return out


def deny_rules(private_dirs: list[str]) -> list[str]:
    """「别人的研究目录」→ 引擎拒绝规则（bypass / --yolo 也不豁免）。

    Read / Grep / Glob / Edit / Write 按路径拦；Bash 按「命令里出现该路径」拦；另拦以「私有目录的上一级」
    为根的递归扫描（grep -r / find / rg / tree / ls -R / du）。已知局限：引擎对 Bash 的规则要求每个子命令
    都命中才拒，所以直白的单条读取会被拦，拆成多段、或把路径写进脚本文件的命令拦不住——引擎守则
    （不读别人的研究内容）是第一道约束，这里是第二道。
    """
    rules: list[str] = []
    scan_roots: list[str] = []
    for d in private_dirs:
        if not d.strip():
            continue
        for alias in _path_aliases(d.strip()):
            e = _fn_escape(alias.rstrip("/"))
            for tool in ("Read", "Grep", "Glob", "Edit", "Write", "MultiEdit"):
                rules += [f"{tool}:{e}", f"{tool}:{e}/*"]
            rules.append(f"Bash:*{e}*")
            parent = str(Path(alias).parent)
            if parent not in scan_roots and parent != "/":
                scan_roots.append(parent)
    for root in scan_roots:
        rules += _scan_rules(root)
    return list(dict.fromkeys(rules))


def write_engine_rules(root: Path, private_dirs: list[str]) -> list[str]:
    """把拒绝规则写进引擎的全局 settings.json（引擎数据根下的 ``settings.json``）。

    命令行研究经 ``--disallowedTools`` 下发同一份规则；dashboard 会话由控制面拉起引擎、拿不到那组参数，
    靠这份文件生效。只替换 QuantMan 自己管理的条目（``_quantman.deny``），用户手写的其它规则不动。
    """
    rules = deny_rules(private_dirs)
    path = root / ENGINE_SETTINGS_DST
    data: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            data = loaded if isinstance(loaded, dict) else {}
        except ValueError:
            data = {}
    perms = data.get("permissions")
    perms = perms if isinstance(perms, dict) else {}
    mine = data.get("_quantman")
    managed = set((mine.get("deny") if isinstance(mine, dict) else None) or [])
    keep = [str(r) for r in (perms.get("deny") or []) if str(r) not in managed]
    perms["deny"] = keep + rules
    data["permissions"] = perms
    if rules:
        data["_quantman"] = {"deny": rules}
    else:
        data.pop("_quantman", None)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return rules


def config_overrides(root: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """config.yaml 的 ``quantman:`` 节 → 环境变量增量。

    进程里已经设置的环境变量优先（命令行 / 部署环境的显式配置不被配置文件覆盖）；空值不导出。
    ``base_env`` 缺省取当前进程环境。
    """
    base = os.environ if base_env is None else base_env
    out: dict[str, str] = {}
    for key, env_name in CONFIG_ENV_MAP.items():
        value = read_config(root).get(key)
        if value and str(value).strip() and not base.get(env_name):
            out[env_name] = str(value).strip()
    dirs = private_dirs_of(root)
    if dirs and not base.get(PRIVATE_DIRS_ENV):
        out[PRIVATE_DIRS_ENV] = os.pathsep.join(dirs)
    return out


# config.yaml 的引擎段（engines.helmopc；旧配置的 engines.loadn 也读）→ 引擎环境变量。
# 命令行 research 与 dashboard 必须是同一份配置：控制面起引擎时会自己读这一段（build_env），命令行这条路不读——
# 在这里补齐，否则「改了配置文件，命令行研究还是打不到自己的端点」。进程里已有的同名变量优先
# （正式名或旧名镜像，任一设了就算；容器 / CI 用环境变量显式配置时不被覆盖）。
LLM_ENV_SUFFIX = {"provider": "PROVIDER", "base_url": "BASE_URL", "api_key": "API_KEY", "model": "MODEL",
                  # 研究员派出的单个子代理的上限（秒）：部署级缺省，走引擎的环境变量层——
                  # 任务书 budget.task_timeout_s / 命令行 --task-timeout 给了则以旗标为准（引擎侧旗标优先）。
                  # 控制面那条路同样读这个键（engines.helmopc.task_timeout_s → build_env），两路同一份配置
                  "task_timeout_s": "TASK_TIMEOUT_S"}


def llm_overrides(root: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    from .engine import get_env, pair, section

    base = os.environ if base_env is None else base_env
    sub = section(read_config(root, whole=True).get("engines"))
    out: dict[str, str] = {}
    for key, suffix in LLM_ENV_SUFFIX.items():
        val = str(sub.get(key) or "").strip()
        if val and not get_env(suffix, base):
            out.update(pair(suffix, val))      # 过渡期正式名与旧名镜像各一份：哪一代的引擎都读得到
    return out


_PASS_ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*_?")


def pass_env_of(root: Path) -> tuple[set[str], tuple[str, ...]]:
    """config.yaml ``engines.helmopc.pass_env`` → 研究子进程额外透传的环境变量：``{名字}`` 与 ``(前缀_, …)``。

    研究引擎的环境是白名单（见 :func:`quantman.agent.research_env`）：与本项研究无关的第三方令牌不透传给研究员。
    确实需要的（SSH 代理、内部工具的令牌）在这里点名——名字要合法定义（字母 / 数字 / 下划线，前缀以 ``_`` 结尾），
    写错的直接报错：静默忽略会让人以为透传生效了。
    """
    from .engine import config_key, section

    raw = (section(read_config(root, whole=True).get("engines")).get("pass_env")) or []
    names: set[str] = set()
    prefixes: list[str] = []
    for x in (raw if isinstance(raw, list) else [raw]):
        s = str(x).strip()
        if not _PASS_ENV_RE.fullmatch(s):
            raise ValueError(f"config.yaml 的 engines.{config_key()}.pass_env 里有不合法的项：{x!r}（环境变量名，或以 _ 结尾的前缀）")
        prefixes.append(s) if s.endswith("_") else names.add(s)
    return names, tuple(prefixes)


def resolve_frontend_dist(root: Path) -> Path:
    """有真实构建产物用产物；否则在数据根落占位页。绝不返回上游控制面的界面目录。"""
    real = web_dist()
    if real is not None:
        return real
    dist = root / "web_placeholder"
    dist.mkdir(parents=True, exist_ok=True)
    idx = dist / "index.html"
    if not idx.exists():
        idx.write_text(PLACEHOLDER_INDEX, encoding="utf-8")
    return dist


def _render_config(root: Path, *, port: int, finhack_bin: str | None, finhack_server: str,
                   market_readonly: str, panel: str, private_dirs: list[str]) -> str:
    from .engine import prefix

    return CONFIG_TEMPLATE.format(
        engine=ENGINE, env_prefix=prefix(),
        port=port, frontend_dist=str(resolve_frontend_dist(root)),
        finhack_bin=finhack_bin or "", finhack_server=finhack_server,
        market_readonly=market_readonly, panel=panel,
        private_dirs=repr([str(d) for d in private_dirs]))   # YAML 流序列：['/a', '/b']


def set_config_key(text: str, section: str, key: str, value: str, *, quote: bool = True) -> tuple[str, bool]:
    """把 config.yaml 文本里顶层 ``section:`` 节下 ``key:`` 这一行的值换成 ``value``，别的一个字不动。

    为什么不整份重渲染：配置里有用户自己的东西——模型端点与密钥（``quantman model set`` 写的）、
    远程访问的 host / extra_hosts、sandbox 档位。整份重渲染会把这些静默清空。节找不到就不改、返回 (原文, False)；
    键不存在就插到该节最后一个实义行之后。``quote=False`` 时值原样写（YAML 流序列，如 ``['/a', '/b']``）。
    """
    lines = text.split("\n")
    start: int | None = None
    end = len(lines)
    for i, ln in enumerate(lines):
        if not ln.strip() or ln[0].isspace() or ln.lstrip().startswith("#"):
            continue
        if start is not None:
            end = i
            break
        if ln.split("#", 1)[0].strip().rstrip(":") == section:
            start = i
    if start is None:
        return text, False
    new_val = f'"{value}"' if quote else value
    body = lines[start + 1:end]
    indent = "  "
    for ln in body:
        if ln.strip() and ln[0].isspace():
            indent = ln[: len(ln) - len(ln.lstrip())]
            break
    for k, ln in enumerate(body):
        s = ln.lstrip()
        if not s or s.startswith("#"):
            continue
        m = re.match(rf"{re.escape(key)}\s*:(.*)$", s)
        if not m:
            continue
        cm = re.search(r"\s{2,}#.*$", m.group(1))          # 行尾注释原样保留
        body[k] = f"{indent}{key}: {new_val}" + (cm.group(0) if cm else "")
        return "\n".join(lines[: start + 1] + body + lines[end:]), True
    last = max((k for k, ln in enumerate(body) if ln.strip() and not ln.lstrip().startswith("#")), default=-1)
    body.insert(last + 1, f"{indent}{key}: {new_val}")
    return "\n".join(lines[: start + 1] + body + lines[end:]), True


def _write_atomic(path: Path, text: str) -> None:
    """原子写：先写一个**只属于这次调用**的临时文件再 replace——两个调用同时写同一个文件时不会写进同一个临时文件里
    （以前临时文件名是固定的 ``<名字>.tmp``，并发时两边的内容交织，replace 出去的文件就坏了）。
    临时文件一建出来就只有本人可读（0600）：config.yaml 里有模型密钥，不能有一瞬间是别人也能读的 0644。
    没换成（替换失败、进程被打断）就把临时文件带走，不在数据根里留下带密钥的半成品。"""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident():x}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, stat.S_IRUSR | stat.S_IWUSR)
    except FileExistsError:
        tmp.unlink(missing_ok=True)          # 上一次崩在半路留下的同名临时文件（进程号与线程号被复用才会撞上）
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, stat.S_IRUSR | stat.S_IWUSR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError:                     # 还没有这个文件（或刚被别的调用换掉）：保持 0600
            pass
        else:
            # 已有文件的权限原样带过去：model set 写的是 0600，不能被重写放宽成 0644；用户特意放宽过的（0644）也不替他收紧
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


_CONFIG_WRITE_LOCK = threading.Lock()
CONFIG_LOCK_TIMEOUT_S = 30.0           # 改配置是毫秒级的操作；等这么久还拿不到锁，就是别的操作卡住了或锁被人占着


class ConfigLockBusy(RuntimeError):
    """配置锁在时限内没拿到：别的操作正在改 ``config.yaml``，或锁文件被同机别的进程占着。文件没有改动。"""


@contextmanager
def config_lock(root: Path, *, timeout_s: float | None = None):
    """改 ``config.yaml`` 的统一入口：谁要「读了再写」这份文件，整段都包在这里面。

    两把锁：同一进程里的线程互斥（线程锁）；命令行与界面、两个命令行同时改时跨进程互斥（数据根
    ``var/config.lock`` 上的排他文件锁，文件建成 0600——同机别的用户占不住它）。拿不到就等，最多等 ``timeout_s``
    （缺省 30 秒），超时抛 :class:`ConfigLockBusy`，文件一个字节不动。没有 ``fcntl`` 的平台（Windows）只有线程锁——
    跨进程并发改配置在这类平台上没有防护，如实写在这里。

    为什么要它：端点池的新增 / 删除是「读出整池 → 换一个 → 整池写回」，两个请求同时到时都读到旧池、
    各写各的（丢一个端点），再加上临时文件同名，20 路并发新增会把 config.yaml 写坏、端点全丢
    （全面测试 H2，2026-12-20 实测）。锁必须包住「读—改—写」整段，只锁写入那一步没有用。
    """
    wait = CONFIG_LOCK_TIMEOUT_S if timeout_s is None else timeout_s
    deadline = time.monotonic() + wait
    try:
        import fcntl
    except ImportError:                    # pragma: no cover — Windows：没有文件锁，只有线程锁
        if _wait_thread_lock(deadline):
            try:
                yield
            finally:
                _CONFIG_WRITE_LOCK.release()
        else:
            raise ConfigLockBusy(_lock_busy_message(wait, "(线程锁)")) from None
        return
    root = Path(root)
    (root / "var").mkdir(parents=True, exist_ok=True)
    lock_path = root / "var" / "config.lock"
    if not _wait_thread_lock(deadline):    # 两把锁共用同一个截止时刻：同进程里排在前面的持有人卡住，也不会无限期等
        raise ConfigLockBusy(_lock_busy_message(wait, str(lock_path)))
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, stat.S_IRUSR | stat.S_IWUSR)
        try:
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o600:
                os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)      # 早先建成的锁文件权限偏松：收到只有本人可读写
        except OSError:                     # pragma: no cover — 不是自己的文件：不强行改
            pass
        fh = os.fdopen(fd, "a+", encoding="utf-8")
        try:
            while True:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise ConfigLockBusy(_lock_busy_message(wait, str(lock_path))) from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                fh.close()                # 关掉描述符就释放了文件锁
        except BaseException:
            fh.close()
            raise
    finally:
        _CONFIG_WRITE_LOCK.release()


def _wait_thread_lock(deadline: float) -> bool:
    """拿线程锁，最多拿到截止时刻；拿到了返回 True。"""
    while not _CONFIG_WRITE_LOCK.acquire(timeout=0.05):
        if time.monotonic() >= deadline:
            return False
    return True


def _lock_busy_message(wait: float, where: str) -> str:
    return (f"等了 {wait:g} 秒没拿到配置锁（{where}）：别的操作正在改 config.yaml，或锁被同机别的进程占着"
            "——文件没有改动，稍后再试")


def ensure_config(root: Path, *, port: int = DEFAULT_PORT, finhack_bin: str | None = None,
                  finhack_server: str = DEFAULT_FINHACK_SERVER,
                  market_readonly: str = "", panel: str = "",
                  private_dirs: list[str] | None = None,
                  force: bool = False) -> tuple[bool, str]:
    """写 config.yaml。首次（或 ``--force``）整份生成；已存在的配置**不整份重写**，只按需定点改两项：

    - ``server.frontend_dist``：上次落的是占位页、这次有真实构建产物 → 切过去。净室实测卡在这里：
      按 README「构建前端后重跑 init」做完了，配置仍指着占位页，而 init 还打印着新目录——打开还是占位页；
    - ``quantman.private_dirs``：这次显式给了且与现有不同 → 只换清单（模型端点等别的键原样保留）。

    返回 (是否写入, 本次解析出的前端目录)。读—改—写整段在 :func:`config_lock` 里（界面可能正在改端点池）。
    """
    cfg = root / CONFIG_NAME
    real = web_dist()
    dist = str(resolve_frontend_dist(root))
    with config_lock(root):
        if cfg.exists() and not force:
            edits: list[tuple[str, str, str, bool]] = []
            cur_fe = str((((read_config(root, whole=True).get("server") or {}).get("frontend_dist"))) or "")
            if real is not None and Path(cur_fe).name == "web_placeholder":
                edits.append(("server", "frontend_dist", dist, True))
            if private_dirs is not None and [str(d) for d in private_dirs] != private_dirs_of(root):
                edits.append(("quantman", "private_dirs", repr([str(d) for d in private_dirs]), False))
            if not edits:
                return False, dist
            text = cfg.read_text(encoding="utf-8")
            for sec, key, val, quote in edits:
                text, _ = set_config_key(text, sec, key, val, quote=quote)
            _write_atomic(cfg, text)
            return True, dist
        text = _render_config(root, port=port, finhack_bin=finhack_bin, finhack_server=finhack_server,
                              market_readonly=market_readonly, panel=panel,
                              private_dirs=private_dirs or private_dirs_of(root))
        _write_atomic(cfg, text)
        return True, dist


def mount_panel(root: Path, src: str | Path) -> str:
    """把面板文件以符号链接挂到数据根 ``data/panel.parquet``（只读约定）。返回链接路径；挂不上返回空串。

    挂不上 = 源不存在，或挂接点已被真实文件 / 指向别处的链接占用（一律不动别人的东西）。
    """
    src = Path(src)
    if not src.is_file():
        return ""
    link = root / PANEL_LINK
    if link.is_symlink():
        return str(link) if link.resolve() == src.resolve() else ""
    if link.exists():
        return ""
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(src)
    except OSError:                          # Windows 无符号链接权限 / 文件系统不支持：如实不挂
        return ""
    return str(link)


def mount_market(proj: Path, src: str | Path | None) -> tuple[str, bool]:
    """把行情目录以符号链接只读挂到 finhack 项目的 data/market。返回 (说明, 是否告警)。

    只在目标位置为空时创建链接；已有真实目录/别的链接一律不动并告警（绝不删除别人的数据）。
    没给行情源就不挂（不是告警）：新部署没有数据中枢是常态，行情可以走开源数据。
    """
    if src is None:
        return "未指定行情源，未挂接（要挂：quantman init --finhack-market <目录>）", False
    src = Path(src)
    link = proj / "data" / "market"
    if link.is_symlink():
        if link.resolve() == src.resolve():
            return f"{link} -> {src}", False
        return f"{link} 已是指向别处的符号链接，未改动", True
    if link.exists():
        return f"{link} 已存在真实目录，未改动（只读挂接需要空位）", True
    if not src.is_dir():
        return f"行情源不存在，未挂接：{src}", True
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(src, target_is_directory=True)
    except OSError as e:                     # Windows 无符号链接权限 / 文件系统不支持
        return (f"无法创建符号链接 {link} → {src}（{e}）；Windows 需开发者模式或管理员权限，"
                "或直接用 --finhack-market 指向真实目录"), True
    return f"{link} -> {src}（只读挂接）", False


def ensure_finhack_project(root: Path, finhack_bin: str | None, market_src: str | Path | None,
                           *, skip: bool = False,
                           runner: Callable[..., tuple[int, str]] = _run
                           ) -> tuple[str, str, bool]:
    """自建 finhack 项目（不碰 demo_project）。返回 (项目状态, 行情挂接说明, 是否告警)。"""
    proj = root / "finhack_project"
    if skip:
        return "skipped：--skip-finhack", "", False
    if not finhack_bin:
        return "skipped：未找到 finhack（见 docs/finhack-environment.md）", "", True
    if (proj / ".proj").exists():
        state = "已存在"
    else:
        if proj.exists() and any(proj.iterdir()):
            return f"skipped：{proj} 已存在且不是 finhack 项目", "", True
        rc, out = runner([finhack_bin, "project", "create", "-p", str(proj)],
                        timeout=FINHACK_CREATE_TIMEOUT_S, cwd=str(root))
        if rc != 0:
            return f"failed：退出码 {rc}：{out}", "", True
        state = "created"
    note, warn = mount_market(proj, market_src)
    return state, note, warn


def init(root: Path | None = None, *, port: int = DEFAULT_PORT, finhack_bin: str | None = None,
         finhack_server: str = DEFAULT_FINHACK_SERVER, market_src: str | Path | None = None,
         force: bool = False, skip_finhack: bool = False, panel: str | Path | None = None,
         private_dirs: list[str] | None = None,
         runner: Callable[..., tuple[int, str]] = _run) -> InitReport:
    """建数据根、写配置、装 packs、建 finhack 项目、挂接面板。幂等；问题进 warnings，不静默。

    ``market_src`` / ``panel`` 不传就不挂——不从任何一台机器上的示例路径猜；``private_dirs`` 给了才改配置里的清单。
    """
    root = Path(root) if root is not None else data_root()
    rep = InitReport(root=root)
    for sub in ("var", "profiles", "skills", "engine_home", "research"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    panel_src = Path(panel) if panel else None
    panel_cfg = str(panel_src) if (panel_src is not None and panel_src.is_file()) else ""
    if panel_src is not None and panel_src.is_file():
        mounted = mount_panel(root, panel_src)
        if mounted:
            rep.panel_mount, panel_cfg = mounted, mounted
        else:
            why = ("挂接点已被占用" if (root / PANEL_LINK).exists()
                   else "无法创建符号链接（Windows 需开发者模式或管理员权限）")
            rep.warnings.append(f"面板未挂接（{why}）：配置里仍写源路径 {panel_src}，"
                                "agent 可用 --panel 指定的绝对路径")
    def _fe() -> str:
        return str((((read_config(root, whole=True).get("server") or {}).get("frontend_dist"))) or "")

    fe_before = _fe()
    # 行情源在这台机器上不存在（新部署就没有数据中枢）：配置里不留一个别人机器上的路径，留空。
    # 面板同理（见上：存在才挂）。行情改用 quantman data fetch-open 拉开源数据。
    market_cfg = str(market_src) if market_src and Path(market_src).is_dir() else ""
    try:
        rep.config_written, rep.frontend_dist = ensure_config(
            root, port=port, finhack_bin=finhack_bin, finhack_server=finhack_server,
            market_readonly=market_cfg, panel=panel_cfg, private_dirs=private_dirs, force=force)
    except OSError as e:
        rep.warnings.append(f"config.yaml 写入失败：{e!r}")
    fe_after = _fe()
    if fe_before and fe_after != fe_before:
        rep.config_note = f"已更新（前端目录：{Path(fe_before).name} → {Path(fe_after).name}）"
    elif fe_before and fe_after == fe_before and rep.config_written:
        rep.config_note = "已更新（只改了 private_dirs）"
    # 配置指着一个已经不在的前端目录（换过目录 / 删了构建产物）：如实告警，不替用户改
    if fe_after and not Path(fe_after).is_dir():
        rep.warnings.append(f"配置里的前端目录不存在：{fe_after}——重新构建前端（cd web && npm ci && npm run build）"
                            "后重跑 init，或 quantman init --force 重写配置")
    rep.packs_installed, rep.packs_unchanged, rep.packs_source = install_packs(root)
    if not rep.packs_source:
        rep.warnings.append("未找到 packs/（角色档案、技能、工具包都没装）——这是安装不完整："
                            "pip 安装形态应随包分发，源码检出形态在仓库 quantman/packs/；"
                            "也可用 QUANTMAN_PACKS 指向一份 packs 目录")
    # 前端没构建时 init 会落一个占位页：必须说清楚「这不是 dashboard」，并给出两条拿到真界面的路
    if rep.frontend_dist and Path(rep.frontend_dist).name == "web_placeholder":
        rep.warnings.append("dashboard 未构建，当前是占位页（API 与命令行照常可用）。"
                            "源码检出：cd web && npm ci && npm run build 后重跑 init；"
                            "或用 Docker 镜像（已含构建产物）")
    try:
        write_engine_rules(root, private_dirs_of(root))
    except OSError as e:
        rep.warnings.append(f"引擎拒绝规则写入失败：{e!r}")
    try:
        write_manifest(root)
    except OSError as e:
        rep.warnings.append(f"{MANIFEST_NAME} 写入失败：{e!r}")
    # 没显式给 finhack：先按常规解析；再退到这个数据根配置里上次写的路径（幂等重跑不必每次带 --finhack-bin）
    resolved = finhack_bin or resolve_finhack_bin() or str(read_config(root).get("finhack_bin") or "").strip() or None
    state, note, warn = ensure_finhack_project(
        root, resolved, market_src, skip=skip_finhack, runner=runner)
    rep.finhack_project, rep.market_mount = state, note
    if warn:
        rep.warnings.append(state if not note else f"{state}；{note}")
    return rep
