"""测试环境的硬保护：任何被测代码拉起的引擎（HelmOPC / 旧 loadn）一律 fake provider——「LLM 侧零 token」是硬约束。

2026-12-12 实证：一个忘了写 ``--provider fake`` 的 ``task run --resume`` 用例让引擎回落到
``~/.claude/settings.json`` 的真实端点，挂了五分钟还在烧 token。这里兜底：进程环境里强制 fake，
真实端点的环境变量一律摘掉。
"""
from __future__ import annotations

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
