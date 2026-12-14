"""doctor 的对赌用例：每个判定门至少一个「不该通过」的反向用例。真实环境零 token。"""
from __future__ import annotations

import loadn_webui

from quantman import doctor
from quantman.doctor import Probe, exit_code, probe_loadn_seams, render_json


def test_exit_code_only_required_fail_is_fatal():
    assert exit_code([Probe("a", "fail", True, "x")]) == 1
    assert exit_code([Probe("a", "warn", False, "x"), Probe("b", "ok", True, "y")]) == 0
    # 可选项失败不算致命
    assert exit_code([Probe("a", "fail", False, "x")]) == 0
    assert exit_code([]) == 0


def test_run_missing_binary_is_127_not_exception():
    rc, out = doctor._run(["/nonexistent/quantman-probe/bin"])
    assert rc == 127
    assert "找不到" in out


def test_finhack_explicit_missing_bin_fails_with_hint():
    p = doctor.probe_finhack("/nonexistent/finhack")
    assert p.status == "fail" and p.required
    assert "finhack" in p.hint


def test_finhack_resolve_prefers_explicit_then_path(monkeypatch):
    assert doctor.resolve_finhack_bin("/x/finhack") == "/x/finhack"
    monkeypatch.setattr(doctor, "FINHACK_BIN_CANDIDATES", ())
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert doctor.resolve_finhack_bin() == "/usr/bin/finhack"
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    assert doctor.resolve_finhack_bin() is None


def test_seams_present_in_installed_loadn():
    """开发与 CI 环境的依赖本身应带两条缝（commit 2b585c8 起）。"""
    p = probe_loadn_seams()
    assert p.status == "ok", p.detail


def _fake_pkg(tmp_path, app_src: str, cfg_src: str):
    pkg = tmp_path / "loadn_webui"
    (pkg / "api").mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "api" / "app.py").write_text(app_src, encoding="utf-8")
    (pkg / "config.py").write_text(cfg_src, encoding="utf-8")
    return pkg


def test_seams_absent_when_neither_mark_exists(tmp_path, monkeypatch):
    pkg = _fake_pkg(tmp_path, "app = None\n", "class ServerConfig:\n    host = '127.0.0.1'\n")
    monkeypatch.setattr(loadn_webui, "__file__", str(pkg / "__init__.py"))
    p = probe_loadn_seams()
    assert p.status == "fail" and p.required
    assert "loadn.webui.routers" in p.detail and "server.frontend_dist" in p.detail
    assert "2b585c8" in p.hint


def test_seams_half_present_reports_only_the_missing_one(tmp_path, monkeypatch):
    """守卫是「与」：只有路由缝时必须仍然判失败，且只点名缺的那一条。"""
    pkg = _fake_pkg(
        tmp_path,
        f'{doctor.SEAM_ROUTERS_MARK}\n{doctor.SEAM_ROUTER_LOADER_MARK}(): ...\n',
        "class ServerConfig:\n    host = '127.0.0.1'\n")
    monkeypatch.setattr(loadn_webui, "__file__", str(pkg / "__init__.py"))
    p = probe_loadn_seams()
    assert p.status == "fail"
    assert "server.frontend_dist" in p.detail
    assert "loadn.webui.routers" not in p.detail


def test_seams_router_name_typo_is_not_accepted(tmp_path, monkeypatch):
    """组名写错不算数（防「看起来像」的假缝）。"""
    pkg = _fake_pkg(
        tmp_path,
        f'ROUTERS_ENTRYPOINT_GROUP = "loadn.webui.router"\n{doctor.SEAM_ROUTER_LOADER_MARK}(): ...\n',
        f"class ServerConfig:\n    {doctor.SEAM_DIST_MARK}\n")
    monkeypatch.setattr(loadn_webui, "__file__", str(pkg / "__init__.py"))
    assert probe_loadn_seams().status == "fail"


def test_server_probe_unreachable_is_optional_warn():
    p = doctor.probe_finhack_server("http://127.0.0.1:9")  # 回环 discard 端口：连接被拒
    assert p.status == "warn" and not p.required
    assert "finhack server run" in p.hint


