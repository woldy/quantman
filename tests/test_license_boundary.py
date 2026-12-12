"""许可边界与归属：QuantMan 是 GPL-3.0，但不 import finhack（外部程序）；上游归属必须写明。"""
from __future__ import annotations

import re
from pathlib import Path

from quantman.paths import packs_dir

IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+finhack\b", re.MULTILINE)


def _repo() -> Path:
    root = packs_dir()
    assert root is not None
    return root.parent


def test_quantman_never_imports_finhack():
    """finhack 是外部程序（CLI/HTTP）。进程内 import 会把两套重依赖绑在一起——不允许悄悄发生。"""
    offenders = []
    for p in list((_repo() / "quantman").rglob("*.py")) + list((_repo() / "packs" / "extensions").glob("*.py")):
        if IMPORT_RE.search(p.read_text(encoding="utf-8")):
            offenders.append(str(p.relative_to(_repo())))
    assert not offenders, offenders


def test_license_is_gpl3_and_notice_names_both_upstreams():
    text = (_repo() / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = "GPL-3.0-or-later"' in text
    assert "loadn[webui]" in text and "finhack" not in text.split("dependencies")[1].split("]")[0]
    notice = (_repo() / "NOTICE").read_text(encoding="utf-8")
    assert "loadn" in notice and "Apache-2.0" in notice
    assert "finhack" in notice and "GPL-3.0" in notice
    head = (_repo() / "LICENSE").read_text(encoding="utf-8").splitlines()[:3]
    assert any("GNU GENERAL PUBLIC LICENSE" in x for x in head) and any("Version 3" in x for x in head)


def test_copied_loadn_assets_carry_attribution():
    packs = packs_dir()
    for rel in ("profiles/researcher.md", "profiles/coder.md", "profiles/assistant.md",
                "profiles/chat.md", "prompts/workspace.md.tmpl"):
        text = (packs / rel).read_text(encoding="utf-8")
        assert "Apache-2.0" in text.splitlines()[0] and "loadn-ai contributors" in text.splitlines()[0], rel
