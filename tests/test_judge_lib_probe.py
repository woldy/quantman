"""裁判库体检（empyrical / skfolio / TA-Lib）不借 QuantMan 环境里的库：空的数值解释器判 [!]，真装了库的照常 ✓。

2026-12-24 终验复验 F7-N2（G-162 的根因）：``probe_lab_lib`` 给子进程设 ``PYTHONPATH=<QuantMan 的 site-packages>``，
一个只有 pip 的空 venv 当数值解释器时 ``tools doctor`` 照样 ✓、还把借来的版本记在它名上——而同一屏 quantlab 写
「未安装 numpy、pandas」，``quantman lab --lab-python <同一个空 venv>`` 直接拒绝。口径与 ``runtime.missing_libs`` 一致：
探测不带 ``PYTHONPATH``，靠别的环境的 site-packages 蒙混过关的不算装了。
"""
from __future__ import annotations

import json
import subprocess
import sys
import sysconfig

import pytest

from quantman import tools as t
from quantman.adapters._lablib import probe_lab_lib
from quantman.lab import runtime

# (模块名, 发行包名, 对应的可选依赖, 注册表里的名字)
JUDGES = (("empyrical", "empyrical-reloaded", "lab-perf", "empyrical"),
          ("skfolio", "skfolio", "lab-portfolio", "skfolio"),
          ("talib", "TA-Lib", "lab-talib", "ta-lib"))


@pytest.fixture(scope="module")
def empty_venv(tmp_path_factory) -> str:
    """一个只有解释器的空 venv：自己 import 不了 numpy / pandas / 裁判库。建不了裸 venv 的机器上跳过。"""
    bare = tmp_path_factory.mktemp("empty-venv") / "venv"
    made = subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(bare)],
                          capture_output=True, text=True, timeout=300, check=False)
    if made.returncode != 0:
        pytest.skip(f"这台机器上建不了裸 venv：{made.stderr[-200:]}")
    py = str(bare / "bin" / "python")
    for mod in ("numpy", "pandas", *(j[0] for j in JUDGES)):
        if subprocess.run([py, "-c", f"import {mod}"], capture_output=True, check=False).returncode == 0:
            pytest.skip(f"建出来的 venv 自己就导得进 {mod}（系统 site-packages 漏进来了），验不了「空解释器」")
    return py


def _site_packages() -> str:
    """pip 安装形态下 quantman 包的上一级目录就是 site-packages（``runtime._pkg_parent()`` 的取值）；可编辑安装时它是源码目录，
    本来就没有 numpy——用例按 pip 安装的形态钉住，「借得到 / 借不到」才有定论。"""
    return sysconfig.get_paths()["purelib"]


def test_probe_does_not_borrow_quantman_libraries_for_an_empty_interpreter(empty_venv, monkeypatch):
    """空 venv 当数值解释器：三个裁判库都判「未装或 import 失败」，点名缺的库与对应的可选依赖。"""
    site = _site_packages()
    monkeypatch.setattr(runtime, "_pkg_parent", lambda: site)
    monkeypatch.setenv("PYTHONPATH", site)      # 宿主 shell 里设了 PYTHONPATH 也不算这个解释器装了
    for mod, dist, extra, _name in JUDGES:
        ok, detail = probe_lab_lib(mod, dist, python=empty_venv)
        assert ok is False, f"{dist}：空解释器判了 ✓——{detail}"
        assert detail.startswith("未装或 import 失败"), detail
        assert f"No module named '{mod}'" in detail, "带 import 的原始报错"
        assert empty_venv in detail and dist in detail and extra in detail, "点名缺的库与对应的可选依赖"


def test_tools_doctor_marks_judge_libs_of_an_empty_interpreter_as_not_installed(empty_venv, monkeypatch, capsys):
    """`quantman tools doctor` 的三行裁判库：空 venv 当数值解释器（QUANTMAN_LAB_PYTHON）时标 [!]，可选项只告警、退出码 0；
    `--json` 里 status=warn、不带任何版本号。"""
    from quantman.cli import main

    names = [j[3] for j in JUDGES]
    entries = [e for e in t.load_registry() if e["name"] in names]
    assert [e["name"] for e in entries] == names
    monkeypatch.setattr(t, "load_registry", lambda path=None: entries)
    monkeypatch.setattr(runtime, "_pkg_parent", _site_packages)
    monkeypatch.setenv("QUANTMAN_LAB_PYTHON", empty_venv)
    rows = {s.name: s for s in t.doctor()}
    for name in names:
        assert rows[name].status == "warn", f"{name}：{rows[name].detail}"
        assert rows[name].detail.startswith("未装或 import 失败") and "适配器可用" not in rows[name].detail
    assert main(["tools", "doctor"]) == 0, "可选项未装只告警，不是必需项失败"
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[")]
    assert [ln.split()[1] for ln in lines] == names and all(ln.startswith("[!]") for ln in lines), lines
    assert main(["tools", "doctor", "--json"]) == 0
    got = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    assert all(got[n]["status"] == "warn" and got[n]["required"] is False for n in names), got
    assert all(got[n]["detail"].startswith("未装或 import 失败") for n in names), got


def test_probe_still_accepts_an_interpreter_that_really_has_the_libraries():
    """正例：数值解释器里真装了裁判库（可选依赖 lab-perf / lab-portfolio / lab-talib）照常 ✓，版本记在它名上。
    没装这几个库的环境上跳过。"""
    py = runtime.lab_python()
    if not py:
        pytest.skip("没有带 numpy / pandas 的解释器")
    for mod, dist, _extra, _name in JUDGES:
        want = subprocess.run([py, "-c", f"import importlib.metadata as md; print(md.version('{dist}'))"],
                              capture_output=True, text=True, check=False)
        if want.returncode != 0:
            pytest.skip(f"数值解释器里没装 {dist}（可选依赖 {_extra}）")
        ok, detail = probe_lab_lib(mod, dist, python=py)
        assert ok is True, detail
        assert detail == f"{py} → {dist} {want.stdout.strip()}", detail
    st = t.probe({"name": "empyrical", "type": "adapter", "module": "quantman.adapters.empyrical", "access": "r"})
    assert st.status == "ok" and st.detail == f"适配器可用：quantman.adapters.empyrical → {probe_lab_lib(*JUDGES[0][:2])[1]}"
