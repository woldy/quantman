"""文档里的数字不能靠记忆维护。

评审点名的漂移：同一个事实在仓库里有三种写法——中文 README「18 个」、英文 README「30 built-ins」、实际 33 个；
部署文档、镜像文件、编排文件、环境模板里还留着「30 个里 27 个不需要 finhack」的旧口径（现在是 33 / 30 / 13）。
这里把它从「记忆问题」变成「构建失败」：任务库一变，没跟着改的文档直接判红。
"""
from __future__ import annotations

import re
from pathlib import Path

from quantman import tasks as tk

REPO = Path(__file__).resolve().parents[1]
# 当前面向用户的文件。CHANGELOG 不在其内（那是当时的事实）；站点的文档副本 site/docs/docs/ 由 sync-docs.py
# 在构建时生成、不入库，所以不在这里扫。docs/tasks.md 的「实跑记录」写的是历史批次（如「新品种 11 个任务」），只核对拆开写的两个数。
FACING = ["README.md", "README.en.md", "ARCHITECTURE.md", "ROADMAP.md", "SECURITY.md", "AGENTS.md", "CLAUDE.md",
          "CONTRIBUTING.md", "GOVERNANCE.md", "Dockerfile", "compose.yaml", ".env.example", "install.sh", "docs/*.md",
          "deploy/**/*.sh", "deploy/**/*.py", "deploy/**/*.md", "site/docs/index.md", "site/docs/en/*.md", "docs/en/*.md"]


def _files() -> list[Path]:
    out: list[Path] = []
    for pat in FACING:
        out += [p for p in REPO.glob(pat) if p.is_file()]
    return sorted(set(out))


def _counts() -> tuple[int, int, int]:
    ts = tk.load_tasks(REPO / "no-such-data-root")     # 读仓库 packs/ 里的内置任务，不看本机数据根里可能过期的副本
    return len(ts), sum(1 for t in ts if not t.needs_finhack), sum(1 for t in ts if t.open_data_ready)


def _lines(path: Path) -> list[tuple[int, str]]:
    return [(i, ln) for i, ln in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1)]


def test_readme_task_counts_match_the_library():
    total, _no_finhack, _open = _counts()
    cn = (REPO / "README.md").read_text(encoding="utf-8")
    en = (REPO / "README.en.md").read_text(encoding="utf-8")
    assert re.search(rf"quantman task list\s+# {total} 个：", cn), f"中文 README 的任务数应与任务库一致（现为 {total} 个）"
    assert re.search(rf"quantman task list\s+# {total} built-ins:", en), f"英文 README 的任务数应与任务库一致（现为 {total}）"


def test_split_counts_match_the_library():
    """「33 个任务里 30 个」「30/33 个任务」「其中 13 个只要有开源行情」——拆开写的每个数都要对。"""
    total, no_finhack, open_n = _counts()
    bad: list[str] = []
    for p in _files():
        for i, ln in _lines(p):
            for m in re.finditer(r"(\d+)\s*个(?:的)?(?:内置)?任务里\s*(\d+)\s*个", ln):
                if (int(m.group(1)), int(m.group(2))) != (total, no_finhack):
                    bad.append(f"{p.relative_to(REPO)}:{i}: {m.group(0)}（应为 {total} 个里 {no_finhack} 个）")
            for m in re.finditer(r"(\d+)\s*/\s*(\d+)\s*个任务", ln):
                if (int(m.group(2)), int(m.group(1))) != (total, no_finhack):
                    bad.append(f"{p.relative_to(REPO)}:{i}: {m.group(0)}（应为 {no_finhack}/{total}）")
            for m in re.finditer(r"其中\s*(\d+)\s*个只要有开源行情", ln):
                if int(m.group(1)) != open_n:
                    bad.append(f"{p.relative_to(REPO)}:{i}: {m.group(0)}（应为 {open_n}）")
    assert not bad, "文档里的任务数与任务库不一致：\n" + "\n".join(bad)


def test_no_stale_total_anywhere_user_facing():
    """除了 docs/tasks.md 的历史批次记录，任何地方写「N 个任务」都只能是总数——旧口径（18 / 27 / 30）一出现就判红。"""
    total, _no_finhack, _open = _counts()
    bad: list[str] = []
    for p in _files():
        if p.name == "tasks.md" or p.name == "CHANGELOG.md":
            continue
        for i, ln in _lines(p):
            for m in re.finditer(r"(?<![\d/.])(\d+)\s*个(?:的)?(?:内置)?任务(?!书)", ln):
                if int(m.group(1)) != total:
                    bad.append(f"{p.relative_to(REPO)}:{i}: {m.group(0)}（任务库现为 {total} 个）")
            for m in re.finditer(r"(\d+)\s+built-in (?:research )?tasks", ln):
                if int(m.group(1)) != total:
                    bad.append(f"{p.relative_to(REPO)}:{i}: {m.group(0)}（任务库现为 {total}）")
    assert not bad, "\n".join(bad)
    cap = (REPO / "quantman" / "capabilities.py").read_text(encoding="utf-8")
    assert re.search(rf"内置 {total} 个任务书", cap), "「它能做什么」页的任务书数量与任务库不一致"


