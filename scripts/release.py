#!/usr/bin/env python3
"""一键发版的步骤脚本：改版本号 → 核对 → 开请求 → 等检查、合并、打标签 → 发完核对。

由 .github/workflows/release-one-click.yml 逐步调用（Actions 页「Run workflow」）；每一步不对就停下并把原因说清（退出码 2），
不猜、不替人决定。发版是不可撤回的动作，所以顺序上只有一样东西是不可逆的（标签触发发布流水线），它前面的每一步
都先核对再走：合并前等主分支的必需检查全绿，打标签前再读一遍合并提交上的版本号。

  bump     改版本号：「当前版本」的写法整体换成新版本号，变更记录的 [Unreleased] 收成新版本并写一段引言
  check    核对改完的树：上一个版本号一处不剩、版本真源一致、变更记录顶部结构对、这次提交只动了该动的文件
  pr-body  生成发版请求的说明（勾选项只勾这一步真做过的）
  open-pr  开请求（演练开草稿）
  ship     等必需检查全绿 → 压缩合并 → 在合并提交上打附注标签 → 派发发布流水线 → 等它跑完
  verify   发完核对：发布页附件、PyPI 的文件摘要与项目说明、镜像标签

令牌只从环境变量读（GH_TOKEN / GITHUB_TOKEN），不进命令行参数、不打印。工作流自带的令牌建的请求，检查会停在
「等待批准」，要一个有写权限的人在请求页点一下才跑（GitHub 的规定，防递归触发）——ship 会一直等到你点。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
HEADING = re.compile(r"^## \[(?P<ver>\d+\.\d+\.\d+)\] [—-] (?P<date>\d{4}-\d{2}-\d{2})[ \t]*$", re.M)
RELEASE_WORKFLOW = "release.yml"
OK_CONCLUSIONS = ("success", "skipped", "neutral")

# 「当前版本」的写法所在的文件：里面出现的旧版本号全部是「现在这一版」的意思，整体换成新版本号。
# 新增一处要跟的位置而没列进来：文档口径用例（tests/test_docs_consistency.py）判红并点名，再把它加到这里。
CURRENT_FILES = (
    "pyproject.toml", "quantman/__init__.py", "CITATION.cff",
    "README.md", "README.en.md",
    "docs/install.md", "docs/en/install.md", "docs/deploy.md", "docs/compatibility.md",
    "GOVERNANCE.md", "SECURITY.md",
    "site/docs/index.md", "site/docs/en/index.md",
    # 「QuantMan 0.1.4 · 外部工具 13 项」是 tools doctor 的原样输出：跟着当前版本走（放进历史清单，check 会判「还写着上一个版本」）
    "docs/tool-integration.md",
)
# 允许继续提到当前版本号的文件（不换、不拦）：变更记录是当时的事实，路线图里已勾选的条目是历史；发版流程自己的文档与
# 工作流里写的是示例或当时的记录。每个带一句理由——「示例」哪天被写成「现在这一版」，就从这里挪到 CURRENT_FILES。
HISTORY_FILES: dict[str, str] = {
    "CHANGELOG.md": "变更记录是当时的事实",
    "ROADMAP.md": "已勾选的条目是历史",
    ".github/workflows/release-one-click.yml": "「第一次真发版（v0.1.4）就停在这里」是当时的记录；输入提示与报错里的「如 0.1.4」是示例",
    "docs/maintainers.md": "「新版本号：如 0.1.4」是填什么的示例，不是「现在这一版」",
}
# 生成物：不在上面两张清单里，由 site/scripts/make_badges.py 与 sync-docs.py 重新生成，check 子命令核对。
GENERATED = ("site/docs/public/badges/release.svg",)
# 「像文档或配置」的文件——与 tests/test_docs_consistency.py 的扫描集同一口径
DOC_SUFFIXES = (".md", ".yaml", ".yml", ".toml", ".cff", ".sh")
DOC_NAMES = ("Dockerfile", ".env.example", "config.ts")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", ".mypy_cache", ".pytest_cache",
             ".ruff_cache", ".tox"}


class Stop(Exception):
    """这一步不对：停下来，把原因说清。"""


# ───────── 版本号 ─────────
def _read(tree: Path, rel: str) -> str:
    return (tree / rel).read_bytes().decode("utf-8")      # 不做换行转换：换回去时逐字节只差该改的地方


# 版本号作为一个完整的记号：前面不是数字或小数点（10.1.3 不算），后面不接字母、数字、下划线或「.数字」
# （0.1.30、0.1.3.1、0.1.3rc1 不算）。句末的句点不算——「Current release: v0.1.3.」里的版本号要认
# （本机预演时站点英文首页就是这样漏改的）。
def _token(version: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\d.]){re.escape(version)}(?![A-Za-z0-9_]|\.\d)")


def _tokens(text: str, version: str) -> int:
    return len(_token(version).findall(text))


def _swap(text: str, old: str, new: str) -> str:
    return _token(old).sub(new, text)


def _triple(version: str) -> tuple[int, int, int]:
    a, b, c = version.split(".")
    return int(a), int(b), int(c)


def current_version(tree: Path) -> str:
    m = re.search(r'^version\s*=\s*"([^"]+)"', _read(tree, "pyproject.toml"), re.M)
    if not m:
        raise Stop("pyproject.toml 里找不到 version")
    return m.group(1)


def doc_like_files(tree: Path) -> list[str]:
    """检出里像文档或配置的文件（相对路径）：受跟踪的加没被忽略的新文件；不在 git 检出里（或在别的检出里面）
    就按目录走一遍。"""
    top = subprocess.run(["git", "-C", str(tree), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if top.returncode == 0 and top.stdout.strip() == str(tree.resolve()):
        r = subprocess.run(["git", "-C", str(tree), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, check=True, timeout=60)
        names = [n.decode("utf-8") for n in r.stdout.split(b"\0") if n]
    else:
        names = []
        for root, dirs, files in os.walk(tree):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            names += [os.path.relpath(os.path.join(root, f), tree) for f in files]
    return sorted(n for n in names
                  if n.lower().endswith(DOC_SUFFIXES) or Path(n).name in DOC_NAMES or n in GENERATED)


# ───────── bump ─────────
def plan_bump(tree: Path, new: str, summary: str, date: str) -> dict[str, Any]:
    """算出要写的东西，先不落盘。任何一处对不上就停，一个字节不动。"""
    old = current_version(tree)
    if not VERSION.match(new):
        raise Stop(f"版本号要写成 X.Y.Z（现在是 {new!r}）；预发布号不走这条流程")
    if _triple(new) <= _triple(old):
        raise Stop(f"新版本 {new} 不比当前版本 {old} 大")
    if old.startswith("0.") and old.split(".")[:2] != new.split(".")[:2]:
        raise Stop(f"1.0 之前只递增补丁号（GOVERNANCE.md「版本与发版」）：{old} → {new} 不行；升次版本号按 "
                   "docs/maintainers.md 的手工步骤走")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        raise Stop(f"日期要写成 YYYY-MM-DD（现在是 {date!r}）")

    stray = {}
    for rel in doc_like_files(tree):
        if rel in HISTORY_FILES or rel in GENERATED:
            continue
        n = _tokens(_read(tree, rel), old)
        if n and rel not in CURRENT_FILES:
            stray[rel] = n
    if stray:
        raise Stop("这些文件也提到当前版本，却不在清单里——是历史提法就加进 HISTORY_FILES，是要跟着改的就加进 CURRENT_FILES："
                   + "、".join(f"{k}（{v} 处）" for k, v in stray.items()))
    missing = [rel for rel in (*CURRENT_FILES, *HISTORY_FILES) if not (tree / rel).is_file()]
    if missing:
        raise Stop(f"清单里有不存在的文件（清单烂了）：{missing}")

    # 变更记录：顶部是 [Unreleased]，其下第一条版本标题是当前版本；[Unreleased] 下面必须有东西
    cl = _read(tree, "CHANGELOG.md")
    head = re.search(r"^## \[Unreleased\]\n", cl, re.M)
    if not head:
        raise Stop("CHANGELOG.md 里找不到顶部的「## [Unreleased]」")
    first = HEADING.search(cl, head.end())
    if not first or first.group("ver") != old:
        raise Stop(f"CHANGELOG.md 的 [Unreleased] 下面第一条版本标题应是当前版本 {old}，"
                   f"现在是 {first.group('ver') if first else '找不到'}")
    if any(h.group("ver") == new for h in HEADING.finditer(cl)):
        raise Stop(f"CHANGELOG.md 里已经有 [{new}]：这个版本是不是发过了？")
    body = cl[head.end():first.start()].strip("\n")
    if not body.strip():
        raise Stop("没有可发布的内容：CHANGELOG.md 的 [Unreleased] 是空的（先按贡献指南把这一版的变化记进去）")
    old_date = first.group("date")
    intro = "\n".join("> " + ln.strip() for ln in summary.splitlines() if ln.strip())
    if not intro:
        raise Stop("这一版的引言是空的：用 --summary-file 给一段话，说明这一版含什么")

    writes: dict[str, str] = {}
    counts: dict[str, int] = {}
    for rel in CURRENT_FILES:
        text = _read(tree, rel)
        counts[rel] = _tokens(text, old)
        if not counts[rel]:
            continue
        out = []
        for ln in text.split("\n"):
            if _tokens(ln, old):
                ln = _swap(ln, old, new)
                if old_date != date:
                    ln = ln.replace(old_date, date)        # 「最新版本 vX（日期）」同一行里的日期跟着走
            out.append(ln)
        new_text = "\n".join(out)
        if rel == "CITATION.cff":
            key = f'date-released: "{old_date}"'
            if new_text.count(key) != 1:
                raise Stop("CITATION.cff 的 date-released 不是预期写法（应恰有一处 date-released: \"<上一个发版日期>\"）")
            new_text = new_text.replace(key, f'date-released: "{date}"')
        writes[rel] = new_text
    writes["CHANGELOG.md"] = (cl[:head.end()] + f"\n## [{new}] — {date}\n\n{intro}\n\n{body}\n\n" + cl[first.start():])
    return {"old": old, "new": new, "date": date, "old_date": old_date, "writes": writes, "counts": counts}


def cmd_bump(a: argparse.Namespace) -> int:
    tree = Path(a.tree)
    summary = Path(a.summary_file).read_text(encoding="utf-8")
    plan = plan_bump(tree, a.version, summary, a.date)
    meta = release_meta(a.version, plan["old"], a.branch or f"release/v{a.version}", summary)
    print(f"{plan['old']} → {plan['new']}（{plan['date']}；上一个版本发于 {plan['old_date']}）")
    for rel in CURRENT_FILES:
        print(f"  {rel:<26} {plan['counts'][rel]} 处")
    for key, value in meta.items():
        print(f"  {key}: {value}")
    if not a.write:
        print("（预演，没有写盘；加 --write 才落盘）")
        return 0
    for rel, text in plan["writes"].items():
        (tree / rel).write_bytes(text.encode("utf-8"))
    print(f"已写入 {len(plan['writes'])} 个文件（含 CHANGELOG.md）")
    _outputs(meta)
    return 0


def release_meta(version: str, previous: str, branch: str, summary: str) -> dict[str, str]:
    """后面几步要用的值：分支、请求标题（压缩合并后也是主分支上的提交标题）、标签说明。"""
    first = _first_line(summary)
    return {"version": version, "previous": previous, "branch": branch, "title": f"release: v{version}——{first}",
            "tag_message": f"v{version}：{first}"}


def _outputs(values: dict[str, str]) -> None:
    """在 Actions 里把值交给后面的步骤（$GITHUB_OUTPUT）；不在 Actions 里就什么都不做。"""
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in values.items():
            fh.write(f"{key}={value}\n")


def _first_line(summary: str) -> str:
    for ln in summary.splitlines():
        if ln.strip():
            return ln.strip()
    raise Stop("引言是空的")


# ───────── check ─────────
def tree_problems(tree: Path) -> list[str]:
    """改完的树应当满足的事。返回问题清单（空 = 通过）。"""
    new = current_version(tree)
    problems: list[str] = []
    cl = _read(tree, "CHANGELOG.md")
    top = re.search(r"^## \[Unreleased\]\n", cl, re.M)
    first = HEADING.search(cl, top.end()) if top else None
    if not top or not first or first.group("ver") != new or cl[top.end():first.start()].strip():
        problems.append(f"CHANGELOG.md 顶部应是「[Unreleased]（空）→ [{new}] — 日期 → 一段引言」")
    elif not cl[first.end():].lstrip("\n").startswith("> "):
        problems.append("CHANGELOG.md 的新版本标题下面应紧跟一段以「> 」开头的引言（这一版含什么）")
    second = HEADING.search(cl, first.end()) if first else None
    if second:
        for rel in doc_like_files(tree):
            if rel in HISTORY_FILES:
                continue
            n = _tokens(_read(tree, rel), second.group("ver"))
            if n:
                hint = "（生成物：重跑 site/scripts/make_badges.py）" if rel in GENERATED else ""
                problems.append(f"{rel}: 还有 {n} 处写着上一个版本 {second.group('ver')}{hint}")
    if f'__version__ = "{new}"' not in _read(tree, "quantman/__init__.py"):
        problems.append(f"quantman/__init__.py 的 __version__ 不是 {new}")
    if not re.search(rf'^version:\s*"{new}"', _read(tree, "CITATION.cff"), re.M):
        problems.append(f"CITATION.cff 的 version 不是 {new}")
    return problems


def cmd_check(a: argparse.Namespace) -> int:
    problems = tree_problems(Path(a.tree))
    if a.staged_file:
        staged = [ln for ln in Path(a.staged_file).read_text(encoding="utf-8").splitlines() if ln.strip()]
        allowed = set(CURRENT_FILES) | {"CHANGELOG.md"} | set(GENERATED)
        problems += [f"这次提交动了不该动的文件：{rel}" for rel in staged if rel not in allowed]
        if not staged:
            problems.append("这次提交是空的：版本号没改？")
    for p in problems:
        print("✗", p)
    if not problems:
        print("✓ 改完的树核对通过")
    return 0 if not problems else 2


# ───────── GitHub 接口 ─────────
def _message(data: Any) -> str:
    return str(data.get("message") if isinstance(data, dict) else data)[:300]


class GitHub:
    """只做本脚本要用的那几个接口。令牌只进请求头，不打印。"""

    def __init__(self, repo: str, token: str, api: str = "https://api.github.com") -> None:
        self.repo, self.token, self.api = repo, token, api

    @classmethod
    def from_env(cls) -> GitHub:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        repo = os.environ.get("GITHUB_REPOSITORY")
        if not token or not repo:
            raise Stop("缺环境变量：GITHUB_REPOSITORY 与 GH_TOKEN / GITHUB_TOKEN（在 Actions 里由工作流给）")
        return cls(repo, token, os.environ.get("GITHUB_API_URL") or "https://api.github.com")

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        return _json(self.api + path, {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
                     self.token, data, method)

    def get(self, path: str) -> Any:
        status, data = self.call("GET", path)
        if status != 200:
            raise Stop(f"GET {path.split('?')[0]} → {status}：{_message(data)}")
        return data

    def download(self, asset_api_url: str) -> bytes:
        """发布页附件：接口 302 到对象存储，那一跳不带令牌（带了会被拒）。"""
        if not asset_api_url.startswith(self.api + "/"):
            raise Stop(f"不是本仓库接口的地址：{asset_api_url[:80]}")
        status, raw, location = _request(asset_api_url, {"Accept": "application/octet-stream"}, self.token)
        if status in _REDIRECT and location:
            status, raw, _ = _request(location, {})
        if status != 200:
            raise Stop(f"下载发布页附件失败（{status}）：{asset_api_url.rsplit('/', 1)[-1]}")
        return raw

    def file_at(self, path: str, ref: str) -> bytes:
        data = self.get(f"/repos/{self.repo}/contents/{path}?ref={ref}")
        return base64.b64decode("".join(data["content"].split()))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None            # 不自动跟随：跳转后的那一跳不该带着令牌去别的域


_OPENER = urllib.request.build_opener(_NoRedirect)
_REDIRECT = (301, 302, 303, 307, 308)


def _request(url: str, headers: dict[str, str], token: str = "", data: bytes | None = None,
             method: str | None = None) -> tuple[int, bytes, str]:
    """一次请求。返回 (状态码, 正文, 跳转地址)。"""
    hdr = {"User-Agent": "quantman-release", **headers}
    if token:
        hdr["Authorization"] = "Bearer " + token
    try:
        with _OPENER.open(urllib.request.Request(url, data=data, headers=hdr, method=method), timeout=90) as r:
            return r.status, r.read(), ""
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Location", "")


def _json(url: str, headers: dict[str, str], token: str = "", data: bytes | None = None,
          method: str | None = None) -> tuple[int, Any]:
    status, raw, _ = _request(url, headers, token, data, method)
    try:
        return status, (json.loads(raw) if raw else None)
    except ValueError:
        return status, {"message": raw[:300].decode("utf-8", "replace")}


# ───────── 请求说明 ─────────
PR_BODY = """<!-- 由一键发版流程开出（.github/workflows/release-one-click.yml）；条目对应 .github/PULL_REQUEST_TEMPLATE.md -->

