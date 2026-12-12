"""quantman doctor：只读环境体检（零 token、不写任何文件）。

四项探测，各有「必需 / 可选」属性：

1. ``loadn_engine``（必需）——定位 loadn 可执行文件并取版本；
2. ``loadn_seams``（必需）——已安装的 loadn_webui 是否带两条白标缝
   （``server.frontend_dist`` 与 entry point 组 ``loadn.webui.routers``）。
   读包内源码文本判断，**不 import** ``loadn_webui.api.app``（它会读取当前
   进程环境指向的数据根配置）；只 import 无副作用的包 ``__init__``；
3. ``finhack``（必需）——finhack 可执行文件与其解释器版本（显式指定 > conda
   环境候选 > ``PATH``）；
4. ``finhack_server``（可选）——finhack 自带 HTTP 服务的探活，离线只告警。

退出码：必需项失败 → 1；仅可选项告警 → 0；全部正常 → 0。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

FINHACK_BIN_CANDIDATES = (
    "/root/anaconda3/envs/finhack-dev/bin/finhack",
    "/root/anaconda3/envs/finhack/bin/finhack",
)
DEFAULT_FINHACK_SERVER = "http://127.0.0.1:5000"
SEAM_ROUTERS_MARK = 'ROUTERS_ENTRYPOINT_GROUP = "loadn.webui.routers"'
SEAM_ROUTER_LOADER_MARK = "def load_entrypoint_routers"
SEAM_DIST_MARK = "frontend_dist: str | None"
RUN_TIMEOUT_S = 30.0
HTTP_TIMEOUT_S = 3.0


@dataclass
class Probe:
    name: str
    status: str  # ok | warn | fail
    required: bool
    detail: str
    hint: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def _run(cmd: list[str], timeout: float = RUN_TIMEOUT_S,
         cwd: str | None = None) -> tuple[int, str]:
    """跑一条命令，返回 (退出码, 输出摘要)。成功取首行（版本号一类），失败取末行（报错通常在最后）。不抛异常。"""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False, cwd=cwd)
    except FileNotFoundError:
        return 127, f"找不到可执行文件：{cmd[0]}"
    except PermissionError as e:
        return 126, f"无权执行：{e}"
    except subprocess.TimeoutExpired:
        return 124, f"超时（>{timeout:.0f}s）：{' '.join(cmd[:3])}"
    except OSError as e:  # 例如ENOEXEC、EACCES之外的系统错误
        return 125, f"无法执行：{e}"
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    lines = [x for x in (out + "\n" + err).splitlines() if x.strip()]
    if not lines:
        return p.returncode, ""
    return p.returncode, lines[0] if p.returncode == 0 else lines[-1]


def resolve_loadn_bin() -> list[str]:
    """loadn 可执行文件：env 覆盖 > PATH > 同 venv 兄弟 > ``python -m loadn``。"""
    override = os.environ.get("LOADN_ENGINE_BIN")
    if override:
        return [override]
    which = shutil.which("loadn")
    if which:
        return [which]
    sibling = Path(sys.executable).parent / "loadn"
    if sibling.exists():
        return [str(sibling)]
    return [sys.executable, "-m", "loadn"]


def probe_loadn_engine() -> Probe:
    cmd = resolve_loadn_bin()
    rc, out = _run([*cmd, "--version"])
    if rc == 0 and out:
        return Probe("loadn_engine", "ok", True, f"{cmd[0]} → {out}")
    return Probe(
        "loadn_engine", "fail", True, f"{' '.join(cmd)} --version 退出码 {rc}：{out or '无输出'}",
        "pip install 'loadn[webui]'，或设 LOADN_ENGINE_BIN 指向 loadn 可执行文件")


def _seam_sources(pkg_dir) -> tuple[str, str] | str:
    """返回 (app.py 源码, config.py 源码)；读不到时返回错误说明字符串。"""
    pkg = Path(pkg_dir)
    try:
        return ((pkg / "api" / "app.py").read_text(encoding="utf-8"),
                (pkg / "config.py").read_text(encoding="utf-8"))
    except OSError as e:
        return f"读不到 loadn_webui 源码：{e!r}"


def probe_loadn_seams() -> Probe:
    hint = ("需要带白标缝的 loadn（commit 2b585c8 起）：pip install '/path/to/loadn[webui]'")
    try:
        import loadn_webui
    except Exception as e:  # noqa: BLE001 — 导入失败即探测失败，原因回显
        return Probe("loadn_seams", "fail", True, f"无法导入 loadn_webui：{e!r}", hint)
    src = _seam_sources(Path(loadn_webui.__file__).resolve().parent)
    if isinstance(src, str):
        return Probe("loadn_seams", "fail", True, src, hint)
    app_src, cfg_src = src
    has_routers = (SEAM_ROUTERS_MARK in app_src
                   and SEAM_ROUTER_LOADER_MARK in app_src)
    has_dist = SEAM_DIST_MARK in cfg_src
    if has_routers and has_dist:
        return Probe("loadn_seams", "ok", True,
                     f"server.frontend_dist + loadn.webui.routers 均在 "
                     f"({loadn_webui.__file__})")
    missing = [n for n, has in (("loadn.webui.routers", has_routers),
                                ("server.frontend_dist", has_dist)) if not has]
    return Probe("loadn_seams", "fail", True,
                 f"安装的 loadn_webui 缺白标缝：{', '.join(missing)}", hint)


def resolve_finhack_bin(explicit: str | None = None) -> str | None:
    """finhack 可执行文件：显式指定 > 可执行候选 > PATH；都没有返回 None。"""
    if explicit:
        return explicit
    for c in FINHACK_BIN_CANDIDATES:
        if os.access(c, os.X_OK):
            return c
    return shutil.which("finhack")


def probe_finhack(finhack_bin: str | None = None) -> Probe:
    hint = ("安装 finhack（Python 3.10–3.13，从源码）：见 docs/finhack-environment.md；"
            "或在 quantman 配置里指定 finhack.bin")
    path = resolve_finhack_bin(finhack_bin)
    if not path:
        return Probe("finhack", "fail", True, "未找到 finhack 可执行文件", hint)
    rc, out = _run([path, "--version"])
    if rc != 0:
        return Probe("finhack", "fail", True, f"{path} --version 退出码 {rc}：{out or '无输出'}", hint)
    py_rc, py_out = _run([os.path.join(os.path.dirname(path), "python"), "--version"])
    py_info = py_out if py_rc == 0 else f"解释器版本未知（退出码 {py_rc}）"
    return Probe("finhack", "ok", True, f"{path} → {out}；{py_info}")


def probe_finhack_server(url: str = DEFAULT_FINHACK_SERVER) -> Probe:
    """探活 finhack 自带 HTTP 服务（GET /api/vendors，只读）。可选：离线只告警。"""
    endpoint = url.rstrip("/") + "/api/vendors"
    try:
        # 本机回环探活不走系统代理
        with build_opener(ProxyHandler({})).open(endpoint, timeout=HTTP_TIMEOUT_S) as resp:
            code = resp.status
    except OSError as e:  # URLError 是 OSError 的子类；连接拒绝、超时都落这里
        return Probe("finhack_server", "warn", False, f"{endpoint} 不可达：{e}",
                     "在 finhack 项目目录执行 `finhack server run`（默认端口 5000）后重试")
    if code == 200:
        return Probe("finhack_server", "ok", False, f"{endpoint} → 200")
    return Probe("finhack_server", "warn", False, f"{endpoint} → HTTP {code}")


def run_all(finhack_bin: str | None = None,
            finhack_server: str = DEFAULT_FINHACK_SERVER) -> list[Probe]:
    """跑全部探测，单项异常降级为 fail（探测本身不该炸）。"""
    probes: list[Probe] = []
    calls = [
        ("loadn_engine", True, lambda: probe_loadn_engine()),
        ("loadn_seams", True, lambda: probe_loadn_seams()),
        ("finhack", True, lambda: probe_finhack(finhack_bin)),
        ("finhack_server", False, lambda: probe_finhack_server(finhack_server)),
    ]
    for name, required, call in calls:
        try:
            probes.append(call())
        except Exception as e:  # noqa: BLE001
            probes.append(Probe(name, "fail", required, f"探测异常：{e!r}"))
    return probes


def exit_code(probes: list[Probe]) -> int:
    """必需项 fail → 1，否则 0。"""
    return 1 if any(p.status == "fail" and p.required for p in probes) else 0


_MARK = {"ok": "✓", "warn": "!", "fail": "✗"}


def render_text(probes: list[Probe]) -> str:
    lines = []
    for p in probes:
        tag = "必需" if p.required else "可选"
        lines.append(f"[{_MARK[p.status]}] {p.name:15s} {tag}  {p.detail}")
        if p.hint and p.status != "ok":
            lines.append(f"      ↳ {p.hint}")
    return "\n".join(lines)


def render_json(probes: list[Probe]) -> str:
    return json.dumps([asdict(p) for p in probes], ensure_ascii=False, indent=2)
