"""持续集成自身的对赌用例：工作流与门禁脚本必须满足它们对外承诺的东西。

这些不是「配置文件长得好看」：开源安全健康度里有四项直接读这些——动作有没有钉到提交哈希、有没有危险触发器、
权限是不是最小、依赖更新机器人有没有开；镜像与发布两条流水线曾在同一个标签上双写（已修，这里守住）；
一键发版的作业之间曾断在「步骤交了、作业没转交」（已修，这里对着全部工作流守住）。
"""
from __future__ import annotations

import http.server
import importlib.util
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = {p.name: p for p in (REPO / ".github" / "workflows").glob("*.yml")}
SHA = re.compile(r"^[0-9a-f]{40}$")


def _yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path
    return data


def _on(data: dict) -> dict:
    """触发器：PyYAML 把键 `on` 读成布尔 True。"""
    triggers = data.get("on") or data.get(True)
    assert isinstance(triggers, dict), triggers
    return triggers


def _uses(line: str) -> str | None:
    m = re.match(r"\s*-?\s*uses:\s*([^\s#]+)", line)
    return m.group(1) if m else None


def test_every_action_is_pinned_to_a_commit_hash_and_named():
    """动作引用形如 `owner/repo@<40 位提交哈希>  # owner/repo vX`：标签可以被移动，提交哈希不会。"""
    assert WORKFLOWS, "找不到工作流"
    used = 0
    for name, path in sorted(WORKFLOWS.items()):
        for ln, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            ref = _uses(line)
            if ref is None:
                continue
            used += 1
            where = f"{name}:{ln}"
            action, _, version = ref.partition("@")
            assert SHA.match(version), f"{where}: {ref} 没有钉到提交哈希"
            repo = "/".join(action.split("/")[:2])        # 子动作（github/codeql-action/init）按仓库注释
            assert f"# {repo} " in line, f"{where}: {ref} 缺「# owner/repo vX」注释——升级的人要知道它对应哪个版本"
    assert used >= 20, used


def test_workflows_declare_least_privilege_and_no_dangerous_triggers():
    """每条工作流显式声明权限；没有 pull_request_target（拿着写权限去跑 forks 的代码）。"""
    for name, path in sorted(WORKFLOWS.items()):
        data = _yaml(path)
        triggers = _on(data)
        assert triggers, f"{name}: 没有触发器"
        assert "pull_request_target" not in triggers, f"{name}: pull_request_target 会拿着写权限跑外部分支的代码"
        perms = data.get("permissions")
        assert isinstance(perms, dict) and perms or perms == "read-all", f"{name}: 没有显式声明 permissions（最小权限）"
        for job, spec in (data.get("jobs") or {}).items():
            perms = spec.get("permissions")
            if perms is not None:
                assert perms not in ("write-all", {"all": "write"}), f"{name}/{job}: 作业级权限开成了全部可写"
    codeql = _yaml(WORKFLOWS["codeql.yml"])
    assert codeql["permissions"]["security-events"] == "write" and codeql["permissions"]["contents"] == "read"
    for name in ("ci.yml", "nightly.yml", "site.yml"):
        perms = _yaml(WORKFLOWS[name])["permissions"]
        assert perms == "read-all" or (isinstance(perms, dict) and all(v == "read" or v is False for v in perms.values())), \
            (name, perms)


def test_only_the_release_workflow_writes_tag_images():
    """镜像工作流只在 main 上写 latest / 短 sha；v* 标签的镜像只由发布工作流写——两条流水线曾在同一个标签上双写。"""
    image = _yaml(WORKFLOWS["image.yml"])
    push = _on(image)["push"]
    assert push.get("branches") == ["main"] and "tags" not in push, "image.yml 不得在标签上触发"
    assert "!startsWith(github.ref, 'refs/tags/')" in str(image["jobs"]["push"]["if"]), "手工触发也不许在标签上写镜像"
    release = _yaml(WORKFLOWS["release.yml"])
    assert _on(release)["push"]["tags"] == ["v*"]
    names = {s.get("name", "") for j in release["jobs"].values() for s in j.get("steps", [])}
    assert any("标签版本必须等于 pyproject" in n for n in names), "标签版本与 pyproject 对不上时要失败"
    assert any("物料清单" in n for n in names) and any("校验和" in n for n in names), "发布要有物料清单与校验和"
    assert any("签名" in n for n in names), "校验和要签名"
    assert set(release["jobs"]["release"]["needs"]) == {"preflight", "package", "images"}, "发布页要等预检、包与镜像都成"