def test_run_all_degrades_probe_exception_to_fail(monkeypatch):
    def boom():
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(doctor, "probe_loadn_engine", boom)
    probes = doctor.run_all(finhack_bin="/nonexistent/finhack", finhack_server="http://127.0.0.1:9")
    by = {p.name: p for p in probes}
    assert by["loadn_engine"].status == "fail" and "probe exploded" in by["loadn_engine"].detail
    assert set(by) == {"loadn_engine", "loadn_seams", "llm", "finhack", "finhack_server", "analysis_python", "licenses"}


def test_probe_subprocesses_never_write_bytecode(monkeypatch):
    """体检拉起的子进程一律 PYTHONDONTWRITEBYTECODE=1：finhack 源码树对本机用户可写，不能留写入。"""
    seen: dict = {}

    class _P:
        returncode, stdout, stderr = 0, "ok", ""

    def fake_run(cmd, capture_output, text, timeout, check, cwd, env):
        seen.update(env=env)
        return _P()

    monkeypatch.setattr(doctor.subprocess, "run", fake_run)
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    assert doctor._run(["x"])[0] == 0
    assert seen["env"]["PYTHONDONTWRITEBYTECODE"] == "1"


def test_analysis_python_probe_reports_what_is_available(monkeypatch):
    monkeypatch.setattr(doctor, "analysis_python", lambda: None)
    p = doctor.probe_analysis_python()
    assert p.status == "warn" and not p.required and "QUANTMAN_PYTHON" in p.hint
    monkeypatch.setattr(doctor, "analysis_python", lambda: "/opt/py/bin/python")
    monkeypatch.setattr(doctor, "_has_analysis_libs", lambda py: "pandas 2 / pyarrow 25")
    p = doctor.probe_analysis_python()
    assert p.status == "ok" and "/opt/py/bin/python" in p.detail and "pandas 2" in p.detail
    monkeypatch.setattr(doctor, "_has_analysis_libs", lambda py: None)
    assert doctor.probe_analysis_python().status == "fail", "指定的解释器缺库要点名"


def test_finhack_bin_env_is_honoured_between_explicit_and_candidates(monkeypatch):
    monkeypatch.delenv(doctor.FINHACK_BIN_ENV, raising=False)
    monkeypatch.setattr(doctor, "FINHACK_BIN_CANDIDATES", ())
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setenv(doctor.FINHACK_BIN_ENV, "/opt/finhack/bin/finhack")
    assert doctor.resolve_finhack_bin() == "/opt/finhack/bin/finhack", "config.yaml 导出的地址要生效"
    assert doctor.resolve_finhack_bin("/explicit/finhack") == "/explicit/finhack", "命令行显式指定仍最优先"


def test_render_json_roundtrip():
    probes = [Probe("a", "ok", True, "d", "h")]
    assert '"name": "a"' in render_json(probes)


def test_license_probe_flags_restricted_ones_and_stays_quiet_on_clean(monkeypatch):
    from quantman import doctor

    monkeypatch.setattr(doctor, "analysis_python", lambda: "/fake/python")
    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=30, cwd=None: (
        0, '{"backtrader": "1.9.78", "numpy": "2.5.0"}'))
    p = doctor.probe_licenses()
    assert p.status == "warn" and "backtrader" in p.detail and "GPL" in p.detail
    assert "Commons Clause" in p.hint, "提示要把三种受限许可都点到"

    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=30, cwd=None: (
        0, '{"numpy": "2.5.0", "pandas": "3.1.0"}'))
    p2 = doctor.probe_licenses()
    assert p2.status == "ok" and "干净" in p2.detail

    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=30, cwd=None: (0, "{}"))
    p3 = doctor.probe_licenses()
    assert p3.status == "warn" and "[lab]" in p3.hint, "没装数值依赖要指路，不能假装没事"


def test_license_probe_survives_broken_interpreter(monkeypatch):
    from quantman import doctor

    monkeypatch.setattr(doctor, "analysis_python", lambda: None)
    monkeypatch.setattr(doctor, "_run", lambda *a, **k: (127, "找不到"))
    assert doctor.probe_licenses().status in ("ok", "warn")
