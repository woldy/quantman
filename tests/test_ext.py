"""loadn.ext 工具包的用例：真加载、只读标记、每个工具的拒绝路径。"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from loadn.core.ext import ExtensionAPI, ExtResult, _load_module
from loadn.tools.base import ToolContext

from quantman import finhack as fh
from quantman import trade as tr
from quantman.paths import packs_dir


def _ext_path() -> Path:
    root = packs_dir()
    assert root is not None
    return root / "extensions" / "quant_tools.py"


@pytest.fixture(scope="module")
def tools() -> dict:
    mod = _load_module(_ext_path())
    api = ExtensionAPI("quant_tools", ExtResult())
    mod.load(api)
    return api._result.tools


def _run(tool, args: dict, cwd: Path) -> str:
    return asyncio.run(tool.execute(args, ToolContext(cwd=cwd)))


def test_registers_six_tools_with_readonly_flags(tools):
    assert set(tools) == {"FinhackCLI", "FinhackAPI", "QuantPanel", "QuantBacktest",
                          "QuantReport", "QuantTrade"}
    assert {n: t.read_only for n, t in tools.items()} == {
        "FinhackCLI": False, "FinhackAPI": True, "QuantPanel": False,
        "QuantBacktest": True, "QuantReport": False, "QuantTrade": True}
    for name, tool in tools.items():
        assert tool.description and tool.input_schema.get("type") == "object", name


def test_finhack_cli_reports_saved_result_and_record(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(fh, "run_cli", lambda a, **k: fh.CliResult(
        0, ["finhack", "trader", "run"], "/p", {"FINHACK_RULE_MODE": "versioned"}, 1.2,
        saved_result="/r.pkl", record="/rec.json", stderr_tail="done"))
    out = _run(tools["FinhackCLI"], {"args": ["trader", "run"]}, tmp_path)
    assert "退出码 0" in out and "/r.pkl" in out and "/rec.json" in out and "done" in out


def test_finhack_cli_refusal_comes_back_as_text(tools, tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise fh.FinhackError("已拒绝执行 finhack collector run：只读挂接")
    monkeypatch.setattr(fh, "run_cli", refuse)
    out = _run(tools["FinhackCLI"], {"args": ["collector", "run"]}, tmp_path)
    assert out.startswith("[QuantMan]") and "已拒绝" in out and "quantman doctor" in out


def test_finhack_cli_warns_on_non_versioned_rule_mode(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(fh, "run_cli", lambda a, **k: fh.CliResult(
        0, ["finhack"], "/p", {"FINHACK_RULE_MODE": "anachronistic"}, 0.1))
    out = _run(tools["FinhackCLI"], {"args": ["trader", "run"], "rule_mode": "anachronistic"}, tmp_path)
    assert "门禁会判不通过" in out


def test_finhack_cli_failure_is_visible(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(fh, "run_cli", lambda a, **k: fh.CliResult(3, ["finhack"], "/p", {}, 0.1))
    out = _run(tools["FinhackCLI"], {"args": ["factor", "init"]}, tmp_path)
    assert "退出码 3" in out and "失败" in out


def test_finhack_api_uses_the_read_only_layer(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(fh, "api_get", lambda p, base_url: {"path": p, "base": base_url})
    out = _run(tools["FinhackAPI"], {"path": "/api/vendors"}, tmp_path)
    assert '"path": "/api/vendors"' in out and "127.0.0.1:5000" in out


def test_panel_and_backtest_errors_are_returned_not_raised(tools, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise fh.FinhackError("panel 文件不存在")
    monkeypatch.setattr(fh, "panel_info", boom)
    monkeypatch.setattr(fh, "read_backtest_result", boom)
    assert "不存在" in _run(tools["QuantPanel"], {"action": "info"}, tmp_path)
    assert "不存在" in _run(tools["QuantBacktest"], {"pkl_path": "/x.pkl"}, tmp_path)


def test_backtest_tool_returns_indicators(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(fh, "read_backtest_result",
                        lambda p, finhack=None: {"indicators": {"total_return": 0.01}, "strategy": "buyhold"})
    out = _run(tools["QuantBacktest"], {"pkl_path": "/x.pkl"}, tmp_path)
    assert '"total_return": 0.01' in out and '"buyhold"' in out


def test_trade_tool_refuses_orders(tools, tmp_path):
    out = _run(tools["QuantTrade"], {"path": "/api/v1/accounts/x/orders/place"}, tmp_path)
    assert out.startswith("[QuantMan]") and "不提供下单" in out


def test_report_tool_exports_html(tools, tmp_path):
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "report.md").write_text("# 研报\n\n总收益 0.0443%\n", encoding="utf-8")
    out = _run(tools["QuantReport"], {"markdown_path": "artifacts/report.md", "formats": ["html"]}, tmp_path)
    assert ".html" in out and (tmp_path / "artifacts" / "report.html").exists()


def test_report_tool_missing_file_is_an_error(tools, tmp_path):
    out = _run(tools["QuantReport"], {"markdown_path": "artifacts/none.md"}, tmp_path)
    assert "不存在" in out


def test_trade_module_has_no_order_function():
    """一期不实现下单：模块里不该出现任何下单入口（没有后门）。"""
    names = [n for n in dir(tr) if not n.startswith("_") and not n.isupper() and callable(getattr(tr, n))]
    assert not [n for n in names if any(k in n.lower() for k in ("order", "cancel", "place", "transfer"))], names
    assert "不提供下单" in tr.ORDERS_NOT_IMPLEMENTED
