"""交易边界严格用例：只读白名单的正例/相邻反例、写语义扫描、MCP 配置守卫的字面量契约。

期望全部为字面量（路径、env 值、理由关键词），不用被测模块常量推导。
"""
from __future__ import annotations

import pytest

from quantman import trade as tr


def _allowed(method, path):
    try:
        tr.guard_http(method, path)
    except tr.TradeBlocked as e:
        return False, str(e)
    return True, ""


def test_get_whitelist_literal_paths_pass():
    for path in ("/api/health", "/api/v1/health", "/api/v1/adapters",
                 "/api/v1/accounts", "/api/v1/accounts/qmt_stock",
                 "/api/v1/accounts/qmt/positions", "/api/v1/accounts/qmt/orders?order_id=42",
                 "/api/v1/accounts/qmt/trades", "/api/v1/accounts/qmt/account",
                 "/api/v1/instruments/qmt_stock", "/api/v1/instruments/qmt_stock/600000.SH",
                 "/api/v1/price/qmt_stock/600000.SH", "/api/v1/quote?codes=600000.SH",
                 "/api/v1/kline?codes=600000.SH&freq=1d", "/api/v1/price?symbol=600000.SH"):
        ok, why = _allowed("GET", path)
        assert ok, f"{path} 不该被拒：{why}"


def test_method_normalization_lower_case_none_and_missing_slash():
    assert _allowed("get", "/api/v1/adapters")[0], "方法大小写要归一"
    assert _allowed(None, "/api/v1/adapters")[0], "缺方法按 GET"
    assert _allowed("GET", "api/v1/adapters")[0], "补上开头的斜杠后是白名单路径"


def test_whitelist_negative_neighbors_fail_closed():
    neighbors = [
        "/api/v1/adapter",                      # 白名单词的前缀兄弟（少个 s）
        "/api/v1/adapters/",                    # 尾斜杠
        "/api/v1/quotes",                       # 复数兄弟
        "/api/v1/account",                      # 单账户路由的兄弟
        "/api/v1/accounts/qmt/positions/42",    # 多一段
        "/api/v1/price/qmt",                    # 缺 symbol
        "/api/v1/price/qmt/600000.SH/candles",  # 多一段
        "/api/v1/instruments/a/b/c",            # 三段
        "/api/healthz",                         # health 的后缀兄弟
        "/api/v2/quote",                        # 版本号不同
        "",                                     # 空路径
        "/api/v1/quote#frag",                   # 片段号不属于查询串
    ]
    for path in neighbors:
        ok, why = _allowed("GET", path)
        assert not ok, f"{path} 是白名单邻居，必须 fail-closed"
        assert "白名单" in why, f"{path} 的拒绝理由要说清是白名单外：{why}"


def test_write_scan_catches_disguises_with_readonly_reason():
    disguised = [("POST", "/api/v1/quote"),
                 ("GET", "/api/v1/accounts/qmt/orders/place"),
                 ("GET", "/api/v1/accounts/x/positions/CANCEL"),
                 ("GET", "/api/v1/adapters/REFRESH"),
                 ("delete", "/api/v1/health"),
                 ("PUT", "/api/v1/quote"),
                 ("PATCH", "/api/v1/quote")]
    for method, path in disguised:
        with pytest.raises(tr.TradeBlocked) as ei:
            tr.guard_http(method, path)
        msg = str(ei.value)
        assert "不提供下单" in msg, f"{method} {path} 的理由要点明只读边界：{msg}"
        assert method.upper() in msg, f"理由要复述被拒的方法与路径：{msg}"


def test_non_get_non_whitelisted_gets_whitelist_reason():
    with pytest.raises(tr.TradeBlocked, match="白名单"):
        tr.guard_http("HEAD", "/api/v1/quote")
    with pytest.raises(tr.TradeBlocked, match="白名单"):
        tr.guard_http("OPTIONS", "/api/v1/quote")


def test_query_string_is_stripped_before_write_scan():
    assert _allowed("GET", "/api/v1/quote?codes=place_order&x=cancel")[0], \
        "查询串里的写语义词不算写路径"


def test_read_success_returns_status_and_json_data(monkeypatch):
    """read() 的成功路径：状态码与 JSON body 原样装进返回值（拨号打桩，不连真服务）。"""
    import json as _json

    payload = {"adapters": [{"id": "qmt"}]}

    class _Resp:
        status = 200

        def read(self):
            return _json.dumps(payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class _Opener:
        def open(self, url, timeout):
            assert url == "http://unit.test/api/v1/adapters", url
            return _Resp()

    monkeypatch.setattr(tr, "build_opener", lambda *a, **k: _Opener())
    assert tr.read("/api/v1/adapters", base_url="http://unit.test") == \
        {"status": 200, "data": payload}


def test_mcp_snippet_literal_shape():
    # 服务脚本必须由调用方给：本仓库不随带 unitrader，缺省值不写任何人的检出目录
    assert tr.mcp_snippet(args=[]) == {"command": "python",
                                      "args": [],
                                      "env": {"UNITRADER_MCP_TRADE": "0"}}
    with pytest.raises(TypeError):
        tr.mcp_snippet()
    custom = tr.mcp_snippet(command="python3.13", args=["/opt/srv.py"])
    assert custom["command"] == "python3.13" and custom["args"] == ["/opt/srv.py"]
    assert custom["env"]["UNITRADER_MCP_TRADE"] == "0"


@pytest.mark.parametrize("value", ["0", "false", "no", "off", ""])
def test_guard_mcp_config_off_values_pass(value):
    cfg = {"mcpServers": {"unitrader": {"command": "python",
                                        "env": {"UNITRADER_MCP_TRADE": value}}}}
    assert tr.guard_mcp_config(cfg) == []


def test_guard_mcp_config_missing_env_or_unrelated_servers_pass():
    assert tr.guard_mcp_config({"mcpServers": {"unitrader": {"command": "python"}}}) == []
    assert tr.guard_mcp_config({"servers": {"other": {"command": "x"},
                                            "broken": "not-a-dict",
                                            "nul": None}}) == []
    assert tr.guard_mcp_config({}) == []
    # 没有配置就别调这道守卫：None 不是 dict，一律 TypeError（此前返回空列表 = 判合规）
    with pytest.raises(TypeError, match="须是 dict"):
        tr.guard_mcp_config(None)


def test_guard_mcp_config_reports_server_name_and_tool():
    on = tr.mcp_snippet(args=[])
    on["env"]["UNITRADER_MCP_TRADE"] = "1"
    problems = tr.guard_mcp_config({"servers": {"unitrader": on}})
    assert len(problems) == 1 and "UNITRADER_MCP_TRADE" in problems[0] and "unitrader" in problems[0]

    sneaky = tr.mcp_snippet(args=[])
    sneaky["args"] = ["/x/server.py", "--enable=cancel_order"]
    problems2 = tr.guard_mcp_config({"mcpServers": {"unitrader": sneaky}})
    assert len(problems2) == 1 and "cancel_order" in problems2[0] and "unitrader" in problems2[0]
