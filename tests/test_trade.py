"""交易边界的对赌用例：一期只读——任何写方法与写语义路径都必须被拒，且没有绕过开关。"""
from __future__ import annotations

import pytest

from quantman import trade as tr


def test_get_queries_are_allowed():
    for path in ("/api/v1/adapters", "/api/v1/accounts/qmt/positions",
                 "/api/v1/accounts/qmt/orders?order_id=42", "/api/v1/accounts/qmt/trades",
                 "/api/v1/accounts/qmt/account", "/api/v1/quote?codes=600000.SH",
                 "/api/v1/kline?codes=600000.SH&freq=1d", "/api/v1/price?symbol=600000.SH",
                 "/api/v1/health",
                 # unitrader OpenAPI 里真实的 GET 查询路径
                 "/api/health", "/api/v1/accounts/qmt_stock", "/api/v1/accounts",
                 "/api/v1/instruments/qmt_stock", "/api/v1/instruments/qmt_stock/600000.SH",
                 "/api/v1/price/qmt_stock/600000.SH"):
        tr.guard_http("GET", path)


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/v1/accounts/qmt/orders"),            # 下单
    ("DELETE", "/api/v1/accounts/qmt/orders/42"),       # 撤单
    ("POST", "/api/v1/accounts/qmt/transfer"),          # 划转
    ("GET", "/api/v1/accounts/qmt/orders/place"),       # 用 GET 伪装的写
    ("GET", "/api/v1/accounts/qmt/positions/cancel"),
    ("GET", "/api/v1/accounts/qmt/trade/buy"),
    ("PUT", "/api/v1/health"),
    # 真实接口里的写与触发类端点（含 POST 形式的行情查询——只读通道不放行 POST）
    ("POST", "/api/v1/orders"),
    ("POST", "/api/v1/orders/cancel"),
    ("POST", "/api/v1/adapters/refresh"),
    ("POST", "/api/v1/adapters/refresh-status"),
    ("POST", "/api/v1/kline/qmt_stock"),
    ("POST", "/api/v1/quote/qmt_stock"),
    ("GET", "/api/v1/adapters/refresh"),
])
def test_writes_are_blocked(method, path):
    with pytest.raises(tr.TradeBlocked):
        tr.guard_http(method, path)


def test_unknown_read_path_is_blocked_fail_closed():
    with pytest.raises(tr.TradeBlocked, match="只读白名单"):
        tr.guard_http("GET", "/api/v1/admin/reset")


def test_unreachable_service_is_not_a_permission_problem():
    with pytest.raises(tr.TradeUnavailable):
        tr.read("/api/v1/adapters", base_url="http://127.0.0.1:9", timeout=2)


def _fake_opener(monkeypatch, exc):
    class _Opener:
        def open(self, url, timeout):
            raise exc

    monkeypatch.setattr(tr, "build_opener", lambda *a, **k: _Opener())


def test_timeout_and_http_error_are_not_reported_as_service_down(monkeypatch):
    """实测（2026-12-12 账户快照任务）：未连接的适配器会超时、不支持的查询回 400——服务其实在线。"""
    import io

    _fake_opener(monkeypatch, TimeoutError("timed out"))
    with pytest.raises(tr.TradeUnavailable, match="查询超时"):
        tr.read("/api/v1/accounts/openctp_gj/positions")
    err = tr.HTTPError("http://x/api/v1/accounts/qmt/account", 400, "Bad Request", {}, io.BytesIO(b'{"error":"unsupported"}'))
    _fake_opener(monkeypatch, err)
    with pytest.raises(tr.TradeUnavailable, match=r"HTTP 400.*unsupported"):
        tr.read("/api/v1/accounts/qmt/account")
    _fake_opener(monkeypatch, OSError("Connection refused"))
    with pytest.raises(tr.TradeUnavailable, match="服务不可达"):
        tr.read("/api/v1/adapters")


def test_read_refuses_before_dialing():
    """守卫在拨号之前：写语义路径即使服务不可达，也报「被拒」而不是「不可达」。"""
    with pytest.raises(tr.TradeBlocked):
        tr.read("/api/v1/accounts/x/orders/place", base_url="http://127.0.0.1:9")
    with pytest.raises(tr.TradeBlocked):
        tr.guard_http("POST", "/api/v1/accounts/x/orders")


def test_mcp_snippet_keeps_trading_off():
    snip = tr.mcp_snippet(args=[])
    assert snip["env"][tr.TRADE_ENV_FLAG] == "0"
    assert tr.guard_mcp_config({"mcpServers": {"unitrader": snip}}) == []


def test_mcp_guard_catches_trading_switch_and_tool_names():
    on = tr.mcp_snippet(args=[])
    on["env"][tr.TRADE_ENV_FLAG] = "1"
    problems = tr.guard_mcp_config({"mcpServers": {"unitrader": on}})
    assert any(tr.TRADE_ENV_FLAG in p for p in problems)
    sneaky = tr.mcp_snippet(args=[])
    sneaky["args"] = ["/x/server.py", "--enable=place_order"]
    problems2 = tr.guard_mcp_config({"servers": {"unitrader": sneaky}})
    assert any("place_order" in p for p in problems2)


def test_guard_ignores_unrelated_servers_and_bad_shapes():
    cfg = {"mcpServers": {"other": {"command": "x"}, "broken": "not-a-dict", "nul": None}}
    assert tr.guard_mcp_config(cfg) == []
    assert tr.guard_mcp_config({}) == []


def test_guard_mcp_config_refuses_non_dict_input_instead_of_passing_it():
    """2026-12-22 净室实测（D9-13）：JSON 字符串（忘了 json.loads）带着交易开关进来，守卫此前返回空列表 = 合规。
    非 dict 一律抛 TypeError（None 见下一例：同样抛）。"""
    import json

    text = json.dumps({"mcpServers": {"unitrader": {"command": "python", "args": ["x"],
                                                    "env": {tr.TRADE_ENV_FLAG: "1"}}}})
    assert tr.guard_mcp_config(json.loads(text)), "同一份配置解析成 dict：查得出交易开关"
    for wrong in (text, [], "x", 1, True):
        with pytest.raises(TypeError, match="dict"):
            tr.guard_mcp_config(wrong)


def test_guard_mcp_config_treats_none_like_any_other_non_dict():
    """``guard_mcp_config(None)`` 此前返回空列表（等于判合规）：str / list 都抛 TypeError，None 没理由放行——
    没有配置就别过守卫（或传 ``{}``）（2026-12-22 文档验证 D13-N6）。"""
    with pytest.raises(TypeError, match="dict"):
        tr.guard_mcp_config(None)
    assert tr.guard_mcp_config({}) == []