## 解决什么问题

发 v{version}：只改版本号与变更记录，把 `[Unreleased]` 里的内容发给 `pip install quantman` 的用户。
合并之后由同一个流程打标签；打包、签名、镜像、发布页与 PyPI 上传由标签上的发布流水线产出，不在本请求里。

## 这一版含什么

> {summary}

## 怎么验证的

- [x] `ruff check .` 干净
- [x] `pytest tests/test_docs_consistency.py tests/test_packaging.py tests/test_ci_tooling.py tests/test_release_tooling.py` 全绿（{pytest}）
- [x] 改版本号：`scripts/release.py bump` 按清单整体替换并报告每个文件的出现次数；上一个版本号在非历史文件里一处不剩（`check` 核对）
- [x] 徽章用 `site/scripts/make_badges.py` 重新生成，站点文档副本用 `site/scripts/sync-docs.py` 刷新
- [x] 类型门不退化
- [ ] 全量测试与真浏览器冒烟：由本请求的必需检查跑——五道全绿才合并{draft_note}
- 不涉及判定门、数值、界面

## 提交声明

- [x] 提交带 `Signed-off-by`（以 `github-actions[bot]` 的名义，由 {actor} 触发的流程生成）；改动只有版本号、日期与变更记录引言
- [x] 我读过并同意[行为准则](https://github.com/woldy/quantman/blob/main/CODE_OF_CONDUCT.md)。
- [x] 没有把私有数据路径、密钥或别人未公开的研究内容带进来。

## 没做什么 / 已知限制

- 只动补丁号。
- 合并后主分支不会有由推送触发的持续集成与 `latest` 镜像构建（工作流令牌推的提交不触发新运行）：
  必需检查在本请求的头上跑过，带版本号的镜像由发布流水线产出。
"""


def cmd_pr_body(a: argparse.Namespace) -> int:
    summary = Path(a.summary_file).read_text(encoding="utf-8").strip()
    body = PR_BODY.format(version=a.version, summary=summary, pytest=a.pytest_line, actor=a.actor,
                          draft_note="（演练：到开请求为止，不合并不打标签）" if a.draft else "")
    Path(a.out).write_text(body, encoding="utf-8")
    print(f"请求说明已写到 {a.out}")
    return 0


def cmd_open_pr(a: argparse.Namespace) -> int:
    gh = GitHub.from_env()
    branch = a.branch
    owner = gh.repo.split("/")[0]
    body = Path(a.body_file).read_text(encoding="utf-8")
    title = Path(a.title_file).read_text(encoding="utf-8").strip()
    if not (title and body.strip() and branch.strip()):
        raise Stop("请求的标题、说明或分支名是空的：上一步没有交出来，不开请求")
    if a.draft and not title.startswith("【演练】"):
        title = "【演练】" + title
    have = gh.get(f"/repos/{gh.repo}/pulls?state=open&head={owner}:{branch}")
    if have:
        raise Stop(f"分支 {branch} 上已有未合并请求 #{have[0]['number']}：先处理它（关掉或合并），不重复开")
    status, data = gh.call("POST", f"/repos/{gh.repo}/pulls",
                           {"title": title, "head": branch, "base": "main", "body": body, "draft": bool(a.draft)})
    if status == 403 and "not permitted to create or approve pull requests" in _message(data):
        raise Stop("仓库设置不允许 GitHub Actions 创建合并请求：到 Settings → Actions → General → Workflow permissions 勾上"
                   "「Allow GitHub Actions to create and approve pull requests」（缺省令牌权限保持只读即可），再重跑")
    if status != 201 or not isinstance(data, dict) or not data.get("number"):
        raise Stop(f"开请求失败（{status}）：{_message(data)}")
    print(f"已开 #{data['number']} {data['html_url']}")
    _outputs({"pr": str(data["number"]), "head": data["head"]["sha"], "url": data["html_url"]})
    return 0


# ───────── ship ─────────
def required_contexts(tree: Path) -> list[str]:
    """必需检查 = 持续集成工作流的每个作业（分支保护里登记的就是它们）。保护规则本身要管理员权限才读得到，
    工作流自带的令牌读不了；照 ci.yml 等只会更严，不会更松。"""
    import yaml

    data = yaml.safe_load((tree / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    names = [job["name"] for job in data["jobs"].values()]
    if len(names) < 5:
        raise Stop(f"ci.yml 里只读到 {len(names)} 个作业：分支保护的必需检查不止这些")
    return names


def _when(run: dict) -> str:
    return str(run.get("completed_at") or run.get("started_at") or run.get("created_at") or "")


def verdict(check_runs: list[dict], required: list[str]) -> tuple[str, list[str]]:
    """每个必需检查取最近的一次结果（重跑会留下旧记录）。返回 (ok | pending | failed, 说明)。"""
    latest: dict[str, dict] = {}
    for r in check_runs:
        if (r.get("app") or {}).get("slug") == "github-actions" and (r["name"] not in latest or _when(r) > _when(latest[r["name"]])):
            latest[r["name"]] = r
    state, why = "ok", []
    for ctx in required:
        r = latest.get(ctx)
        if r is None:
            state, why = "pending", why + [f"{ctx}：还没出结果"]
        elif r.get("status") != "completed":
            state, why = "pending", why + [f"{ctx}：{r.get('status')}"]
        elif r.get("conclusion") not in OK_CONCLUSIONS:
            state, why = "failed", why + [f"{ctx}：{r.get('conclusion')}"]
    return state, why


def wait_for_checks(gh: GitHub, pr: int, required: list[str], deadline: float,
                    sleep: Callable[[float], None], clock: Callable[[], float], log: Callable[[str], None]) -> dict:
    last = ""
    while True:
        info = gh.get(f"/repos/{gh.repo}/pulls/{pr}")
        if info.get("merged"):
            return info
        sha = info["head"]["sha"]
        runs = gh.get(f"/repos/{gh.repo}/commits/{sha}/check-runs?per_page=100").get("check_runs", [])
        state, why = verdict(runs, required)
        runs = gh.get(f"/repos/{gh.repo}/actions/runs?head_sha={sha}&per_page=30").get("workflow_runs", [])
        # 等批准的运行在接口里是 status=completed、conclusion=action_required（真环境实测；status=action_required 的写法也留着）
        awaiting = any(r.get("conclusion") == "action_required" or r.get("status") == "action_required" for r in runs)
        statuses = sorted({str(r.get("status")) for r in runs if r.get("status") in ("waiting", "requested", "pending")})
        line = f"必需检查：{'全绿' if state == 'ok' else '；'.join(why)[:300]}"
        if awaiting:
            line += "｜检查在等人批准：到请求页点「批准并运行」（Approve workflows to run）"
        elif statuses:
            line += f"｜运行状态：{'、'.join(statuses)}"
        left = int((deadline - clock()) // 60)
        if line != last:
            log(f"{time.strftime('%H:%M:%S')} {line}｜还可等约 {left} 分钟")
            last = line
        if state == "ok":
            return info
        if state == "failed":
            raise Stop(f"有必需检查没过，不合并：{'；'.join(why)[:400]}。修好后推到同一个分支，或关掉请求重跑流程")
        if clock() > deadline:
            raise Stop(f"等了太久，停在这里（不合并、不打标签）：{line}。请求还开着——批准确认后可以合并，"
                       "再按 docs/maintainers.md 打标签，或关掉它重跑流程")
        sleep(30)


def merge(gh: GitHub, pr: int, sha: str, log: Callable[[str], None]) -> str:
    status, data = gh.call("PUT", f"/repos/{gh.repo}/pulls/{pr}/merge", {"merge_method": "squash", "sha": sha})
    if status != 200 or not isinstance(data, dict) or not data.get("merged"):
        raise Stop(f"合并被拒（{status}）：{_message(data)}。请求还开着，没有打标签")
    commit = data["sha"]
    log(f"#{pr} 已压缩合并，主分支 {commit[:7]}")
    return commit


def tag_commit(gh: GitHub, commit: str, version: str, message: str, log: Callable[[str], None]) -> None:
    """在合并提交上打附注标签。先读那个提交上的版本号；标签已存在时，指向同一个提交就沿用，指向别的提交就不动。"""
    pyproject = gh.file_at("pyproject.toml", commit).decode("utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
    if not m or m.group(1) != version:
        raise Stop(f"合并提交上的 pyproject 版本是 {m.group(1) if m else '找不到'}，不是 {version}：不打标签")
    status, ref = gh.call("GET", f"/repos/{gh.repo}/git/ref/tags/v{version}")
    if status == 200:
        obj = ref["object"]
        pointed = gh.get(f"/repos/{gh.repo}/git/tags/{obj['sha']}")["object"]["sha"] if obj["type"] == "tag" else obj["sha"]
        if pointed != commit:
            raise Stop(f"标签 v{version} 已经存在，指向别的提交 {pointed[:7]}：不动它")
        log(f"标签 v{version} 已存在且指向 {commit[:7]}：沿用")
        return
    if status != 404:
        raise Stop(f"查标签 v{version} 失败（{status}）：{_message(ref)}")
    status, data = gh.call("POST", f"/repos/{gh.repo}/git/tags",
                           {"tag": f"v{version}", "message": message, "object": commit, "type": "commit"})
    if status != 201:
        raise Stop(f"建标签对象失败（{status}）：{_message(data)}")
    status, data = gh.call("POST", f"/repos/{gh.repo}/git/refs", {"ref": f"refs/tags/v{version}", "sha": data["sha"]})
    if status != 201:
        raise Stop(f"推标签引用失败（{status}）：{_message(data)}")
    log(f"标签 v{version} 已打在 {commit[:7]}：{message}")


def wait_release(gh: GitHub, version: str, commit: str, since: str, minutes: int,
                 sleep: Callable[[float], None], now: Callable[[], float]) -> dict:
    """等标签上那次发布运行跑完（由标签推送或一键流程派发触发）。同一个标签若有两次运行，等最后开始的那次。"""
    deadline = now() + minutes * 60
    while True:
        runs = gh.get(f"/repos/{gh.repo}/actions/workflows/{RELEASE_WORKFLOW}/runs?per_page=20").get("workflow_runs", [])
        hit = [r for r in runs if r["head_sha"] == commit and r["head_branch"] == f"v{version}" and r["created_at"] >= since]
        if hit:
            run = max(hit, key=lambda r: r["created_at"])
            if run["status"] == "completed":
                return run
        if now() > deadline:
            raise Stop(f"等不到发布流水线跑完（{minutes} 分钟）：到 Actions 页看 release 工作流在 v{version} 上的运行")
        sleep(30)


def ship(gh: GitHub, *, pr: int, version: str, tag_message: str, required: list[str], wait_minutes: int,
         dispatch: bool, watch: bool, sleep: Callable[[float], None], clock: Callable[[], float],
         log: Callable[[str], None], branch: str = "", release_minutes: int = 40) -> dict:
    if pr < 1:
        raise Stop("请求号不对")
    info = gh.get(f"/repos/{gh.repo}/pulls/{pr}")
    if info.get("merged"):
        commit = info["merge_commit_sha"]
        log(f"#{pr} 已经合并过（主分支 {commit[:7]}）：接着打标签")
    else:
        if info.get("state") != "open" or info["base"]["ref"] != "main":
            raise Stop(f"#{pr} 不是开向 main 的未合并请求（state={info.get('state')}）")
        if info.get("draft"):
            raise Stop(f"#{pr} 是草稿：先把草稿标记去掉再跑这一步")
        info = wait_for_checks(gh, pr, required, clock() + wait_minutes * 60, sleep, clock, log)
        if info.get("merged"):                       # 等的过程中有人手工合了：不重复合并，接着打标签
            commit = info["merge_commit_sha"]
            log(f"#{pr} 等的过程中已被合并（主分支 {commit[:7]}）：接着打标签")
        else:
            commit = merge(gh, pr, info["head"]["sha"], log)
    tag_commit(gh, commit, version, tag_message, log)
    if branch:
        status, data = gh.call("DELETE", f"/repos/{gh.repo}/git/refs/heads/{branch.replace('/', '%2F')}")
        log(f"分支 {branch} 已删" if status == 204 else f"分支 {branch} 没删掉（{status}）：{_message(data)}")
    result: dict[str, Any] = {"commit": commit, "tag": f"v{version}"}
    if not dispatch:
        log(f"标签 v{version} 已建。没有派发：推送标签的话发布流水线会自己跑；工作流令牌建的标签不会触发，"
            "要对准这个标签手动运行 release")
        return result
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(max(0.0, clock() - 120)))
    status, data = gh.call("POST", f"/repos/{gh.repo}/actions/workflows/{RELEASE_WORKFLOW}/dispatches", {"ref": f"v{version}"})
    if status != 204:
        raise Stop(f"派发发布流水线失败（{status}）：{_message(data)}。标签已打好——到 Actions 页对准 v{version} 手动运行 release")
    log(f"发布流水线已派发到 v{version}")
    if watch:
        run = wait_release(gh, version, commit, since, release_minutes, sleep, clock)
        result["run"] = run["html_url"]
        log(f"发布运行结束：{run['conclusion']}  {run['html_url']}")
        if run["conclusion"] != "success":
            raise Stop(f"发布流水线没有全绿（{run['conclusion']}）：{run['html_url']}。其余产物保留——"
                       "修好后在那次运行里只重跑失败的作业，不要重新派发")
    return result


def cmd_ship(a: argparse.Namespace) -> int:
    gh = GitHub.from_env()

    def log(line: str) -> None:
        print(line, flush=True)

    ship(gh, pr=a.pr, version=a.version, tag_message=a.tag_message, required=required_contexts(Path(a.tree)),
         wait_minutes=a.wait_minutes, dispatch=a.dispatch, watch=a.watch, sleep=time.sleep, clock=time.time, log=log,
         branch=a.branch, release_minutes=a.release_minutes)
    return 0


# ───────── verify ─────────
def release_assets(version: str) -> set[str]:
    return {f"quantman-{version}-py3-none-any.whl", f"quantman-{version}.tar.gz", "SHA256SUMS",
            "SHA256SUMS.sigstore.json", "sbom.cdx.json"}


def _http(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
    status, raw, _ = _request(url, headers)
    return status, raw


def _pypi(version: str) -> dict | None:
    status, raw = _http(f"https://pypi.org/pypi/quantman/{version}/json", {})
    if status == 404:
        return None
    if status != 200:
        raise Stop(f"查 PyPI 上的 {version} 失败（{status}）")
    return json.loads(raw)


def _manifest(owner: str, tag: str, token: str) -> int:
    accept = ("application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, "
              "application/vnd.docker.distribution.manifest.v2+json")
    return _http(f"https://ghcr.io/v2/{owner}/quantman/manifests/{tag}", {"Authorization": "Bearer " + token,
                                                                           "Accept": accept})[0]


def verify(gh: GitHub, version: str, pypi: Callable[[str], dict | None], manifest: Callable[[str], int],
           deadline: float, sleep: Callable[[float], None], clock: Callable[[], float]) -> list[str]:
    """发完核对（docs/maintainers.md「发完核对」里机器能做的那几条）。返回问题清单（空 = 全部对上）。"""
    problems: list[str] = []
    rel = gh.get(f"/repos/{gh.repo}/releases/tags/v{version}")
    if rel.get("tag_name") != f"v{version}" or rel.get("draft") or rel.get("prerelease"):
        problems.append(f"发布页不对：tag={rel.get('tag_name')} draft={rel.get('draft')} prerelease={rel.get('prerelease')}")
    assets = {a["name"]: a for a in rel.get("assets", [])}
    gone = sorted(release_assets(version) - set(assets))
    if gone:
        problems.append(f"发布页缺附件：{gone}")
    sums: dict[str, str] = {}
    if "SHA256SUMS" in assets:
        for ln in gh.download(assets["SHA256SUMS"]["url"]).decode("utf-8").splitlines():
            parts = ln.split()
            if len(parts) == 2:
                sums[parts[1]] = parts[0]

    files: dict[str, str] = {}
    data = pypi(version)
    while data is None and clock() < deadline:
        print("PyPI 索引还没刷出这个版本，30 秒后再查（流水线跑完后约两分钟内才出现）", flush=True)
        sleep(30)
        data = pypi(version)
    digest_ok = False
    if data is None:
        problems.append(f"PyPI 上没有 {version}（等到了时限）")
    else:
        files = {u["filename"]: u["digests"]["sha256"] for u in data.get("urls", [])}
        before = len(problems)
        for name, digest in sorted(files.items()):
            if sums.get(name) != digest:
                problems.append(f"PyPI 上 {name} 的摘要与发布页 SHA256SUMS 对不上" if name in sums
                                else f"发布页 SHA256SUMS 里没有 {name}")
        problems += [f"PyPI 上缺 {name}" for name in sorted(set(sums) - set(files))]
        digest_ok = len(problems) == before
        readme = gh.file_at("README.md", f"v{version}").decode("utf-8")
        desc = data.get("info", {}).get("description") or ""
        if desc != readme:
            same = "\n".join(desc.splitlines()) == "\n".join(readme.splitlines())
            problems.append("PyPI 项目页说明与标签上的 README 不同" + ("（只差换行符）" if same
                                else f"（{len(desc)} 对 {len(readme)} 字符）"))
    owner = gh.repo.split("/")[0].lower()
    status, raw = _http(f"https://ghcr.io/token?scope=repository:{owner}/quantman:pull", {})
    token = json.loads(raw).get("token", "") if status == 200 else ""
    for image in (version, f"slim-{version}", "latest", "slim"):
        code = manifest(image, token)
        print(f"  ghcr.io/{owner}/quantman:{image} → {code}")
        if code != 200:
            problems.append(f"镜像标签 {image} 不在（{code}）")
    print(f"  发布页附件 {len(assets)} 个；PyPI {version} {len(files)} 个文件"
          + ("，摘要与发布页 SHA256SUMS 逐条相同" if digest_ok else "，与发布页 SHA256SUMS 没有全部对上"))
    return problems


def cmd_verify(a: argparse.Namespace) -> int:
    gh = GitHub.from_env()
    owner = gh.repo.split("/")[0].lower()
    problems = verify(gh, a.version, _pypi, lambda tag, token: _manifest(owner, tag, token),
                      deadline=time.time() + a.pypi_minutes * 60, sleep=time.sleep, clock=time.time)
    for p in problems:
        print("✗", p)
    print("✓ 发完核对通过" if not problems else "发完核对没全过")
    return 0 if not problems else 2


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="release.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bump", help="改版本号与变更记录")
    b.add_argument("--version", required=True)
    b.add_argument("--summary-file", required=True, help="这一版含什么（一段话，写进变更记录的引言）")
    b.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    b.add_argument("--tree", default=str(REPO))
    b.add_argument("--write", action="store_true", help="真写盘（缺省只报告要改什么）")
    b.add_argument("--branch", default="", help="分支名（缺省 release/v<版本>；演练用 release-dryrun/v<版本>）")
    b.set_defaults(func=cmd_bump)
    c = sub.add_parser("check", help="核对改完的树")
    c.add_argument("--tree", default=str(REPO))
    c.add_argument("--staged-file", help="git diff --cached --name-only 的输出：这次提交只许动该动的文件")
    c.set_defaults(func=cmd_check)
    pb = sub.add_parser("pr-body", help="生成发版请求的说明")
    pb.add_argument("--version", required=True)
    pb.add_argument("--summary-file", required=True)
    pb.add_argument("--actor", default="维护者")
    pb.add_argument("--pytest-line", default="")
    pb.add_argument("--out", required=True)
    pb.add_argument("--draft", action="store_true", help="演练：说明里写明到开请求为止")
    pb.set_defaults(func=cmd_pr_body)
    op = sub.add_parser("open-pr", help="开请求")
    op.add_argument("--branch", required=True)
    op.add_argument("--title-file", required=True)
    op.add_argument("--body-file", required=True)
    op.add_argument("--draft", action="store_true", help="演练：开草稿")
    op.set_defaults(func=cmd_open_pr)
    s = sub.add_parser("ship", help="等检查、合并、打标签、派发发布")
    s.add_argument("--pr", type=int, required=True)
    s.add_argument("--version", required=True)
    s.add_argument("--tag-message", required=True)
    s.add_argument("--branch", default="", help="合并后要删掉的分支")
    s.add_argument("--wait-minutes", type=int, default=180, help="等必需检查（含等人批准）最多多久")
    s.add_argument("--release-minutes", type=int, default=40, help="等发布流水线跑完最多多久")
    s.add_argument("--dispatch", action="store_true", help="把发布流水线派发到刚打的标签上")
    s.add_argument("--watch", action="store_true", help="等发布流水线跑完并要求全绿")
    s.add_argument("--tree", default=str(REPO))
    s.set_defaults(func=cmd_ship)
    v = sub.add_parser("verify", help="发完核对")
    v.add_argument("--version", required=True)
    v.add_argument("--pypi-minutes", type=int, default=10)
    v.set_defaults(func=cmd_verify)
    a = p.parse_args(argv)
    try:
        return a.func(a)
    except Stop as exc:
        print(f"停：{exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
