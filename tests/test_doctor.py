"""doctor 的对赌用例：每个判定门至少一个「不该通过」的反向用例。真实环境零 token。"""
from __future__ import annotations

import re
import shutil
import subprocess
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
                       "finhack_server", "analysis_python", "licenses", "upstream_residue"}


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


def _residue_root(tmp_path, *, polluted: bool) -> Path:
    """造一个数据根：干净时角色 / 技能与包内清单一模一样；污染时多放旧版 serve 写进来的那三类东西。"""
    root = tmp_path / "home"
    agents, skills, profiles = (
        root / "engine_home" / "agents",
        root / "engine_home" / "skills",
        root / "profiles",
    )
    for d in (agents, skills, profiles):
        d.mkdir(parents=True)
    pkg_agents, pkg_skills = doctor.package_manifest()
    for n in pkg_agents:
        (agents / n).write_text("---\nname: qm\n---\n", encoding="utf-8")
    for n in pkg_skills:
        (skills / n).mkdir()
        (skills / n / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    (profiles / "registry.yaml").write_text(
        "profiles:\n  chat:\n    description: 聊天\n", encoding="utf-8"
    )
    if polluted:
        for n in ("霍谨言.md", "陆知远.md"):
            (agents / n).write_text("---\nname: 上游角色\n---\n", encoding="utf-8")
        for n in ("pay-hands-on", "doc-export"):
            (skills / n).mkdir()
            (skills / n / "SKILL.md").write_text("# 上游技能\n", encoding="utf-8")
        (profiles / "registry.yaml.pre-opc-team.bak").write_text(
            "profiles:\n  chat:\n", encoding="utf-8"
        )
        (profiles / "registry.yaml").write_text(
            "profiles:\n  chat:\n    description: 聊天\n  team:\n    description: 智能体团队负责人\n",
            encoding="utf-8",
        )
    return root


def test_upstream_residue_is_quiet_while_the_data_root_matches_the_package(tmp_path):
    p = doctor.probe_upstream_residue(_residue_root(tmp_path, polluted=False))
    assert p.status == "ok" and not p.required, (p.status, p.detail)
    fresh = doctor.probe_upstream_residue(tmp_path / "uninitialized")
    assert fresh.status == "ok", "没 init 过的数据根没有残留可言"


def test_upstream_residue_reports_counts_and_gives_a_cleanup_recipe(tmp_path):
    """被旧版 serve 污染过的数据根：⚠ 并写明三类数量、来源版本与清理命令（第一步是备份）；
    非必需项不改退出码；体检不动数据根里的任何文件。"""
    root = _residue_root(tmp_path, polluted=True)
    before = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
    p = doctor.probe_upstream_residue(root)
    assert p.status == "warn" and not p.required
    assert "上游角色文件 2 个" in p.detail and "霍谨言.md" in p.detail and "陆知远.md" in p.detail
    assert "非 QuantMan 的技能 2 个" in p.detail and "pay-hands-on" in p.detail
    assert "registry.yaml 有 team 条目" in p.detail and "registry.yaml.pre-opc-team.bak" in p.detail
    hint = p.hint
    assert "v0.1.1" in hint and "只报不删" in hint and "重启 quantman serve" in hint, hint
    assert hint.split("\n")[1].startswith("① 先备份"), "清理办法的第一步必须是备份"
    assert "rm -f -- 陆知远.md 霍谨言.md" in hint and "rm -rf -- doc-export pay-hands-on" in hint, (
        hint
    )
    assert (
        f"cp -a {root}/profiles/registry.yaml.pre-opc-team.bak {root}/profiles/registry.yaml"
        in hint
    ), hint
    assert sorted(str(x.relative_to(root)) for x in root.rglob("*")) == before, (
        "体检不许动数据根里的任何东西"
    )
    assert exit_code([p]) == 0, "非必需项：有残留也不改退出码"
    shown = doctor.render_text([p]).split("\n")
    assert shown[0].startswith("[!] upstream_residue 可选  上游角色文件 2 个"), shown[0]
    assert shown[1].startswith("      ↳ 本修复之前的 quantman serve"), shown[1]
    assert len(shown) > 2 and all(ln.startswith("        ") for ln in shown[2:]), (
        "多行提示的续行要缩进对齐"
    )


def test_upstream_residue_cleanup_recipe_actually_cleans(tmp_path):
    """提示里的清理办法必须真的能用：在被污染的临时数据根上逐条执行提示里的命令行（第一步是备份），
    再体检应回到 ok；备份包里留着清理前的文件；QuantMan 自己的角色与技能一个不动。"""
    root = _residue_root(tmp_path, polluted=True)
    assert root.parent == tmp_path, "只许在临时目录里执行清理命令"
    pkg_skills = doctor.package_manifest()[1]

    def quantman_own() -> dict:
        return {
            str(p.relative_to(root)): p.read_bytes()
            for p in root.rglob("*")
            if p.is_file() and (p.name.startswith("qm-") or p.parent.name in pkg_skills)
        }

    keep = quantman_own()
    assert keep
    hint = doctor.probe_upstream_residue(root).hint
    lines = hint.split("\n")
    assert lines[1].startswith("① 先备份"), lines[1]
    cmds = [ln[4:] for ln in lines[1:] if ln.startswith("    ")]
    assert len(cmds) >= 4, "备份、删角色、删技能、还原 registry 各至少一条"
    assert not any(ln.startswith("  ") and not ln.startswith("    ") for ln in lines[1:]), (
        "说明与命令各占一行"
    )
    for cmd in cmds:  # 命令里出现的每个绝对路径都必须落在这个临时数据根里（或是数据根本身）
        for path in re.findall(r"(?<![\w.-])/[\w.@%+~=:/-]+", cmd):
            assert path == str(root) or path.startswith(str(root) + "/"), (
                f"清理命令碰到了数据根之外的路径：{path}"
            )
    backup_dir = tmp_path / "backup"
    backup_dir.mkdir()
    for cmd in cmds:
        r = subprocess.run(["bash", "-c", cmd], cwd=backup_dir, capture_output=True, text=True)
        assert r.returncode == 0, (cmd, r.stderr)
    assert doctor.probe_upstream_residue(root).status == "ok", (
        "照着清理办法做完，体检应回到没有残留"
    )
    tars = sorted(backup_dir.glob("quantman-upstream-residue-*.tgz"))
    assert len(tars) == 1, tars
    archived = subprocess.run(
        ["tar", "-tzf", str(tars[0])], capture_output=True, text=True, check=True
    ).stdout.split()
    assert (
        "engine_home/agents/霍谨言.md" in archived
        and "profiles/registry.yaml.pre-opc-team.bak" in archived
    )
    assert (root / "profiles" / "registry.yaml").read_text(
        encoding="utf-8"
    ) == "profiles:\n  chat:\n"
    assert quantman_own() == keep, "清理办法不许动 QuantMan 自己的角色与技能"


def test_upstream_residue_recipe_follows_what_is_actually_there(tmp_path):
    """只有 team 条目、没有备份：给手删的办法；只剩备份：只删备份；带 shell 特殊字符的名字加引号；
    registry.yaml 解析不了时不谎报「无 team 条目」。"""
    root = _residue_root(tmp_path, polluted=False)
    registry = root / "profiles" / "registry.yaml"
    clean_text = "profiles:\n  chat:\n    description: 聊天\n"

    def cmds(p) -> list[str]:
        return [ln[4:] for ln in p.hint.split("\n")[1:] if ln.startswith("    ")]

    registry.write_text(clean_text + "  team:\n    description: x\n", encoding="utf-8")
    p = doctor.probe_upstream_residue(root)
    assert p.detail == "registry.yaml 有 team 条目"
    assert "手工删掉 `  team:`" in p.hint and not any("cp -a" in c for c in cmds(p)), p.hint
    registry.write_text(clean_text, encoding="utf-8")
    (root / "profiles" / "registry.yaml.pre-opc-team.bak").write_text(
        "profiles:\n  chat:\n", encoding="utf-8"
    )
    p = doctor.probe_upstream_residue(root)
    assert p.detail == "留有备份 registry.yaml.pre-opc-team.bak", p.detail
    assert (
        "只剩备份" in p.hint
        and cmds(p)[-1] == f"rm -f {root}/profiles/registry.yaml.pre-opc-team.bak"
    ), p.hint
    (root / "profiles" / "registry.yaml.pre-opc-team.bak").unlink()
    odd = root / "engine_home" / "skills" / "my skill;rm -rf x"
    odd.mkdir()
    (odd / "SKILL.md").write_text("# 定制技能\n", encoding="utf-8")
    p = doctor.probe_upstream_residue(root)
    assert p.detail == "非 QuantMan 的技能 1 个（my skill;rm -rf x）；registry.yaml 无 team 条目", (
        p.detail
    )
    assert cmds(p)[-1].endswith("rm -rf -- 'my skill;rm -rf x'"), p.hint
    shutil.rmtree(odd)
    registry.write_text("profiles: [没闭合\n", encoding="utf-8")
    p = doctor.probe_upstream_residue(root)
    assert (
        p.status == "warn" and "registry.yaml 读不了" in p.detail and "无 team 条目" not in p.detail
    ), p.detail


def test_upstream_residue_says_so_when_it_cannot_judge(tmp_path, monkeypatch):
    """registry.yaml 读不了、或包内清单不全：不能假装没事，要如实说「没法判定」（可选告警，不改退出码）。"""
    root = _residue_root(tmp_path, polluted=False)
    (root / "profiles" / "registry.yaml").write_text("profiles: [没闭合\n", encoding="utf-8")
    p = doctor.probe_upstream_residue(root)
    assert p.status == "warn" and "registry.yaml 读不了" in p.detail and exit_code([p]) == 0
    (root / "profiles" / "registry.yaml").write_text("profiles: {}\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "package_manifest", lambda: None)
    p = doctor.probe_upstream_residue(root)
    assert p.status == "warn" and "清单缺失" in p.detail and "QUANTMAN_PACKS" in p.hint, (
        p.detail,
        p.hint,
    )
    # 清单在但缺了一半：按「全部不符」报会把 QuantMan 自己的角色说成上游的——同样如实说没法判定
    monkeypatch.setattr(doctor, "package_manifest", lambda: (set(), {"a"}))
    p = doctor.probe_upstream_residue(root)
    assert p.status == "warn" and "清单缺失" in p.detail and "qm-" not in p.detail, p.detail


def test_residue_verdict_reads_only_the_quantman_package_list(tmp_path, monkeypatch):
    """残留只认「与 QuantMan 包内清单不符」：判定路径上不许 import 上游的控制面包（它一导入就读数据根配置）。"""
    import builtins

    real_import = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name.startswith("helmopc_webui") or name.startswith("loadn_webui"):
            pytest.fail(f"上游残留探测不该依赖上游包：import {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    p = doctor.probe_upstream_residue(_residue_root(tmp_path, polluted=True))
    assert p.status == "warn" and "上游角色文件 2 个" in p.detail, p.detail


def test_finhack_version_output_must_look_like_finhack(tmp_path):
    """`QUANTMAN_FINHACK_BIN=/bin/true` 此前照样 ✓：退出码 0 但打印的不是 finhack 的版本号，判 ✗ 并说清指向的不是 finhack。"""
    true = shutil.which("true")
    if true:
        p = doctor.probe_finhack(true)
        assert p.status == "fail" and p.required and "指向的不是 finhack" in p.detail, p.detail
    assert doctor.looks_like_finhack_version("finhack 0.0.3.dev2")
    assert doctor.looks_like_finhack_version("0.1.0")
    assert doctor.looks_like_finhack_version("FinHack version 0.2.0")
    assert not doctor.looks_like_finhack_version("true (GNU coreutils) 9.7")
    assert not doctor.looks_like_finhack_version("")
    fake = tmp_path / "finhack"
    fake.write_text("#!/bin/sh\necho 'finhack 9.9.9'\n", encoding="utf-8")
    fake.chmod(0o755)
    assert doctor.probe_finhack(str(fake)).status == "ok"


def test_finhack_hint_names_the_real_config_key():
    """提示文案里的键名要和 config.yaml 里真写的一致：quantman: 节下的 finhack_bin（此前写成 finhack.bin）。"""
    hint = doctor.probe_finhack("/nonexistent/finhack").hint
    assert "finhack_bin" in hint and "finhack.bin" not in hint, hint
    assert "quantman.finhack_bin" in doctor.resolve_finhack_bin.__doc__


def test_finhack_server_address_env_overrides_config(tmp_path, monkeypatch):
    """环境变量指向通着的服务时 doctor 不该再报配置里那个地址「不可达」：命令行 > 环境变量 > 配置 > 缺省，来源写进详情。"""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text('quantman:\n  finhack_server: "http://127.0.0.1:6001"\n', encoding="utf-8")
    monkeypatch.delenv(doctor.FINHACK_SERVER_ENV, raising=False)
    assert doctor.resolve_finhack_server(root=home) == ("http://127.0.0.1:6001", "config.yaml 的 quantman.finhack_server")
    assert doctor.resolve_finhack_server(root=tmp_path / "none") == (doctor.DEFAULT_FINHACK_SERVER, "缺省")
    monkeypatch.setenv(doctor.FINHACK_SERVER_ENV, "http://127.0.0.1:6002")
    assert doctor.resolve_finhack_server(root=home) == ("http://127.0.0.1:6002", doctor.FINHACK_SERVER_ENV)
    assert doctor.resolve_finhack_server("http://127.0.0.1:9", home)[0] == "http://127.0.0.1:9", "命令行仍最优先"
    probes = {p.name: p for p in doctor.run_all(finhack_bin="/nonexistent/finhack", root=home)}
    assert "6002" in probes["finhack_server"].detail and doctor.FINHACK_SERVER_ENV in probes["finhack_server"].detail


def test_finhack_server_probe_tries_5555_when_the_default_port_is_down(monkeypatch):
    """按文档源码装的 finhack（main）缺省在 5555：5000 不通时顺手试它，并写明该把地址改成什么；别的主机 / 端口不猜。"""
    seen = []

    def fake_status(endpoint):
        seen.append(endpoint)
        if endpoint.startswith("http://127.0.0.1:5555/"):
            return 200
        raise OSError("refused")

    monkeypatch.setattr(doctor, "_http_status", fake_status)
    p = doctor.probe_finhack_server("http://127.0.0.1:5000", source="缺省")
    assert p.status == "warn" and "http://127.0.0.1:5555 应答" in p.detail, p.detail
    assert "QUANTMAN_FINHACK_SERVER=http://127.0.0.1:5555" in p.hint and "quantman.finhack_server" in p.hint, p.hint
    seen.clear()
    p = doctor.probe_finhack_server("http://10.0.0.5:6001")
    assert p.status == "warn" and "5555" not in p.detail and seen == ["http://10.0.0.5:6001/api/vendors"], "别的端口不猜"

    def all_down(endpoint):
        raise OSError("refused")

    monkeypatch.setattr(doctor, "_http_status", all_down)
    p = doctor.probe_finhack_server("http://127.0.0.1:5000/")
    assert p.status == "warn" and "5555 应答" not in p.detail and "finhack server run" in p.hint, "两个端口都不通：照旧说不可达"


def test_doctor_command_names_the_broken_config_line(tmp_path, capsys):
    """config.yaml 语法坏了：doctor 点出哪一行坏了、退出码 1（此前只说「未配置模型端点」）；探测项照跑。"""
    from quantman import cli

    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("server:\n  host: 127.0.0.1\n  port: 8793\n  host: 127.0.0.1: extra\n", encoding="utf-8")
    rc = cli.main(["doctor", "--home", str(home), "--finhack-bin", "/nonexistent/finhack",
                   "--finhack-server", "http://127.0.0.1:9"])
    out = capsys.readouterr().out
    assert rc == 1 and out.startswith("[✗] config") and "第 4 行" in out, out
    assert "[!] finhack_server" in out, "探测项照跑"
    rc = cli.main(["doctor", "--home", str(home), "--json", "--finhack-bin", "/nonexistent/finhack",
                   "--finhack-server", "http://127.0.0.1:9"])
    assert rc == 1 and "第 4 行" in capsys.readouterr().err, "JSON 模式：坏配置的说明走 stderr，不弄脏 JSON"
