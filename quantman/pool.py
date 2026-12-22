"""模型端点池：多个端点按优先级排队，被限流的进冷却，下发时取第一个健康的。

为什么要有它（2026-12-13 实测）：只有一个端点时，网关的「5 小时使用上限」或账户速率限制一打断，研究就得等人——
那次的处置写在一个一次性的队列脚本里（读研究工作区的 stderr 判原因、睡到重置时刻再重发）。长研究要敢放手跑，
这套处置必须是产品的一部分：端点按优先级排队；被 1308（用量上限）/ 1302 / HTTP 429 打断就给这个端点记冷却，
换下一个健康端点接着同一个会话续跑；全都在冷却时等到最早的那个恢复（有上限）。

参照 ARTEX 的 LLM profiles with failover：多个配置按序故障切换。这里不做的：轮换（把不同意图分给不同供应商）——
QuantMan 的瓶颈是额度，不是并行度。

配置（数据根 ``config.yaml``）::

    engines:
      helmopc:                    # 原有的缺省端点，照旧生效（旧配置里的 loadn: 也读）
        provider: …  base_url: …  api_key: …  model: …
      endpoints:                  # 可选：端点池，按 priority 升序
        - {name: main,  provider: openai_compat, base_url: …, api_key: …, model: …, priority: 10}
        - {name: spare, provider: openai_compat, base_url: …, api_key: …, model: …, priority: 20}

没有池时就只有缺省端点一个；容器用环境变量配端点时，它就是那个唯一的端点（名字 ``env``）。
冷却状态落 ``<数据根>/var/endpoint_cooldown.json``，每次冷却追加一行到 ``var/endpoint_events.jsonl``（可审计）。
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .bootstrap import CONFIG_NAME, _write_atomic, config_lock, read_config
from .paths import data_root

COOLDOWN_FILE = "var/endpoint_cooldown.json"
EVENTS_FILE = "var/endpoint_events.jsonl"
RATE_COOLDOWN_S = 600.0            # 1302 / HTTP 429：账户速率限制，十分钟量级
CAP_FALLBACK_S = 5 * 3600.0       # 1308 读不到重置时刻时的缺省冷却
CAP_MARGIN_S = 120.0              # 重置时刻之后多等两分钟，别掐着点再撞一次
MAX_WAIT_S = 5 * 3600.0           # 全部端点都在冷却时最多等多久
ENV_SUFFIX = ("PROVIDER", "BASE_URL", "API_KEY", "MODEL")     # 前缀随引擎那一代（HELMOPC_ / LOADN_）
_CAP_RE = re.compile(r"限额将在\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s*重置")


class PoolError(ValueError):
    """端点池配置不合法。"""


@dataclass(frozen=True)
class Endpoint:
    name: str
    provider: str
    base_url: str
    api_key: str
    model: str
    priority: int = 100
    source: str = "pool"           # pool（config.yaml 的 endpoints）| default（engines.helmopc）| env（环境变量）

    def env(self) -> dict[str, str]:
        """注入研究环境的端点变量：过渡期正式名与旧名镜像各一份（见 quantman/engine.py）。"""
        from .engine import pair

        out: dict[str, str] = {}
        for suffix, value in zip(ENV_SUFFIX, (self.provider, self.base_url, self.api_key, self.model), strict=True):
            out.update(pair(suffix, value))
        return out

    def masked(self) -> dict:
        """给接口与页面看的：密钥只留指纹。"""
        from .llm import mask_key, mask_url

        d = asdict(self)
        d["base_url"] = mask_url(d["base_url"])     # 地址里嵌的口令 / 查询参数里的密钥同样只留指纹
        # 密钥指纹与 ``model show`` / 设置接口是同一个函数（首尾各 4 位，过短的全遮）。此前池里自己拼了一套首尾各 3 位、
        # 短密钥写「已设置」：同一把钥匙在三处显示三种样子（2026-12-22 文档验证 D3-8）。
        d["api_key"] = mask_key(self.api_key)
        return d

    @property
    def identity(self) -> tuple[str, str]:
        return self.base_url.rstrip("/"), self.model


def _cfg_engines(root: Path) -> dict:
    eng = read_config(root, whole=True).get("engines")
    return eng if isinstance(eng, dict) else {}


def _one(raw: object, where: str) -> Endpoint:
    if not isinstance(raw, dict):
        raise PoolError(f"engines.endpoints 的每一项必须是映射（{where}）")
    name = str(raw.get("name") or "").strip()
    fields = {k: str(raw.get(k) or "").strip() for k in ("provider", "base_url", "api_key", "model")}
    if not name:
        raise PoolError(f"engines.endpoints 里有端点没写 name（{where}）")
    bad_dir = any(c in name for c in ("/", "\\", "\x00")) or name in (".", "..")
    if bad_dir:
        raise PoolError(f"端点 name 不能带路径分隔符：{name!r}")
    if not fields["provider"] or not fields["model"]:
        raise PoolError(f"端点 {name!r} 缺 provider 或 model")
    try:
        priority = int(raw.get("priority", 100))
    except (TypeError, ValueError) as e:
        raise PoolError(f"端点 {name!r} 的 priority 不是整数") from e
    return Endpoint(name=name, priority=priority, **fields)


def endpoints(root: Path | None = None, *, base_env: dict[str, str] | None = None) -> list[Endpoint]:
    """端点列表（按 priority 升序、同名稳定）。缺省端点（``engines.helmopc``，旧配置的 ``engines.loadn`` 也读）与池里重复时只留池里那个；
    环境变量配的端点（容器）在既没有池也没有缺省端点时顶上。一个都没有返回空列表。"""
    root = Path(root) if root is not None else data_root()
    eng = _cfg_engines(root)
    out: list[Endpoint] = []
    seen: set[str] = set()
    for i, raw in enumerate(eng.get("endpoints") or []):
        ep = _one(raw, f"第 {i + 1} 项")
        if ep.name in seen:
            raise PoolError(f"端点名重复：{ep.name!r}")
        seen.add(ep.name)
        out.append(ep)
    from .engine import get_env, section

    default = section(eng)
    fields = {k: str(default.get(k) or "").strip() for k in ("provider", "base_url", "api_key", "model")}
    if fields["provider"] and fields["model"]:
        d = Endpoint(name="default", priority=1000, **fields, source="default")
        if not any(x.identity == d.identity for x in out):
            out.append(d)
    if not out:
        env = os.environ if base_env is None else base_env
        vals = {k: get_env(k, env) for k in ENV_SUFFIX}
        if vals["PROVIDER"] and vals["MODEL"]:
            out.append(Endpoint(name="env", priority=2000, provider=vals["PROVIDER"],
                                base_url=vals["BASE_URL"], api_key=vals["API_KEY"],
                                model=vals["MODEL"], source="env"))
    return sorted(out, key=lambda x: (x.priority, x.name))


# ------------------------------------------------------------------ 冷却状态
def cooldown_path(root: Path | None = None) -> Path:
    return (Path(root) if root is not None else data_root()) / COOLDOWN_FILE


def _now(now: float | None = None) -> float:
    return time.time() if now is None else float(now)


def cooldowns(root: Path | None = None, *, now: float | None = None) -> dict[str, float]:
    """还在冷却里的端点 → 恢复时刻（epoch 秒）。过期的条目顺手清掉，文件坏了当空。"""
    p = cooldown_path(root)
    t = _now(now)
    try:
        raw = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}
    live = {str(k): float(v) for k, v in (raw.items() if isinstance(raw, dict) else []) if float(v) > t}
    if isinstance(raw, dict) and len(live) != len(raw):
        _save(p, live)
    return live


def _save(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def mark(root: Path | None, name: str, seconds: float, *, reason: str, now: float | None = None) -> dict:
    """给端点记冷却；同时追加一行事件（谁、为什么、多久、到几点）。"""
    t = _now(now)
    until = t + max(60.0, float(seconds))
    p = cooldown_path(root)
    live = cooldowns(root, now=t)
    live[name] = until
    try:
        _save(p, live)
    except OSError:
        pass                                   # 记不下冷却不影响本次判断，但要说清楚
    ev = p.parent / "endpoint_events.jsonl"
    try:
        ev.parent.mkdir(parents=True, exist_ok=True)
        with ev.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds"),
                                 "endpoint": name, "reason": reason, "seconds": round(until - t),
                                 "until": datetime.fromtimestamp(until).astimezone().isoformat(timespec="seconds")},
                                ensure_ascii=False) + "\n")
    except OSError:
        pass
    return {"endpoint": name, "until": until, "seconds": round(until - t)}


def pick(root: Path | None = None, *, now: float | None = None, exclude: tuple[str, ...] = (),
         base_env: dict[str, str] | None = None) -> Endpoint | None:
    """第一个不在冷却里、也不在排除名单里的端点；没有返回 None。"""
    hot = cooldowns(root, now=now)
    for ep in endpoints(root, base_env=base_env):
        if ep.name in exclude or ep.name in hot:
            continue
        return ep
    return None


def wait_seconds(root: Path | None = None, *, now: float | None = None, cap_s: float = MAX_WAIT_S) -> float:
    """全部端点都在冷却时，离最早恢复还有多少秒（封顶 ``cap_s``）；没有端点或不用等返回 0。"""
    hot = cooldowns(root, now=now)
    names = {x.name for x in endpoints(root)}
    live = [until for name, until in hot.items() if name in names]
    if not live:
        return 0.0
    return max(0.0, min(min(live) - _now(now), cap_s))


def state(root: Path | None = None, *, now: float | None = None) -> list[dict]:
    """端点池现状（给命令行与接口）：每个端点是否可用、还要冷却多少秒。"""
    t = _now(now)
    hot = cooldowns(root, now=t)
    out = []
    for ep in endpoints(root):
        left = max(0, int(hot.get(ep.name, 0) - t))
        out.append({**ep.masked(), "cooling": left > 0, "cooldown_left_s": left})
    return out


# ------------------------------------------------------------------ 限流判定
def read_from(path: Path, offset: int = 0, *, limit: int = 400_000) -> str:
    """读文件 ``offset`` 之后的新内容（只看末尾 ``limit`` 字节）： stderr 是跨轮次追加的，只判本轮新增的部分。"""
    try:
        size = path.stat().st_size
    except OSError:
        return ""
    start = max(int(offset), 0)
    if size <= start:
        return ""
    start = max(start, size - limit)
    try:
        with path.open("rb") as fh:
            fh.seek(start)
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def classify(text: str, *, now: float | None = None) -> tuple[str, float] | None:
    """本轮新增的 stderr 是不是被网关限流打断的；是则返回 (原因, 建议冷却秒数)。

    实测口径（2026-12-13）：``HTTP 429`` 只写在研究工作区的 ``work/stderr.log``，下发日志里没有；
    ``[1308]`` 是「5 小时使用上限」，报错里带重置时刻；``[1302]`` 是账户速率限制。
    """
    if not text:
        return None
    if "[1308]" in text:
        m = _CAP_RE.search(text)
        if m:
            try:
                reset = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").astimezone()
                secs = (reset.timestamp() - _now(now)) + CAP_MARGIN_S
            except ValueError:
                secs = CAP_FALLBACK_S
        else:
            secs = CAP_FALLBACK_S
        return "cap", max(RATE_COOLDOWN_S, min(secs, CAP_FALLBACK_S))
    if "[1302]" in text or "HTTP 429" in text:
        return "rate", RATE_COOLDOWN_S
    return None


def describe(kind: str) -> str:
    return {"cap": "网关用量上限（1308）", "rate": "账户速率限制（1302 / HTTP 429）",
            "degenerate": "模型输出退化（乱码 / 空转收工）"}.get(kind, kind)


# ------------------------------------------------------------------ 写配置（定点改写，保留其余内容与注释）
def _render_endpoints(items: list[dict]) -> list[str]:
    lines = ["  endpoints:"]
    for it in items:
        body = ", ".join(f"{k}: {json.dumps(str(it.get(k) or ''), ensure_ascii=False)}" for k in
                         ("name", "provider", "base_url", "api_key", "model"))
        lines.append(f"    - {{{body}, priority: {int(it.get('priority') or 100)}}}" + "   # 端点池：按 priority 升序")
    return lines


def upsert_endpoints(text: str, items: list[dict]) -> str:
    """把 ``engines.endpoints`` 整块换成 ``items``（空列表 = 删掉这一块）。``engines:`` 节不存在就在文件末尾补一个。

    只动这一块：引擎段（缺省端点）、注释、其余配置原样保留——配置文件是人手维护的，不能被整份重排。
    """
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if re.match(r"^engines:\s*(#.*)?$", ln)), None)
    block = _render_endpoints(items) if items else []
    if start is None:
        tail = [*lines, "", "engines:", *block] if lines else ["engines:", *block]
        return "\n".join(tail) + "\n"
    end = next((j for j in range(start + 1, len(lines))
                if lines[j].strip() and not lines[j].startswith((" ", "\t", "#"))), len(lines))
    # engines: 节内部：找到已有的 endpoints: 子块（缩进 2）连同它下面缩进更深的行
    e0 = next((j for j in range(start + 1, end) if re.match(r"^  endpoints:\s*(#.*)?$", lines[j])), None)
    if e0 is not None:
        e1 = e0 + 1
        while e1 < end and (not lines[e1].strip() or lines[e1].startswith("    ")):
            e1 += 1
        rest_before, rest_after = lines[:e0], lines[e1:]
    elif block:
        # 插在 engines: 节的末尾（其余子键之后），保持节内原有顺序
        k = end
        while k > start + 1 and not lines[k - 1].strip():
            k -= 1
        rest_before, rest_after = lines[:k], lines[k:]
    else:
        return text
    out = [*rest_before, *block, *rest_after]
    return ("\n".join(out) + "\n") if out else ""


_POOL_FIELDS = ("name", "provider", "base_url", "api_key", "model", "priority")
# 端点名会进地址（/llm/endpoints/{name}）与配置文件：只认字母、数字、点、下划线、连字符
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def pool_items(root: Path | None = None) -> list[Endpoint]:
    """池里的端点（``config.yaml`` 的 ``engines.endpoints``），不含缺省端点与环境变量端点。"""
    return [x for x in endpoints(root) if x.source == "pool"]


def _root_of(root: Path | None) -> Path:
    root = Path(root) if root is not None else data_root()
    if not (root / CONFIG_NAME).is_file():
        raise FileNotFoundError(f"{root / CONFIG_NAME} 不存在——先跑 `quantman init` 建数据根")
    return root


def _save_locked(root: Path, items: list[dict]) -> list[Endpoint]:
    """整池替换 ``engines.endpoints``（调用方必须已经拿着 :func:`config_lock`）：先整体校验，有问题一个字都不写；原子写 + 0600。"""
    import stat

    checked = [_one(raw, f"第 {i + 1} 项") for i, raw in enumerate(items)]
    names = [x.name for x in checked]
    if len(names) != len(set(names)):
        dup = sorted({n for n in names if names.count(n) > 1})
        raise PoolError(f"端点名重复：{'、'.join(dup)}")
    text = upsert_endpoints((root / CONFIG_NAME).read_text(encoding="utf-8"),
                            [{**{k: getattr(x, k) for k in _POOL_FIELDS if k != "priority"}, "priority": x.priority}
                             for x in checked])
    _write_atomic(root / CONFIG_NAME, text)
    os.chmod(root / CONFIG_NAME, stat.S_IRUSR | stat.S_IWUSR)      # 0600：里面有密钥
    return checked


def save_endpoints(root: Path | None, items: list[dict]) -> list[Endpoint]:
    """整池替换（调用方自己算好了整份清单）。要「读出整池改一个再写回」的用 :func:`upsert_endpoint` / :func:`remove_endpoint`。"""
    root = _root_of(root)
    with config_lock(root):
        return _save_locked(root, items)


def upsert_endpoint(root: Path | None, item: dict, *, keep_key: bool = True) -> tuple[list[Endpoint], bool]:
    """新增或更新池里的一个端点（按 ``name``）。「读出整池 → 换这一个 → 整池写回」整段在 :func:`config_lock` 里：
    并发新增不丢端点、不写坏文件。没给密钥（空串）且 ``keep_key`` 时，已有同名端点保留原密钥。
    返回 (写入后的整池, 这个名字原来在不在)。"""
    root = _root_of(root)
    name = str(item.get("name") or "")
    if not NAME_RE.match(name):
        raise PoolError(f"端点名只能是英文字母、数字、点、下划线、连字符（字母或数字开头，最长 64 位）：{name!r}")
    with config_lock(root):
        cur = pool_items(root)
        old = next((x for x in cur if x.name == name), None)
        new = dict(item)
        if keep_key and not str(new.get("api_key") or "").strip() and old is not None:
            new["api_key"] = old.api_key
        if new.get("priority") is None:
            # 没给优先级：更新已有端点保留原值（与密钥同口径），新增的才是 100。此前命令行与接口的缺省都是 100——
            # 只想改个模型，--priority 5 设好的顺序也被打回 100（2026-12-22 文档验证 D6-06）。
            new["priority"] = old.priority if old is not None else 100
        items = [new] + [{k: getattr(x, k) for k in _POOL_FIELDS} for x in cur if x.name != name]
        return _save_locked(root, items), old is not None


def remove_endpoint(root: Path | None, name: str) -> tuple[list[Endpoint], bool]:
    """从池里删掉一个端点（整段在 :func:`config_lock` 里）。返回 (删之后的整池, 是不是真删了)。"""
    root = _root_of(root)
    with config_lock(root):
        cur = pool_items(root)
        rest = [x for x in cur if x.name != name]
        if len(rest) == len(cur):
            return cur, False
        return _save_locked(root, [{k: getattr(x, k) for k in _POOL_FIELDS} for x in rest]), True
