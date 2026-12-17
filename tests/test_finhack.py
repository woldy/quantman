"""finhack 调用层的对赌用例：守卫先于执行、运行记录如实、只读接口白名单；另有真实回测与面板的集成例。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from quantman import finhack as fh
from quantman.doctor import resolve_finhack_bin
from quantman.lab.paths import market_root, panel_path


class _CP:
    def __init__(self, rc: int, out: str, err: str) -> None:
        self.returncode, self.stdout, self.stderr = rc, out, err


def test_refuse_reason_blocks_writers_to_shared_market():
    assert "只读挂接" in fh.refuse_reason(["collector", "run", "--vendor=tushare"])
    assert fh.refuse_reason(["kline", "cache"])
    assert fh.refuse_reason(["trader", "run"]) == ""
    assert fh.refuse_reason([]) == ""


def test_run_cli_refuses_before_spawning(tmp_path, monkeypatch):
    (tmp_path / "finhack_project").mkdir()
    (tmp_path / "finhack_project" / ".proj").write_text("")

    def boom(*a, **k):
        raise AssertionError("被拒绝的命令不得起子进程")

    monkeypatch.setattr(fh.subprocess, "run", boom)
    with pytest.raises(fh.FinhackError, match="已拒绝"):
        fh.run_cli(["collector", "run"], root=tmp_path, finhack="/bin/true")
    with pytest.raises(fh.FinhackError, match="已拒绝"):
        fh.run_cli(["kline", "cache"], root=tmp_path, finhack="/bin/true")


def test_run_cli_requires_an_initialised_project(tmp_path):
    with pytest.raises(fh.FinhackError, match="quantman init"):
        fh.run_cli(["check"], root=tmp_path, finhack="/bin/true")


def test_run_cli_records_rule_mode_and_saved_result(tmp_path, monkeypatch):
    (tmp_path / "finhack_project").mkdir()
    (tmp_path / "finhack_project" / ".proj").write_text("")
    seen: dict = {}

    def fake_run(cmd, cwd, env, capture_output, text, timeout, check):
        seen.update(cmd=cmd, env=env, cwd=cwd)
        return _CP(0, "", "…\n回测结果已保存: /p/r.pkl\n")

    monkeypatch.setattr(fh.subprocess, "run", fake_run)
    runs = tmp_path / "ws" / "work" / "finhack_runs"
    res = fh.run_cli(["trader", "run", "--vendor=backtest"], root=tmp_path,
                     finhack="/fake/finhack", runs_dir=runs)
    assert res.returncode == 0 and res.saved_result == "/p/r.pkl"
    assert seen["env"]["FINHACK_RULE_MODE"] == "versioned", "回测默认按当日有效规则版本撮合"
    assert seen["env"]["PYTHONDONTWRITEBYTECODE"] == "1", "finhack 源码树只读：不落字节码缓存"
    assert seen["cwd"] == str(tmp_path / "finhack_project")
    rec = json.loads(Path(res.record).read_text(encoding="utf-8"))
    assert rec["env"]["FINHACK_RULE_MODE"] == "versioned" and rec["saved_result"] == "/p/r.pkl"
    # 显式换口径：不拦，但如实记下——门禁据此裁决
    res2 = fh.run_cli(["trader", "run"], root=tmp_path, finhack="/fake/finhack",
                      env_extra={"FINHACK_RULE_MODE": "anachronistic"}, runs_dir=runs)
    rec2 = json.loads(Path(res2.record).read_text(encoding="utf-8"))
    assert rec2["env"]["FINHACK_RULE_MODE"] == "anachronistic"


def test_run_cli_reports_timeout_as_124(tmp_path, monkeypatch):
    (tmp_path / "finhack_project").mkdir()
    (tmp_path / "finhack_project" / ".proj").write_text("")

    def slow(*a, **k):
        raise fh.subprocess.TimeoutExpired(cmd="finhack", timeout=1, stderr=b"partial", output=None)

    monkeypatch.setattr(fh.subprocess, "run", slow)
    res = fh.run_cli(["trader", "run"], root=tmp_path, finhack="/fake/finhack", timeout=1)
    assert res.returncode == 124 and "超时" in res.stderr_tail


def test_api_get_is_read_only_allowlist():
    for bad in ("/api/run/backtest", "/api/backtest_pkl", "/api/model/delete", "/api/anything"):
        with pytest.raises(fh.FinhackError):
            fh.api_get(bad, base_url="http://127.0.0.1:9")


def test_api_get_unreachable_service_gives_fix_hint():
    with pytest.raises(fh.FinhackError, match="finhack server run"):
        fh.api_get("/api/vendors", base_url="http://127.0.0.1:9")


def test_read_backtest_result_missing_file_is_an_error():
    with pytest.raises(fh.FinhackError, match="不存在"):
        fh.read_backtest_result("/nonexistent/r.pkl", finhack="/bin/true")


def test_panel_slice_rejects_bad_output_format(tmp_path):
    with pytest.raises(fh.FinhackError, match="parquet"):
        fh.panel_slice(tmp_path / "none.parquet", "2024-01-01", "2024-02-01",
                       out=tmp_path / "x.txt", finhack="/bin/true")


# 跳过条件与执行上下文用同一个解析结果（同 tests/e2e/test_acceptance.py）：用例在临时数据根里跑，
# finhack 只登记在真实数据根配置里的机器上，只按全局解析判跳过会是 FAILED 而不是 SKIPPED（实测）。
FH_BIN = resolve_finhack_bin()
MARKET = market_root()          # 本机数据中枢的行情目录（QUANTMAN_MARKET 或数据根里的挂接点）；没有就不跑真实回测


@pytest.mark.skipif(FH_BIN is None, reason="本机没有 finhack")
@pytest.mark.skipif(MARKET is None, reason="本机没有数据中枢的行情目录")
def test_real_backtest_round_trip(tmp_path):
    """真实小样本：自建项目 → buyhold 回测（一个月）→ 读回指标。行情目录只读挂接（显式传入）。"""
    from quantman.bootstrap import init

    init(tmp_path, market_src=MARKET)
    runs = tmp_path / "ws" / "work" / "finhack_runs"
    res = fh.run_cli(
        ["trader", "run", "--vendor=backtest", "market=cn_stock", "start_time=2024-01-02",
         "end_time=2024-01-31", "freq=1d", "strategy=buyhold"],
        root=tmp_path, finhack=FH_BIN, timeout=240, runs_dir=runs)
    assert res.returncode == 0, res.stderr_tail
    assert res.saved_result.endswith(".pkl") and res.record
    data = fh.read_backtest_result(res.saved_result)
    assert data["strategy"] == "buyhold" and data["market"] == "cn_stock"
    for key in ("total_return", "annual_return", "sharpe_ratio", "max_drawdown"):
        assert isinstance(data["indicators"][key], float), key


@pytest.mark.skipif(panel_path() is None, reason="本机没有 panel.parquet（设 QUANTMAN_PANEL 或 quantman init --panel）")
@pytest.mark.skipif(resolve_finhack_bin() is None, reason="本机没有 finhack")
def test_real_panel_info_reads_metadata_only():
    info = fh.panel_info(panel_path())
    assert info["rows"] > 10_000_000, "面板应为千万行量级"
    assert info["columns"] >= 100 and "alpha101" not in info["names_head"][:5]
