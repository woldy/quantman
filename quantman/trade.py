"""交易边界（一期只读）：行情与持仓查询以外的交易能力不在范围内。

两层防线，都是确定性代码、默认 fail-closed：

1. **HTTP 只读通道** ``read()``：只放行 GET 且只放行查询路径；下单、撤单、划转等写路径与方法一律拒绝。
2. **MCP 配置守卫** ``guard_mcp_config()``：QuantMan 给会话挂 unitrader 的 MCP 服务时，配置里不得开启
   交易工具（环境变量 ``UNITRADER_MCP_TRADE=1`` 会让 unitrader 的 MCP 服务注册 place_order /
   cancel_order），也不得把这些工具名写进放行清单。

下单类工具本期**不实现**；将来若要开放，必须走 loadn 的审批确认码门且默认关闭——这里没有后门。
"""
from __future__ import annotations

import json
import re
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

ORDERS_NOT_IMPLEMENTED = (
    "QuantMan 一期只做只读查询（行情、账户、持仓、委托、成交），不提供下单/撤单/划转；"
    "该能力未实现，且没有绕过开关。")

DEFAULT_BASE = "http://127.0.0.1:8000"
HTTP_TIMEOUT_S = 15.0
# 只读路径：均为查询语义。按 unitrader 的 OpenAPI 核对过的 GET 查询：
#   /api/health · /api/v1/adapters · /api/v1/accounts/{adapter_id}（资金）及其 /positions /orders /trades ·
#   /api/v1/instruments/{adapter_id}[/{symbol}] · /api/v1/price/{adapter_id}/{symbol}
# 真实接口的 kline / quote 是 POST——只读通道不放行任何 POST（查行情用 price 端点或 MCP 工具）。
READ_PATH_RE = re.compile(
    r"^(?:/api/health"
    r"|/api/v1/(?:adapters"
    r"|accounts(?:/[^/]+(?:/(?:positions|orders|trades|account))?)?"
    r"|instruments(?:/[^/]+(?:/[^/]+)?)?"
    r"|price/[^/]+/[^/]+"
    r"|quote|kline|price|health))(\?[^#]*)?$")
# 写语义：命中即拒绝（即使将来有人把它加进只读表）。GET …/orders 是查询，不算写。
WRITE_PATH_RE = re.compile(r"place|cancel|transfer|submit|refresh|close_position|/trade/(buy|sell)",
                           re.IGNORECASE)
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
TRADE_ENV_FLAG = "UNITRADER_MCP_TRADE"
TRADE_TOOL_NAMES = ("place_order", "cancel_order")


class TradeBlocked(PermissionError):
    """交易写操作被拒绝（只读边界）。"""


class TradeUnavailable(RuntimeError):
    """只读查询失败（服务不可达或返回异常）。"""


def guard_http(method: str, path: str) -> None:
    """交易请求的统一闸门：非 GET 或写语义路径 → TradeBlocked。"""
    m = (method or "GET").upper()
    p = "/" + path.lstrip("/")
    bare = p.split("?", 1)[0]
    if m in WRITE_METHODS or WRITE_PATH_RE.search(bare):
        raise TradeBlocked(f"{ORDERS_NOT_IMPLEMENTED}（拒绝 {m} {p}）")
    if m != "GET" or not READ_PATH_RE.match(bare):
        raise TradeBlocked(f"不在只读白名单内：{m} {p}")


def read(path: str, *, base_url: str = DEFAULT_BASE, timeout: float = HTTP_TIMEOUT_S) -> dict:
    """只读查询（行情/账户/持仓/委托/成交）。本机服务不走系统代理。"""
    guard_http("GET", path)
    base = base_url.rstrip("/")
    try:
        with build_opener(ProxyHandler({})).open(base + path, timeout=timeout) as resp:
            return {"status": resp.status, "data": json.loads(resp.read().decode("utf-8", "replace"))}
    except HTTPError as e:
        # 服务是通的，是这一笔查询被拒（参数不对、适配器不支持该查询）——别误报成「服务不可达」
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:200]
        except OSError:
            pass
        raise TradeUnavailable(f"unitrader 接口返回 HTTP {e.code}（GET {path}）：{body or e.reason}") from e
    except TimeoutError as e:
        # 实测：未连接的适配器（如 openctp_gj）会挂到超时——服务在，是那个适配器不应答
        raise TradeUnavailable(
            f"unitrader 查询超时（>{timeout:.0f}s，GET {path}）：该适配器可能未连接或其网关无响应") from e
    except OSError as e:
        raise TradeUnavailable(f"unitrader 服务不可达（{base}）：{e}") from e
    except ValueError as e:
        raise TradeUnavailable(f"unitrader 接口返回的不是 JSON：{e}") from e


def mcp_snippet(*, args: list[str], command: str = "python") -> dict:
    """给 loadn 会话用的 unitrader MCP 声明（.mcp.json 的 mcpServers 条目）；不开启交易工具。

    ``args`` 必须由调用方给出（指向使用者自己部署里的服务脚本）——本仓库不随带 unitrader，也不写死任何人的检出目录。
    """
    return {"command": command,
            "args": list(args),
            "env": {TRADE_ENV_FLAG: "0"}}


def guard_mcp_config(config: dict) -> list[str]:
    """检查一份 .mcp.json（或 mcp.servers 配置）：返回违规说明列表，空列表 = 合规。

    违规：任一 server 的 env 开启了交易开关；或配置里出现交易工具名被显式放行/引用。
    ``config`` 须是解析后的对象（dict）：没有配置就别调这道守卫（或传 ``{}``）。不是 dict 的一律抛 ``TypeError``，
    不静默放行——``None`` 此前返回空列表（等于判合规，2026-12-22 文档验证 D13-N6）；JSON 字符串（忘了 ``json.loads``、
    带着交易开关进来）同理。
    """
    if not isinstance(config, dict):
        raise TypeError(f"MCP 配置须是 dict（.mcp.json 解析后的对象），收到 {type(config).__name__}"
                        "——JSON 字符串先 json.loads 再传；没有配置就别调这道守卫")
    problems: list[str] = []
    servers = config.get("mcpServers") or config.get("servers") or {}
    for name, spec in servers.items():
        if not isinstance(spec, dict):
            continue
        env = spec.get("env") or {}
        if str(env.get(TRADE_ENV_FLAG, "0")).strip() in ("1", "true", "yes", "on"):
            problems.append(f"MCP server {name!r} 的 env 开启了 {TRADE_ENV_FLAG}（会注册下单/撤单工具）")
        blob = json.dumps(spec, ensure_ascii=False)
        for tool in TRADE_TOOL_NAMES:
            if tool in blob:
                problems.append(f"MCP server {name!r} 的配置引用了交易工具 {tool}")
    return problems
