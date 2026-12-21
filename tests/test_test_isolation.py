"""测试套件自己的隔离硬闸：数据根不落在临时目录就拒绝开跑（见 tests/conftest.py）。

2026-12-20 的事故教训：测试夹具只「顺手」隔离，外部环境变量就能穿透到生产库。本项目没有可写数据库，
对应物是数据根（``QUANTMAN_HOME`` 或 ``HOME/.quantman``）与上游控制面的数据目录（``HELMOPC_WEBUI_HOME``
或 ``HOME/.helmopc-data``，审计账本落在那里）。硬闸是会话级的：带着真实数据根开跑时
整个 pytest 进程直接退出（退出码 4）并给出路标，而不是靠运行器记得加 ``env -i HOME=<临时>``。

每条用例都起一个干净的 pytest 子进程（只收集、不执行用例）。「什么算临时目录」由子进程的 ``TMPDIR``
决定——用例据此造出「临时目录之外」的 HOME 与数据根，自己不往 tmp_path 以外写任何东西。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_COLLECT = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--co", "tests/test_demo.py"]


def _pytest(home: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    """在给定的 HOME / 额外环境变量下起一个干净环境的 pytest。"""
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "HELMOPC_PROVIDER": "fake", **extra}
    return subprocess.run(_COLLECT, cwd=REPO, env=env, capture_output=True, text=True, timeout=180)


def _tail(r: subprocess.CompletedProcess[str]) -> str:
    return (r.stdout[-300:] + r.stderr[-500:])


def _outside_tmp(tmp_path: Path) -> Path:
    """让子进程把这里当成「系统临时目录」：tmp_path 自己就不在临时目录下了。"""
    alt = tmp_path / "alt-tmp"
    alt.mkdir()
    return alt


def test_fresh_home_collects(tmp_path):
    r = _pytest(tmp_path / "home")
    assert r.returncode == 0, (r.returncode, _tail(r))


def test_real_data_root_under_home_refuses_to_start(tmp_path):
    home = tmp_path / "home"
    (home / ".quantman").mkdir(parents=True)
    (home / ".quantman" / "config.yaml").write_text("trading: readonly\n", encoding="utf-8")
    r = _pytest(home, TMPDIR=str(_outside_tmp(tmp_path)))
    assert r.returncode == 4, (r.returncode, _tail(r))
    out = r.stdout + r.stderr
    assert "真实数据根" in out, _tail(r)
    assert "QUANTMAN_HOME" in out and "HOME=" in out, _tail(r)   # 路标：两种跑法都给


def test_inherited_data_root_outside_tmp_refuses_to_start(tmp_path):
    r = _pytest(tmp_path / "home", TMPDIR=str(_outside_tmp(tmp_path)),
                QUANTMAN_HOME=str(tmp_path / "elsewhere" / "quantman"))
    assert r.returncode == 4, (r.returncode, _tail(r))
    assert "QUANTMAN_HOME" in r.stdout + r.stderr, _tail(r)


def test_inherited_webui_home_outside_tmp_refuses_to_start(tmp_path):
    """上游控制面的数据根（审计账本 var/audit.db 落在这里）同样不许指向真实目录。"""
    r = _pytest(tmp_path / "home", TMPDIR=str(_outside_tmp(tmp_path)),
                HELMOPC_WEBUI_HOME=str(tmp_path / "elsewhere" / "webui"))
    assert r.returncode == 4, (r.returncode, _tail(r))
    assert "HELMOPC_WEBUI_HOME" in r.stdout + r.stderr, _tail(r)


def test_platform_data_dir_alone_refuses_to_start(tmp_path):
    """HOME 下没有 ~/.quantman、只有平台自己的 ~/.helmopc-data（审计账本）也要拦。"""
    home = tmp_path / "home"
    (home / ".helmopc-data" / "var").mkdir(parents=True)
    r = _pytest(home, TMPDIR=str(_outside_tmp(tmp_path)))
    assert r.returncode == 4, (r.returncode, _tail(r))
    assert ".helmopc-data" in r.stdout + r.stderr, _tail(r)


def test_data_root_pinned_into_tmp_passes_even_with_a_real_looking_home(tmp_path):
    """端到端的跑法：HOME 是真实的（浏览器在 ~/.cache），两处数据根都钉到临时目录 → 放行。"""
    alt = _outside_tmp(tmp_path)
    home = tmp_path / "home"
    (home / ".quantman").mkdir(parents=True)
    (home / ".helmopc-data").mkdir()
    r = _pytest(home, TMPDIR=str(alt), QUANTMAN_HOME=str(alt / "quantman"),
                HELMOPC_WEBUI_HOME=str(alt / "webui"))
    assert r.returncode == 0, (r.returncode, _tail(r))


def test_home_inside_tmp_is_scratch(tmp_path):
    """HOME 本身在临时目录下时，它下面的 .quantman 也是临时的（同一套件连跑两次不该被自己拦住）。"""
    home = tmp_path / "home"
    (home / ".quantman" / "var").mkdir(parents=True)
    r = _pytest(home)
    assert r.returncode == 0, (r.returncode, _tail(r))


def test_explicit_override_is_honoured_and_named(tmp_path):
    home = tmp_path / "home"
    (home / ".quantman").mkdir(parents=True)
    alt = str(_outside_tmp(tmp_path))
    r = _pytest(home, TMPDIR=alt, QUANTMAN_TEST_ALLOW_REAL_DATA_ROOT="1")
    assert r.returncode == 0, (r.returncode, _tail(r))
    r = _pytest(home, TMPDIR=alt)
    assert r.returncode == 4, (r.returncode, _tail(r))
    assert "QUANTMAN_TEST_ALLOW_REAL_DATA_ROOT" in r.stdout + r.stderr, _tail(r)
