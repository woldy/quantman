"""文档里的数字不能靠记忆维护。

评审点名的漂移：同一个事实在仓库里有三种写法——中文 README「18 个」、英文 README「30 built-ins」、实际 33 个；
部署文档、镜像文件、编排文件、环境模板里还留着「30 个里 27 个不需要 finhack」的旧口径（现在是 33 / 30 / 24）。
这里把它从「记忆问题」变成「构建失败」：任务库一变，没跟着改的文档直接判红。
"""
from __future__ import annotations

import re
from pathlib import Path

from quantman import tasks as tk

REPO = Path(__file__).resolve().parents[1]
# 当前面向用户的文件。CHANGELOG 不在其内（那是当时的事实）；站点的文档副本 site/docs/docs/ 由 sync-docs.py
# 在构建时生成、不入库，所以不在这里扫。docs/tasks.md 的「实跑记录」写的是历史批次（如「新品种 11 个任务」），只核对拆开写的两个数。
FACING = ["README.md", "README.en.md", "ARCHITECTURE.md", "ROADMAP.md", "AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md",
          "GOVERNANCE.md", "Dockerfile", "compose.yaml", ".env.example", "install.sh", "docs/*.md", "deploy/**/*.sh",
          "deploy/**/*.py", "deploy/**/*.md", "site/docs/index.md", "site/docs/en/*.md", "docs/en/*.md"]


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
    """「33 个任务里 30 个」「30/33 个任务」「其中 24 个只要有开源行情」——拆开写的每个数都要对。"""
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
    rewrite = lambda m: f"]({mod.BLOB_BASE}{m.group('path')}{m.group('frag') or ''})"  # noqa: E731 — 与同步脚本同一条改写
    edited = []
    for src in sorted((REPO / "docs").glob("*.md")):
        dst = generated / src.name
        if dst.is_file() and mod.LINK.sub(rewrite, src.read_text(encoding="utf-8")) != dst.read_text(encoding="utf-8"):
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


def test_task_table_in_the_chinese_doc_matches_the_library():
    """docs/tasks.md 的任务总表逐个 id 对账：任务库加了任务没更新表（或删了没删行）就判红。"""
    ids = {t.id for t in tk.load_tasks(REPO / "no-such-data-root")}
    text = (REPO / "docs" / "tasks.md").read_text(encoding="utf-8").split("## 怎么跑", 1)[0]     # 只看「任务库」一节的总表
    listed = set(re.findall(r"^\|\s*`([a-z0-9][a-z0-9-]*)`\s*\|", text, re.M))
    assert listed == ids, f"总表与任务库不一致：表里有库里没有 {sorted(listed - ids)}；库里有表里没有 {sorted(ids - listed)}"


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


_ENV_TOKEN = re.compile(r"\bQUANTMAN_[A-Z0-9_]+\b")
# 同形但不是环境变量的记号：quantstats 适配器的子进程用这个前缀标记它的输出行
_NOT_AN_ENV_VAR = {"QUANTMAN_QS": "quantman/adapters/quantstats.py：适配器子进程输出的行首标记"}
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


def test_every_env_var_the_code_reads_is_in_the_install_table():
    """安装页的环境变量表要覆盖源码与部署脚本读取的每一个变量。

    开源项目自检 F-02：有 5 个变量全仓文档都没提，要读源码才知道它们存在。表靠人记必然再漏——
    这里让「代码新读了一个变量而文档没跟上」直接判红。
    """
    names = _env_names_in_code()
    stale = sorted(set(_NOT_AN_ENV_VAR) - set(names))
    assert not stale, f"_NOT_AN_ENV_VAR 里有代码里已经不存在的名字，删掉它：{stale}"
    for doc in ("docs/install.md", "docs/en/install.md"):
        text = (REPO / doc).read_text(encoding="utf-8")
        missing = [f"{n}（第一次出现在 {loc}）" for n, loc in sorted(names.items())
                   if n not in _NOT_AN_ENV_VAR and not re.search(rf"\b{n}\b", text)]
        assert not missing, f"{doc} 的环境变量表漏了：" + "；".join(missing)
