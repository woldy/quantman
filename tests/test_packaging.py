"""打包形态的断言：wheel 里要有的东西、元数据里要声明的东西——「pip 安装形态自带 packs 与界面」不靠人记。

实测踩过的坑：给 pyproject 加 `[project.urls]` 时把它插在了 `dependencies` 之前——表头之后的键都归那张表，
依赖声明被挤进了 urls，装出来的包就没有任何依赖（build 与测试都不会报错）。这里把 wheel 真的构建出来看。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def test_pyproject_declares_the_dependency_with_a_bound_and_the_links():
    """依赖声明、项目链接、入口点都还在 [project] 这张表里（表头插错位置会把后面的键挤走）。"""
    project = PYPROJECT["project"]
    engine = [d for d in project["dependencies"] if d.startswith("helmopc")]
    assert engine == ["helmopc[webui]>=0.9.4,<0.10"], "HelmOPC 是唯一的 agent 框架依赖，带兼容上界"
    assert not [d for d in project["dependencies"] if d.startswith("loadn")], "旧名 loadn 不再是依赖（上游 v1.0 移除）"
    assert set(project["urls"]) == {"Homepage", "Documentation", "Repository", "Issues", "Security", "Changelog"}
    assert project["urls"]["Homepage"] == "https://quantman.cn"
    assert project["scripts"]["quantman"] == "quantman.cli:main"
    # 两个入口点组都声明：helmopc.webui.routers 是正式名，loadn.webui.routers 给只装了旧控制面的环境
    assert PYPROJECT["project"]["entry-points"]["helmopc.webui.routers"] == {"quantman": "quantman.api:router"}
    assert PYPROJECT["project"]["entry-points"]["loadn.webui.routers"] == {"quantman": "quantman.api:router"}
    assert "quantitative-research" in project["keywords"] and "llm-agent" in project["keywords"], "按国际检索习惯写关键词"


def test_engine_bound_is_the_same_in_every_place_that_states_it():
    """pyproject、镜像构建、编排文件、兼容矩阵、部署页里的引擎依赖写法是同一口径——上界抬了哪一处没跟，这里判红。"""
    spec = "helmopc[webui]>=0.9.4,<0.10"
    for rel, needle in (("Dockerfile", f'ARG HELMOPC_SPEC="{spec}"'),
                        ("compose.yaml", f"HELMOPC_SPEC: ${{HELMOPC_SPEC:-{spec}}}"),
                        ("docs/compatibility.md", "`>= 0.9.4, < 0.10`"),
                        ("docs/deploy.md", f"PyPI `{spec}`")):
        assert needle in (REPO / rel).read_text(encoding="utf-8"), f"{rel} 里的引擎依赖写法与 pyproject 不一致"


def _build_wheel(tmp: Path) -> Path:
    """真的构建一个 wheel（不装、不取依赖）。本机有 setuptools>=77 就不走构建隔离；否则走隔离（要能到 PyPI）。"""
    try:
        import setuptools

        have = int(setuptools.__version__.split(".")[0]) >= 77
    except Exception:  # noqa: BLE001 — 没装就是没有
        have = False
    env = {**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    attempts = [[], ["--no-build-isolation"]] if have else [[]]
    last = ""
    for extra in attempts:
        r = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", *extra, "-q", "-w", str(tmp), str(REPO)],
                           capture_output=True, text=True, timeout=900, env=env, check=False)
        if r.returncode == 0:
            break
        last = (r.stdout + r.stderr)[-600:]
    else:
        pytest.skip(f"这台机器上构建不了 wheel（没有 setuptools>=77，或到不了 PyPI）：{last}")
    return Path(sorted(tmp.glob("*.whl"))[-1])


@pytest.mark.parametrize("with_web", [False, True])
def test_wheel_ships_packs_and_the_dashboard(tmp_path, with_web):
    """wheel 里要有 packs/**（任务库、技能、工具、模板）与 py.typed；构建过 dashboard 时还要有 static/index.html。
    「装完是占位页」的事故来自后者缺失，这里两种形态都断言：没有构建产物时如实不含，有则必须在。"""
    static = REPO / "quantman" / "static"
    has_static = (static / "index.html").is_file()
    if with_web and not has_static:
        pytest.skip("没构建过 dashboard（scripts/build_wheel.sh 会先构建再打包）：只验无界面形态")
    if not with_web and has_static:
        pytest.skip("工作树里已有界面产物：无界面形态由另一例覆盖不了，跳过")
    wheel = _build_wheel(tmp_path)
    names = zipfile.ZipFile(wheel).namelist()
    for need in ("quantman/py.typed", "quantman/packs/tasks/buyhold-benchmark.md", "quantman/packs/tools.yaml",
                 "quantman/packs/prompts/research-brief.md", "quantman/adapters/xcheck/xcheck_alphalens_factor.py"):
        assert need in names, f"wheel 里缺 {need}"
    assert sum("/packs/skills/" in n and n.endswith("SKILL.md") for n in names) == 10, "十个技能都要随包分发"
    assert ("quantman/static/index.html" in names) is has_static, "界面产物：工作树里有则包里必须有，没有则不虚报"
    meta = next(n for n in names if n.endswith("METADATA"))
    text = zipfile.ZipFile(wheel).read(meta).decode("utf-8")
    assert "Requires-Dist: helmopc[webui]<0.10,>=0.9.4" in text, "依赖声明必须进元数据——缺了它装出来的包不会带引擎"
    assert "Project-URL: Homepage, https://quantman.cn" in text
    assert "Project-URL: Security, https://github.com/woldy/quantman/blob/main/SECURITY.md" in text
    assert "License-Expression: GPL-3.0-or-later" in text, "许可证要用 SPDX 表达式声明（PyPI 与依赖审计工具读它）"
    ep = next(n for n in names if n.endswith("entry_points.txt"))
    entry = zipfile.ZipFile(wheel).read(ep).decode("utf-8")
    assert "quantman = quantman.cli:main" in entry and "[helmopc.webui.routers]" in entry
    assert "[loadn.webui.routers]" in entry, "旧控制面（只装了 loadn）也要能挂上 QuantMan 的路由"
    for junk in ("build", "quantman.egg-info"):
        if (REPO / junk).is_dir():
            shutil.rmtree(REPO / junk, ignore_errors=True)      # 构建留下的中间产物不留在工作树里
