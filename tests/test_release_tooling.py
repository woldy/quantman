"""一键发版的步骤脚本（scripts/release.py）与它的两条工作流：每一步不对就停，且停在不可逆的动作之前。

发版撤不回来（PyPI 不许重传、不许删），所以这里对赌的不是「跑通了」，而是：
改版本号时历史提法与形似的数字不被误改、清单外的文件被拦下、[Unreleased] 为空时不发；
合并之前必需检查必须真的全绿（不是「有检查绿了」）；标签只能打在版本号对得上的合并提交上；
发完核对能把「PyPI 上的文件与发布页校验和不是同一份」这种事判出来。
"""
from __future__ import annotations

import base64
import importlib.util
import io
import re
import subprocess
import tarfile
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("qm_release", REPO / "scripts" / "release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load()
NEW, OLD, DATE, OLD_DATE = "0.1.4", "0.1.3", "2026-12-22", "2026-12-21"
CHANGELOG = ("# Changelog\n\n## [Unreleased]\n\n### Fixed — 2026-12-22：X\n\n- 修了 X\n\n"
             f"## [{OLD}] — {OLD_DATE}\n\n> 上一个版本\n")
BADGE = "site/docs/public/badges/release.svg"


def make_tree(tmp_path: Path, changelog: str = CHANGELOG) -> Path:
    """一棵只含版本号清单、变更记录与两份历史文件的最小树（内容形态照仓库里的真实写法）。"""
    files = {
        "pyproject.toml": '[project]\nversion = "0.1.3"\n',
        "quantman/__init__.py": '__version__ = "0.1.3"\n',
        "CITATION.cff": f'version: "{OLD}"\ndate-released: "{OLD_DATE}"\n',
        "README.md": f"> 最新版本 **v{OLD}**（{OLD_DATE}）\n\n自 0.1.0 起上 PyPI；0.1.30 是别的版本；10.1.3 不算。\n",
        "README.en.md": f"Latest release **v{OLD}** ({OLD_DATE}). Try {OLD}.1 too.\n",
        "docs/install.md": f"`pip install quantman=={OLD}`；镜像 `ghcr.io/woldy/quantman:{OLD}` 与 `:slim-{OLD}`\n",
        "docs/en/install.md": f"download `quantman-{OLD}-py3-none-any.whl`\n",
        "docs/deploy.md": f"release.yml@refs/tags/v{OLD}\n",
        "docs/compatibility.md": f"| QuantMan | {OLD} |\n",
        "GOVERNANCE.md": f"最新的小版本（当前 `v{OLD}`）\n",
        "SECURITY.md": f"最新正式版本是 [v{OLD}]（{OLD_DATE}）。\n",
        "site/docs/index.md": f"当前版本 v{OLD}。\n",
        "site/docs/en/index.md": f"Current release: v{OLD}.\n",
        "docs/tool-integration.md": f"QuantMan {OLD} · 外部工具 13 项\n",
        BADGE: f"<title>release: v{OLD}</title>\n",
        "CHANGELOG.md": changelog,
        "ROADMAP.md": f"- [x] 发 {OLD}\n",
        "docs/maintainers.md": f"- **新版本号**：如 `{OLD}`（只递增补丁号）\n",
        ".github/workflows/release-one-click.yml": f"    # 第一次真发版（v{OLD}）就停在这里\n",
    }
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
    return tmp_path


def _snapshot(tree: Path) -> dict[str, bytes]:
    return {str(p.relative_to(tree)): p.read_bytes() for p in tree.rglob("*") if p.is_file()}


def _write_bumped(tree: Path) -> None:
    for rel, text in R.plan_bump(tree, NEW, "这一版修了 X。", DATE)["writes"].items():
        (tree / rel).write_bytes(text.encode("utf-8"))
    (tree / BADGE).write_bytes(f"<title>release: v{NEW}</title>\n".encode())


# ───────── bump ─────────
def test_bump_replaces_the_current_version_everywhere_and_nothing_else(tmp_path):
    tree = make_tree(tmp_path)
    plan = R.plan_bump(tree, NEW, "这一版修了 X。\n第二行", DATE)
    assert (plan["old"], plan["old_date"]) == (OLD, OLD_DATE)
    assert plan["counts"]["README.md"] == 1 and plan["counts"]["docs/install.md"] == 3
    readme = plan["writes"]["README.md"]
    assert f"**v{NEW}**（{DATE}）" in readme, "「最新版本」与同一行的日期要跟着走"
    assert "自 0.1.0 起上 PyPI；0.1.30 是别的版本；10.1.3 不算。" in readme, "历史提法与形似的数字不动"
    assert f'date-released: "{DATE}"' in plan["writes"]["CITATION.cff"]
    assert f'__version__ = "{NEW}"' in plan["writes"]["quantman/__init__.py"]
    assert plan["writes"]["CHANGELOG.md"] == (
        "# Changelog\n\n## [Unreleased]\n\n"
        f"## [{NEW}] — {DATE}\n\n> 这一版修了 X。\n> 第二行\n\n"
        f"### Fixed — 2026-12-22：X\n\n- 修了 X\n\n## [{OLD}] — {OLD_DATE}\n\n> 上一个版本\n")
    assert plan["writes"]["site/docs/en/index.md"] == f"Current release: v{NEW}.\n", \
        "句末的句点不是版本号的一部分（本机预演时站点英文首页就是这样漏改的）"
    assert f"Try {OLD}.1 too." in plan["writes"]["README.en.md"], "四段的版本串不算当前版本"
    assert R.current_version(tree) == OLD, "算计划不落盘"
    assert plan["writes"]["docs/tool-integration.md"] == f"QuantMan {NEW} · 外部工具 13 项\n", "tools doctor 的原样输出跟着当前版本走"
    assert not {"docs/maintainers.md", ".github/workflows/release-one-click.yml"} & set(plan["writes"]), \
        "示例与当时的记录不换"


def _next_patch(version: str) -> str:
    a, b, c = (int(x) for x in version.split("."))
    return f"{a}.{b}.{c + 1}"


def test_bump_rehearsal_on_this_checkout_never_stops_on_the_lists(tmp_path, capsys):
    """在仓库的任意提交上预演改版本号（一键发版的第一步）：不许停在「这些文件也提到当前版本，却不在清单里」。
    2026-12-22 在分支头上点发版，第一步就停在这里——三个文件提到当前版本，两张清单里都没有它们。"""
    summary = tmp_path / "summary.txt"
    summary.write_text("预演：这一版含什么。\n", encoding="utf-8")
    files = [*R.doc_like_files(REPO), "CHANGELOG.md"]
    before = {rel: (REPO / rel).read_bytes() for rel in files}
    rc = R.main(["bump", "--version", _next_patch(R.current_version(REPO)), "--summary-file", str(summary)])
    out = capsys.readouterr().out
    assert {rel: (REPO / rel).read_bytes() for rel in files} == before, "预演不落盘"
    assert "不在清单里" not in out, out
    if "没有可发布的内容" in out:                      # 刚发完版、[Unreleased] 还空着：停下来是对的
        pytest.skip(out.strip())
    assert rc == 0, out


def _export_head(tmp_path: Path) -> Path | None:
    """把当前提交导出成一棵干净的树（不是工作区里没提交的改动）；不在 git 检出里就回 None。"""
    r = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", "HEAD"], capture_output=True)
    if r.returncode != 0:
        return None
    export = tmp_path / "tree"
    export.mkdir()
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tf:
        try:
            tf.extractall(export, filter="data")
        except TypeError:                               # Python 3.11.4 之前没有 filter 参数
            tf.extractall(export)
    return export


def _seed_unreleased(export: Path) -> bool:
    """导出树的 [Unreleased] 是空的就补一条（只写在这棵导出的树上），回「补没补」。

    发版分支上 [Unreleased] 刚被收走、是空的，bump 会按设计停下——预演用例要验的是「任意提交上预演不停」，
    「没有可发布的内容就停」由 test_bump_stops_and_touches_nothing 守住。2026-12-23 发 v0.1.5 时这条用例
    就在发版分支上红了，一键发版停在「等必需检查全绿」那一步。
    """
    changelog = export / "CHANGELOG.md"
    text = changelog.read_text(encoding="utf-8")
    head = re.search(r"^## \[Unreleased\]\n", text, re.M)
    if not head:
        return False
    first = re.search(r"^## \[", text[head.end():], re.M)
    if first is None or text[head.end():head.end() + first.start()].strip():
        return False
    changelog.write_text(text[:head.end()] + "\n- 预演用的一条。\n" + text[head.end():], encoding="utf-8")
    return True


def _bump(export: Path, tmp_path: Path, new: str) -> list[str]:
    summary = tmp_path / "summary.txt"
    summary.write_text("这一版修了 X。", encoding="utf-8")
    return ["--version", new, "--summary-file", str(summary), "--date", DATE, "--tree", str(export)]


def test_bump_then_check_passes_on_a_clean_export_of_the_current_commit(tmp_path, capsys):
    """把当前提交导出成一棵干净的树，真走一遍「改版本号 → 重新生成徽章 → 核对」：一步都不许停。
    导出的是提交里的内容（不是工作区里没提交的改动），写盘只落在这棵导出的树上。"""
    export = _export_head(tmp_path)
    if export is None:
        pytest.skip("不在 git 检出里跑，导不出当前提交")
    _seed_unreleased(export)
    new = _next_patch(R.current_version(export))
    args = _bump(export, tmp_path, new)
    assert R.main(["bump", *args, "--write"]) == 0, capsys.readouterr().out
    (export / BADGE).write_bytes(f"<title>release: v{new}</title>\n".encode())      # 真流程里由 make_badges.py 生成
    assert R.main(["check", "--tree", str(export)]) == 0, capsys.readouterr().out
    tools_doc = (export / "docs" / "tool-integration.md").read_text(encoding="utf-8")
    assert f"QuantMan {new} · 外部工具" in tools_doc, "tools doctor 的原样输出换成了新版本号"


def test_bump_preview_passes_again_right_after_a_bump(tmp_path, capsys):
    """发版分支上 [Unreleased] 刚被收走、是空的：预演照样要走通（不依赖这条用例恰好在哪个分支上跑）。"""
    export = _export_head(tmp_path)
    if export is None:
        pytest.skip("不在 git 检出里跑，导不出当前提交")
    _seed_unreleased(export)
    first = _next_patch(R.current_version(export))
    assert R.main(["bump", *_bump(export, tmp_path, first), "--write"]) == 0, capsys.readouterr().out
    text = (export / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{first}]" in text and "## [Unreleased]" in text, "第一次改版本号把上一版的 [Unreleased] 收成了版本标题"
    # 不补内容：空 [Unreleased] 按设计停
    second = _next_patch(first)
    with pytest.raises(R.Stop, match="没有可发布的内容"):
        R.plan_bump(export, second, "这一版修了 X。", DATE)
    assert _seed_unreleased(export) is True, "补了一条待发布内容"
    assert R.main(["bump", *_bump(export, tmp_path, second), "--write"]) == 0, capsys.readouterr().out


@pytest.mark.parametrize(("mutate", "new", "summary", "needle"), [
    (lambda t: (t / "docs/faq.md").write_text(f"当前 {OLD}\n"), NEW, "x", "不在清单里"),
    (lambda t: (t / "CHANGELOG.md").write_bytes(f"# Changelog\n\n## [Unreleased]\n\n## [{OLD}] — {OLD_DATE}\n\n> x\n".encode()),
     NEW, "x", "没有可发布的内容"),
    (lambda t: None, OLD, "x", "不比当前版本"),
    (lambda t: None, "0.2.0", "x", "只递增补丁号"),
    (lambda t: None, "0.1.4rc1", "x", "X.Y.Z"),
    (lambda t: (t / "GOVERNANCE.md").unlink(), NEW, "x", "清单烂了"),
    (lambda t: (t / "docs/maintainers.md").unlink(), NEW, "x", "清单烂了"),
    (lambda t: (t / "CHANGELOG.md").write_bytes(CHANGELOG.replace(f"## [{OLD}] — {OLD_DATE}", "## [0.1.2] — 2026-12-20").encode()),
     NEW, "x", "第一条版本标题"),
    (lambda t: None, NEW, "  \n\n", "引言是空的"),
])
def test_bump_stops_and_touches_nothing(tmp_path, mutate, new, summary, needle):
    tree = make_tree(tmp_path)
    mutate(tree)
    before = _snapshot(tree)
    with pytest.raises(R.Stop, match=needle):
        R.plan_bump(tree, new, summary, DATE)
    assert _snapshot(tree) == before


def test_bump_cli_writes_only_with_the_flag_and_hands_values_to_the_next_steps(tmp_path, capsys, monkeypatch):
    tree = make_tree(tmp_path)
    summary, out = tmp_path / "summary.txt", tmp_path / "output.txt"
    summary.write_text("这一版修了 X。\n", encoding="utf-8")
    out.write_text("", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    before = _snapshot(tree)
    rc = R.main(["bump", "--version", NEW, "--summary-file", str(summary), "--date", DATE, "--tree", str(tree)])
    assert rc == 0 and _snapshot(tree) == before and "没有写盘" in capsys.readouterr().out
    assert out.read_text(encoding="utf-8") == "", "预演不向后续步骤交值"
    rc = R.main(["bump", "--version", NEW, "--summary-file", str(summary), "--date", DATE, "--tree", str(tree),
                 "--write", "--branch", f"release-dryrun/v{NEW}"])
    assert rc == 0 and _snapshot(tree) != before
    assert out.read_text(encoding="utf-8") == (
        f"version={NEW}\nprevious={OLD}\nbranch=release-dryrun/v{NEW}\n"
        f"title=release: v{NEW}——这一版修了 X。\ntag_message=v{NEW}：这一版修了 X。\n")
    assert R.release_meta(NEW, OLD, f"release/v{NEW}", "\n  第一行\n")["title"] == f"release: v{NEW}——第一行"


def test_open_pr_refuses_what_it_should_and_marks_rehearsals_as_draft(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "woldy/quantman")
    monkeypatch.setenv("GH_TOKEN", "sekret")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    title, body = tmp_path / "title.txt", tmp_path / "body.md"
    title.write_text(f"release: v{NEW}——这一版修了 X\n", encoding="utf-8")
    body.write_text("说明", encoding="utf-8")
    open_prs, posts = [[{"number": 9}]], []
    reply = {"status": 201, "data": {"number": 11, "html_url": "https://github.com/woldy/quantman/pull/11",
                                    "head": {"sha": "b" * 40}}}

    def answers(method, path, payload):
        if method == "GET":
            assert "state=open&head=woldy:release/v0.1.4" in path, path
            return 200, open_prs[0]
        posts.append(payload)
        return reply["status"], reply["data"]

    monkeypatch.setattr(R.GitHub, "from_env", lambda: Fake(answers))
    args = ["open-pr", "--branch", f"release/v{NEW}", "--title-file", str(title), "--body-file", str(body)]

    assert R.main(args) == 2
    assert "停：分支 release/v0.1.4 上已有未合并请求 #9" in capsys.readouterr().out and posts == [], "同一分支上已有请求时不重复开"
    open_prs[0] = []
    title.write_text("\n", encoding="utf-8")
    assert R.main(args) == 2 and posts == [], "标题是空的（上一步没交出来）不开请求"
    assert "是空的" in capsys.readouterr().out
    title.write_text(f"release: v{NEW}——这一版修了 X\n", encoding="utf-8")
    reply.update(status=403, data={"message": "GitHub Actions is not permitted to create or approve pull requests"})
    assert R.main(args) == 2
    assert "Allow GitHub Actions to create and approve pull requests" in capsys.readouterr().out, \
        "仓库没开「允许 Actions 创建合并请求」时要说清去哪开（第三次真演练停在这里）"
    reply.update(status=201, data={"number": 11, "html_url": "https://github.com/woldy/quantman/pull/11", "head": {"sha": "b" * 40}})

    outputs = tmp_path / "output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    posts.clear()                                  # 前面被拒的那几次也各发过一次请求
    assert R.main([*args, "--draft"]) == 0
    assert posts == [{"title": f"【演练】release: v{NEW}——这一版修了 X", "head": f"release/v{NEW}", "base": "main",
                      "body": "说明", "draft": True}], "演练开的请求是草稿，标题带【演练】"
    assert outputs.read_text(encoding="utf-8") == (
        f"pr=11\nhead={'b' * 40}\nurl=https://github.com/woldy/quantman/pull/11\n")


# ───────── check ─────────
def test_check_names_what_is_still_stale(tmp_path):
    tree = make_tree(tmp_path)
    for rel, text in R.plan_bump(tree, NEW, "这一版修了 X。", DATE)["writes"].items():
        (tree / rel).write_bytes(text.encode("utf-8"))           # 徽章故意不重新生成
    problems = R.tree_problems(tree)
    assert len(problems) == 1 and problems[0].startswith(BADGE) and "make_badges.py" in problems[0]
    (tree / BADGE).write_bytes(f"<title>release: v{NEW}</title>\n".encode())
    assert R.tree_problems(tree) == []
    (tree / "quantman/__init__.py").write_bytes(b'__version__ = "0.1.2"\n')
    assert any("__version__" in p for p in R.tree_problems(tree))


def test_check_staged_set_and_changelog_shape(tmp_path, capsys):
    tree = make_tree(tmp_path)
    _write_bumped(tree)
    staged = tmp_path / "staged.txt"
    staged.write_text("README.md\nCHANGELOG.md\n", encoding="utf-8")
    assert R.main(["check", "--tree", str(tree), "--staged-file", str(staged)]) == 0
    staged.write_text("README.md\nquantman/agent.py\n", encoding="utf-8")
    assert R.main(["check", "--tree", str(tree), "--staged-file", str(staged)]) == 2
    assert "quantman/agent.py" in capsys.readouterr().out
    staged.write_text("\n", encoding="utf-8")
    assert R.main(["check", "--tree", str(tree), "--staged-file", str(staged)]) == 2
    (tree / "CHANGELOG.md").write_bytes(CHANGELOG.encode("utf-8"))
    assert any("CHANGELOG.md 顶部" in p for p in R.tree_problems(tree))


def test_check_on_a_tree_inside_another_checkout_lists_its_own_files(tmp_path):
    """测试目录落在别的检出里时，不能把外面那个仓库的文件当成这棵树的。"""
    make_tree(tmp_path)
    (tmp_path / "docs/faq.md").write_text(f"当前 {OLD}\n", encoding="utf-8")
    with pytest.raises(R.Stop, match="docs/faq.md"):
        R.plan_bump(tmp_path, NEW, "x", DATE)


# ───────── 必需检查的判定 ─────────
def test_required_contexts_are_the_ci_jobs():
    names = R.required_contexts(REPO)
    ci = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    assert names == [job["name"] for job in ci["jobs"].values()] and len(names) == 5


def _run(name, conclusion, status="completed", at="2026-12-22T01:00:00Z", app="github-actions"):
    return {"name": name, "status": status, "conclusion": conclusion, "app": {"slug": app}, "completed_at": at,
            "started_at": at, "created_at": at}


def test_verdict_takes_the_latest_result_of_each_required_check():
    req = ["a", "b"]
    assert R.verdict([_run("a", "success"), _run("b", "success")], req) == ("ok", [])
    assert R.verdict([_run("a", "success")], req)[0] == "pending"                       # 少一道不行
    assert R.verdict([_run("a", "success"), _run("b", "success", status="in_progress")], req)[0] == "pending"
    assert R.verdict([_run("a", "failure"), _run("b", "success")], req)[0] == "failed"
    assert R.verdict([_run("a", "success"), _run("b", "success", app="dependabot")], req)[0] == "pending", \
        "别的应用报的同名检查不算数"
    rerun = [_run("a", "failure", at="2026-12-22T01:00:00Z"), _run("a", "success", at="2026-12-22T02:00:00Z"),
             _run("b", "success")]
    assert R.verdict(rerun, req) == ("ok", []), "重跑后取最近一次的结果"
    assert R.verdict([_run("a", "success", at="2026-12-22T01:00:00Z"),
                      _run("a", "failure", at="2026-12-22T02:00:00Z"), _run("b", "success")], req)[0] == "failed"


# ───────── ship ─────────
class Fake:
    """按脚本演 GitHub 接口：answers(method, path, body) → (状态码, 数据)；记下每一次调用。"""

    def __init__(self, answers):
        self.answers, self.calls = answers, []
        self.repo = "woldy/quantman"

    def call(self, method, path, body=None):
        self.calls.append((method, path.split("?")[0], body))
        return self.answers(method, path, body)

    def get(self, path):
        status, data = self.call("GET", path)
        if status != 200:
            raise R.Stop(f"GET {path} → {status}")
        return data

    def file_at(self, path, ref):
        data = self.get(f"/repos/{self.repo}/contents/{path}?ref={ref}")
        return base64.b64decode(data["content"])


def _pr(**over):
    base = {"number": 7, "state": "open", "draft": False, "merged": False, "base": {"ref": "main"},
            "head": {"sha": "b" * 40}, "merge_commit_sha": None}
    return {**base, **over}


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _world(tree_state):
    """tree_state 是个可变字典：pr / check_runs / runs / merge_status / pyproject / tag / dispatch / release_runs。"""
    s = tree_state

    def answers(method, path, body):
        if method == "GET" and path == "/repos/woldy/quantman/pulls/7":
            return 200, s["pr"]
        if method == "GET" and "/check-runs" in path:
            return 200, {"check_runs": s["check_runs"]}
        if method == "GET" and "/actions/runs?" in path:
            return 200, {"workflow_runs": s.get("runs", [])}
        if method == "PUT" and path.endswith("/merge"):
            if body != {"merge_method": "squash", "sha": "b" * 40}:
                return 405, {"message": "sha 不对"}
            s["pr"] = _pr(merged=True, merge_commit_sha="m" * 40)
            return s.get("merge_status", (200, {"sha": "m" * 40, "merged": True}))
        if method == "GET" and path.startswith("/repos/woldy/quantman/contents/pyproject.toml"):
            return 200, {"content": _b64(s.get("pyproject", f'[project]\nversion = "{NEW}"\n'))}
        if method == "GET" and path == "/repos/woldy/quantman/git/ref/tags/v0.1.4":
            return s.get("tag", (404, {"message": "Not Found"}))
        if method == "GET" and path.startswith("/repos/woldy/quantman/git/tags/"):
            return 200, {"object": {"sha": s["tag_pointee"], "type": "commit"}}
        if method == "POST" and path == "/repos/woldy/quantman/git/tags":
            s["tag"] = (200, {"object": {"sha": "t" * 40, "type": "tag"}})
            return 201, {"sha": "t" * 40}
        if method == "POST" and path == "/repos/woldy/quantman/git/refs":
            return 201, {"ref": "refs/tags/v0.1.4"}
        if method == "DELETE":
            return 204, None
        if method == "POST" and path.endswith("/dispatches"):
            s["dispatched"] = s.get("dispatched", 0) + 1
            return s.get("dispatch", (204, None))
        if method == "GET" and "/workflows/release.yml/runs" in path:
            return 200, {"workflow_runs": s["release_runs"]}
        raise AssertionError(f"意料之外的调用 {method} {path}")

    return Fake(answers)


GREEN = [_run(n, "success") for n in "abcde"]
PENDING = [_run("a", None, status="in_progress", at=None)]


def _clock():
    now = [1_000_000.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    return sleep, (lambda: now[0])


def _ship(fake, **over):
    sleep, clock = _clock()
    logs: list[str] = []
    kw = {"pr": 7, "version": NEW, "tag_message": "v0.1.4：这一版修了 X", "required": list("abcde"), "wait_minutes": 30,
          "dispatch": True, "watch": True, "sleep": sleep, "clock": clock, "log": logs.append,
          "branch": "release/v0.1.4", "release_minutes": 5}
    kw.update(over)
    return R.ship(fake, **kw), logs


def _writes(fake):
    return [(m, p) for m, p, _b in fake.calls if m != "GET"]


def test_ship_merges_tags_dispatches_and_waits_in_that_order():
    s = {"pr": _pr(), "check_runs": PENDING, "runs": [{"name": "ci", "status": "action_required"}],
         "release_runs": [{"status": "in_progress", "head_sha": "m" * 40, "head_branch": "v0.1.4",
                           "created_at": "2030-01-01T00:00:00Z", "conclusion": None, "html_url": "u"}]}
    fake = _world(s)
    polls = {"n": 0}

    def flip():
        polls["n"] += 1
        if polls["n"] == 1:
            assert any("等人批准" in ln for ln in logs), "检查在等批准时要说清去哪点"
            s["check_runs"], s["runs"] = GREEN, []
        if polls["n"] == 2:
            s["release_runs"] = [{"status": "completed", "head_sha": "m" * 40, "head_branch": "v0.1.4",
                                  "created_at": "2030-01-01T00:00:00Z", "conclusion": "success", "html_url": "u"}]

    sleep, clock = _clock()
    logs: list[str] = []
    result = R.ship(fake, pr=7, version=NEW, tag_message="v0.1.4：这一版修了 X", required=list("abcde"), wait_minutes=30,
                    dispatch=True, watch=True, sleep=lambda sec: (sleep(sec), flip()), clock=clock, log=logs.append,
                    branch="release/v0.1.4", release_minutes=5)
    assert _writes(fake) == [
        ("PUT", "/repos/woldy/quantman/pulls/7/merge"),
        ("POST", "/repos/woldy/quantman/git/tags"),
        ("POST", "/repos/woldy/quantman/git/refs"),
        ("DELETE", "/repos/woldy/quantman/git/refs/heads/release%2Fv0.1.4"),
        ("POST", "/repos/woldy/quantman/actions/workflows/release.yml/dispatches"),
    ]
    bodies = {p: b for _m, p, b in fake.calls if b is not None}
    assert bodies["/repos/woldy/quantman/git/tags"] == {"tag": "v0.1.4", "message": "v0.1.4：这一版修了 X",
                                                        "object": "m" * 40, "type": "commit"}
    assert bodies["/repos/woldy/quantman/actions/workflows/release.yml/dispatches"] == {"ref": "v0.1.4"}
    assert result["commit"] == "m" * 40 and result["tag"] == "v0.1.4"


@pytest.mark.parametrize(("state", "over", "needle", "absent"), [
    ({"check_runs": [_run("c", "failure")] + [_run(n, "success") for n in "abde"]}, {}, "有必需检查没过", "merge"),
    ({"check_runs": PENDING}, {"wait_minutes": 0}, "等了太久", "merge"),
    ({"check_runs": GREEN, "merge_status": (405, {"message": "Base branch was modified"})}, {}, "合并被拒", "git/tags"),
    ({"check_runs": GREEN, "pyproject": '[project]\nversion = "0.1.3"\n'}, {}, "不打标签", "git/tags"),
    ({"check_runs": GREEN, "tag": (200, {"object": {"sha": "z" * 40, "type": "commit"}})}, {}, "指向别的提交", "git/tags"),
    ({"check_runs": GREEN, "tag": (200, {"object": {"sha": "t" * 40, "type": "tag"}}), "tag_pointee": "z" * 40}, {},
     "指向别的提交", "git/tags"),
    ({"check_runs": GREEN, "dispatch": (403, {"message": "Resource not accessible"})}, {}, "手动运行", None),
    ({"check_runs": GREEN, "release_runs": [{"status": "completed", "head_sha": "m" * 40, "head_branch": "v0.1.4",
                                             "created_at": "2030-01-01T00:00:00Z", "conclusion": "failure",
                                             "html_url": "u"}]}, {}, "没有全绿", None),
])
def test_ship_stops_before_the_next_irreversible_step(state, over, needle, absent):
    s = {"pr": _pr(), "runs": [], "release_runs": []}
    s.update(state)
    fake = _world(s)
    with pytest.raises(R.Stop, match=needle):
        _ship(fake, **over)
    done = [p for _m, p in _writes(fake)]
    if absent is not None:
        assert not any(absent in p for p in done), done


def test_wait_for_checks_says_so_when_the_runs_are_waiting_for_approval():
    """真环境里等批准的运行是 status=completed、conclusion=action_required，头提交上还没有任何检查记录——
    只看 status 会把它当成「什么都没在跑」，不说去哪点。"""
    s = {"pr": _pr(), "check_runs": [], "runs": [{"name": "ci", "status": "completed", "conclusion": "action_required"}]}
    logs: list[str] = []
    with pytest.raises(R.Stop, match="等了太久"):
        R.wait_for_checks(_world(s), 7, list("abcde"), deadline=0, sleep=lambda sec: None, clock=lambda: 1.0, log=logs.append)
    assert any("等人批准" in ln for ln in logs), logs
    s["runs"] = [{"name": "ci", "status": "waiting", "conclusion": None}]
    logs.clear()
    with pytest.raises(R.Stop):
        R.wait_for_checks(_world(s), 7, list("abcde"), deadline=0, sleep=lambda sec: None, clock=lambda: 1.0, log=logs.append)
    assert any("运行状态：waiting" in ln and "等人批准" not in ln for ln in logs), logs


def test_ship_resumes_when_already_merged_or_tag_already_points_there():
    s = {"pr": _pr(merged=True, merge_commit_sha="m" * 40), "tag": (200, {"object": {"sha": "t" * 40, "type": "tag"}}),
         "tag_pointee": "m" * 40, "release_runs": []}
    fake = _world(s)
    result, _logs = _ship(fake, watch=False)
    assert result["commit"] == "m" * 40
    done = _writes(fake)
    assert not any(p.endswith("/merge") for _m, p in done) and not any(p == "/repos/woldy/quantman/git/tags" for _m, p in done)
    assert ("POST", "/repos/woldy/quantman/actions/workflows/release.yml/dispatches") in done, "重跑时派发照做"


def test_ship_refuses_a_draft_or_a_closed_request():
    for pr, needle in ((_pr(draft=True), "草稿"), (_pr(state="closed"), "未合并请求")):
        s = {"pr": pr}
        fake = _world(s)
        with pytest.raises(R.Stop, match=needle):
            _ship(fake)
        assert _writes(fake) == []


def test_ship_without_dispatch_stops_after_tagging():
    s = {"pr": _pr(), "check_runs": GREEN, "runs": []}
    fake = _world(s)
    result, logs = _ship(fake, dispatch=False, branch="")
    assert result["tag"] == "v0.1.4"
    assert not any(p.endswith("/dispatches") for _m, p in _writes(fake))
    assert any("手动运行" in ln for ln in logs)


# ───────── verify ─────────
SUMS = f"{'a' * 64}  quantman-{NEW}-py3-none-any.whl\n{'b' * 64}  quantman-{NEW}.tar.gz\n"


def _release_world(tmp_path: Path, digest=None, description=None):
    readme = tmp_path / "README.md"
    readme.write_text(f"# QuantMan\n\n最新版本 v{NEW}\n", encoding="utf-8")
    rel = {"tag_name": f"v{NEW}", "draft": False, "prerelease": False,
           "assets": [{"name": n, "url": f"https://api.github.com/repos/woldy/quantman/releases/assets/{i}"}
                      for i, n in enumerate(sorted(R.release_assets(NEW)))]}
    pypi = {"urls": [{"filename": f"quantman-{NEW}-py3-none-any.whl",
                      "digests": {"sha256": digest or "a" * 64}},
                     {"filename": f"quantman-{NEW}.tar.gz", "digests": {"sha256": "b" * 64}}],
            "info": {"description": readme.read_text(encoding="utf-8") if description is None else description}}

    class FakeVerify(Fake):
        def download(self, url):
            return SUMS.encode("utf-8")

        def file_at(self, path, ref):
            assert (path, ref) == ("README.md", f"v{NEW}")
            return readme.read_bytes()

    fake = FakeVerify(lambda method, path, body: (200, rel) if "/releases/tags/" in path else (404, {}))
    return fake, pypi


def test_verify_passes_when_pypi_matches_the_release_page(tmp_path, capsys):
    fake, pypi = _release_world(tmp_path)
    sleep, clock = _clock()
    seen = []
    assert R.verify(fake, NEW, lambda v: pypi, lambda tag, token: (seen.append(tag), 200)[1],
                    deadline=0, sleep=sleep, clock=clock) == []
    assert seen == [NEW, f"slim-{NEW}", "latest", "slim"]
    assert "逐条相同" in capsys.readouterr().out


def test_verify_catches_a_file_that_is_not_the_one_on_the_release_page(tmp_path):
    fake, pypi = _release_world(tmp_path, digest="c" * 64)
    sleep, clock = _clock()
    problems = R.verify(fake, NEW, lambda v: pypi, lambda tag, token: 200, deadline=0, sleep=sleep, clock=clock)
    assert len(problems) == 1 and "摘要" in problems[0] and "对不上" in problems[0]


def test_verify_catches_a_stale_pypi_description_and_a_missing_image(tmp_path):
    fake, pypi = _release_world(tmp_path, description=f"# QuantMan\n\n最新版本 v{OLD}\n")
    sleep, clock = _clock()
    problems = R.verify(fake, NEW, lambda v: pypi, lambda tag, token: 404 if tag == "latest" else 200,
                        deadline=0, sleep=sleep, clock=clock)
    assert any("项目页说明" in p for p in problems) and any(p.startswith("镜像标签 latest") for p in problems)


def test_verify_waits_for_the_pypi_index_then_judges(tmp_path):
    fake, pypi = _release_world(tmp_path)
    sleep, clock = _clock()
    calls = {"n": 0}

    def late(v):
        calls["n"] += 1
        return pypi if calls["n"] >= 3 else None

    assert R.verify(fake, NEW, late, lambda tag, token: 200, deadline=clock() + 3600, sleep=sleep, clock=clock) == []
    assert calls["n"] == 3
    problems = R.verify(fake, NEW, lambda v: None, lambda tag, token: 200, deadline=0, sleep=sleep, clock=clock)
    assert any("PyPI 上没有" in p for p in problems)


def test_release_asset_download_follows_the_redirect_without_the_token(monkeypatch):
    seen = []

    def fake_request(url, headers, token="", data=None, method=None):
        seen.append((url, token))
        return (302, b"", "https://objects.example/signed") if "releases/assets" in url else (200, b"abc", "")

    monkeypatch.setattr(R, "_request", fake_request)
    gh = R.GitHub("woldy/quantman", "sekret")
    assert gh.download("https://api.github.com/repos/woldy/quantman/releases/assets/1") == b"abc"
    assert [t for _u, t in seen] == ["sekret", ""], "跳转到对象存储的那一跳不带令牌"
    with pytest.raises(R.Stop, match="不是本仓库接口"):
        gh.download("https://evil.example/repos/woldy/quantman/releases/assets/1")
