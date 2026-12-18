"""引擎扩展（helmopc.ext；曾用名 loadn.ext）工具包的用例：真加载、只读标记、每个工具的拒绝路径。"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from quantman import finhack as fh
from quantman import trade as tr
from quantman.engine import core_ext, tools_base
from quantman.paths import packs_dir

# 经引擎解析取扩展机制与工具基类：helmopc 与只装了旧 loadn 的环境都能跑
_ext = core_ext()
ExtensionAPI, ExtResult, _load_module = _ext.ExtensionAPI, _ext.ExtResult, _ext._load_module
ToolContext = tools_base().ToolContext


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


def test_registers_all_tools_with_readonly_flags(tools):
    lab_tools = {"QuantMarketData", "QuantPricing", "QuantAssetPricing", "QuantPortfolio", "QuantVol", "QuantOptions",
                 "QuantAttribution", "QuantFactor", "QuantPerformance", "QuantSignals"}
    assert set(tools) == {"FinhackCLI", "FinhackAPI", "QuantPanel", "QuantBacktest",
                          "QuantReport", "QuantTrade", "QuantQlib"} | lab_tools
    assert {n: t.read_only for n, t in tools.items()} == {
        "FinhackCLI": False, "FinhackAPI": True, "QuantPanel": False,
        "QuantBacktest": True, "QuantReport": False, "QuantTrade": True, "QuantQlib": False,
        # 数值栈工具都会往研究工作区写 out 文件（期权采集还写数据根），所以不是只读
        **{n: False for n in lab_tools}}
    for name, tool in tools.items():
        assert tool.description and tool.input_schema.get("type") == "object", name
    for name in lab_tools:  # 数值栈工具的参数面统一：action 枚举 + params 对象
        props = tools[name].input_schema["properties"]
        assert set(props["action"]["enum"]) >= {props["action"]["enum"][0]} and props["params"]["type"] == "object", name
        assert tools[name].input_schema["required"] == ["action", "params"], name


def test_tool_data_root_follows_the_engine_data_root(monkeypatch):
    """控制面起引擎时环境是白名单：QUANTMAN_HOME 不在时从 $HELMOPC_HOME 反推，不靠数据根恰好是 ~/.quantman。"""
    mod = _load_module(_ext_path())
    monkeypatch.delenv("QUANTMAN_HOME", raising=False)
    monkeypatch.setenv("HELMOPC_HOME", "/x/qm/engine_home")
    assert mod._root() == Path("/x/qm")
    monkeypatch.setenv("HELMOPC_HOME", "/home/u/.helmopc")
    assert mod._root() == Path.home() / ".quantman", "不是 QuantMan 的引擎数据根就回落到缺省"
    monkeypatch.setenv("QUANTMAN_HOME", "/explicit")
    assert mod._root() == Path("/explicit")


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
    seen: list[tuple] = []

    def boom(*a, **k):
        seen.append(a)
        raise fh.FinhackError("panel 文件不存在")

    # 面板位置显式给：这条用例不靠「这台机器上恰好配了面板」——没配面板时工具会先返回「未配置」，
    # 走不到这里要验的错误路径（干净机器上的持续集成就是这么红的）。
    monkeypatch.setenv("QUANTMAN_PANEL", str(tmp_path / "panel.parquet"))
    monkeypatch.setattr(fh, "panel_info", boom)
    monkeypatch.setattr(fh, "read_backtest_result", boom)
    assert "不存在" in _run(tools["QuantPanel"], {"action": "info"}, tmp_path)
    assert seen and seen[0][0] == str(tmp_path / "panel.parquet"), seen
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


def test_qlib_tool_is_honest_about_missing_interpreter_and_lists_artifacts(tools, tmp_path, monkeypatch):
    import sys

    from quantman.adapters import qlib

    def missing(*a, **k):
        raise FileNotFoundError("未找到 qlib 解释器：设 QLIB_PYTHON 或把 qrun 所在环境加进 PATH")

    monkeypatch.setattr(qlib, "run", missing)
    out = _run(tools["QuantQlib"], {"args": ["qrun", "x.yaml"]}, tmp_path)
    assert out.startswith("[QuantMan]") and "QLIB_PYTHON" in out and "quantman tools doctor" in out

    (tmp_path / "mlruns" / "1" / "abc" / "artifacts").mkdir(parents=True)
    (tmp_path / "mlruns" / "1" / "abc" / "artifacts" / "pred.pkl").write_text("", encoding="utf-8")
    cmd = [sys.executable, "-m", "qlib.cli.run", "x.yaml"]
    monkeypatch.setattr(qlib, "run", lambda a, **k: qlib.QlibResult(0, cmd, 1.5, "训练完成"))
    out = _run(tools["QuantQlib"], {"args": ["qrun", "x.yaml"]}, tmp_path)
    assert "退出码 0" in out and "训练完成" in out and "mlruns/1/abc/artifacts/pred.pkl" in out

    monkeypatch.setattr(qlib, "run", lambda a, **k: qlib.QlibResult(2, cmd[:1], 0.1, "boom"))
    out = _run(tools["QuantQlib"], {"args": ["qrun", "x.yaml"]}, tmp_path)
    assert "退出码 2" in out and "失败" in out and "boom" in out and "产物" not in out


def test_trade_module_has_no_order_function():
    """一期不实现下单：模块里不该出现任何下单入口（没有后门）。"""
    names = [n for n in dir(tr) if not n.startswith("_") and not n.isupper() and callable(getattr(tr, n))]
    assert not [n for n in names if any(k in n.lower() for k in ("order", "cancel", "place", "transfer"))], names
    assert "不提供下单" in tr.ORDERS_NOT_IMPLEMENTED


def test_panel_tool_says_so_when_no_panel_is_configured(tools, monkeypatch, tmp_path):
    """没配面板：工具返回人话，而不是去读某个机器上的示例文件。"""
    from quantman.packs.extensions import quant_tools

    monkeypatch.delenv("QUANTMAN_PANEL", raising=False)
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))       # 数据根里没有挂接点
    assert quant_tools._panel_path() is None
    out = _run(tools["QuantPanel"], {"action": "info"}, tmp_path)   # 真的调工具，不只是看解析函数
    assert "未配置面板" in out and "QUANTMAN_PANEL" in out
    assert "/data/" not in out and "/home/" not in out
    monkeypatch.setenv("QUANTMAN_PANEL", str(tmp_path / "p.parquet"))
    assert quant_tools._panel_path() == str(tmp_path / "p.parquet")


def test_panel_info_requires_an_explicit_path():
    from quantman import finhack as fh

    with pytest.raises(TypeError):
        fh.panel_info()
