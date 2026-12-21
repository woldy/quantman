"""可选依赖组的安装提示：按安装形态给命令；只装核心时 demo seed 说清缺什么，不出回溯。

2026-12-22 净室实测（干净容器，pip install quantman）：demo seed 直接抛 ModuleNotFoundError: numpy；
数据页与运行时提示让 pip 安装的用户去跑 pip install -e ".[open-data]"（那个目录里没有 pyproject）。

「缺 numpy」用子进程模拟（导入钩子拦在解释器启动处）：在同一个进程里拦，会把 pyarrow 这类「缺 numpy 就把 np 记成 None」
的三方模块永久带坏，后面的用例一片红（第一版就这么红过）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from quantman import extras

BLOCKER = r'''
import sys
class Block:
    names = set(sys.argv[2].split(","))
    def find_spec(self, name, path=None, target=None):
        if name in self.names or name.split(".")[0] in self.names:
            raise ModuleNotFoundError("No module named %r" % name, name=name)
        return None
sys.meta_path.insert(0, Block())
from quantman.cli import main
sys.exit(main(["demo", "seed", "--home", sys.argv[1]]))
'''


def _fake_distribution(monkeypatch, direct_url: str | None):
    class _D:
        def read_text(self, name: str):
            return direct_url if name == "direct_url.json" else None    # 真实的 Distribution.read_text：没有这个文件就回 None

    monkeypatch.setattr(extras.metadata, "distribution", lambda name: _D())


def test_install_hint_follows_the_install_form(monkeypatch):
    _fake_distribution(monkeypatch, json.dumps({"dir_info": {"editable": True}, "url": "file:///x/quantman"}))
    assert extras.is_editable() and extras.install_hint("lab") == 'pip install -e ".[lab]"'
    assert extras.install_hint("lab", "open-data") == 'pip install -e ".[lab,open-data]"'
    _fake_distribution(monkeypatch, json.dumps({"archive_info": {"hashes": {"sha256": "ab"}}, "url": "file:///x/quantman-0.1.4.whl"}))
    assert not extras.is_editable() and extras.install_hint("lab") == 'pip install "quantman[lab]"'
    _fake_distribution(monkeypatch, None)                    # 从 PyPI 装：没有 direct_url.json
    assert not extras.is_editable() and extras.install_hint("open-data") == 'pip install "quantman[open-data]"'
    _fake_distribution(monkeypatch, "not json")               # 坏记录：按 pip 安装给（宁可多打一个包名）
    assert not extras.is_editable()

    def _no_record(name):
        raise extras.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(extras.metadata, "distribution", _no_record)
    assert extras.is_editable(), "没有安装记录（开发树）：按源码检出给命令"


def _seed_without(tmp_path, blocked: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-c", BLOCKER, str(tmp_path), blocked], env=env, capture_output=True, text=True, timeout=180)


def test_demo_seed_without_numpy_says_what_to_install(tmp_path):
    r = _seed_without(tmp_path / "a", "numpy")
    assert r.returncode == 2, r.stderr[-800:]
    assert "Traceback" not in r.stderr and "示例数据要数值栈" in r.stderr and "缺 numpy" in r.stderr, r.stderr[-800:]
    assert "pip install" in r.stderr and "[lab]" in r.stderr, "按安装形态给出装可选组的命令"
    assert not (tmp_path / "a" / "research").exists(), "没装数值栈时不留半截示例"


def test_other_missing_modules_still_raise(tmp_path):
    r = _seed_without(tmp_path / "b", "quantman.demo")
    assert r.returncode not in (0, 2) and "Traceback" in r.stderr and "示例数据要数值栈" not in r.stderr, r.stderr[-800:]
