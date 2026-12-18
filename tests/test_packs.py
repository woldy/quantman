"""packs/ 的内容门：技能与数字员工的 frontmatter 合规、公开内容守围栏、技能过引擎的供应链扫描。"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from quantman.paths import packs_dir

# 围栏：finhack-dev 专利申请日前不得公开的研究主题（清单由项目所有者维护；这里是其中的可机检关键词）
FENCE_KEYWORDS = ("规则时代", "触板", "anachronism")
FENCE_WORDS = ("RAB",)
PUBLIC_DIRS = ("quantman", "docs")   # packs/ 已并入 quantman/packs
PUBLIC_FILES = ("README.md", "CLAUDE.md", "AGENTS.md", "NOTICE", "pyproject.toml")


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



def _public_texts():
    repo = _repo()
    for d in PUBLIC_DIRS:
        for p in sorted((repo / d).rglob("*")):
            if p.is_file() and p.suffix in (".py", ".md", ".yaml", ".yml", ".json", ".ts", ".tsx", ".css", ".html"):
                yield p, p.read_text(encoding="utf-8", errors="replace")
    for f in PUBLIC_FILES:
        p = repo / f
        if p.is_file():
            yield p, p.read_text(encoding="utf-8", errors="replace")


def test_public_content_respects_the_patent_fence():
    hits = []
    for p, text in _public_texts():
        for kw in FENCE_KEYWORDS:
            if kw in text:
                hits.append(f"{p.relative_to(_repo())}:{kw}")
        for w in FENCE_WORDS:
            if re.search(rf"(?<![A-Za-z]){w}(?![A-Za-z])", text):
                hits.append(f"{p.relative_to(_repo())}:{w}")
    assert not hits, f"公开内容命中围栏关键词：{hits}"


def _skills() -> list[Path]:
    root = packs_dir()
    return sorted((root / "skills").glob("*/SKILL.md"))


def _agents() -> list[Path]:
    root = packs_dir()
    return sorted((root / "agents").glob("*.md"))


def test_all_skills_with_valid_frontmatter():
    from quantman.engine import util

    parse_frontmatter = util().parse_frontmatter

    skills = _skills()
    assert {p.parent.name for p in skills} == {
        "backtest-validity", "factor-mining", "finhack-operations", "quant-research-playbook", "risk-review",
        # 多品种（2026-12-13）
        "derivatives-pricing", "asset-pricing-models", "portfolio-construction", "multi-asset-research",
        # 开源金融工具（2026-12-15）
        "technical-signals"}
    for p in skills:
        meta, body = parse_frontmatter(p.read_text(encoding="utf-8"))
        assert meta.get("name") == p.parent.name, p
        assert len(str(meta.get("description", ""))) >= 20, p
        assert len(body.strip()) > 200, f"{p} 正文过短"


def test_skills_pass_engine_supply_chain_scan():
    import importlib

    from quantman.engine import webui

    scan_skill = importlib.import_module(f"{webui().__name__}.security.skill_scan").scan_skill

    for p in _skills():
        res = scan_skill(p.parent)
        assert res["level"] != "red", (p, res["findings"])


def test_five_agents_with_builtin_tools_only():
    from quantman.engine import util

    parse_frontmatter = util().parse_frontmatter

    agents = _agents()
    assert [p.stem for p in agents] == ["qm-backtest-engineer", "qm-data-analyst", "qm-factor-researcher",
                                        "qm-reviewer", "qm-risk-officer"]
    builtin_ok = {"Bash", "Read", "Write", "Edit", "MultiEdit", "Grep", "Glob", "TodoWrite"}
    for p in agents:
        meta, body = parse_frontmatter(p.read_text(encoding="utf-8"))
        assert meta.get("name") == p.stem, p
        assert 8 <= len(str(meta.get("description", ""))) <= 160, p
        tools = [t.strip() for t in str(meta.get("tools", "")).split(",") if t.strip()]
        assert tools and set(tools) <= builtin_ok, (p, tools)   # 引擎扩展工具不在子代理工具面内
        assert "Task" not in tools and "Skill" not in tools, "技能只能经 skills 绑定开放"
        assert len(body.strip()) > 100, p


def test_reviewers_cannot_write():
    """风控官与审稿员只读：工具白名单里不得有写类工具。"""
    for stem in ("qm-risk-officer", "qm-reviewer"):
        text = (packs_dir() / "agents" / f"{stem}.md").read_text(encoding="utf-8")
        meta = next(iter(yaml.safe_load_all(text))) if text.startswith("---") else {}
        tools = {t.strip() for t in str(meta.get("tools", "")).split(",")}
        assert not (tools & {"Write", "Edit", "MultiEdit"}), stem


def test_profile_registry_lists_only_skills_that_exist():
    root = packs_dir()
    reg = yaml.safe_load((root / "profiles" / "registry.yaml").read_text(encoding="utf-8"))
    existing = {p.parent.name for p in _skills()}
    for name, prof in reg["profiles"].items():
        missing = set(prof.get("skills") or []) - existing
        assert not missing, (name, missing)
    assert set(reg["profiles"]) == {"quant-researcher", "researcher", "coder", "assistant", "chat"}
    assert (root / "profiles" / "quant-researcher.md").is_file()