def test_ci_has_the_three_gates_and_the_browser_job():
    ci = _yaml(WORKFLOWS["ci.yml"])
    assert set(ci["jobs"]) >= {"python", "types", "web", "e2e", "docker"}
    text = WORKFLOWS["ci.yml"].read_text(encoding="utf-8")
    assert "coverage run -m pytest" in text and "coverage report" in text, "pytest 要在覆盖率下跑并过门禁"
    assert "scripts/typecheck_gate.py" in text, "类型检查基线棘轮"
    assert "pip-audit" in text, "依赖漏洞审计"
    assert "playwright install --with-deps chromium" in text and "pytest tests/e2e" in text, "端到端要在持续集成里真跑"
    assert "constraints.txt" in text, "依赖按约束文件钉版本"
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert "fail_under = 80" in pyproject


def test_dependabot_is_configured_for_every_ecosystem_in_use():
    cfg = yaml.safe_load((REPO / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    got = {(u["package-ecosystem"], u["directory"]) for u in cfg["updates"]}
    assert {("pip", "/"), ("github-actions", "/"), ("npm", "/web"), ("docker", "/")} <= got, got


def test_sub_actions_of_one_action_share_one_version_and_are_grouped():
    """同一个动作的子动作必须同版本（代码扫描动作的 init / autobuild / analyze 版本不一致时直接报错）。

    机器人曾把三步拆成两个请求、各自只升一步，两个都红；所以除版本一致外，还要它们在依赖更新配置里
    归成一组，通配符要真能盖住用到的名字。上传 / 取产物是一对，同理。
    """
    from fnmatch import fnmatch

    used: dict[str, set[str]] = {}
    for path in WORKFLOWS.values():
        for line in path.read_text(encoding="utf-8").splitlines():
            ref = _uses(line)
            if ref is not None:
                action, _, rev = ref.partition("@")
                used.setdefault("/".join(action.split("/")[:2]), set()).add(rev)
    mixed = {k: sorted(v) for k, v in used.items() if len(v) > 1}
    assert not mixed, f"同一个动作的子动作版本不一致：{mixed}"
    cfg = yaml.safe_load((REPO / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    actions = next(u for u in cfg["updates"] if u["package-ecosystem"] == "github-actions")
    patterns = [p for grp in (actions.get("groups") or {}).values() for p in grp.get("patterns", [])]
    for family in ("github/codeql-action/init", "actions/upload-artifact", "actions/download-artifact"):
        assert any(fnmatch(family, p) for p in patterns), f"{family} 没有被归组：{patterns}"


def test_release_signing_matches_the_cosign_major_version_it_installs():
    """签名命令必须与安装的 cosign 大版本配套。

    cosign v3（cosign-installer v4 缺省装的那个）去掉了 v2 的 --output-signature / --output-certificate /
    --cert / --signature，签名与验签都走 --bundle。只升安装器不改命令，发布流水线会在签名那步报未知参数
    （依赖更新机器人开过这样一个请求）。装 v3 及以上：命令里只能有 v3 还有的参数，发布页附件里有签名写出的那个
    bundle；装 v2：旧参数原样保留。
    """
    text = WORKFLOWS["release.yml"].read_text(encoding="utf-8")
    m = re.search(r"sigstore/cosign-installer@([0-9a-f]{40})\s*#\s*sigstore/cosign-installer v(\d+)", text)
    assert m, "cosign-installer 要钉到完整提交哈希并在注释里写版本"
    release = _yaml(WORKFLOWS["release.yml"])
    run = "\n".join(s.get("run", "") for s in release["jobs"]["package"]["steps"])
    signing = [ln for ln in run.splitlines() if "cosign " in ln and not ln.strip().startswith("#")]
    assert any("sign-blob" in ln for ln in signing) and any("verify-blob" in ln for ln in signing)
    removed = ("--output-signature", "--output-certificate", " --cert ", "--signature ")
    if int(m.group(2)) >= 4:
        stray = [flag for ln in signing for flag in removed if flag in ln]
        assert not stray, f"cosign v3 已移除这些参数：{stray}"
        bundle = re.search(r"cosign sign-blob .*?--bundle (\S+)", text)
        joined = text.replace("\\\n", " ")
        assert bundle, "签名要用 --bundle 写出 Sigstore bundle"
        assert f"cosign verify-blob --bundle {bundle.group(1)} " in joined, "自验要用签名写出的同一个 bundle"
        files = release["jobs"]["release"]["steps"][-1]["with"]["files"].split()
        assert f"dist/{bundle.group(1)}" in files, "签名写出的 bundle 要挂到发布页"
    else:
        assert "--output-signature" in run and "--output-certificate" in run, "cosign v2 的签名命令应保留 v2 的参数"


def test_pypi_upload_uses_trusted_publishing_only_on_tags():
    """PyPI 上传只用可信发布（不用令牌）、只在标签上跑、排在发布页之后、上传前核对过校验和。

    PyPI 删掉一个版本后同一个版本号不能再上传，所以这一步必须是整条流水线的最后一步：前面任何一步失败都不占用版本号。
    「在标签上」= 标签推送，或一键发版把本工作流派发到刚打的标签上；在分支上手工触发是预演，不上传。
    """
    release = _yaml(WORKFLOWS["release.yml"])
    job = release["jobs"]["pypi"]
    on_tag = "startsWith(github.ref, 'refs/tags/')"
    assert job["needs"] == ["preflight", "release"], "上传排在预检与发布页之后"
    assert job["if"] == ("needs.preflight.outputs.go == 'true' && (github.event_name == 'push' || "
                         "(github.event_name == 'workflow_dispatch' && " + on_tag + "))"), \
        "上传只在标签上：在分支上手工触发是预演，不上传"
    perms = job["permissions"]
    assert perms.get("id-token") == "write" and perms.get("contents") == "read", perms
    assert "packages" not in perms and perms.get("contents") != "write", "上传作业不需要写仓库与镜像仓库的权限"
    steps = job["steps"]
    blob = "\n".join(str(s) for s in steps)
    assert "secrets." not in blob and "password" not in blob, "PyPI 上传不得使用令牌（只走可信发布）"
    pins = [s.get("uses", "") for s in steps if str(s.get("uses", "")).startswith("pypa/gh-action-pypi-publish@")]
    assert len(pins) == 1 and SHA.fullmatch(pins[0].split("@")[1].split()[0]), "发布动作要钉到完整提交哈希"
    assert any("sha256sum -c SHA256SUMS" in str(s.get("run", "")) for s in steps), "上传前要核对校验和"
    order = list(release["jobs"])
    assert order.index("pypi") == len(order) - 1, "上传是最后一步"


def test_release_publishes_only_on_a_tag_and_never_twice():
    """正式发布的判据是「在标签上」，不是「事件是推送」——一键发版用工作流自带的令牌打标签，那种标签推送不会再触发
    工作流，只能把发布工作流派发到标签上。派发到标签上时先看 PyPI：同一个版本号不能重传；已经在 PyPI 上的不重发
    （重发会用新构建的文件覆盖发布页上原本与 PyPI 对得上的那一批）。查不到 PyPI（既不是 200 也不是 404）就停——
    判不了就不发。标签版本与 pyproject 对不上的，推送与派发一样在第一步就失败。
    """
    jobs = _yaml(WORKFLOWS["release.yml"])["jobs"]
    on_tag = "startsWith(github.ref, 'refs/tags/')"
    assert set(jobs["preflight"]["outputs"]) == {"go"}
    for name in ("package", "images", "release", "pypi"):
        assert "preflight" in jobs[name]["needs"] and "needs.preflight.outputs.go == 'true'" in jobs[name]["if"], name
    assert jobs["release"]["if"] == f"needs.preflight.outputs.go == 'true' && {on_tag}", "在分支上手工触发不建发布页"
    pre = "\n".join(str(s.get("run", "")) for s in jobs["preflight"]["steps"])
    assert "pypi.org/pypi/" in pre and "exists=true" in pre and "exists=false" in pre and "go=false" in pre
    assert re.search(r"\*\)[^\n]*判不了[^\n]*exit 1", pre), "查不到 PyPI 时要停，不能当成「没发过」"
    check = next(s for s in jobs["preflight"]["steps"] if "标签版本必须等于 pyproject" in s.get("name", ""))
    assert check["if"] == f"github.event_name == 'push' || {on_tag}"
    assert 'test "refs/tags/v' in check["run"] and '" = "$GITHUB_REF"' in check["run"], "对不上要让这一步失败"


def test_no_step_reads_its_own_outputs():
    """同一步里读自己的产出，运行时拿到的是空字符串（表达式在步骤开始前求值）。预检作业的第一版把要打印的包名写成了
    `steps.meta.outputs.name`，就在 `id: meta` 的那一步里，本机实跑才发现——这里对全部工作流守住。"""
    for name, path in sorted(WORKFLOWS.items()):
        for job, spec in (_yaml(path).get("jobs") or {}).items():
            for step in spec.get("steps") or []:
                sid = step.get("id")
                if sid:
                    assert f"steps.{sid}.outputs" not in str(step), f"{name}/{job}: 步骤 {sid} 读了自己的产出：{step.get('name')}"


def test_cross_job_outputs_are_declared_by_the_producing_job():
    """作业之间用 needs.<作业>.outputs.<名字> 传值时，交出的一方必须把这个名字登记在自己的 outputs 里，并指向本作业里带 id 的步骤。
    步骤交了、作业没往外转交，后面读到的就是空字符串——第一次真发版（v0.1.4）就停在这里：ship 读到的 PR / VERSION / TAG_MESSAGE /
    BRANCH 全是空的。四次演练都只走到开请求，这一段从没跑过；这里对全部工作流守住。"""
    for name, path in sorted(WORKFLOWS.items()):
        jobs = _yaml(path).get("jobs") or {}
        for job, spec in jobs.items():
            declared = spec.get("outputs") or {}
            step_ids = {s.get("id") for s in (spec.get("steps") or []) if s.get("id")}
            for key, expr in declared.items():
                m = re.fullmatch(r"\$\{\{ steps\.([\w-]+)\.outputs\.([\w-]+) \}\}", str(expr))
                assert m, f"{name}/{job}: outputs.{key} 应写成 ${{{{ steps.<id>.outputs.<名字> }}}}，现在是 {expr}"
                assert m.group(1) in step_ids, f"{name}/{job}: outputs.{key} 指向的步骤 {m.group(1)} 不在本作业里（要带 id）"
            needs = spec.get("needs") or []
            needs = [needs] if isinstance(needs, str) else list(needs)
            for src, key in sorted(set(re.findall(r"needs\.([\w-]+)\.outputs\.([\w-]+)", str(spec)))):
                assert src in needs, f"{name}/{job}: 读 needs.{src}.outputs.{key}，但 needs 里没有 {src}"
                assert src in jobs, f"{name}/{job}: needs.{src} 不是这个工作流里的作业"
                assert key in (jobs[src].get("outputs") or {}), \
                    f"{name}/{job}: 读 needs.{src}.outputs.{key}，但 {src} 的 outputs 里没有登记 {key}（运行时读到空字符串）"


def test_one_click_release_merges_only_after_the_required_checks_and_dispatches_only_after_tagging():
    """一键发版：只手动触发。开请求的作业拿不到派发发布的权限；合并打标签的作业要等必需检查全绿（scripts/release.py ship），
    并显式派发发布（工作流令牌推的标签不会自己触发）；演练时后面的作业不跑；发完核对只读。
    """
    one = _yaml(WORKFLOWS["release-one-click.yml"])
    assert set(_on(one)) == {"workflow_dispatch"}, "发版必须有人点"
    assert set(_on(one)["workflow_dispatch"]["inputs"]) == {"version", "summary", "rehearsal"}
    assert _on(one)["workflow_dispatch"]["inputs"]["rehearsal"]["default"] is False
    jobs = one["jobs"]
    assert list(jobs) == ["prepare", "ship", "verify"]
    assert jobs["prepare"]["permissions"] == {"contents": "write", "pull-requests": "write"}, "开请求的作业不需要派发发布的权限"
    assert jobs["ship"]["permissions"] == {"contents": "write", "pull-requests": "write", "actions": "write"}
    assert "permissions" not in jobs["verify"], "发完核对只读（沿用工作流级的 contents: read）"
    assert one["permissions"] == {"contents": "read"}
    assert jobs["ship"]["needs"] == "prepare" and jobs["verify"]["needs"] == ["prepare", "ship"], \
        "发完核对要同时拿到 prepare 交出的版本号：只依赖 ship 时读不到 needs.prepare.outputs.version"
    assert jobs["prepare"]["outputs"] == {"pr": "${{ steps.pr.outputs.pr }}", "version": "${{ steps.bump.outputs.version }}",
                                          "tag_message": "${{ steps.bump.outputs.tag_message }}", "branch": "${{ steps.bump.outputs.branch }}"}, \
        "prepare 交出去的四个值要一个不少：ship 的 PR / VERSION / TAG_MESSAGE / BRANCH 与 verify 的 VERSION 都从这里来"
    # 这四个名字确实是那两步写进 $GITHUB_OUTPUT 的（scripts/release.py：bump 交出 version / previous / branch / title / tag_message，open-pr 交出 pr / head / url）
    assert set(jobs["prepare"]["outputs"]) <= {"version", "branch", "tag_message", "pr"}
    assert "!inputs.rehearsal" in jobs["ship"]["if"] and "!inputs.rehearsal" in jobs["verify"]["if"], "演练不合并、不打标签"
    run = "\n".join(str(s.get("run", "")) for s in jobs["ship"]["steps"]).replace("\\\n", " ")
    assert re.search(r"release\.py ship .*--wait-minutes \d+ --dispatch --watch", run), \
        "等检查、合并、打标签、派发、等结果都按这个顺序在 ship 一步里"
    prep = "\n".join(str(s.get("run", "")) for s in jobs["prepare"]["steps"])
    for need in ("release.py bump", "make_badges.py", "sync-docs.py", "release.py check", "ruff check .",
                 "typecheck_gate.py", "pytest tests/", "git commit -s", "release.py open-pr"):
        assert need in prep, f"改版本号的作业缺一步：{need}"
    assert "--staged-file" in prep, "提交前要核对这次只动了该动的文件"
    assert "ls-remote" in prep and "refs/tags/v$VERSION" in prep, "这个版本号用过（标签已在）就不往下走"
    commit = next(s for s in jobs["prepare"]["steps"] if "git commit -s" in str(s.get("run", "")))
    assert ': "${TITLE:?请求标题是空的' in commit["run"] and ': "${PREVIOUS:?' in commit["run"], \
        "上一步没交出标题或版本时提交那步要停下——否则会做出一个没有标题的提交（本机预演时真做出来过）"
    assert commit["env"]["TITLE"] == "${{ steps.bump.outputs.title }}" and \
        commit["env"]["PREVIOUS"] == "${{ steps.bump.outputs.previous }}"
    for job in jobs.values():
        for step in job.get("steps") or []:
            if re.search(r"release\.py (open-pr|ship|verify)", str(step.get("run", ""))):
                assert (step.get("env") or {}).get("GH_TOKEN") == "${{ github.token }}", \
                    f"调 GitHub 接口的步骤要带 GH_TOKEN：{step.get('name')}（第二次真演练就漏在开请求这一步）"


def test_audit_ignore_list_is_reasoned():
    """接受的漏洞逐条带原因；空行与注释不算。"""
    lines = (REPO / "scripts" / "audit-ignore.txt").read_text(encoding="utf-8").splitlines()
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        ident, _, reason = s.partition(" ")
        assert re.match(r"^(GHSA|PYSEC)-[0-9A-Za-z-]+$", ident) and reason.strip(), ln


def _pyproject() -> dict:
    import tomllib

    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def test_constraints_are_resolved_against_every_optional_extra():
    """python 作业要按约束把**全部**可选依赖做一次安装预演。

    约束文件里多是间接依赖：某个包把它们提到「别的包不接受」的版本，只看 pyproject 的直接依赖发现不了。
    实测：peewee 提到 4.5.3 的更新请求五道全绿——而持续集成装的几组里没有对拍库（它要求 peewee<3.17.4），
    按约束装就对不上。预演覆盖的可选依赖必须与 pyproject 声明的一致，新加一组不会被漏掉。
    """
    ci = _yaml(WORKFLOWS["ci.yml"])
    runs = [s.get("run", "") for s in ci["jobs"]["python"]["steps"] if isinstance(s, dict)]
    dry = [r for r in runs if "pip install --dry-run -c constraints.txt" in r]
    assert len(dry) == 1, "python 作业里要恰好有一步按约束对全部可选依赖做安装预演"
    extras = set(re.search(r"\.\[([^\]]+)\]", dry[0]).group(1).split(","))
    declared = set(_pyproject()["project"]["optional-dependencies"])
    assert extras == declared, f"少了 {sorted(declared - extras)}，多了 {sorted(extras - declared)}"


def test_constraint_pins_satisfy_requirements_of_installed_packages():
    """约束文件里的钉版本必须满足本环境已安装包对它的版本要求（装了哪组可选依赖就核对到哪一组）。

    这是在开发环境里跑的那一半：装了全部可选依赖时，它抓得住「约束把某个间接依赖提到对拍库不接受的版本」。
    """
    import importlib.metadata as md

    import pytest
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    from packaging.version import InvalidVersion, Version

    pins: dict[str, str] = {}
    for ln in (REPO / "constraints.txt").read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if s and not s.startswith("#"):
            name, _, version = s.partition("==")
            pins[canonicalize_name(name)] = version.strip()
    assert len(pins) >= 100, len(pins)
    checked, violations = 0, []
    for dist in md.distributions():
        for req_line in dist.requires or []:
            req = Requirement(req_line)
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            pinned = pins.get(canonicalize_name(req.name))
            if pinned is None or not req.specifier:
                continue
            try:
                have = Version(pinned)
            except InvalidVersion:
                continue
            checked += 1
            if have not in req.specifier:
                violations.append(f"{dist.metadata['Name']} 要求 {req}，约束钉的是 {pinned}")
    if checked < 50:
        pytest.skip(f"本环境装的包太少（核对了 {checked} 条），装上全部可选依赖再跑")
    assert not violations, "\n".join(sorted(set(violations)))


def _gate():
    spec = importlib.util.spec_from_file_location("qm_typecheck_gate", REPO / "scripts" / "typecheck_gate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_typecheck_gate_counts_by_multiset_not_by_line_number():
    """基线不带行号：代码挪位置不算新增；同一条错误多出一次才算新增。"""
    gate = _gate()
    base = Counter({"a.py: error: x [union-attr]": 2, "b.py: error: y [arg-type]": 1})
    new, fixed = gate.diff(Counter({"a.py: error: x [union-attr]": 2, "b.py: error: y [arg-type]": 1}), base)
    assert not new and not fixed, "原样：既没新增也没修掉"
    new, fixed = gate.diff(Counter({"a.py: error: x [union-attr]": 3}), base)
    assert new == Counter({"a.py: error: x [union-attr]": 1}) and fixed == Counter({"b.py: error: y [arg-type]": 1})
    new, _fixed = gate.diff(Counter({"c.py: error: z [misc]": 1}), base)
    assert new == Counter({"c.py: error: z [misc]": 1})


def test_mypy_baseline_has_no_line_numbers_and_is_sorted():
    lines = [ln for ln in (REPO / ".mypy-baseline.txt").read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.startswith("#")]
    assert lines, "基线是空的就删掉这个文件与棘轮，改成必须零错误"
    assert lines == sorted(lines)
    assert not any(re.match(r"^[^:]+:\d+: ", ln) for ln in lines), "基线带行号：代码挪位置就会被当成新增错误"
    assert all(ln.endswith("]") for ln in lines), "基线条目要带错误码"


def _compose_environment(name: str) -> dict:
    """quantman 服务的 environment：仓库的 compose.yaml，或 install.sh 写进 ~/quantman 的那份（heredoc 原文）。"""
    if name == "install.sh":
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        m = re.search(r"<<'YAML'\n(.*?)\nYAML\n", text, re.S)
        assert m, "install.sh 里找不到写 compose.yaml 的 heredoc"
        data = yaml.safe_load(m.group(1).replace("__IMAGE__", "img:tag"))
    else:
        data = _yaml(REPO / name)
    return data["services"]["quantman"]["environment"]


def test_both_compose_files_pass_the_entrypoint_every_variable_it_reads():
    """入口脚本（deploy/entrypoint.sh）读的每个变量，仓库的 compose.yaml 与 install.sh 生成的那份都得传进容器，取值来自 .env。

    QUANTMAN_FINHACK_AUTOSTART=0 在 Compose 部署下设了没用（2026-12-22 文档验证 D16-4）：入口脚本读它，两份 compose 的
    environment 里都没有——.env 里写了也到不了容器，finhack 服务照样在后台起。这里守住整类问题，不只这一个变量。"""
    entry = (REPO / "deploy" / "entrypoint.sh").read_text(encoding="utf-8")
    reads = set(re.findall(r"\$\{(QUANTMAN_[A-Z_]+)", entry)) - {"QUANTMAN_IMAGE_FINHACK"}     # 后者是镜像内部用的开关
    assert "QUANTMAN_FINHACK_AUTOSTART" in reads, reads
    for name in ("compose.yaml", "install.sh"):
        env = _compose_environment(name)
        missing = sorted(reads - set(env))
        assert not missing, f"{name} 的 environment 没有传入口脚本读的变量：{missing}"
        for key in sorted(reads):
            assert str(env[key]).startswith("${" + key + ":-") and str(env[key]).endswith("}"), \
                f"{name}: {key} 应写成 ${{{key}:-<缺省值}}（取值来自 .env），现在是 {env[key]}"


FAKE_DOCKER = """#!/bin/sh
# install.sh 用例的假 docker：只记下每一条调用，全部回 0
echo "$*" >> "$FAKE_DOCKER_LOG"
case "$1" in
  info | pull) exit 0 ;;
  compose)
    case "$2" in version | up | exec) exit 0 ;; esac
    ;;
esac
echo "意料之外的 docker 调用：$*" >&2
exit 1
"""


def _run_install(tmp_path: Path, tty_answers: list[str] | None) -> tuple[int, str, Path]:
    """在隔离环境里跑一遍 install.sh（假 docker；HOME 与安装目录都在临时目录），返回 (退出码, 输出, 安装目录)。

    tty_answers 是 None：没有控制终端、stdin 不是终端（定时任务 / 容器里跑的形态）。
    给了答案：子进程有一个伪终端当控制终端，stdin 却接一根已经读完的管道——照文档 `curl … | sh` 跑就是这个形态；
    看到一条提示才敲一行答案。"""
    import os
    import pty
    import select
    import signal
    import subprocess
    import time

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "docker").write_text(FAKE_DOCKER, encoding="utf-8")
    (bin_dir / "docker").chmod(0o755)
    target = tmp_path / "home" / "q"
    env = {"HOME": str(tmp_path / "home"), "PATH": f"{bin_dir}:/usr/bin:/bin", "LANG": "C.UTF-8",
           "FAKE_DOCKER_LOG": str(tmp_path / "docker.log")}
    cmd = [str(REPO / "install.sh"), "--dir", str(target), "--image", "img:tag"]
    if tty_answers is None:
        r = subprocess.run(["sh", *cmd], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env,
                           start_new_session=True, timeout=60)
        return r.returncode, r.stdout + r.stderr, target
    try:
        pid, master = pty.fork()
    except OSError as exc:
        import pytest

        pytest.skip(f"这台机器开不了伪终端：{exc}")
    if pid == 0:                                        # 子进程：伪终端是控制终端；stdin 换成一根写完了的管道
        read_end, write_end = os.pipe()
        os.dup2(read_end, 0)
        os.close(read_end)
        os.close(write_end)
        os.execve("/bin/sh", ["sh", *cmd], env)
    prompts = ["OpenAI 兼容地址", "模型名", "密钥"]
    out = b""
    fed = 0
    deadline = time.monotonic() + 90
    while True:
        left = deadline - time.monotonic()
        assert left > 0, "install.sh 90 秒内没有退出"
        ready, __, _ = select.select([master], [], [], min(left, 1.0))
        if not ready:
            continue
        try:
            chunk = os.read(master, 4096)
        except OSError:                                 # 另一头关了（子进程已退出）
            break
        if not chunk:
            break
        out += chunk
        while fed < len(prompts) and fed < len(tty_answers) and prompts[fed].encode() in out:
            time.sleep(0.3)                             # 等脚本把这条提示之后的准备做完（密钥那条要先关回显再读）
            os.write(master, tty_answers[fed].encode() + b"\n")
            fed += 1
    _, status = os.waitpid(pid, 0)
    os.close(master)
    if not os.WIFEXITED(status):
        os.kill(pid, signal.SIGKILL)
        raise AssertionError(f"install.sh 没有正常退出：{status}")
    text = out.decode("utf-8", "replace").replace("\r", "")
    return os.waitstatus_to_exitcode(status), text + f"\n（敲进去 {fed} 条答案）", target


def test_install_script_asks_for_the_endpoint_whenever_there_is_a_terminal_even_if_stdin_is_a_pipe(tmp_path):
    """文档给的一键安装是 `curl … | sh -s -- --with-demo`：stdin 是脚本本身，不是终端。install.sh 此前只在 stdin 是终端时才问
    模型端点——照文档跑，三个提示一个都不出，密钥留空就起服务，第一条研究任务 401（2026-12-22 文档验证 D15-03 / D16-10）。
    现在：有控制终端就从 /dev/tty 读；实在没有终端才跳过，并在结尾说清去哪补。"""
    rc, out, target = _run_install(tmp_path / "pipe", ["https://example.test/v1", "mymodel", "sk-test"])
    env = (target / ".env").read_text(encoding="utf-8")
    assert rc == 0, out
    assert "HELMOPC_BASE_URL=https://example.test/v1\n" in env and "HELMOPC_MODEL=mymodel\n" in env
    assert "HELMOPC_API_KEY=sk-test\n" in env, "密钥写进了 .env（不回显：输出里不能有它）"
    assert "sk-test" not in out and "模型端点没填" not in out, out
    assert oct((target / ".env").stat().st_mode & 0o777) == "0o600"
    assert "compose up -d" in (tmp_path / "pipe" / "docker.log").read_text(encoding="utf-8")

    rc, out, target = _run_install(tmp_path / "notty", None)
    assert rc == 0, out
    assert "填模型端点" not in out, "没有终端就别干等"
    assert "模型端点没填：编辑 " + str(target / ".env") in out, out
    assert "HELMOPC_API_KEY=\n" in (target / ".env").read_text(encoding="utf-8")

    (target / ".env").write_text("HELMOPC_API_KEY=sk-already\n", encoding="utf-8")      # 上一步那个目录：已填过（或 --no-start 之后手填）
    rc, out, _target = _run_install(tmp_path / "notty", [])
    assert rc == 0 and "填模型端点" not in out, out
    assert "HELMOPC_API_KEY=sk-already\n" in (target / ".env").read_text(encoding="utf-8"), "已有的 .env 不覆盖"


def test_dockerfile_declares_every_build_arg_the_docs_tell_you_to_pass():
    """文档里让人 `--build-arg 名字=值` 的每个名字，Dockerfile 都得声明 ARG：没声明的构建参数被构建器直接忽略——命令不报错，
    也不生效。安装页给构建换 PyPI 镜像的 `--build-arg PIP_INDEX_URL=…` 就是这样不生效的（2026-12-22 文档验证 D15-05）。
    跑 pip 的每个阶段还得把它交给 pip（ENV），否则声明了也只是个摆设。"""
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    declared = set(re.findall(r"^ARG\s+([A-Z_][A-Z0-9_]*)", dockerfile, re.M))
    used: set[str] = set()
    for doc in ("docs/install.md", "docs/en/install.md", "docs/deploy.md", "docs/maintainers.md"):
        used |= set(re.findall(r"--build-arg\s+([A-Z_][A-Z0-9_]*)=", (REPO / doc).read_text(encoding="utf-8")))
    assert "PIP_INDEX_URL" in used, f"文档里的 --build-arg 写法变了，跟着改这里：{sorted(used)}"
    assert used <= declared, f"文档让人传、Dockerfile 却没声明的构建参数：{sorted(used - declared)}"
    stages = re.split(r"^FROM .+ AS (\S+)[ \t]*$", dockerfile, flags=re.M)
    bodies = dict(zip(stages[1::2], stages[2::2], strict=True))
    assert len(bodies) == dockerfile.count(" AS ") + 0, "每个阶段都认出来了"
    for name in ("finhack", "app-slim"):
        assert re.search(r'^ARG PIP_INDEX_URL=""$', bodies[name], re.M), f"{name} 阶段没有声明 ARG PIP_INDEX_URL"
        assert re.search(r"^ENV PIP_INDEX_URL=\$\{PIP_INDEX_URL\}$", bodies[name], re.M), f"{name} 阶段没有把它交给 pip"


class _TokenGate(http.server.BaseHTTPRequestHandler):
    """控制面的令牌门（只留这个用例要的部分）：界面外壳不要令牌；接口要 `Authorization: Bearer <令牌>`，否则 401。"""

    def do_GET(self) -> None:
        if self.path != "/" and self.headers.get("Authorization") != "Bearer t0ken":
            self.send_response(401)
            self.end_headers()
            return
        body = b'{"ok": true}' * 40
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


def _run_probe(source: str, port: int, args: list[str], token: str) -> str:
    """把一段探针原文交给解释器跑（stdin 就是脚本，和 heredoc 一样），令牌只经环境变量 TOKEN 给。"""
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", **({"TOKEN": token} if token else {})}
    r = subprocess.run([sys.executable, "-", str(port), *args], input=source, capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_image_smoke_probes_send_the_token_and_expect_401_without_it():
    """`deploy/finhack-image-smoke.sh` 的 C 段从宿主经发布端口探服务：请求经 Docker 网桥进来，是「非回环来源」，控制面要访问令牌。
    此前三段探针都不带令牌等 200，现版本必红（2026-12-22 文档验证 D16-5）。整段要行情目录、会重建镜像，这里不跑整段——
    把 C 段三段探针的原文放到一个「接口要令牌」的假服务上跑：带令牌 200、不带 401。"""
    import threading

    text = (REPO / "deploy" / "finhack-image-smoke.sh").read_text(encoding="utf-8")
    probes = re.findall(r"python3 - \"\$PORT\"[^\n]*<<'PY'\n(.*?)\nPY\n", text, re.S)
    assert len(probes) == 3, f"C 段的探针数变了（等就绪 / 三条接口 / 宿主核令牌门），跟着改这里：{len(probes)}"
    assert "cat /data/var/server_token" in text, "令牌从容器里读（/data/var/server_token），不写死、不打日志"
    wait, paths, host = probes
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TokenGate)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = int(srv.server_address[1])
        assert _run_probe(wait, port, [], "") == "401", "等就绪那段：不带令牌拿到的是 401"
        assert _run_probe(wait, port, [], "t0ken") == "200", "等就绪那段：带上令牌才 200"
        assert _run_probe(paths, port, ["/api/qm/health"], "").startswith("401"), "三条接口那段：不带令牌是 401"
        assert _run_probe(paths, port, ["/api/qm/health"], "t0ken").startswith("200"), "三条接口那段：带上令牌 200"
        assert _run_probe(host, port, [], "t0ken") == "200 401", "宿主核令牌门那段：界面 200、接口不带令牌 401"
    finally:
        srv.shutdown()
        srv.server_close()


def test_install_script_prints_a_port_even_when_env_has_none(tmp_path):
    """一键安装结尾的「打开 http://127.0.0.1:<端口>」：.env 里没写 QUANTMAN_PORT（缺省就是这样）时此前打印的是
    「打开 http://127.0.0.1:」——命令替换成功但结果为空，`|| echo 8793` 不触发（2026-12-24 终验复验 F5-deploy-maint-N1）。
    把那两行单独跑一遍。"""
    import re
    import subprocess

    text = (REPO / "install.sh").read_text(encoding="utf-8")
    m = re.search(r'^  port=\$\(grep -E [^\n]+\n  say "打开 http://127\.0\.0\.1:\$\{port:-8793\}"\n', text, re.M)
    assert m, "install.sh 结尾要先把端口取出来、再用 ${port:-8793} 兜底"
    lines = m.group(0).replace('  say "', '  printf \'%s\\n\' "')

    def run(env_text: str) -> str:
        (tmp_path / ".env").write_text(env_text, encoding="utf-8")
        r = subprocess.run(["sh", "-c", 'DIR="$1"\n' + lines, "sh", str(tmp_path)], capture_output=True, text=True)
        return r.stdout.strip()

    assert run("HELMOPC_API_KEY=\n") == "打开 http://127.0.0.1:8793"
    assert run("QUANTMAN_PORT=18793\n") == "打开 http://127.0.0.1:18793"
    assert run("QUANTMAN_PORT=\n") == "打开 http://127.0.0.1:8793", "写了键但没给值也算缺省"

