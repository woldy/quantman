"""数值栈运行时：定位带 numpy / pandas 的解释器，并在其中执行 lab 配方（子进程，JSON 进 JSON 出）。

为什么是子进程：QuantMan 的基础依赖只有 loadn；数值栈（numpy / pandas / QuantLib / cvxpy …）是可选的
``[lab]`` extras。工具在引擎进程里调用，数值计算落到数值解释器——定位不到就如实报「未安装」，
不静默降级成别的算法。

数值解释器的解析序：显式参数 > ``QUANTMAN_LAB_PYTHON`` > QuantMan 自己的解释器（装了 ``[lab]`` 就是它）
> finhack 的解释器（与回测同一套 pandas）。执行时只透传 ``QUANTMAN_`` 前缀的环境变量（与 loadn 起引擎的
白名单同一个思路），外加 PATH / HOME / 语言环境。

显式指定的解释器（参数或 ``QUANTMAN_LAB_PYTHON``）自己导不进 numpy / pandas 就当场报错，不换人、也不静默跑：
执行时 ``PYTHONPATH`` 指向 quantman 所在的 site-packages，同版本的解释器能借到那边的 numpy——那是碰巧能用，
不是这个解释器装了数值栈（2026-12-22 净室复查：指向一个没装 numpy 的 venv，rc=0、一字不提）。

数据源库（akshare 这类）的穿透：finhack 在 QuantMan 里是一个配置项（``quantman.finhack_bin``），数据源库通常随
finhack 的环境装。要额外库的配方（``run(..., needs=...)``）先看数值解释器有没有；没有、而 finhack 的解释器有，就直接
借用 finhack 的解释器跑**同一份配方代码**（结果里 ``borrowed=True``）。显式指定的解释器（参数或 ``QUANTMAN_LAB_PYTHON``）
不替调用方换人；两边都没有就如实报缺什么，不静默换算法。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROBE_TIMEOUT_S = 120.0
DEFAULT_TIMEOUT_S = 600.0
_LIBS = ("numpy", "pandas")


class LabUnavailable(RuntimeError):
    """没有可用的数值解释器（或它缺这个配方要的库）。"""


@dataclass
class LabResult:
    recipe: str
    ok: bool
    returncode: int
    duration_s: float
    data: dict
    output_tail: str
    python: str
    borrowed: bool = False       # True：数值解释器缺库，这次借用的是 finhack 的解释器（配置项穿透）


# 数据源库装不上时给人话的提示（按库名）
def _lib_hints() -> dict[str, str]:
    """数据源库怎么装（按安装形态给命令：源码检出 pip install -e ".[组]"，pip 安装 pip install "quantman[组]"）。"""
    from ..extras import install_hint

    return {
        "akshare": f"{install_hint('open-data')}（或 pip install akshare）",
        "yfinance": f"{install_hint('open-data-yf')}（或 pip install yfinance）",
    }


def _probe_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


@lru_cache(maxsize=64)
def has_modules(python: str, names: tuple[str, ...]) -> bool:
    """解释器能不能 import 这几个库（探测本身不写字节码）；一个都导不进就是 False。"""
    if not names:
        return True
    code = ("import importlib, json\n"
            "out = {}\n"
            f"for name in {names!r}:\n"
            "    try:\n"
            "        importlib.import_module(name)\n"
            "        out[name] = True\n"
            "    except Exception:\n"
            "        out[name] = False\n"
            "print(json.dumps(out))\n")
    try:
        p = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=PROBE_TIMEOUT_S,
                           check=False, env=_probe_env())
    except (OSError, subprocess.TimeoutExpired):
        return False
    if p.returncode != 0:
        return False
    try:
        got = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return False
    return isinstance(got, dict) and all(got.get(n) for n in names)


@lru_cache(maxsize=16)
def has_libs(python: str) -> dict[str, str] | None:
    """解释器能否 import numpy 与 pandas；能则返回 {模块: 版本}，不能返回 None。探测本身不写字节码。"""
    code = ("import json\n"
            "out = {}\n"
            "for name in ('numpy', 'pandas'):\n"
            "    try:\n"
            "        m = __import__(name)\n"
            "        out[name] = getattr(m, '__version__', '?')\n"
            "    except Exception:\n"
            "        out[name] = None\n"
            "print(json.dumps(out))\n")
    env = _probe_env()
    try:
        p = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=PROBE_TIMEOUT_S,
                           check=False, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    try:
        versions = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    return versions if all(versions.get(n) for n in _LIBS) else None


@lru_cache(maxsize=16)
def missing_libs(python: str) -> tuple[str, ...] | None:
    """显式指定的解释器缺哪些数值库：``()`` 齐全、缺的名单、解释器本身起不来（不存在 / 不可执行）是 ``None``。

    探测不带 ``PYTHONPATH``：靠别的环境的 site-packages 蒙混过关的不算装了（见模块说明）。
    """
    if has_libs(python) is not None:
        return ()
    try:
        p = subprocess.run([python, "-c", ""], capture_output=True, text=True, timeout=PROBE_TIMEOUT_S, check=False,
                           env=_probe_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    return tuple(n for n in _LIBS if not has_modules(python, (n,)))


def finhack_python() -> str | None:
    """finhack 自己的解释器：配置项 ``finhack_bin`` 的旁边那个 ``python``；没配 finhack 或没有它就是 None。"""
    from ..doctor import resolve_finhack_bin

    fb = resolve_finhack_bin()
    if not fb:
        return None
    py = Path(fb).parent / "python"
    return str(py) if os.access(py, os.X_OK) else None


def for_needs(python: str | None, needs: tuple[str, ...], *, pinned: bool = False) -> str | None:
    """要额外库的配方用哪个解释器；都不合适返回 None（原因由调用方按情形说）。

    - ``needs`` 为空：原样返回；
    - 数值解释器有 numpy / pandas 与要的库：就是它；
    - ``pinned``（显式参数或 ``QUANTMAN_LAB_PYTHON`` 指定的）：不换人——换了就是悄悄换环境；
    - 否则看 finhack 的解释器：有就用它（同一份配方代码，借用这件事记在 ``LabResult.borrowed``）。
    """
    if not needs:
        return python
    if python and has_libs(python) is not None and has_modules(python, needs):
        return python
    if pinned:
        return None
    fb = finhack_python()
    if fb and fb != python and has_libs(fb) is not None and has_modules(fb, needs):
        return fb
    return None


def lab_python(explicit: str | None = None) -> str | None:
    """数值解释器：显式 > ``QUANTMAN_LAB_PYTHON`` > QuantMan 自己的 > finhack 的；都没有返回 None。"""
    if explicit:
        return explicit
    env = os.environ.get("QUANTMAN_LAB_PYTHON")
    if env:
        return env
    own = Path(sys.executable).with_name("python3")
    if own.exists() and has_libs(str(own)):
        return str(own)
    fb = finhack_python()
    return fb if fb and has_libs(fb) else None


def resolved(explicit: str | None = None) -> tuple[bool, str]:
    """(数值栈是否可用, 实际使用的解释器)——体检与执行看同一个解释器。"""
    py = lab_python(explicit)
    if not py:
        return False, ""
    return has_libs(py) is not None, py


def describe(explicit: str | None = None) -> str:
    """给体检用的一句话：解释器与它已有的数值库（含可选的 QuantLib / cvxpy / arch / scipy）。"""
    ok, py = resolved(explicit)
    if not ok:
        if py:  # 走到这里且不合格，只可能是显式指定的（自动探测的两条路都先验过 numpy / pandas）
            return (f"显式指定的数值解释器 {py} 导不进 numpy / pandas——显式指定的不换人，跑配方会直接报错："
                    "给它装上数值栈，或去掉 QUANTMAN_LAB_PYTHON / --lab-python 让 QuantMan 用自己的解释器")
        return "没有带 numpy / pandas 的解释器"
    code = ("import json\n"
            "out = {}\n"
            "for name in ('numpy', 'pandas', 'scipy', 'statsmodels', 'QuantLib', 'cvxpy', 'arch',\n"
            "               'skfolio', 'talib', 'alphalens', 'quantstats', 'empyrical', 'yfinance'):\n"
            "    try:\n"
            "        out[name] = getattr(__import__(name), '__version__', '?')\n"
            "    except Exception:\n"
            "        out[name] = None\n"
            "print(json.dumps(out))\n")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        p = subprocess.run([py, "-c", code], capture_output=True, text=True, timeout=PROBE_TIMEOUT_S,
                           check=False, env=env)
        versions = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        versions = {}
    have = [k for k, v in versions.items() if v]
    missing = [k for k in ("QuantLib", "cvxpy", "arch") if not versions.get(k)]
    text = f"{py} → {' / '.join(have) or 'numpy / pandas'}"
    if missing:
        text += f"（未装：{'、'.join(missing)}——对应的高级定价 / 凸优化 / GARCH 配方不可用，其余照常）"
    labels = {"skfolio": "skfolio", "talib": "TA-Lib", "alphalens": "alphalens", "quantstats": "quantstats",
              "empyrical": "empyrical", "yfinance": "yfinance"}
    got = [v for k, v in labels.items() if versions.get(k)]
    if got:
        text += f"；独立裁判 / 开源数据已装：{'、'.join(got)}"
    return text


def _pkg_parent() -> str:
    """quantman 包的上一级目录：数值解释器里没装 quantman 时靠 PYTHONPATH 找到它。"""
    import quantman

    return str(Path(quantman.__file__).resolve().parent.parent)


def _missing_message(py: str | None, needs: tuple[str, ...], *, pinned: bool) -> str:
    """为什么跑不了、怎么补：缺数值栈、缺数据源库、显式指定的解释器不换人——分开说。"""
    libs = " / ".join(needs)
    hints = "；".join(_lib_hints().get(n, f"pip install {n}") for n in needs)
    if py is None:
        from ..extras import install_hint

        return ("没有带 numpy / pandas 的解释器：给 QuantMan 的环境装上数值栈可选依赖"
                f"（{install_hint('lab')}），"
                "或设 QUANTMAN_LAB_PYTHON 指向一个装了数值栈的解释器"
                + (f"（这个配方还要 {libs}）" if needs else ""))
    why = (f"数值解释器 {py} 没有 {libs}：给 QuantMan 的环境装上（{hints}）")
    if pinned:
        return why + "；解释器是显式指定的（参数或 QUANTMAN_LAB_PYTHON），不替你换成别的"
    if finhack_python() is None:
        return why + "；或者配置 finhack（quantman init --finhack-bin …）——finhack 的环境里装了这几个库就会被直接借用"
    return why + "；finhack 的解释器（配置里的 finhack_bin）里也没有这几个库"


def _unqualified_message(py: str, needs: tuple[str, ...], missing: tuple[str, ...] | None) -> str:
    """显式指定的解释器不合格：起不来，或自己没有 numpy / pandas——说清是哪一个、怎么补，不换人。"""
    if missing is None:
        return (f"显式指定的数值解释器不可用：{py}（不存在、不可执行或起不来）——"
                "检查 QUANTMAN_LAB_PYTHON / --lab-python 的路径，或去掉它让 QuantMan 用自己的解释器")
    from ..extras import install_hint

    return (f"显式指定的数值解释器 {py} 没有 {' / '.join(missing)}，数值栈跑不起来。显式指定的解释器不替你换——"
            f"给它装上数值栈（{install_hint('lab')}），或去掉 QUANTMAN_LAB_PYTHON / --lab-python 让 QuantMan 用自己的解释器"
            + (f"；这个配方还要 {' / '.join(needs)}" if needs else ""))


def run(recipe: str, params: dict, *, cwd: Path | str, python: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_S, home: Path | str | None = None,
        env_extra: dict[str, str] | None = None, needs: tuple[str, ...] = ()) -> LabResult:
    """在数值解释器里执行一个配方。参数经工作区里的临时文件传递（不走命令行，避免引号与长度问题）。

    ``needs``：这个配方除 numpy / pandas 外还要的库（数据源库，如 akshare）。数值解释器没有、finhack 的解释器有，
    就借用 finhack 的（配置项穿透，见 :func:`for_needs`）；两边都没有就如实说缺什么。显式指定的解释器不换人——
    连它自己有没有 numpy / pandas 也先验：没有就报错，不靠 PYTHONPATH 借来的库静默跑下去。
    """
    from ..doctor import NO_BYTECODE_ENV, safe_path_flags

    pinned = bool(python) or bool(os.environ.get("QUANTMAN_LAB_PYTHON"))
    resolved_py = lab_python(python)
    if pinned and resolved_py:
        missing = missing_libs(resolved_py)
        if missing is None or missing:
            raise LabUnavailable(_unqualified_message(resolved_py, tuple(needs), missing))
    py = for_needs(resolved_py, tuple(needs), pinned=pinned)
    if not py:
        raise LabUnavailable(_missing_message(resolved_py, tuple(needs), pinned=pinned))
    borrowed = bool(needs) and py != resolved_py
    cwd = Path(cwd)
    work = cwd / ".lab"
    try:
        work.mkdir(parents=True, exist_ok=True)
    except PermissionError as e:  # 容器里缺省在 /app（只读）：给人话，不吐一串 traceback
        raise LabUnavailable(f"当前目录不可写，数值栈要在其中落临时文件（{cwd}）：换到研究工作区或任何可写目录再执行") from e
    stamp = f"{os.getpid()}-{time.time_ns()}"
    pin, pout = work / f"{recipe}.{stamp}.params.json", work / f"{recipe}.{stamp}.out.json"
    pin.write_text(json.dumps(params, ensure_ascii=False, default=str), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k.startswith("QUANTMAN_") or k == "TUSHARE_TOKEN"}
    env.update({k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ") if k in os.environ})
    env.update(NO_BYTECODE_ENV)
    env["PYTHONPATH"] = _pkg_parent()
    if home is not None:
        env["QUANTMAN_HOME"] = str(home)
    env.update(env_extra or {})
    cmd = [py, *safe_path_flags(py), "-m", "quantman.lab", recipe, "--params", str(pin), "--out", str(pout)]
    t0 = time.monotonic()
    data: dict = {}
    tail = ""
    try:
        p = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout,
                           check=False)
        rc, tail = p.returncode, ((p.stdout or "") + (p.stderr or ""))[-2000:]
    except subprocess.TimeoutExpired as e:
        rc, tail = 124, (str(e.stdout or "") + f"\n超时（>{timeout:.0f}s）")[-2000:]
    except OSError as e:  # 解释器不存在 / 不可执行
        for f in (pin, pout):
            f.unlink(missing_ok=True)
        raise LabUnavailable(f"数值解释器不可用：{py}（{e}）") from e
    if pout.is_file():
        try:
            data = json.loads(pout.read_text(encoding="utf-8"))
        except ValueError:
            data = {"error": "数值解释器的输出不是 JSON", "output_tail": tail[-800:]}
    else:
        data = {"error": f"数值解释器没有产出结果（退出码 {rc}）", "output_tail": tail[-1200:]}
    for f in (pin, pout):
        try:
            f.unlink()
        except OSError:
            pass
    try:
        work.rmdir()
    except OSError:
        pass
    return LabResult(recipe=recipe, ok="error" not in data, returncode=rc, duration_s=round(time.monotonic() - t0, 2),
                     data=data, output_tail=tail, python=py, borrowed=borrowed)
