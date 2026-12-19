"""doctor 的对赌用例：每个判定门至少一个「不该通过」的反向用例。真实环境零 token。"""
from __future__ import annotations

from pathlib import Path

import pytest

from quantman import doctor
from quantman.doctor import Probe, exit_code, probe_seams, render_json
from quantman.engine import webui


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


def test_finhack_resolve_prefers_explicit_then_path(monkeypatch, tmp_path):
    assert doctor.resolve_finhack_bin("/x/finhack") == "/x/finhack"
    monkeypatch.delenv(doctor.FINHACK_BIN_ENV, raising=False)
    monkeypatch.setattr(doctor, "FINHACK_BIN_CANDIDATES", ())
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}")
    # root 指到空目录：别读这台机器真实数据根的 config.yaml——那里配了 finhack_bin 时这条用例会假红
    assert doctor.resolve_finhack_bin(root=tmp_path) == "/usr/bin/finhack"
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    assert doctor.resolve_finhack_bin(root=tmp_path) is None


def test_finhack_candidate_must_be_executable(monkeypatch, tmp_path):
    """候选路径只有真的可执行才算数：目录在、文件在但不可执行，都不能当成 finhack。"""
    monkeypatch.delenv(doctor.FINHACK_BIN_ENV, raising=False)
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    fake = tmp_path / "bin" / "finhack"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "FINHACK_BIN_CANDIDATES", (str(fake),))
    assert doctor.resolve_finhack_bin(root=tmp_path) is None, "没有执行位的文件不算 finhack"
    fake.chmod(0o755)
    assert doctor.resolve_finhack_bin(root=tmp_path) == str(fake)


def test_image_finhack_location_is_shared_by_doctor_dockerfile_and_entrypoint():
    """镜像自带的 finhack 装在哪，三处必须写同一个位置：Dockerfile 装进 /opt/fh、入口脚本按它初始化、
    doctor 把它列为最后一个候选（配置与环境变量都优先）。源码检出形态才有这些文件。"""
    root = Path(doctor.__file__).resolve().parent.parent
    dockerfile, entrypoint = root / "Dockerfile", root / "deploy" / "entrypoint.sh"
    if not (dockerfile.is_file() and entrypoint.is_file()):
        pytest.skip("非源码检出形态（没有 Dockerfile / 入口脚本）")
    assert doctor.FINHACK_BIN_CANDIDATES[-1] == "/opt/fh/bin/finhack", "镜像自带的 finhack 必须排在最后"
    src = dockerfile.read_text(encoding="utf-8")
    assert "python -m venv /opt/fh" in src
    # 缺省构建目标 = 最后一个阶段，必须是带 finhack 的那个
    head, sep, app = src.rstrip().rpartition("FROM app-slim AS app")
    assert sep and "FROM " not in app, "缺省目标（最后一个阶段）必须是自带 finhack 的那个"
    assert "COPY --from=finhack /opt/fh /opt/fh" in app
    # 阶段之间只搬 /opt/fh：finhack 阶段装进系统目录的 libgomp1（lightgbm 要用）最终镜像里要再装一次，
    # 且 import 自检要在最终镜像里、以运行用户再跑一遍（2026-12-14 实测：只在 finhack 阶段自检，发出去的镜像照样崩）
    assert "libgomp1" in app, "最终镜像缺 libgomp1：finhack server run 会在 import lightgbm 时崩"
    assert "/opt/fh/bin/python /tmp/check-imports.py" in app, "import 自检必须在最终镜像里跑"
    last_user = [ln.strip() for ln in app.splitlines() if ln.startswith("USER ")][-1]
    assert last_user == "USER quantman", f"镜像不能以 root 收尾：{last_user}"
    assert "/tmp/check-imports.py" not in app.rsplit("USER quantman", 1)[1].replace("RUN /opt/fh/bin/python /tmp/check-imports.py \\\n    && rm -f /tmp/check-imports.py", ""), "自检脚本跑完要删掉"
    sh = entrypoint.read_text(encoding="utf-8")
    assert 'IMAGE_FINHACK="${QUANTMAN_IMAGE_FINHACK:-/opt/fh/bin/finhack}"' in sh
    assert '--finhack-market "${QUANTMAN_FINHACK_MARKET:-/mnt/market}"' in sh, "没挂行情时不能退回开发机路径"
    assert "/opt/fh/bin" not in _env_path_lines(src), "/opt/fh/bin 不能进 PATH：引擎在同一个容器里，裸 finhack 会绕开守卫"


