"""测试环境的硬保护：任何被测代码拉起的引擎（HelmOPC / 旧 loadn）一律 fake provider——「LLM 侧零 token」是硬约束。

2026-12-12 实证：一个忘了写 ``--provider fake`` 的 ``task run --resume`` 用例让引擎回落到
``~/.claude/settings.json`` 的真实端点，挂了五分钟还在烧 token。这里兜底：进程环境里强制 fake，
真实端点的环境变量一律摘掉。
"""
from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from pathlib import Path

import pytest

# 两代前缀都摘：只装了旧 loadn 的环境认 LOADN_*，新环境两套都在
_REAL_ENDPOINT_VARS = ("HELMOPC_API_KEY", "HELMOPC_BASE_URL", "HELMOPC_MODEL",
                       "LOADN_API_KEY", "LOADN_BASE_URL", "LOADN_MODEL",
                       "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                       "OPENAI_API_KEY", "OPENAI_BASE_URL")


@pytest.fixture(autouse=True)
def _fake_provider_only(monkeypatch):
    monkeypatch.setenv("HELMOPC_PROVIDER", "fake")
    monkeypatch.setenv("LOADN_PROVIDER", "fake")
    for k in _REAL_ENDPOINT_VARS:
        monkeypatch.delenv(k, raising=False)


# ---------------------------------------------------------------- 测试套件自己的隔离硬闸（数据根）
# 2026-12-21（全面测试·审计班）：数据根隔离此前只靠运行器自觉（env -i HOME=<临时>），夹具里没有硬闸——
# 外部环境带着 QUANTMAN_HOME、或 HOME 就是有真实数据根的那个，开跑后凡是不显式传 --home 的代码路径都会
# 读写真实数据根（2026-12-20 的事故同类：夹具的 drop_all 把生产库清空了）。本项目没有可写数据库，
# 对应物是数据根（paths.data_root()）。会话一开始就判：会碰到「临时目录之外」的数据 → 整个 pytest
# 进程直接退出（退出码 4）并给出路标，一条用例都不跑。
#
# 真实 HOME 下有两处会被写（2026-12-21 全量实测，scratch HOME 里留下了两样东西）：
#   ~/.quantman/data/options/          —— QuantMan 数据根（有用例走缺省数据根）
#   ~/.helmopc-data/var/audit.db       —— 上游控制面的审计账本；本机跑着 HelmOPC 平台时就是平台自己的账本
# 所以放行条件是：HOME 本身在临时目录下，或两处数据根都显式钉到了临时目录。
_WEBUI_HOME_VARS = ("HELMOPC_WEBUI_HOME", "LOADN_WEBUI_HOME")   # 上游控制面数据根（新旧两代名字）
_REAL_HOME_DIRS = (".quantman", ".helmopc-data", ".loadn-data")
_ALLOW_REAL_DATA_ROOT = "QUANTMAN_TEST_ALLOW_REAL_DATA_ROOT"   # 确实要对着真实数据根跑时的显式放行（不建议）


def _data_root_problems(environ: Mapping[str, str], home: Path) -> list[str]:
    """开跑会碰到「临时目录之外」数据的情形；空列表 = 安全。只把系统临时目录之下当成安全。"""
    tmp = Path(tempfile.gettempdir()).resolve()

    def in_tmp(p: str) -> bool:
        return Path(p).expanduser().resolve().is_relative_to(tmp)

    problems: list[str] = []
    for var in ("QUANTMAN_HOME", *_WEBUI_HOME_VARS):
        val = environ.get(var, "")
        if val and not in_tmp(val):
            problems.append(f"环境里的 {var}={val} 不在临时目录下")
    home_path = Path(home).expanduser().resolve()
    if not in_tmp(str(home)):
        real = [str(home_path / d) for d in _REAL_HOME_DIRS if (home_path / d).exists()]
        pinned = (bool(environ.get("QUANTMAN_HOME")) and in_tmp(environ["QUANTMAN_HOME"])
                  and any(environ.get(v) and in_tmp(environ[v]) for v in _WEBUI_HOME_VARS))
        if real and not pinned:
            problems.append("HOME 下有真实数据目录：" + "、".join(real))
    return problems


def pytest_sessionstart(session: pytest.Session) -> None:
    problems = _data_root_problems(os.environ, Path.home())
    if problems and os.environ.get(_ALLOW_REAL_DATA_ROOT) != "1":
        pytest.exit(
            "测试套件拒绝开跑：会碰到真实数据根（一条用例都不跑）。\n  - " + "\n  - ".join(problems)
            + "\n换成临时目录再跑，两种写法任选：\n"
              "  HOME=/tmp/qm-test-home python -m pytest -q\n"
              "  QUANTMAN_HOME=/tmp/qm-test-root HELMOPC_WEBUI_HOME=/tmp/qm-test-webui python -m pytest -q"
              "   # 端到端要用真实的 HOME（浏览器装在 ~/.cache）时用这种\n"
              f"确实要对着真实数据根跑（不建议）：{_ALLOW_REAL_DATA_ROOT}=1",
            returncode=4,
        )
