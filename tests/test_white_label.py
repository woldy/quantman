"""白标守卫：`quantman serve` 不得把上游产品的岗位、技能与任务类型写进 QuantMan 的数据根。

上游控制面（helmopc_webui.api.app）的 lifespan 里有段启动引导 opc_bootstrap.bootstrap()：把包内的岗位主
Skill 同步进引擎数据根、补齐上游的组织与角色定义文件、往数据根 profiles/registry.yaml 追加 team: 任务类型。
2026-12-20 实测（helmopc 0.9.4 与 0.9.13 各一次）：全新数据根 serve 一次，engine_home/agents/ 从 5 个 qm-*
涨到 10 个、engine_home/skills/ 从 10 个涨到 34 个、registry.yaml 留下 team: 条目与 .pre-opc-team.bak。
QuantMan 是白标产品，数据根里只能有 QuantMan 自己的品牌、角色与技能；研究员引擎按 engine_home/skills
发现技能，多出来的它都看得到。上游没有正式的白标开关，serve 用 HELMOPC_TEST_NO_OPC_SYNC 关掉它
（quantman/server.py 的 OPC_SYNC_DISABLE_ENV）。

这条用例走真实的 `quantman serve`（子进程 + 临时端口 + 全新数据根）。子进程的环境按 serve 的真实调用现搭，
但**故意不带**这个开关——所以上游哪天把它改名 / 拆掉、或有人把 serve 里那一行拿掉，这里必须红；那时改
quantman/server.py，不要改上游，也不要在这里把开关补上（补上等于把缺陷重新藏起来）。
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
import yaml

from quantman import server
from quantman.bootstrap import init
from quantman.engine import pair
from quantman.paths import packs_dir

START_TIMEOUT_S = 120.0
HEALTH_PATH = "/api/qm/health"
# 上游引导「有新增」时才打的日志行（helmopc_webui/api/app.py）
OPC_LOG_MARK = "[OPC] 岗位技能"


def _free_port() -> int:
    """现取一个空闲端口起服务：8793 是线上在用的，测试与评审都不许碰。"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _packs() -> Path:
    packs = packs_dir()
    assert packs is not None, "找不到 packs/：角色与技能的清单要从包里读"
    return packs


def _package_agents() -> set[str]:
    """QuantMan 包里的角色文件名（packs/agents/*.md）——清单从包里读，不写死。"""
    return {p.name for p in (_packs() / "agents").iterdir() if p.is_file() and p.suffix == ".md"}


def _package_skills() -> set[str]:
    """QuantMan 包里的技能目录名（packs/skills/<name>/SKILL.md）。"""
    return {
        p.name for p in (_packs() / "skills").iterdir() if p.is_dir() and (p / "SKILL.md").is_file()
    }


def _root_agents(home: Path) -> set[str]:
    return {p.name for p in (home / "engine_home" / "agents").glob("*.md")}


def _root_skills(home: Path) -> set[str]:
    d = home / "engine_home" / "skills"
    return {p.name for p in d.iterdir() if p.is_dir()} if d.is_dir() else set()


def _registry_profiles(home: Path) -> list[str]:
    text = (home / "profiles" / "registry.yaml").read_text(encoding="utf-8")
    return sorted((yaml.safe_load(text) or {}).get("profiles") or {})


def _opc_backups(home: Path) -> list[str]:
    return sorted(p.name for p in (home / "profiles").glob("*.pre-opc-team.bak"))


@pytest.fixture(scope="module")
def served(tmp_path_factory) -> dict:
    """全新数据根上真起一次 `quantman serve`，应答后停下，把数据根与启动前的快照交还给用例。

    子进程的环境是手搭的最小环境，且不带 OPC 开关（外层 shell 里碰巧有也摘掉）：开关只能由
    quantman/server.py 自己来设，否则这条用例是假绿。
    """
    home = tmp_path_factory.mktemp("qm_white_label")
    init(home, skip_finhack=True)
    before = {
        "agents": _root_agents(home),
        "skills": _root_skills(home),
        "profiles": _registry_profiles(home),
        "backups": _opc_backups(home),
    }
    port = _free_port()
    env = {
        "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
        "HOME": str(home),
        "LANG": "C.UTF-8",
        **pair(
            "PROVIDER", "fake"
        ),  # conftest 的零 token 保护管不到子进程：这里自己给，引擎一律 fake
        "QUANTMAN_HOME": str(home),
    }
    env.pop(server.OPC_SYNC_DISABLE_ENV, None)
    log_path = home / "serve.log"
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "quantman.cli",
                "serve",
                "--home",
                str(home),
                "--port",
                str(port),
            ],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            deadline = time.monotonic() + START_TIMEOUT_S
            while True:
                try:
                    with opener.open(f"http://127.0.0.1:{port}{HEALTH_PATH}", timeout=5) as r:
                        r.read()
                    break
                except OSError:
                    assert proc.poll() is None and time.monotonic() < deadline, log_path.read_text(
                        encoding="utf-8"
                    )[-2000:]
                    time.sleep(0.5)
            yield {"home": home, "before": before, "log": log_path.read_text(encoding="utf-8")}
        finally:
            proc.terminate()
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(10)


def test_fresh_init_ships_only_quantman_assets(served):
    """前提：全新数据根 init 之后是干净的——上游残留是 serve 写进去的，不是 init 带进来的。"""
    before = served["before"]
    assert before["agents"] == _package_agents(), before["agents"]
    assert all(n.startswith("qm-") for n in before["agents"]), before["agents"]
    assert before["skills"] == _package_skills(), before["skills"]
    assert "team" not in before["profiles"] and before["backups"] == [], (
        before["profiles"],
        before["backups"],
    )


def test_serve_leaves_only_quantman_roles_in_the_engine_home(served):
    agents = _root_agents(served["home"])
    assert agents == _package_agents(), (
        f"serve 往 engine_home/agents 写进了 QuantMan 包外的角色：{sorted(agents - _package_agents())}"
    )
    assert all(n.startswith("qm-") for n in agents), agents


def test_serve_leaves_only_quantman_skills_in_the_engine_home(served):
    skills = _root_skills(served["home"])
    extra = sorted(skills - _package_skills())
    assert skills == _package_skills(), (
        f"serve 往 engine_home/skills 写进了 QuantMan 包外的技能：{extra}"
    )


def test_serve_does_not_register_the_upstream_team_task_type(served):
    home = served["home"]
    assert "team" not in _registry_profiles(home), (
        "serve 往 profiles/registry.yaml 追加了上游的 team: 任务类型"
    )
    assert _opc_backups(home) == [], "追加 team: 条目时留下的备份也在数据根里"


def test_serve_log_shows_no_upstream_bootstrap(served):
    """辅助信号：上游引导只在「有新增」时打这一行，全新数据根上没有新增就是没跑。它哪天改了措辞这条会空转，
    所以真正守契约的是上面三条文件断言。"""
    assert OPC_LOG_MARK not in served["log"]
