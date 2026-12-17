"""外部工具注册表的用例：形状校验 fail-closed、各类探测的正反路径。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from quantman import tools as t


def _yaml(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "tools.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_real_registry_loads_and_names_are_unique():
    entries = t.load_registry()
    assert [e["name"] for e in entries] == ["finhack", "finhack-server", "panel", "unitrader", "qlib",
                                             "quantlab", "quantlib", "tushare",
                                             "empyrical", "quantstats", "alphalens", "skfolio", "ta-lib"]
    assert entries[0]["required"] is True and all(e.get("required") is False for e in entries[1:])
    assert t.probe(entries[0]).name == "finhack"


@pytest.mark.parametrize("text,needle", [
    ("tools: []\n", "非空列表"),
    ("tools:\n  - {name: a}\n", "type 非法"),
    ("tools:\n  - {name: a, type: plugin}\n  - {name: b, type: cli}\n", "type 非法"),
    ("tools:\n  - {name: a, type: cli}\n  - {name: a, type: http}\n", "重名"),
    ("other: 1\n", "非空列表"),
    ("tools:\n  - {name: a, type: file}\n", "path 或 resolver"),
    ("tools:\n  - {name: a, type: file, path: /x, resolver: panel}\n", "path 或 resolver"),
    ("tools:\n  - {name: a, type: file, resolver: nope}\n", "不认识的 resolver"),
])
def test_malformed_registry_is_rejected(tmp_path, text, needle):
    with pytest.raises(t.RegistryError, match=needle):
        t.load_registry(_yaml(tmp_path, text))


def test_missing_registry_file_is_an_error(tmp_path):
    with pytest.raises(t.RegistryError, match="找不到"):
        t.load_registry(tmp_path / "nope.yaml")


def test_file_probe(tmp_path):
    missing = t.probe({"name": "panel", "type": "file", "path": str(tmp_path / "x.parquet")})
    assert missing.status == "warn" and "不存在" in missing.detail
    real = tmp_path / "y.parquet"
    real.write_bytes(b"0" * 2048)
    ok = t.probe({"name": "panel", "type": "file", "path": str(real)})
    assert ok.status == "ok" and "0.00" in ok.detail


def test_bundled_panel_entry_resolves_from_local_config_and_never_guesses(tmp_path, monkeypatch):
    """随包的 panel 登记不写死路径：按本机配置解析；没配置就明说，不猜任何机器上的位置。"""
    panel = next(e for e in t.load_registry() if e["name"] == "panel")
    assert "path" not in panel and panel["resolver"] == "panel"
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))          # 数据根里没有挂接点
    monkeypatch.delenv("QUANTMAN_PANEL", raising=False)
    off = t.probe(panel)
    assert off.status == "warn" and "未配置" in off.detail and "QUANTMAN_PANEL" in off.detail
    assert "/data/" not in off.detail and "/home/" not in off.detail
    real = tmp_path / "p.parquet"
    real.write_bytes(b"0" * 1024)
    monkeypatch.setenv("QUANTMAN_PANEL", str(real))
    on = t.probe(panel)
    assert on.status == "ok" and str(real) in on.detail


def test_bundled_registry_carries_no_machine_path():
    """随包分发的注册表里不许出现任何人的机器路径（开源项目自检 F-06 的漏网点）。"""
    unitrader = next(e for e in t.load_registry() if e["name"] == "unitrader")
    assert unitrader["args"] == [], "unitrader 的服务脚本路径由使用者自己给"
    for e in t.load_registry():
        assert not re.search(r"/data/|/home/|/root/|/mnt/", json.dumps(e, ensure_ascii=False)), e["name"]
    gone = t.probe(unitrader)
    assert gone.status == "warn" and "MCP 服务脚本" in gone.detail


def test_http_probe_down_is_a_warning_with_fix_hint():
    st = t.probe({"name": "finhack-server", "type": "http", "url": "http://127.0.0.1:9",
                  "probe_path": "/api/vendors"})
    assert st.status == "warn" and "finhack server run" in st.detail


def test_cli_probe_missing_binary_and_failure(tmp_path):
    absent = t.probe({"name": "finhack", "type": "cli", "bin": "/nonexistent/finhack"})
    assert absent.status == "fail" and "未找到" in absent.detail
    failing = tmp_path / "fake"
    failing.write_text("#!/bin/sh\necho boom >&2\nexit 3\n", encoding="utf-8")
    failing.chmod(0o755)
    st = t.probe({"name": "finhack", "type": "cli", "bin": str(failing)})
    assert st.status == "fail" and "退出码 3" in st.detail and "boom" in st.detail


def test_mcp_probe_flags_trading_switch(tmp_path):
    script = tmp_path / "server.py"
    script.write_text("", encoding="utf-8")
    bad = t.probe({"name": "unitrader", "type": "mcp", "command": "python",
                   "args": [str(script)], "env": {"UNITRADER_MCP_TRADE": "1"}})
    assert bad.status == "fail" and "UNITRADER_MCP_TRADE" in bad.detail
    ok = t.probe({"name": "unitrader", "type": "mcp", "command": "python",
                  "args": [str(script)], "env": {"UNITRADER_MCP_TRADE": "0"}})
    assert ok.status == "ok" and "交易工具未开启" in ok.detail
    gone = t.probe({"name": "unitrader", "type": "mcp", "command": "python", "args": []})
    assert gone.status == "warn" and "MCP 服务脚本" in gone.detail


def test_adapter_probe_reports_uninstalled_tool_honestly():
    st = t.probe({"name": "qlib", "type": "adapter", "module": "quantman.adapters.qlib"})
    # 本机没装 qlib → warn（不是 ok，也不是崩）
    assert st.status in ("ok", "warn")
    if st.status == "warn":
        assert "未安装" in st.detail
    missing = t.probe({"name": "x", "type": "adapter", "module": "quantman.adapters.nope"})
    assert missing.status == "fail" and "不存在" in missing.detail


def test_exit_code_only_required_failure_is_fatal():
    def st(status, required):
        return t.ToolStatus("n", "cli", status, required, "r", "", [])
    assert t.exit_code([st("warn", False), st("ok", True)]) == 0
    assert t.exit_code([st("fail", False)]) == 0
    assert t.exit_code([st("fail", True)]) == 1
