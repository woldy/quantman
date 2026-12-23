"""可选依赖组的安装提示：按安装形态给命令；只装核心时 demo seed 与 bench 说清缺什么，不出回溯。

2026-12-22 净室实测（干净容器，pip install quantman）：demo seed 直接抛 ModuleNotFoundError: numpy；
数据页与运行时提示让 pip 安装的用户去跑 pip install -e ".[open-data]"（那个目录里没有 pyproject）。
2026-12-23 文档验证（D15-01）：只装核心时 quantman bench 的三个子命令（list / run / report）同样一段回溯、退出码 1——
用例清单在模块导入处就 import numpy，而 bench 入口没有出口。两个入口现在共用一句话（装哪一组、只装核心还能做什么）。

「缺 numpy」用子进程模拟（导入钩子拦在解释器启动处）：在同一个进程里拦，会把 pyarrow 这类「缺 numpy 就把 np 记成 None」
的三方模块永久带坏，后面的用例一片红（第一版就这么红过）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from quantman import extras

BLOCKER = r'''
import json, sys
class Block:
    names = set(sys.argv[2].split(","))
    def find_spec(self, name, path=None, target=None):
        if name in self.names or name.split(".")[0] in self.names:
            raise ModuleNotFoundError("No module named %r" % name, name=name)
        return None
sys.meta_path.insert(0, Block())
from quantman.cli import main
sys.exit(main(json.loads(sys.argv[3])))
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


def _run_without(home: Path, blocked: str, *argv: str) -> subprocess.CompletedProcess:
    """在屏蔽了 blocked 模块的子进程里跑 quantman <argv>（工作目录是 home）。"""
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "HELMOPC_PROVIDER": "fake"}
    return subprocess.run([sys.executable, "-c", BLOCKER, str(home), blocked, json.dumps(list(argv))],
                          cwd=str(home), env=env, capture_output=True, text=True, timeout=180)


def _seed_without(home: Path, blocked: str) -> subprocess.CompletedProcess:
    return _run_without(home, blocked, "demo", "seed", "--home", str(home))


def _why_lines(r: subprocess.CompletedProcess) -> list[str]:
    """stderr 里除首行（点名是哪个入口要数值栈）之外的几行：装哪一组、只装核心还能做什么——两个入口必须逐字相同。"""
    return r.stderr.strip().splitlines()[1:]


def test_demo_seed_without_numpy_says_what_to_install(tmp_path):
    r = _seed_without(tmp_path / "a", "numpy")
    assert r.returncode == 2, r.stderr[-800:]
    assert "Traceback" not in r.stderr and "示例数据要数值栈" in r.stderr and "缺 numpy" in r.stderr, r.stderr[-800:]
    assert "pip install" in r.stderr and "[lab]" in r.stderr, "按安装形态给出装可选组的命令"
    assert not (tmp_path / "a" / "research").exists(), "没装数值栈时不留半截示例"


def test_bench_without_numerical_stack_says_what_to_install(tmp_path):
    """bench list / run / report 的用例清单在模块导入处就 import numpy：只装核心时此前一段回溯、退出码 1。
    --background 更糟——导入被挪到起子进程之后的话，会回「已在后台启动」而子进程马上死于回溯。三个子命令都在起跑前点名。"""
    home = tmp_path / "h"
    for argv in (["bench", "list"], ["bench", "run"], ["bench", "run", "--background"], ["bench", "report", "--home", str(home)]):
        r = _run_without(home, "numpy", *argv)
        assert r.returncode == 2, (argv, r.stderr[-800:])
        assert "Traceback" not in r.stderr and "研究基准要数值栈" in r.stderr and "缺 numpy" in r.stderr, (argv, r.stderr[-800:])
        assert "pip install" in r.stderr and "[lab]" in r.stderr, (argv, "按安装形态给出装可选组的命令")
    assert not (home / "bench").exists() and not (home / "research").exists(), "没装数值栈时不留半截沙盒"


def test_demo_and_bench_give_the_same_sentence(tmp_path):
    a = _seed_without(tmp_path / "a", "numpy")
    b = _run_without(tmp_path / "b", "numpy", "bench", "run")
    assert a.returncode == b.returncode == 2 and len(_why_lines(a)) >= 2, a.stderr + b.stderr
    assert _why_lines(a) == _why_lines(b), "demo seed 与 bench 缺数值栈时各说各的：\n" + a.stderr + "\n---\n" + b.stderr


def test_the_install_command_is_the_one_data_fetch_open_gives(monkeypatch):
    """「按安装形态给安装命令」与 data fetch-open 是同一条：那个入口找不到数值解释器时的提示（quantman.lab.runtime._missing_message）
    括号里的命令，与 demo / bench 的「装上再试」逐字相同，两种安装形态都是。

    首句各说各的对象——示例数据 / 研究基准在 QuantMan 自己的解释器里 import 数值栈，fetch-open 是另起数值解释器、可以借用别的环境——
    所以不整句照搬 fetch-open 那句（它的后半「或设 QUANTMAN_LAB_PYTHON」对这两个入口不成立）；命令不许各写各的。"""
    from quantman.cli import _stack_missing
    from quantman.lab.runtime import _missing_message

    no_numpy = ModuleNotFoundError("No module named 'numpy'", name="numpy")
    for direct_url in (None, json.dumps({"dir_info": {"editable": True}, "url": "file:///x/quantman"})):
        _fake_distribution(monkeypatch, direct_url)
        cmd = extras.install_hint("lab")
        assert f"（{cmd}）" in _missing_message(None, (), pinned=False), "data fetch-open 的提示换了写法：这一条跟着改"
        for what in ("示例数据", "研究基准"):
            why = _stack_missing(what, no_numpy)
            assert f"装上再试：{cmd}\n" in why and why.count("pip install") == 1, why


def test_other_missing_modules_still_raise(tmp_path):
    r = _seed_without(tmp_path / "b", "quantman.demo")
    assert r.returncode not in (0, 2) and "Traceback" in r.stderr and "示例数据要数值栈" not in r.stderr, r.stderr[-800:]


def test_bench_with_an_unrelated_missing_module_still_raises(tmp_path):
    """与数值栈无关的缺模块照旧抛出：不拿「装 [lab]」搪塞真正的缺陷。"""
    r = _run_without(tmp_path / "b", "quantman.bench.runner", "bench", "run")
    assert r.returncode not in (0, 2) and "Traceback" in r.stderr and "要数值栈" not in r.stderr, r.stderr[-800:]