def test_site_docs_come_from_docs():
    """站点文档区在构建时由 scripts/sync-docs.py 从 docs/ 生成（生成物不入库）。两件事会悄悄出错：
    ① 新写了文档却没进站点侧栏（NAV）——读者找不到；② 有人直接改了生成出来的副本——下次构建就被覆盖。
    ② 只在生成物存在时查（开发机上有、全新检出里没有）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("qm_sync_docs", REPO / "site" / "scripts" / "sync-docs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    docs = {p.name for p in (REPO / "docs").glob("*.md")}
    nav = [name for name, _ in mod.NAV]
    assert all(name in docs for name in nav), f"站点侧栏列了不存在的文档：{sorted(set(nav) - docs)}"
    assert docs <= set(nav), f"这些文档没有进站点侧栏（site/scripts/sync-docs.py 的 NAV）：{sorted(docs - set(nav))}"
    generated = REPO / "site" / "docs" / "docs"
    if not generated.is_dir():
        return
    # 与同步脚本同一条改写：仓库链接改成 GitHub 固定链接，录屏的相对路径改成站点根路径、去掉只给 GitHub 看的封面链接
    rewrite = lambda m: f"]({mod.BLOB_BASE}{m.group('path')}{m.group('frag') or ''})"  # noqa: E731
    edited = []
    for src in sorted((REPO / "docs").glob("*.md")):
        dst = generated / src.name
        synced = mod._for_site(mod.LINK.sub(rewrite, src.read_text(encoding="utf-8")))
        if dst.is_file() and synced != dst.read_text(encoding="utf-8"):
            edited.append(src.name)
    assert not edited, (
        f"站点副本与 docs/ 不一致：{edited}。副本是生成的——改 docs/ 里的源文件，别改副本；"
        "确认是没重新同步就在 site/ 下跑 python3 scripts/sync-docs.py")


_CLI_AUTO_START = "<!-- cli:auto-start -->"


def _cli_reference(*flags: str) -> str:
    """跑 scripts/gen_cli_reference.py（子进程：它会把本仓库的源码重新加载到自己的进程里，不动本进程已导入的包）。"""
    import subprocess
    import sys

    r = subprocess.run([sys.executable, str(REPO / "scripts" / "gen_cli_reference.py"), *flags],
                       cwd=REPO, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr).strip()[-800:]
    return r.stdout


def test_cli_reference_command_tree_is_generated_not_hand_copied():
    """docs/cli.md 的命令树由脚本从命令行入口反射生成。新增 / 改名子命令或改了帮助文案而没重新生成 → 这里判红：
    运行 .venv/bin/python scripts/gen_cli_reference.py。"""
    doc = REPO / "docs" / "cli.md"
    assert doc.is_file(), "docs/cli.md 不见了：.venv/bin/python scripts/gen_cli_reference.py 生成"
    text = doc.read_text(encoding="utf-8")
    assert _CLI_AUTO_START in text and "<!-- cli:auto-end -->" in text, "docs/cli.md 缺自动生成段的标记"
    _cli_reference("--check")


def test_cli_reference_index_only_lists_real_commands():
    """手写的「按用途找命令」索引表里，每条 `quantman <子命令>` 都必须真实存在：一级命令逐条核，
    写了完整二级命令的（`quantman demo seed`、`quantman gate check`…）二级也核——独立评审用变异证明过只核一级时改错二级拦不住。"""
    import json

    tree = json.loads(_cli_reference("--json"))
    by_path = {n["path"]: n for n in tree}
    top = {p for p in by_path if " " not in p}
    subs = {p: set(by_path[p]["subcommands"]) for p in top}
    hand_written = (REPO / "docs" / "cli.md").read_text(encoding="utf-8").split(_CLI_AUTO_START)[0]
    listed = set(re.findall(r"`quantman ([a-z][a-z0-9-]*)", hand_written))
    assert listed, "索引表里没有找到任何 `quantman <子命令>`：写法变了就同步这个用例"
    assert listed <= top, f"索引表里有不存在的命令：{sorted(listed - top)}"
    wrong_sub = sorted(f"{cmd} {sub}" for cmd, sub in
                       re.findall(r"`quantman ([a-z][a-z0-9-]*) ([a-z][a-z0-9-]*)", hand_written)
                       if cmd in subs and sub not in subs[cmd])
    assert not wrong_sub, f"索引表里有不存在的二级命令：{wrong_sub}"


def test_release_badge_shows_the_package_version():
    """首页的版本徽章是入库的静态 SVG（site/scripts/make_badges.py 生成）：版本号改了而没重跑脚本，徽章就停在旧版本。"""
    version = re.search(r'^version\s*=\s*"([^"]+)"', (REPO / "pyproject.toml").read_text(encoding="utf-8"), re.M)
    assert version, "pyproject.toml 里找不到 version"
    svg = (REPO / "site" / "docs" / "public" / "badges" / "release.svg").read_text(encoding="utf-8")
    assert f"release: v{version.group(1)}" in svg, (
        f"徽章上的版本与 pyproject 的 {version.group(1)} 不一致：重跑 python3 site/scripts/make_badges.py")


def test_badges_reproduce_byte_for_byte_with_the_pinned_font(tmp_path):
    """徽章 SVG 里的字宽是用 DejaVu Sans 量出来的：换一台装了同一份字体的机器重跑脚本，产物必须逐字节相同。

    此前按字体族名找字体——开发机找到 Verdana、GitHub 的运行机两种都找不到（一键发版第一次演练卡在这里）；
    即便找到了，两台机器用的字体不同，五个徽章就全变，发版时「这次提交只动了该动的文件」会被搅乱。
    没装 Pillow 或没有这份字体的机器上跳过（持续集成的环境里不装它们；发版流程里是真跑的）。
    """
    import subprocess
    import sys

    import pytest

    script = REPO / "site" / "scripts" / "make_badges.py"
    fonts = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf",
             "/usr/share/fonts/TTF/DejaVuSans.ttf")
    if not any(Path(f).is_file() for f in fonts):
        pytest.skip("这台机器上没有 DejaVu Sans（apt install fonts-dejavu-core）")
    r = subprocess.run([sys.executable, str(script), "--out", str(tmp_path)], cwd=REPO, capture_output=True, text=True, timeout=120)
    if "No module named" in r.stderr and "PIL" in r.stderr:
        pytest.skip("没装 Pillow（发版流程里会装）")
    assert r.returncode == 0, (r.stdout + r.stderr)[-400:]
    made = sorted(p.name for p in tmp_path.glob("*.svg"))
    assert len(made) == 5, made
    for name in made:
        assert (tmp_path / name).read_bytes() == (REPO / "site" / "docs" / "public" / "badges" / name).read_bytes(), (
            f"{name} 重跑后与入库的那份不一样：改了徽章文字却没重新生成，或是换了字体")


def _package_version() -> str:
    version = re.search(r'^version\s*=\s*"([^"]+)"', (REPO / "pyproject.toml").read_text(encoding="utf-8"), re.M)
    assert version, "pyproject.toml 里找不到 version"
    return version.group(1)


# 「指向当前版本」的写法：每一类都拿文档里写的版本号去对 pyproject 的版本号。
# 2026-12-20 独立复核实测：此前只扫手写清单里的文件、只认收了的写法——清单外新增的文件、CITATION.cff、被整份豁免的
# 路线图、清单内文件换一种写法说同样的错话（「当前版本：v0.1.0」「22 条命令」「not listed on PyPI yet」），11 步变异全部存活。
# 现在改成：扫描集 = 全部受跟踪的「像文档或配置」的文件（另有一份带理由的豁免清单），写法按语义放宽，
# 历史提法只按行豁免（路线图里已勾选的条目及其续行）。
DOC_SUFFIXES = (".md", ".yaml", ".yml", ".toml", ".cff", ".sh")
DOC_NAMES = ("Dockerfile", ".env.example", "config.ts")      # config.ts 只会命中 site/docs/.vitepress/config.ts（导航与站点描述）
# 豁免：路径 → 理由。被豁免的文件不进下面三条口径的扫描；别的用例（任务数等）照旧。条目里的文件必须仍然存在（有用例守）。
DOC_EXEMPT = {
    "CHANGELOG.md": "当时的事实",
}


_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", ".mypy_cache", ".pytest_cache",
              ".ruff_cache", ".tox"}


def _checkout_files() -> list[str] | None:
    """检出里的全部文件（相对路径）：受跟踪的，加上还没 `git add` 但也没被忽略的（新写的文档先于提交就得被扫到）。
    不在 git 检出里（比如在装好的包里跑测试）就按目录走一遍，跳过依赖与构建产物目录。"""
    import os
    import subprocess

    try:
        r = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, check=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        out: list[str] = []
        for root, dirs, files in os.walk(REPO):
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
            out += [str((Path(root) / f).relative_to(REPO)) for f in files]
        return out
    return [n.decode("utf-8") for n in r.stdout.split(b"\0") if n]


def _tracked_doc_files() -> list[str]:
    """检出里的、像文档或配置的文件（相对路径，全量）。"""
    return sorted(n for n in _checkout_files() or [] if n.lower().endswith(DOC_SUFFIXES) or Path(n).name in DOC_NAMES)


def _doc_files() -> list[tuple[str, Path]]:
    return [(n, REPO / n) for n in _tracked_doc_files() if n not in DOC_EXEMPT and (REPO / n).is_file()]


def _history_lines(text: str) -> set[int]:
    """路线图里已勾选的条目（连同它的缩进续行）记的是历史：返回这些行的行号（1 起）。没勾选的条目是前瞻，照常查。"""
    out: set[int] = set()
    in_item = False
    for i, ln in enumerate(text.splitlines(), 1):
        if re.match(r"^\s*-\s*\[[xX]\]", ln):
            in_item = True
        elif ln.strip() and not ln.startswith((" ", "\t")):
            in_item = False
        if in_item:
            out.add(i)
    return out


_VERSION_POINTERS = (
    (re.compile(r"quantman-(\d+\.\d+\.\d+)-py3-none-any\.whl"), "wheel 文件名"),
    (re.compile(r"quantman==(\d+\.\d+\.\d+)"), "`pip install quantman==X`"),
    (re.compile(r"quantman --version\s+#\s*quantman (\d+\.\d+\.\d+)"), "`--version` 后面的注释"),
    (re.compile(r"releases/(?:tag|download)/v(\d+\.\d+\.\d+)"), "发布页链接"),
    (re.compile(r"ghcr\.io/woldy/quantman:v?(\d+\.\d+\.\d+)(?![\w.-])"), "镜像标签"),
    (re.compile(r":slim-(\d+\.\d+\.\d+)(?![\w.-])"), "精简镜像标签"),
    (re.compile(r"`v?(\d+\.\d+\.\d+)`\s*/\s*`slim-\d+\.\d+\.\d+`"), "渠道表里的镜像标签"),
    (re.compile(r"refs/tags/v(\d+\.\d+\.\d+)"), "签名核对示例里的标签"),
)
# 「最新 / 当前版本」的说法：冒号可有可无、全角半角都认、v 可省、粗体与链接语法都认
_LATEST_WORDINGS = (
    re.compile(r"(?:最新版本|最新正式版本|当前版本)\s*(?:是|[:：])?\s*\**\s*\[?\s*v?(\d+\.\d+\.\d+)"),
    re.compile(r"(?:latest|latest stable|latest formal|current)\s+release\s*(?:is|[:：])?\s*\**\s*\[?\s*v?(\d+\.\d+\.\d+)",
               re.I),
)
# 这条用例至少要看到的命中数：写法全改了、正则一条都对不上时，不能因为「零命中、零错误」而绿着
_VERSION_SEEN_FLOOR = 10


def test_docs_point_at_the_current_release():
    """发 v0.1.1 时版本号只改了十来处，漏掉的偏偏是教人下载和安装的地方：README、安装页、站点首页的代码块仍让人装
    `quantman-0.1.0-…whl`（链接指向的发布页上没有这个文件，照着敲就断在第一步），「最新版本」仍写 v0.1.0，
    「装稳定版」仍点名 0.1.0 的镜像。版本号散落在十几处、靠记忆改必漏——这里逐类对上 pyproject 的版本号，
    漏一处就判红；扫描的是全部受跟踪的文档类文件，不是一份手写清单。"""
    v = _package_version()
    bad: list[str] = []
    seen = 0
    for rel, p in _doc_files():
        history = _history_lines(p.read_text(encoding="utf-8", errors="replace")) if p.name == "ROADMAP.md" else set()
        for i, ln in _lines(p):
            for rx in _LATEST_WORDINGS:
                for m in rx.finditer(ln):
                    seen += 1
                    if m.group(1) != v:
                        bad.append(f"{rel}:{i}: 「最新 / 当前版本」写的是 {m.group(1)}（当前版本 {v}）")
            if i in history:
                continue
            for rx, what in _VERSION_POINTERS:
                for m in rx.finditer(ln):
                    seen += 1
                    if m.group(1) != v:
                        bad.append(f"{rel}:{i}: {what}指向 {m.group(1)}（当前版本 {v}）")
    assert seen >= _VERSION_SEEN_FLOOR and not bad, (
        "文档里的版本号没有跟上发布：\n" + "\n".join(bad) if bad else
        f"版本写法一条都没认出来（只命中 {seen} 处，少于 {_VERSION_SEEN_FLOOR}）：文档写法变了，同步 _VERSION_POINTERS / _LATEST_WORDINGS")


def test_citation_version_matches_the_package():
    """CITATION.cff 是别人引用本项目时读的版本：此前没有任何用例看它（2026-12-20 独立复核的变异 B10 存活）。"""
    m = re.search(r'^version:\s*"?([^"\s]+)"?', (REPO / "CITATION.cff").read_text(encoding="utf-8"), re.M)
    assert m and m.group(1) == _package_version(), f"CITATION.cff 的版本应是 {_package_version()}，现在是 {m.group(1) if m else '找不到'}"


_NOT_ON_PYPI = re.compile(
    r"还没上\s*PyPI|还没发布到\s*PyPI|尚未发布到\s*PyPI|暂未上架|尚未上架|没有把包发到\s*PyPI|不在\s*PyPI"
    r"|PyPI\s*上(?:还|尚)没有|-\s*\[\s\][^\n]*PyPI 上架"
    r"|`pip install quantman`[^.\n。]{0,24}(?:装不上|装不到|装不了|does not work|fails)"
    r"|not (?:yet )?(?:on|listed on|published to|uploaded to|available on)\s*PyPI"
    r"|has not been (?:uploaded|published) to\s*PyPI", re.I)


def test_no_doc_says_the_package_is_not_on_pypi():
    """包已在 PyPI（v0.1.1 起）。上架后只拿几句中文关键词搜旧口径，漏了英文首页的
    「The project is not on PyPI yet: `pip install quantman` does not work」、安全策略与路线图里的同义说法；
    独立复核又实测出「还没发布到 PyPI」「has not been uploaded to PyPI yet」「not listed on PyPI yet」都拦不住——
    中英一起扫、按语义放宽，扫的是全部受跟踪的文档类文件。"""
    bad: list[str] = []
    seen = 0
    for rel, p in _doc_files():
        for i, ln in _lines(p):
            m = _NOT_ON_PYPI.search(ln)
            if m:
                bad.append(f"{rel}:{i}: {ln.strip()[:110]}")
            if "PyPI" in ln:
                seen += 1
    assert seen >= 8 and not bad, ("文档里还写着「没上 PyPI」（包自 v0.1.1 起在 PyPI 上）：\n" + "\n".join(bad) if bad else
                               "文档里提到 PyPI 的行太少，扫描集可能不对")


# finhack 源码里没有叫 demo_project 的目录（QuantMan 建的是数据根的 finhack_project/）。此前两份提示词、bootstrap 的说明、
# 部署文档与 compose 的挂载示例、实测脚本的缺省值还拿它当真（2026-12-24 终验复验 G-170 的连带）——扫描集是全部受跟踪文件，
# 不只文档类：旧说法一半在 .py / 提示词 / 脚本里。豁免：路径 → 理由（条目里的文件必须仍然存在——用例末尾守）。
_OLD_DIR_EXEMPT = {
    "CHANGELOG.md": "当时的事实",
    "tests/test_docs_consistency.py": "这条守卫自己写着要查的那个词",
}
_OLD_DIR = "demo_project"
# 唯一按行豁免的写法：点名说它不存在的那一句（docs/finhack-environment.md）
_OLD_DIR_NOT_THERE = re.compile(r"没有叫\s*`demo_project`\s*的目录")
_NEW_DIR = "finhack_project"
_BINARY_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".mp4", ".woff", ".woff2", ".ttf", ".otf", ".pdf", ".whl")


def _old_dir_lines(text: str) -> list[int]:
    """把旧目录名当真的行号（1 起）：出现它、又没说「没有叫这个的目录」的行。"""
    return [i for i, ln in enumerate(text.splitlines(), 1) if _OLD_DIR in ln and not _OLD_DIR_NOT_THERE.search(ln)]


def test_no_tracked_file_treats_the_old_finhack_project_dir_as_real():
    """受跟踪的文件里不再出现 `demo_project`：改准了九处之后靠记忆必漏——提示词改一句、挂载示例抄回旧路径都不会有人发现。
    扫全部受跟踪文件（含未提交的新文件），二进制文件跳过。"""
    bad: list[str] = []
    files_with_new_name = 0
    kept_clarifications = 0
    for rel in _checkout_files() or []:
        if rel in _OLD_DIR_EXEMPT:
            continue
        p = REPO / rel
        if p.is_symlink() or not p.is_file() or rel.lower().endswith(_BINARY_SUFFIXES):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "\x00" in text[:8192]:
            continue
        hits = set(_old_dir_lines(text))
        bad += [f"{rel}:{i}: {ln.strip()[:110]}" for i, ln in enumerate(text.splitlines(), 1) if i in hits]
        kept_clarifications += sum(1 for ln in text.splitlines() if _OLD_DIR_NOT_THERE.search(ln))
        files_with_new_name += int(_NEW_DIR in text)
    assert not bad, ("受跟踪的文件里还把 finhack 的 `demo_project` 当真（finhack 源码里没有这个目录，QuantMan 建的是 finhack_project/）：\n"
                     + "\n".join(bad))
    # 零命中不能白绿：扫描集要真读到内容（写对的名字在不少文件里），按行豁免的那一句要还在（不然豁免成了摆设）
    assert files_with_new_name >= 5, f"只读到了 {files_with_new_name} 个文件写着 {_NEW_DIR}，扫描集可能不对"
    assert kept_clarifications >= 1 and _OLD_DIR_NOT_THERE.search((REPO / "docs/finhack-environment.md").read_text(encoding="utf-8")), \
        "docs/finhack-environment.md 里「finhack 源码里没有叫 `demo_project` 的目录」那一句没了：改回来了就把 _OLD_DIR_NOT_THERE 一并删掉"
    for rel, why in _OLD_DIR_EXEMPT.items():
        assert (REPO / rel).is_file(), f"豁免的 {rel} 不存在了：{why}——把这一条从 _OLD_DIR_EXEMPT 里删掉"


_SUBCOMMAND_COUNT = (
    re.compile(r"(\d+)\s*个子命令"), re.compile(r"(\d+)\s*个命令(?!节点)"), re.compile(r"(\d+)\s*个一级命令"),
    re.compile(r"(\d+)\s*条命令"),
    re.compile(r"(\d+)\s+subcommands"), re.compile(r"(\d+)\s+(?:top-level\s+|sub-)?commands(?!\s+nodes)"),
)


def test_subcommand_count_in_docs_matches_the_cli():
    """命令行加入 `quantman helmopc` 之后是 23 个子命令：README 与命令行参考跟上了，架构说明、站点中英首页还写着 22。
    命令行参考的命令树是脚本反射出来的，文档里手写的数字逐处对它；写法按语义放宽（「22 条命令」「22 个一级命令」
    「22 top-level commands」是 2026-12-20 独立复核实测的存活变异）。"""
    import json

    top = {n["path"] for n in json.loads(_cli_reference("--json")) if " " not in n["path"]} - {"quantman"}   # 去掉根节点
    bad: list[str] = []
    seen = 0
    for rel, p in _doc_files():
        for i, ln in _lines(p):
            for rx in _SUBCOMMAND_COUNT:
                for m in rx.finditer(ln):
                    seen += 1
                    if int(m.group(1)) != len(top):
                        bad.append(f"{rel}:{i}: {m.group(0)}（命令行入口现在是 {len(top)} 个子命令）")
    assert seen >= 4 and not bad, "\n".join(bad) or "文档里的子命令数写法变了：同步更新 _SUBCOMMAND_COUNT"


def test_doc_scan_set_is_the_whole_checkout_and_exemptions_still_exist():
    """扫描集的守卫：手写清单里受跟踪的文档（.py 是代码，给别的用例用）必须在扫描集里（被删 / 改名要有人知道）；
    豁免清单里的文件必须仍然存在（烂掉的豁免等于悄悄把文件移出扫描）；几个必须被扫到的文件真的在扫。"""
    tracked = set(_tracked_doc_files())
    everything = set(_checkout_files() or [])
    facing = {str(p.relative_to(REPO)) for p in _files()} & everything
    missing = sorted(n for n in facing if n not in tracked and not n.endswith(".py"))
    assert not missing, f"手写清单里有文档不在检出文件集合里：{missing}"
    gone = sorted(n for n in DOC_EXEMPT if not (REPO / n).is_file())
    assert not gone, f"豁免清单里的文件已不存在，删掉这条豁免：{gone}"
    scanned = {n for n, _ in _doc_files()}
    must = ("README.md", "README.en.md", "docs/install.md", "docs/en/install.md", "site/docs/index.md",
            "site/docs/en/index.md", "CITATION.cff", "ROADMAP.md", "site/docs/.vitepress/config.ts", "pyproject.toml")
    not_scanned = [n for n in must if n not in scanned]
    assert not not_scanned, f"这些文件必须在扫描集里：{not_scanned}"


# 英文文档里拆开写的任务数：docs/en/tasks.md 与 docs/en/install.md、站点英文首页
_EN_SPLIT = (
    (re.compile(r"(\d+)\s+tasks;\s*(\d+)\s+of them do not need finhack,\s*(\d+)\s+run on open data"), "total, no_finhack, open"),
    (re.compile(r"(\d+)\s+of them run on open data alone"), "open"),
    (re.compile(r"(\d+)\s+of the\s+(\d+)\s+built-in tasks"), "no_finhack, total"),
)


def test_english_split_counts_match_the_library():
    total, no_finhack, open_n = _counts()
    values = {"total": total, "no_finhack": no_finhack, "open": open_n}
    bad: list[str] = []
    seen = 0
    for p in _files():
        for i, ln in _lines(p):
            if not re.search(r"[A-Za-z]{4,}", ln) or re.search(r"[\u4e00-\u9fff]", ln):
                continue                       # 只看纯英文的行
            for rx, order in _EN_SPLIT:
                for m in rx.finditer(ln):
                    seen += 1
                    want = tuple(values[k] for k in order.split(", "))
                    if tuple(int(x) for x in m.groups()) != want:
                        bad.append(f"{p.relative_to(REPO)}:{i}: {m.group(0)}（应为 {want}）")
    assert seen >= 3 and not bad, "\n".join(bad) or "英文文档里的任务数写法变了：同步更新 _EN_SPLIT"


# 任务总表各列的写法：「需要」按 needs 词表逐项写（词表里加一项，这里要跟着加），「写入」「门禁」是固定说法；
# 「任务」一列是给人看的描述（比任务书的 title 更具体），不对账
_NEED_CELL = {"market": "行情", "analysis-python": "分析解释器", "panel": "panel", "options-data": "期权数据",
              "unitrader": "unitrader", "finhack": "finhack", "delisted": "含退市股的行情（delisted）",
              "hub-tables": "基础表（hub-tables）", "global-market": "外汇 / 加密 / 可转债（global-market）"}
_WRITES_CELL = {"read-only": "只读", "workspace": "研究工作区", "finhack-project": "自建 finhack 项目"}
_GATE_CELL = {"required": "**必须通过**", "none": "无"}


def test_task_table_in_the_chinese_doc_matches_the_library():
    """docs/tasks.md 的任务总表逐个 id、逐列对账：任务库加了任务没更新表（或删了没删行）就判红；「需要」「写入」「门禁」
    三列与任务书 front-matter 逐行一致——此前 11 行把要数据中枢（退市股 / 基础表 / 外汇·加密·可转债行情）的任务写成
    「行情、分析解释器」，照表数有 23 个开源行情可跑，实际只有 13 个（2026-12-22 文档验证 D10-01）。"""
    by_id = {t.id: t for t in tk.load_tasks(REPO / "no-such-data-root")}
    assert set(_NEED_CELL) == tk.NEEDS, "needs 词表变了：_NEED_CELL 里补上它在总表里的写法"
    text = (REPO / "docs" / "tasks.md").read_text(encoding="utf-8").split("## 怎么跑", 1)[0]     # 只看「任务库」一节的总表
    rows: dict[str, list[str]] = {}
    for ln in text.splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) == 5 and re.fullmatch(r"`[a-z0-9][a-z0-9-]*`", cells[0]):
            rows[cells[0].strip("`")] = cells[1:]
    listed = set(rows)
    assert listed == set(by_id), f"总表与任务库不一致：表里有库里没有 {sorted(listed - set(by_id))}；库里有表里没有 {sorted(set(by_id) - listed)}"
    bad = []
    for tid, (_title, needs, writes, gate) in rows.items():
        t = by_id[tid]
        want = ("、".join(_NEED_CELL[n] for n in t.needs) or "—", _WRITES_CELL[t.writes], _GATE_CELL[t.gate])
        if (needs, writes, gate) != want:
            bad.append(f"{tid}: 表里写「{needs}｜{writes}｜{gate}」，任务书是「{'｜'.join(want)}」")
    assert not bad, "总表的「需要 / 写入 / 门禁」与任务书不一致（以 quantman task list 为准）：\n" + "\n".join(bad)


# 表格断行的登记项：文件 → 那一行的开头。目前为空（2026-12-23 文档验证 D15-06 修好了 docs/install.md 环境变量表中间的空行）：
# 新的断行直接判红，不再登记。登记的那一行修好了还留在这里的话用例判红——修好就把那一项删掉
_CUT_OFF_KNOWN: dict[str, str] = {}


def test_no_table_row_is_cut_off_from_its_header():
    """表格中间多一个空行，后面的行就脱离表头、渲染成带竖线的纯文本（2026-12-22 文档验证 D10-02）：
    空行之后的第一行表格必须是表头——下一行是分隔行。"""
    bad: list[tuple[str, int, str]] = []
    for p in sorted(REPO.glob("docs/*.md")):
        lines = p.read_text(encoding="utf-8").splitlines()
        fenced = False
        for i, ln in enumerate(lines):
            if ln.lstrip().startswith("```"):
                fenced = not fenced
            if fenced or i == 0 or not ln.startswith("|") or lines[i - 1].strip():
                continue
            if not (i + 1 < len(lines) and re.match(r"^\|\s*:?-{3,}", lines[i + 1])):
                bad.append((p.relative_to(REPO).as_posix(), i + 1, ln.strip()[:70]))
    fixed = [k for k, row in _CUT_OFF_KNOWN.items() if not any(b[0] == k and b[2].startswith(row) for b in bad)]
    assert not fixed, "登记在 _CUT_OFF_KNOWN 里的断行已经修好，把那一项删掉：" + "、".join(fixed)
    unknown = [b for b in bad if not any(b[0] == k and b[2].startswith(row) for k, row in _CUT_OFF_KNOWN.items())]
    assert not unknown, "这些表格行脱离了表头：\n" + "\n".join(f"{p}:{n}: {row}" for p, n, row in unknown)


def test_mcp_help_says_what_it_does_and_where_the_data_root_is(capsys):
    """`quantman mcp --help` 由 cli 的子解析器接管：要说清这条命令是干什么的、数据根缺省在哪——
    此前只有「--home HOME 数据根」，mcp_server 里带缺省值的那句帮助显示不到终端（2026-12-22 文档验证 D7-4）。"""
    import pytest

    from quantman.cli import build_parser

    with pytest.raises(SystemExit) as e:
        build_parser().parse_args(["mcp", "--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "MCP stdio 服务" in out and "数据根（缺省 QUANTMAN_HOME 或 ~/.quantman）" in out


def test_english_docs_are_all_on_the_site_sidebar():
    """docs/en/ 下每一篇都在同步脚本的 NAV_EN 与站点英文侧栏里；不翻译的文档不在 docs/en 下就不会被同步出来。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("qm_sync_docs_en", REPO / "site" / "scripts" / "sync-docs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    en = {p.name for p in (REPO / "docs" / "en").glob("*.md")}
    assert en, "docs/en/ 是空的：删掉这个用例与英文文档区"
    assert en == {name for name, _ in mod.NAV_EN}, f"NAV_EN 与 docs/en/ 不一致：{sorted(en ^ {n for n, _ in mod.NAV_EN})}"
    config = (REPO / "site" / "docs" / ".vitepress" / "config.ts").read_text(encoding="utf-8")
    for name in sorted(en):
        assert f"link: '/en/{name[:-3]}'" in config, f"站点英文侧栏缺 /en/{name[:-3]}"


def test_no_inline_code_span_runs_across_lines():
    """行内代码段跨行（单行里反引号数为奇数）时，下一行的 <x> 会被 VitePress 当成没闭合的 HTML 标签——构建直接失败。"""
    bad: list[str] = []
    for p in sorted((REPO / "docs").rglob("*.md")):
        fenced = False
        for i, ln in _lines(p):
            if ln.lstrip().startswith("```"):
                fenced = not fenced
                continue
            if not fenced and ln.count("`") % 2:
                bad.append(f"{p.relative_to(REPO)}:{i}: {ln.strip()[:80]}")
    assert not bad, "\n".join(bad)


_RAW_HTML_ALLOWED = {"video", "source", "a", "img", "br", "details", "summary", "p", "b", "i", "em", "strong", "sub", "sup", "kbd"}


def test_no_bare_angle_bracket_placeholder_in_site_docs():
    """代码跨度之外的 `<data root>` 这类占位符会被 VitePress 当成一个没闭合的 HTML 标签——站点构建直接失败
    （2026-12-23 英文安装页就是这样让「site · build」红了，而本地各道门都不构建站点）。占位符一律放进反引号。"""
    bad: list[str] = []
    for p in sorted((REPO / "docs").rglob("*.md")):
        fenced = False
        for i, ln in _lines(p):
            if ln.lstrip().startswith("```"):
                fenced = not fenced
                continue
            if fenced:
                continue
            text = re.sub(r"`[^`]*`", "", ln)
            for m in re.finditer(r"</?([A-Za-z][A-Za-z0-9-]*)", text):
                if m.group(1).lower() in _RAW_HTML_ALLOWED or text[m.end():m.end() + 3] in ("://", "mailto:") \
                        or text[m.end():m.end() + 1] == "@":
                    continue
                bad.append(f"{p.relative_to(REPO)}:{i}: {text[max(0, m.start() - 20):m.end() + 20].strip()}")
    assert not bad, "\n".join(bad)


_RECORDING_FILE = re.compile(r"assets/recordings/([A-Za-z0-9_.-]+\.(?:mp4|jpg|gif))")
_RECORDING_HOME = ("README.md", "README.en.md", "site/docs/index.md", "site/docs/en/index.md")   # 手写的首页；站点文档区是生成的，不扫


def _recording_refs() -> dict[str, set[str]]:
    """文档里（代码跨度之外）引用到的录屏文件 → 引用它的文档。代码跨度里的文件名是给人看的说明（「原文件是 `…mp4`」），不算引用。"""
    refs: dict[str, set[str]] = {}
    for p in [*(REPO / n for n in _RECORDING_HOME), *sorted((REPO / "docs").rglob("*.md"))]:
        text = re.sub(r"`[^`]*`", "", p.read_text(encoding="utf-8"))
        for name in _RECORDING_FILE.findall(text):
            refs.setdefault(name, set()).add(str(p.relative_to(REPO)))
    return refs


def test_recording_files_match_what_the_docs_embed():
    """录屏文件与文档里的引用对得上。GitHub 的 Markdown 不内嵌 <video>：仓库里的文档给 GIF 动图，网页版给 mp4——
    所以每段录屏 mp4 / 封面 jpg / GIF 三样要齐；引用的文件都得在，录屏目录里不留文档不再引用的孤儿文件。"""
    refs = _recording_refs()
    assert refs, "README 与 docs/ 里没有引用任何录屏文件"
    on_disk = {p.name for p in (REPO / "docs" / "assets" / "recordings").iterdir() if p.is_file()}
    missing = sorted(set(refs) - on_disk)
    assert not missing, f"文档引用了不存在的录屏文件：{missing}"
    orphans = sorted(on_disk - set(refs))
    assert not orphans, f"录屏目录里这些文件没有文档引用（删掉，或补进文档）：{orphans}"
    for stem in sorted({name.rsplit(".", 1)[0] for name in on_disk}):
        have = {n for n in on_disk if n.rsplit(".", 1)[0] == stem}
        assert have == {f"{stem}.mp4", f"{stem}.jpg", f"{stem}.gif"}, f"{stem}：mp4 / 封面 jpg / GIF 要齐（现有 {sorted(have)}）"
    for name, where in sorted(refs.items()):
        if name.endswith(".gif"):
            assert any(w in _RECORDING_HOME or w.startswith("docs/") for w in where), f"{name} 只在站点副本里被引用：{where}"


def test_gifs_are_not_shipped_to_the_site(tmp_path):
    """GIF 只给 GitHub 看：同步脚本不把 .gif 复制进站点（站点内嵌的是原画质 mp4），上一版留在站点里的 gif 也要清掉；
    整个录屏目录不进镜像与构建上下文。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("qm_sync_docs_gif", REPO / "site" / "scripts" / "sync-docs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert ".gif" in getattr(mod, "RECORDING_SKIP", ()), "同步脚本要把 .gif 列进不复制到站点的后缀"
    src, dst = tmp_path / "recordings", tmp_path / "public" / "recordings"
    src.mkdir()
    for name in ("a.mp4", "a.jpg", "a.gif", "b.gif"):
        (src / name).write_bytes(b"x")
    names, stale = mod.sync_assets(src, dst, mod.RECORDING_SKIP)
    assert names == {"a.mp4", "a.jpg"} and stale == [] and not list(dst.glob("*.gif"))
    (dst / "old.gif").write_bytes(b"x")
    _names, stale = mod.sync_assets(src, dst, mod.RECORDING_SKIP)
    assert stale == ["old.gif"] and not list(dst.glob("*.gif"))
    assert "docs/assets/recordings" in (REPO / ".dockerignore").read_text(encoding="utf-8"), "录屏目录要整个排除在镜像与构建上下文之外"


_ENV_TOKEN = re.compile(r"\bQUANTMAN_[A-Z0-9_]+\b")
# 同形但不是环境变量的记号：quantstats 适配器的子进程用这个前缀标记它的输出行
_NOT_AN_ENV_VAR = {
    "QUANTMAN_QS": "quantman/adapters/quantstats.py：适配器子进程输出的行首标记",
    # 下发器交给自己起的子进程的内部变量（只认 web / mcp，用户不用设）。与 QUANTMAN_LAUNCH_REQUEST 同类——那一个在安装页的表里
    # 有一行「内部变量」；这一行不在这一单的可改清单里，由主代理补，补上后从这里删掉这一项
    "QUANTMAN_LAUNCH_SOURCE": "quantman/launcher.py → quantman/tasklock.py：下发器告诉子进程是网页 / MCP 下发的，运行锁据此标注来源",
}
# 会读环境变量的地方：源码、随包的注册表、部署脚本、编排文件、前端与它的端到端脚本
_CODE_GLOBS = ("quantman/**/*.py", "quantman/**/*.yaml", "deploy/**/*", "scripts/*", "web/src/**/*.ts",
               "web/src/**/*.tsx", "web/e2e/*.py", "install.sh", "compose.yaml", "Dockerfile")


def _env_names_in_code() -> dict[str, str]:
    """上述位置出现过的 QUANTMAN_ 名字 → 第一次出现的位置（文件:行）。"""
    out: dict[str, str] = {}
    for pat in _CODE_GLOBS:
        for p in REPO.glob(pat):
            if not p.is_file() or p.stat().st_size > 2_000_000:      # 构建机上的本地源码包、截图都不在扫描范围
                continue
            for i, ln in _lines(p):
                for m in _ENV_TOKEN.finditer(ln):
                    out.setdefault(m.group(0), f"{p.relative_to(REPO)}:{i}")
    return out


# 安装页环境变量表的两份（中文为主，英文同步）：小节标题 → 下一节的标题
_ENV_TABLE_SECTIONS = {"docs/install.md": ("## 环境变量一览", "## 支持边界"),
                       "docs/en/install.md": ("## Environment variables at a glance", "## Support boundary")}
# QUANTMAN_ 前缀以外、面向用户的变量：模型端点（旧名 LOADN_* 在同一行里说明，不单列）、finhack 规则模式与两个构建参数。端点的名字在代码里是按前后缀拼出来读的，
# 上面的字面量扫描找不到，所以列在这里；每个名字都要在代码或部署文件里仍然出现（删了变量忘了删这一行 → 判红）。
_OTHER_USER_VARS = (
    "HELMOPC_PROVIDER", "HELMOPC_BASE_URL", "HELMOPC_API_KEY", "HELMOPC_MODEL",
    "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL",
    "HELMOPC_TASK_TIMEOUT_S", "HELMOPC_SPEC", "FINHACK_REF", "FINHACK_RULE_MODE",
    "TUSHARE_TOKEN", "ALPHALENS_PYTHON", "QUANTSTATS_PYTHON", "QLIB_PYTHON",
)


def _env_table_names(doc: str) -> list[str]:
    """安装页环境变量表的各行第一格里列的变量名（一行可以用「/」「、」并列几个）。"""
    begin, end = _ENV_TABLE_SECTIONS[doc]
    section = (REPO / doc).read_text(encoding="utf-8").split(begin, 1)[1].split(end, 1)[0]
    return [n for ln in section.splitlines() if ln.startswith("| `")
            for n in re.findall(r"`([A-Z][A-Z0-9_]+)`", ln.split("|")[1])]


def test_every_env_var_the_code_reads_is_in_the_install_table():
    """安装页的环境变量表要覆盖源码与部署脚本读取的每一个变量——中英两份各自成表。

    开源项目自检 F-02：有 5 个变量全仓文档都没提，要读源码才知道它们存在。表靠人记必然再漏——
    这里让「代码新读了一个变量而文档没跟上」直接判红。
    2026-12-22 文档验证 D15-06：此前只认 QUANTMAN_ 前缀，而且「页面上任何地方提到过」就算数——英文页的表里没有
    QUANTMAN_TRUST_PROXY，只因排错段提到它就过了；FINHACK_RULE_MODE / HELMOPC_SPEC / FINHACK_REF 谁都没管；
    HELMOPC_* 那一行中英各出现两次、「不设时」还互相矛盾。现在：名字必须在表里有自己的一行，两份都是；
    非 QUANTMAN_ 前缀的用户向变量按 _OTHER_USER_VARS 对；同一张表里一个变量只能有一行。
    """
    names = _env_names_in_code()
    stale = sorted(set(_NOT_AN_ENV_VAR) - set(names))
    assert not stale, f"_NOT_AN_ENV_VAR 里有代码里已经不存在的名字，删掉它：{stale}"
    scanned = [p.read_text(encoding="utf-8", errors="replace")
               for pat in _CODE_GLOBS for p in REPO.glob(pat) if p.is_file() and p.stat().st_size <= 2_000_000]
    gone = [n for n in _OTHER_USER_VARS if not any(re.search(rf"\b{n}\b", t) for t in scanned)]
    assert not gone, f"_OTHER_USER_VARS 里有代码和部署文件都不再读的名字，删掉它：{gone}"
    want = {n for n in names if n not in _NOT_AN_ENV_VAR} | set(_OTHER_USER_VARS)
    for doc in _ENV_TABLE_SECTIONS:
        listed = _env_table_names(doc)
        dup = sorted({n for n in listed if listed.count(n) > 1})
        missing = sorted(want - set(listed))
        assert not dup, f"{doc} 的环境变量表里这些变量各出现了不止一行（合成一行，别各说各的）：{dup}"
        assert not missing, f"{doc} 的环境变量表漏了：" + "、".join(missing)


def test_api_reference_routes_are_generated_not_hand_copied():
    """docs/api.md 的接口清单由脚本从路由对象反射生成。新增 / 改了路由或文档串而没重新生成 → 这里判红：
    运行 .venv/bin/python scripts/gen_api_reference.py。"""
    import subprocess
    import sys

    doc = REPO / "docs" / "api.md"
    assert doc.is_file(), "docs/api.md 不见了：.venv/bin/python scripts/gen_api_reference.py 生成"
    text = doc.read_text(encoding="utf-8")
    assert "<!-- api:auto-start -->" in text and "<!-- api:auto-end -->" in text, "docs/api.md 缺自动生成段的标记"
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "gen_api_reference.py"), "--check"],
                       cwd=REPO, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr).strip()[-800:]


def test_every_docs_page_has_an_entry_point():
    """docs/ 下每一篇中文文档都要有入口：README 里链到、站点导航里列着、或站点首页链到——没人点得到等于没写。
    新加文档时三处至少补一处（站点导航在 site/docs/.vitepress/config.ts 与 site/scripts/sync-docs.py 的 NAV）。"""
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    nav = (REPO / "site" / "docs" / ".vitepress" / "config.ts").read_text(encoding="utf-8")
    home = (REPO / "site" / "docs" / "index.md").read_text(encoding="utf-8")
    orphan = [p.name for p in sorted(REPO.glob("docs/*.md"))
              if f"docs/{p.name}" not in readme and f"/docs/{p.stem}" not in nav and f"/docs/{p.stem}" not in home]
    assert not orphan, f"这些文档没有入口（README 或站点导航）：{orphan}"