def _env_path_lines(dockerfile_src: str) -> str:
    """Dockerfile 里与 PATH 有关的 ENV 行，只看带引擎的阶段（finhack 独立镜像那一阶段没有引擎，不算）。"""
    out: list[str] = []
    stage, in_env = "", False
    for line in dockerfile_src.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if line[:1] not in (" ", "\t"):          # 顶格 = 新指令；续行跟着上一条指令
            kw = s.split(" ", 1)[0].upper()
            if kw == "FROM":
                stage = s.rsplit(" ", 1)[-1]
            in_env = kw == "ENV"
        if in_env and stage != "finhack" and "PATH" in s:
            out.append(s)
    return "\n".join(out)


def test_seams_present_in_installed_engine():
    """开发与 CI 环境装的引擎本身应带两条缝（helmopc 全系都带）。"""
    p = probe_seams()
    assert p.status == "ok", p.detail


def _fake_pkg(tmp_path, app_src: str, cfg_src: str):
    pkg = tmp_path / "helmopc_webui"
    (pkg / "api").mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "api" / "app.py").write_text(app_src, encoding="utf-8")
    (pkg / "config.py").write_text(cfg_src, encoding="utf-8")
    return pkg


def test_seams_absent_when_neither_mark_exists(tmp_path, monkeypatch):
    pkg = _fake_pkg(tmp_path, "app = None\n", "class ServerConfig:\n    host = '127.0.0.1'\n")
    monkeypatch.setattr(webui(), "__file__", str(pkg / "__init__.py"))
    p = probe_seams()
    assert p.status == "fail" and p.required
    assert "webui.routers 入口点组" in p.detail and "server.frontend_dist" in p.detail
    assert "2b585c8" in p.hint


def test_seams_half_present_reports_only_the_missing_one(tmp_path, monkeypatch):
    """守卫是「与」：只有路由缝时必须仍然判失败，且只点名缺的那一条。"""
    pkg = _fake_pkg(
        tmp_path,
        f'{doctor.SEAM_ROUTERS_MARKS[0]}\n{doctor.SEAM_ROUTER_LOADER_MARK}(): ...\n',
        "class ServerConfig:\n    host = '127.0.0.1'\n")
    monkeypatch.setattr(webui(), "__file__", str(pkg / "__init__.py"))
    p = probe_seams()
    assert p.status == "fail"
    assert "server.frontend_dist" in p.detail
    assert "入口点组" not in p.detail


def test_seams_accepts_the_legacy_group_mark(tmp_path, monkeypatch):
    """只装了旧 loadn（0.7.x）的环境：入口点组叫 loadn.webui.routers，也算带缝（旧名兜底）。"""
    pkg = _fake_pkg(
        tmp_path,
        f'{doctor.SEAM_ROUTERS_MARKS[1]}\n{doctor.SEAM_ROUTER_LOADER_MARK}(): ...\n',
        f"class ServerConfig:\n    {doctor.SEAM_DIST_MARK}\n")
    monkeypatch.setattr(webui(), "__file__", str(pkg / "__init__.py"))
    assert probe_seams().status == "ok"


def test_seams_router_name_typo_is_not_accepted(tmp_path, monkeypatch):
    """组名写错不算数（防「看起来像」的假缝）。"""
    pkg = _fake_pkg(
        tmp_path,
        f'ROUTERS_ENTRYPOINT_GROUP = "helmopc.webui.router"\n{doctor.SEAM_ROUTER_LOADER_MARK}(): ...\n',
        f"class ServerConfig:\n    {doctor.SEAM_DIST_MARK}\n")
    monkeypatch.setattr(webui(), "__file__", str(pkg / "__init__.py"))
    assert probe_seams().status == "fail"


def test_server_probe_unreachable_is_optional_warn():
    p = doctor.probe_finhack_server("http://127.0.0.1:9")  # 回环 discard 端口：连接被拒
    assert p.status == "warn" and not p.required
    assert "finhack server run" in p.hint


def test_run_all_degrades_probe_exception_to_fail(monkeypatch):
    def boom():
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(doctor, "probe_engine", boom)
    probes = doctor.run_all(finhack_bin="/nonexistent/finhack", finhack_server="http://127.0.0.1:9")
    by = {p.name: p for p in probes}
    assert by["engine"].status == "fail" and "probe exploded" in by["engine"].detail
    assert set(by) == {"engine", "engine_seams", "task_timeout", "llm", "finhack",
                       "finhack_server", "analysis_python", "licenses"}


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
