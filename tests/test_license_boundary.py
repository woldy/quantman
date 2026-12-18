"""许可边界与归属：QuantMan 是 GPL-3.0，但不 import finhack（外部程序）；上游归属必须写明。"""
from __future__ import annotations

import re
from pathlib import Path

from quantman.paths import packs_dir

IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+finhack\b", re.MULTILINE)


def _repo() -> Path:
    root = packs_dir()
    assert root is not None
    return _repo_root(root)


def _repo_root(start: Path) -> Path:
    """从 packs 目录向上找仓库根（含 pyproject.toml 的那一层）。

    packs/ 2026-12-14 起随包分发（quantman/packs），不再是「仓库根下的 packs/」——
    不能再用 packs_dir().parent 反推仓库根。
    """
    for p in (start, *start.parents):
        if (p / "pyproject.toml").is_file():
            return p
    raise AssertionError(f"从 {start} 向上找不到仓库根（pyproject.toml）")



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
    assert "helmopc[webui]" in text and "finhack" not in text.split("dependencies")[1].split("]")[0]
    notice = (_repo() / "NOTICE").read_text(encoding="utf-8")
    assert "HelmOPC" in notice and "https://github.com/helmopc/helmopc" in notice and "Apache-2.0" in notice
    assert "loadn" in notice, "改编自 loadn 的数据文件的归属说明要留着"
    assert "finhack" in notice and "GPL-3.0" in notice
    head = (_repo() / "LICENSE").read_text(encoding="utf-8").splitlines()[:3]
    assert any("GNU GENERAL PUBLIC LICENSE" in x for x in head) and any("Version 3" in x for x in head)


def test_copied_loadn_assets_carry_attribution():
    packs = packs_dir()
    for rel in ("profiles/researcher.md", "profiles/coder.md", "profiles/assistant.md",
                "profiles/chat.md", "prompts/workspace.md.tmpl"):
        text = (packs / rel).read_text(encoding="utf-8")
        assert "Apache-2.0" in text.splitlines()[0] and "loadn-ai contributors" in text.splitlines()[0], rel
