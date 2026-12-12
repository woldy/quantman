"""qlib 适配器的参数级用例：解释器解析顺序、命令拼装、找不到解释器时的报错、输出与超时的回传。
（端到端——真数据、真 qrun——在 tests/e2e/test_qlib_e2e.py，需要装了 pyqlib 的解释器才跑。）
"""
from __future__ import annotations

import os
import sys

import pytest

from quantman.adapters import qlib


def test_python_bin_resolution_order(monkeypatch, tmp_path):
    assert qlib.python_bin("/explicit/python") == "/explicit/python"
    monkeypatch.setenv("QLIB_PYTHON", "/env/python")
    assert qlib.python_bin() == "/env/python", "环境变量次之"
    monkeypatch.delenv("QLIB_PYTHON")
    monkeypatch.setattr(qlib.shutil, "which", lambda name: None)
    assert qlib.python_bin() is None, "都没有就如实返回 None"
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "python").write_text("", encoding="utf-8")
    monkeypatch.setattr(qlib.shutil, "which", lambda name: str(tmp_path / "bin" / "qrun"))
    assert qlib.python_bin() == str(tmp_path / "bin" / "python"), "PATH 上的 qrun 同目录的解释器"


def test_build_cmd_routes_qrun_through_qlib_cli():
    py = "/opt/qlib/bin/python"
    # pyqlib 0.9.7 的 console 脚本 qrun 就是 python -m qlib.cli.run（旧版才是 qlib.workflow.cli）
    assert qlib.build_cmd(py, ["qrun", "w.yaml", "--experiment", "exp"]) == [
        py, "-m", "qlib.cli.run", "w.yaml", "--experiment", "exp"]
    # 其余原样跟在解释器后面（模块形态自己带 -m）
    assert qlib.build_cmd(py, ["-m", "qlib.run.get_data", "qlib_data"]) == [
        py, "-m", "qlib.run.get_data", "qlib_data"]


def test_run_without_interpreter_fails_loudly(monkeypatch, tmp_path):
    monkeypatch.delenv("QLIB_PYTHON", raising=False)
    monkeypatch.setattr(qlib.shutil, "which", lambda name: None)
    with pytest.raises(FileNotFoundError, match="QLIB_PYTHON"):
        qlib.run(["qrun", "w.yaml"], cwd=tmp_path)


def test_run_returns_code_output_and_reports_timeout(tmp_path):
    res = qlib.run(["-c", "import sys; print('qlib-out'); sys.exit(3)"], cwd=tmp_path, python=sys.executable)
    assert res.returncode == 3 and "qlib-out" in res.output_tail and res.duration_s >= 0
    slow = qlib.run(["-c", "import time; time.sleep(5)"], cwd=tmp_path, python=sys.executable, timeout=0.5)
    assert slow.returncode == 124 and "超时" in slow.output_tail


def test_resolved_looks_at_the_interpreter_the_adapter_will_use(monkeypatch, tmp_path):
    """体检与执行看同一个解释器：QLIB_PYTHON 指着一个装好的环境就不该报「未安装」。"""
    monkeypatch.delenv("QLIB_PYTHON", raising=False)
    monkeypatch.setattr(qlib.shutil, "which", lambda name: None)
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("QLIB_PYTHON", str(fake))
    assert qlib.resolved() == (True, str(fake))
    fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    assert qlib.resolved() == (False, str(fake)), "解释器在但 import qlib 失败，照样算未安装"


def test_registry_probe_reports_the_resolved_interpreter(monkeypatch):
    from quantman import tools as t

    entry = {"name": "qlib", "type": "adapter", "module": "quantman.adapters.qlib"}
    monkeypatch.setattr(qlib, "resolved", lambda: (True, "/opt/qlib/bin/python"))
    st = t.probe(entry)
    assert st.status == "ok" and "/opt/qlib/bin/python" in st.detail
    monkeypatch.setattr(qlib, "resolved", lambda: (False, "/x/python"))
    st = t.probe(entry)
    assert st.status == "warn" and "未安装" in st.detail


def test_run_opens_mlflow_file_store_for_the_child_only(tmp_path, monkeypatch):
    """pyqlib 0.9.7 的实验记录走 mlflow 文件后端；mlflow 3 起缺省拒绝它——适配器只给这个子进程打开。"""
    monkeypatch.delenv("MLFLOW_ALLOW_FILE_STORE", raising=False)
    code = "import os; print(os.environ.get('MLFLOW_ALLOW_FILE_STORE'))"
    out = qlib.run(["-c", code], cwd=tmp_path, python=sys.executable).output_tail
    assert out.strip() == "true"
    assert "MLFLOW_ALLOW_FILE_STORE" not in os.environ, "不污染本进程的环境"
    over = qlib.run(["-c", code], cwd=tmp_path, python=sys.executable,
                    env_extra={"MLFLOW_ALLOW_FILE_STORE": "false"}).output_tail
    assert over.strip() == "false", "调用方显式给了就以它为准"
