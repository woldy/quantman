"""quantman doctor：只读环境体检（零 token、不写任何文件）。

探测项，各有「必需 / 可选」属性：

1. ``engine``（必需）——定位引擎可执行文件并取版本（HelmOPC，曾用名 loadn；哪一代见 ``quantman/engine.py``）；
2. ``engine_seams``（必需）——已安装的控制面包是否带两条白标缝
   （``server.frontend_dist`` 与路由入口点组 ``helmopc.webui.routers``，旧组名 ``loadn.webui.routers`` 也认）。
   读包内源码文本判断，**不 import** ``…webui.api.app``（它会读取当前
   进程环境指向的数据根配置）；只 import 无副作用的包 ``__init__``；
2b. ``task_timeout``（可选）——已安装的引擎是否支持可配的子代理超时（``--task-timeout``）；
   （v0.1.0 里这三项叫 ``loadn_engine`` / ``loadn_seams`` / ``loadn_task_timeout``——名字不再带引擎品牌）
   不支持只告警（Task 子代理单次 300 秒即被挨、成果不回传）；
3. ``finhack``（必需）——finhack 可执行文件与其解释器版本（显式指定 > 环境变量 > 数据根配置 > conda
   环境候选 > 镜像自带的 ``/opt/fh`` > ``PATH``）；
4. ``finhack_server``（可选）——finhack 自带 HTTP 服务的探活，离线只告警；地址按「命令行 > 环境变量 > 配置 > 缺省」解析，
   配的缺省 5000 不通时顺手试 5555（源码 main 的缺省端口）；
5. ``analysis_python``（可选）——带 pandas / pyarrow 的解释器（面板上的因子分析用），没有只告警；
6. ``upstream_residue``（可选）——数据根里有没有上游产品的残留（旧版 ``serve`` 启动时写进来的角色文件、
   非 QuantMan 的技能、``registry.yaml`` 的 ``team`` 条目）；有则告警并给清理办法，**只报不删**。

退出码：必需项失败 → 1；仅可选项告警 → 0；全部正常 → 0。

体检拉起的一切子进程都不写字节码缓存（``PYTHONDONTWRITEBYTECODE=1``）：finhack 多为 editable
安装，源码树对当前用户可写，而 finhack-dev 是只读约定——不给它留下任何写入。
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

# 自动探测的候选位置（数据根 config.yaml 的 finhack_bin 与环境变量 QUANTMAN_FINHACK_BIN 都优先）。
# 这里只放各机器上通用的位置，不写任何一台具体机器的路径——自己的 finhack 在别处就写进 config.yaml。
FINHACK_BIN_CANDIDATES = (
    "/opt/conda/envs/finhack/bin/finhack",
    "/opt/conda/envs/finhack-dev/bin/finhack",
    "/usr/local/envs/finhack/bin/finhack",
    # 镜像自带的 finhack（Dockerfile 的 finhack 阶段装在独立环境 /opt/fh）：排最后——
    # 数据根配置与环境变量都优先，挂了宿主 finhack 环境的部署不会被它抢走
    "/opt/fh/bin/finhack",
)
DEFAULT_FINHACK_SERVER = "http://127.0.0.1:5000"
FINHACK_BIN_ENV = "QUANTMAN_FINHACK_BIN"
FINHACK_SERVER_ENV = "QUANTMAN_FINHACK_SERVER"
# 按 docs/finhack-environment.md §2 `git clone` 装的 finhack（main）`server run` 缺省端口是 5555（finhack/core/cli_spec.py）；
# 镜像钉住的 0.0.3.dev2 才是 5000。doctor 在 5000 不通时顺手试它，并把该改哪个地址说清楚。
FINHACK_ALT_PORT = 5555
# 路由入口点组的名字两代都认（helmopc.webui.routers 是正式名，loadn.webui.routers 是 v1.0 前仍读的旧组）
SEAM_ROUTERS_MARKS = ('ROUTERS_ENTRYPOINT_GROUP = "helmopc.webui.routers"',
                       'ROUTERS_ENTRYPOINT_GROUP = "loadn.webui.routers"')
SEAM_ROUTER_LOADER_MARK = "def load_entrypoint_routers"
SEAM_DIST_MARK = "frontend_dist: str | None"
RUN_TIMEOUT_S = 30.0
HTTP_TIMEOUT_S = 3.0
ANALYSIS_PROBE_TIMEOUT_S = 120.0
# finhack 源码树对本机用户可写（editable 安装）：调用它的进程一律不落字节码缓存
NO_BYTECODE_ENV = {"PYTHONDONTWRITEBYTECODE": "1"}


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
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False, cwd=cwd,
                           env={**os.environ, **NO_BYTECODE_ENV})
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


def resolve_engine_bin() -> list[str]:
    """引擎可执行文件（HelmOPC，曾用名 loadn）：解析规则在 :func:`quantman.engine.resolve_bin`。"""
    from .engine import resolve_bin
    return resolve_bin()


resolve_loadn_bin = resolve_engine_bin   # 旧名（v0.1.0 的调用方）


def probe_engine() -> Probe:
    """引擎可执行文件与版本（HelmOPC；只装了旧 loadn 的环境也认）。"""
    from .engine import ENGINE
    cmd = resolve_engine_bin()
    rc, out = _run([*cmd, "--version"])
    if rc == 0 and out:
        return Probe("engine", "ok", True, f"{cmd[0]} → {out}")
    return Probe(
        "engine", "fail", True, f"{' '.join(cmd)} --version 退出码 {rc}：{out or '无输出'}",
        f"pip install '{ENGINE}[webui]'，或设 {ENGINE.upper()}_ENGINE_BIN 指向引擎可执行文件")


# 探测认的旗标：与 agent.build_cmd 写入 argv 的同名（两处漂移由测试对赌）
TASK_TIMEOUT_FLAG = "--task-timeout"


def probe_task_timeout() -> Probe:
    """已安装的引擎是否支持可配的子代理超时（``--task-timeout``）。可选项：不支持只告警。

    不支持的版本把 Task 子代理单次上限写死在 300 秒：研究员派出的审稿人 / 风控官做到一半被掐、
    成果不回传（2026-12-15 两个研究任务的独立复核连掐 6 次的实证）。其余功能照常，所以不列为必需。
    认旗标不认版本号：发布版与源码提交的对应关系会漂，``--help`` 里有没有这个旗标是唯一靠得住的事实。
    """
    from .engine import ENGINE, var
    hint = (f"升级 {ENGINE}（loadn 要 2026-12-15 起的提交；helmopc 全系支持），或用 {var('ENGINE_BIN')} 指向新版引擎；"
            "在那之前让研究员把子任务拆小（任务书写明）")
    cmd = resolve_engine_bin()
    try:
        p = subprocess.run([*cmd, "--help"], capture_output=True, text=True, timeout=RUN_TIMEOUT_S,
                           check=False, env={**os.environ, **NO_BYTECODE_ENV})
    except (OSError, subprocess.TimeoutExpired) as e:
        return Probe("task_timeout", "warn", False, f"无法向引擎 --help 探测：{e!r}", hint)
    if TASK_TIMEOUT_FLAG in ((p.stdout or "") + (p.stderr or "")):
        return Probe("task_timeout", "ok", False,
                     f"{cmd[0]} 支持可配的子代理超时（--task-timeout / {var('TASK_TIMEOUT_S')}）")
    return Probe("task_timeout", "warn", False,
                 f"已安装的 {ENGINE} 不支持可配的子代理超时（缺 --task-timeout）——"
                 "Task 子代理单次 300 秒即被掐、成果不回传", hint)


def _seam_sources(pkg_dir) -> tuple[str, str] | str:
    """返回 (app.py 源码, config.py 源码)；读不到时返回错误说明字符串。"""
    pkg = Path(pkg_dir)
    try:
        return ((pkg / "api" / "app.py").read_text(encoding="utf-8"),
                (pkg / "config.py").read_text(encoding="utf-8"))
    except OSError as e:
        return f"读不到控制面包的源码：{e!r}"


def probe_seams() -> Probe:
    """已安装的控制面包带不带两条白标缝（QuantMan 的界面与路由靠它们挂进去）。"""
    from .engine import ENGINE, routers_group
    hint = (f"需要带白标缝的 {ENGINE}：helmopc 全系都带；loadn 要 2026-12-12（commit 2b585c8）起的版本——"
            f"pip install -U '{ENGINE}[webui]'")
    try:
        from .engine import webui
        pkg = webui()
    except Exception as e:  # noqa: BLE001 — 导入失败即探测失败，原因回显
        return Probe("engine_seams", "fail", True, f"无法导入控制面包：{e!r}", hint)
    src = _seam_sources(Path(pkg.__file__).resolve().parent)
    if isinstance(src, str):
        return Probe("engine_seams", "fail", True, src, hint)
    app_src, cfg_src = src
    has_routers = (any(m in app_src for m in SEAM_ROUTERS_MARKS)
                   and SEAM_ROUTER_LOADER_MARK in app_src)
    has_dist = SEAM_DIST_MARK in cfg_src
    if has_routers and has_dist:
        return Probe("engine_seams", "ok", True,
                     f"server.frontend_dist + {routers_group()} 均在 "
                     f"({pkg.__file__})")
    missing = [n for n, has in (("webui.routers 入口点组", has_routers),
                                ("server.frontend_dist", has_dist)) if not has]
    return Probe("engine_seams", "fail", True,
                 f"安装的 {ENGINE}_webui 缺白标缝：{', '.join(missing)}", hint)


def resolve_finhack_bin(explicit: str | None = None, root: Path | None = None) -> str | None:
    """finhack 可执行文件：显式指定 > 环境变量 ``QUANTMAN_FINHACK_BIN`` > 数据根 ``config.yaml`` 的 ``quantman.finhack_bin``
    （``root`` 缺省是当前数据根）> 可执行候选 > PATH；都没有返回 None。

    读配置这一层是给容器准备的：``quantman init --finhack-bin`` 写进配置的路径，后续子命令不带参数也认得——
    容器里 finhack 不在 PATH 上，也没有 conda 候选目录，全靠这一条。
    """
    if explicit:
        return explicit
    configured = os.environ.get(FINHACK_BIN_ENV)
    if configured:
        return configured
    from .bootstrap import read_config  # 延迟导入：bootstrap 反过来依赖本模块
    from .paths import data_root
    in_cfg = str(read_config(Path(root) if root is not None else data_root()).get("finhack_bin") or "").strip()
    if in_cfg:
        return in_cfg
    for c in FINHACK_BIN_CANDIDATES:
        if os.access(c, os.X_OK):
            return c
    return shutil.which("finhack")


def _has_analysis_libs(python: str) -> str | None:
    """解释器能否 import pandas 与 pyarrow；能则返回版本说明，不能返回 None。"""
    rc, out = _run([python, *safe_path_flags(python), "-c",
                    "import pandas, pyarrow; print('pandas', pandas.__version__, '/ pyarrow', pyarrow.__version__)"],
                   timeout=ANALYSIS_PROBE_TIMEOUT_S)
    return out if rc == 0 and out else None


@lru_cache(maxsize=16)
def safe_path_flags(python: str) -> tuple[str, ...]:
    """给解释器加「不把当前目录 / 脚本目录放进 sys.path」的参数：3.11+ 是 ``-P``。

    更老的解释器不认它（实测 Python 3.10 报 ``Unknown option: -P``，直接退出码 2）——那就退回不加：
    qlib 这类可选工具的解释器版本不由 QuantMan 决定，宁可少一层防护也不能让探测与只读脚本直接失败。
    """
    try:
        r = subprocess.run([python, "-P", "-c", ""], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ()
    return ("-P",) if r.returncode == 0 else ()


@lru_cache(maxsize=16)
def analysis_python() -> str | None:
    """面板分析用的解释器（带 pandas / pyarrow），给引擎经 ``QUANTMAN_PYTHON`` 透传。

    解析序：显式 ``QUANTMAN_PYTHON``（不探测，调用方自己负责）> QuantMan 自己的解释器 >
    finhack 的解释器（``<finhack>/bin/python``，与回测同一套 pandas，口径一致）；都没有返回 None。
    """
    override = os.environ.get("QUANTMAN_PYTHON")
    if override:
        return override
    own = Path(sys.executable).with_name("python3")
    if own.exists() and _has_analysis_libs(str(own)):
        return str(own)
    fb = resolve_finhack_bin()
    if fb:
        py = Path(fb).parent / "python"
        if os.access(py, os.X_OK) and _has_analysis_libs(str(py)):
            return str(py)
    return None


def probe_analysis_python() -> Probe:
    py = analysis_python()
    hint = ("面板上的因子分析需要它：给 QuantMan 的环境 pip install pandas pyarrow，"
            "或设 QUANTMAN_PYTHON 指向一个带这两个库的解释器")
    if py is None:
        return Probe("analysis_python", "warn", False, "没有带 pandas / pyarrow 的解释器", hint)
    info = _has_analysis_libs(py)
    if info is None:
        return Probe("analysis_python", "fail", False, f"{py} 缺 pandas / pyarrow", hint)
    return Probe("analysis_python", "ok", False, f"{py} → {info}")


def _without_finhack_scope(root: Path | None) -> str:
    """没找到 finhack 时说清影响面：pip 安装本来就不带它、不影响起服务，任务库里多数任务不依赖它。

    数字按任务库现数（数据根里没有任务书时读仓库内置的），不写死——任务库变了文档与提示一起变。
    数不出来也不能让体检因此不出提示（2026-12-20 独立评审：新用户看到这一项 ✗ 以为装坏了，得翻文档才敢往下走）。
    """
    try:
        from . import tasks as tk

        ts = tk.load_tasks(root)
        return f"pip 安装没带 finhack 属预期，不影响起服务；{len(ts)} 个任务里 {sum(1 for t in ts if not t.needs_finhack)} 个不依赖它。"
    except Exception:  # noqa: BLE001 — 任务库坏了 / 读不到：提示照给，只是不带数字
        return "pip 安装没带 finhack 属预期，不影响起服务。"


def probe_finhack(finhack_bin: str | None = None, root: Path | None = None) -> Probe:
    hint = ("安装 finhack（Python 3.11.5–3.13，从源码）：见 docs/finhack-environment.md；"
            "或在数据根 config.yaml 的 quantman: 节写 finhack_bin（`quantman init --finhack-bin <路径>` 帮你写）")
    path = resolve_finhack_bin(finhack_bin, root)
    if not path:
        return Probe("finhack", "fail", True, "未找到 finhack 可执行文件", _without_finhack_scope(root) + hint)
    problem, out = finhack_version_problem(path)
    if problem:
        return Probe("finhack", "fail", True, problem, hint)
    py_rc, py_out = _run([os.path.join(os.path.dirname(path), "python"), "--version"])
    py_info = py_out if py_rc == 0 else f"解释器版本未知（退出码 {py_rc}）"
    return Probe("finhack", "ok", True, f"{path} → {out}；{py_info}")


def resolve_finhack_server(explicit: str | None = None, root: Path | None = None) -> tuple[str, str]:
    """finhack HTTP 服务地址，``doctor`` 与 ``tools doctor`` 共用一个口径：命令行 > 环境变量 ``QUANTMAN_FINHACK_SERVER``
    > 数据根 ``config.yaml`` 的 ``quantman.finhack_server`` > 缺省。返回 (地址, 来源)。

    此前 doctor 只读 config.yaml、tools doctor 固定报 5000：环境变量指向通着的服务时两者都给「不可达」的假告警
    （2026-12-22 实测）。服务本身（serve 进程里 ``config_overrides`` 导出的那个值）一直是环境变量优先，这里对齐它。
    """
    if explicit:
        return explicit, "命令行"
    env = os.environ.get(FINHACK_SERVER_ENV, "").strip()
    if env:
        return env, FINHACK_SERVER_ENV
    from .bootstrap import read_config
    from .paths import data_root

    in_cfg = str(read_config(Path(root) if root is not None else data_root()).get("finhack_server") or "").strip()
    if in_cfg:
        return in_cfg, "config.yaml 的 quantman.finhack_server"
    return DEFAULT_FINHACK_SERVER, "缺省"


def _alt_port_url(url: str) -> str | None:
    """配的是缺省的 5000 时，同一主机的 5555（源码 main 的 ``finhack server run`` 缺省端口）；别的主机 / 端口不猜。"""
    from urllib.parse import urlsplit, urlunsplit

    try:
        parts = urlsplit(url)
        is_default = parts.port == 5000
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc or not is_default:
        return None
    netloc = re.sub(r":5000$", f":{FINHACK_ALT_PORT}", parts.netloc)
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _http_status(endpoint: str) -> int:
    # 本机回环探活不走系统代理
    with build_opener(ProxyHandler({})).open(endpoint, timeout=HTTP_TIMEOUT_S) as resp:
        return resp.status


def probe_finhack_server(url: str = DEFAULT_FINHACK_SERVER, *, source: str = "") -> Probe:
    """探活 finhack 自带 HTTP 服务（GET /api/vendors，只读）。可选：离线只告警。

    配的缺省 5000 不通时顺手试同一主机的 5555——按文档 ``git clone`` 装的 finhack（main）缺省就在那儿。
    5555 通了不报 ✓（配置的地址是错的，反代照旧取不到数）：告警并写明该把地址改成什么。
    """
    endpoint = url.rstrip("/") + "/api/vendors"
    where = f"（地址 ← {source}）" if source else ""
    try:
        code = _http_status(endpoint)
    except OSError as e:  # URLError 是 OSError 的子类；连接拒绝、超时都落这里
        alt = _alt_port_url(url)
        if alt:
            try:
                _http_status(alt.rstrip("/") + "/api/vendors")
            except OSError:
                pass
            else:
                return Probe(
                    "finhack_server", "warn", False,
                    f"{endpoint} 不可达：{e}；但 {alt} 应答——finhack 服务起在另一个端口{where}",
                    f"你装的 finhack 缺省端口可能是 5555（源码 main；镜像钉住的 0.0.3.dev2 是 5000）："
                    f"用 QUANTMAN_FINHACK_SERVER={alt} 或把它写进配置的 quantman.finhack_server")
        return Probe("finhack_server", "warn", False, f"{endpoint} 不可达：{e}{where}",
                     "在 finhack 项目目录执行 `finhack server run` 后重试（缺省端口：源码 main 是 5555，"
                     "镜像钉住的 0.0.3.dev2 是 5000；也可 `finhack server run port=5000` 指定）")
    if code == 200:
        return Probe("finhack_server", "ok", False, f"{endpoint} → 200{where}")
    return Probe("finhack_server", "warn", False, f"{endpoint} → HTTP {code}{where}")


# finhack `--version` 的输出形如 `finhack 0.0.3.dev2`；`true (GNU coreutils) 9.7`、`--version` 这类都不像
_VERSION_LINE = re.compile(r"^\s*(?:finhack\s+)?v?\d+(?:\.\d+)+(?:[a-z]+\d*)?(?:\+[0-9a-z.]+)?\s*$", re.IGNORECASE)


def looks_like_finhack_version(out: str) -> bool:
    """``--version`` 的输出像不像 finhack 的版本行。退出码 0 不够：``/bin/true`` 也 0，打印的是 ``true (GNU coreutils) 9.7``。"""
    for ln in out.splitlines():
        if _VERSION_LINE.match(ln):
            return True
        if re.search(r"finhack", ln, re.IGNORECASE) and re.search(r"\d+\.\d+", ln):
            return True
    return False


def finhack_version_problem(path: str, *, run: Callable[..., tuple[int, str]] | None = None) -> tuple[str | None, str]:
    """``path --version``：返回 (一句说明或 ``None``, 输出的首行)。说明非空 = 过不了 finhack 这一关（跑不起来，或打印的不是版本号）。

    :func:`probe_finhack` 与 ``init`` 共用这一口径：指向的不是 finhack 的可执行文件，体检判 ✗、``init`` 不写进配置
    （2026-12-22 文档验证 D13-N5）。``run`` 给了就用它跑（用例里替换子进程），缺省是 :func:`_run`。
    """
    rc, out = (run or _run)([path, "--version"])
    if rc != 0:
        return f"{path} --version 退出码 {rc}：{out or '无输出'}", out
    if not looks_like_finhack_version(out):
        # 退出码 0 但打印的不是 finhack 的版本号：指向的是别的程序（QUANTMAN_FINHACK_BIN=/bin/true 此前照样 ✓）
        return f"{path} --version 的输出不像 finhack 的版本号：{out or '无输出'}——指向的不是 finhack", out
    return None, out


def probe_llm(root: Path | None = None, *, online: bool = False) -> Probe:
    """模型端点是否配好（必需）。没配 = 研究任务根本打不出去，比 finhack 缺失更靠前。

    ``online=True`` 时再真打一次 ``GET /models``（短超时），把网络/密钥问题也查出来；
    缺省只查配置——doctor 要能离线跑。
    """
    from .llm import (
        is_private_endpoint,
        mask_key,
        mask_url,
        provider_problem,
        resolve,
        test_endpoint,
    )

    cfg = resolve(root)
    if not cfg.configured:
        detail = "未配置模型端点" + ("（会回落到 ~/.claude/settings.json）" if cfg.fallback else "")
        from .engine import var

        return Probe("llm", "fail", True, detail,
                     f"quantman model set --preset <预设> --api-key-stdin；或设 "
                     f"{var('BASE_URL')} / {var('API_KEY')} / {var('MODEL')}")
    where = "，".join(f"{k}←{v}" for k, v in cfg.sources.items() if v) or "config.yaml"
    detail = f"{cfg.provider or '未指定'} {mask_url(cfg.base_url)} [{cfg.model or '未指定'}] key {mask_key(cfg.api_key) or '无'}"
    bad = provider_problem(cfg.provider)
    if bad:
        # provider 是表外取值：引擎不认，研究任务起不来——与「没配端点」同样是打不出去，判必需项失败。
        # 此前原样显示 not_a_protocol 并打 ✓、退出码 0（2026-12-22 文档验证 D8-08）。
        return Probe("llm", "fail", True, f"{detail}；{bad}",
                     "quantman model set --provider openai_compat | anthropic"
                     "（或把 config.yaml 里 engines.helmopc 的 provider 改成二者之一）")
    if not cfg.model:
        return Probe("llm", "fail", True, detail, "quantman model set --model <模型名>")
    # 模板里的占位值不是密钥：公网网关上它是「没配」（照安装页 cp .env.example 没改的人，九个 ✓ 会让他以为全配好了）；
    # 本机 / 内网的推理服务不校验密钥，占位着也不影响——照旧只是提醒
    if cfg.key_is_placeholder and not is_private_endpoint(cfg.base_url):
        return Probe("llm", "fail", True, f"{detail}；api_key 还是模板里的占位值（{cfg.api_key.strip()}），不是密钥",
                     "把 .env 里的 HELMOPC_API_KEY 换成你自己的密钥，再 docker compose up -d；"
                     "pip 安装用 quantman model set --preset <预设> --api-key-stdin")
    if not cfg.api_key or cfg.key_is_placeholder:
        return Probe("llm", "warn", True, detail, "没有 api_key：公网网关都会 401；本地 Ollama/vLLM 可忽略")
    if not online:
        return Probe("llm", "ok", True, f"{detail}（{where}）")
    res = test_endpoint(cfg, timeout=6.0, chat=False)
    if not res.ok:
        return Probe("llm", "warn", True, f"{detail}；端点不通：{res.detail}", res.hint)
    return Probe("llm", "ok", True, f"{detail}；端点可达（{res.latency_ms} ms）")


def run_all(finhack_bin: str | None = None,
            finhack_server: str | None = None, root: Path | None = None,
            *, online: bool = False) -> list[Probe]:
    """跑全部探测，单项异常降级为 fail（探测本身不该炸）。``root`` 给了就从它的 config.yaml 取 finhack 路径；
    ``finhack_server`` 不给按「环境变量 > 配置 > 缺省」解析（与 serve 进程里同值）。"""
    probes: list[Probe] = []
    url, source = resolve_finhack_server(finhack_server, root)
    calls = [
        ("engine", True, lambda: probe_engine()),
        ("engine_seams", True, lambda: probe_seams()),
        ("task_timeout", False, probe_task_timeout),
        ("llm", True, lambda: probe_llm(root, online=online)),
        ("finhack", True, lambda: probe_finhack(finhack_bin, root)),
        ("finhack_server", False, lambda: probe_finhack_server(url, source=source)),
        ("analysis_python", False, probe_analysis_python),
        ("licenses", False, probe_licenses),
        ("upstream_residue", False, lambda: probe_upstream_residue(root)),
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
            # 提示可以分多行（清理办法一条命令一行）：首行带 ↳，续行缩进对齐
            for i, ln in enumerate(p.hint.split("\n")):
                lines.append(("      ↳ " if i == 0 else "        ") + ln)
    return "\n".join(lines)


def render_json(probes: list[Probe]) -> str:
    return json.dumps([asdict(p) for p in probes], ensure_ascii=False, indent=2)


# ------------------------------------------------------------------ 可选依赖的许可证（G7）
# 开源产品集成外部框架时，许可证是硬约束：Commons Clause 不能卖、AGPL 对外提供服务要开源、
# 「仅非商业」直接不能用。用户往往是在被法务拦下时才知道——体检时就把这件事摆出来。
LICENSES: dict[str, str] = {
    # —— 2026-12-15 逐个打开仓库 LICENSE 原文核过（缓存见任务产物 notes/raw/ostools；结论见 docs/libraries.md）——
    "qlib": "MIT（干净）",
    "akshare": "MIT（干净）",
    "yfinance": "Apache-2.0（干净；但它是 Yahoo 的非官方接口）",
    "baostock": "BSD（干净；仓库原文未核到）",
    "numpy": "BSD-3（干净）",
    "pandas": "BSD-3（干净）",
    "scipy": "BSD-3（干净）",
    "statsmodels": "BSD-3（干净）",
    "arch": "NCSA（干净）",
    "cvxpy": "Apache-2.0（干净）",
    "QuantLib": "BSD-2（干净）",
    "pyarrow": "Apache-2.0（干净）",
    "scikit-learn": "BSD-3（干净）",
    "empyrical-reloaded": "Apache-2.0（干净）",
    "quantstats": "Apache-2.0（干净）",
    "alphalens-reloaded": "Apache-2.0（干净；官方文档写明只做缺陷 / 安全 / 兼容性维护）",
    "pyfolio-reloaded": "Apache-2.0（干净）",
    "zipline_reloaded": "Apache-2.0（干净，但仅维护）",
    "skfolio": "BSD-3（干净）",
    "Riskfolio-Lib": "BSD-3（自身干净，但硬依赖带 Commons Clause 的 vectorbt——装它就把受限许可带进来）",
    "PyPortfolioOpt": "MIT（干净）",
    "TA-Lib": "BSD-2（ta-lib-python 的 LICENSE；wheel 里的 TA-Lib C 库是 BSD-3）",
    "pandas_ta": "MIT（PyPI 元数据没写，仓库原文未取到——未核实）",
    "hmmlearn": "BSD-3（干净；2024-10 后没有发版）",
    "ruptures": "BSD-2（干净）",
    "sktime": "BSD-3（干净）",
    "lightgbm": "MIT（干净）",
    "shap": "MIT（干净）",
    "ccxt": "MIT（干净；含下单接口，QuantMan 一期只读不用）",
    "exchange_calendars": "Apache-2.0（干净）",
    "pandas-datareader": "BSD-3（干净）",
    "vnpy": "MIT（干净；实盘交易框架）",
    "OpenBB": "Apache-2.0（5.0.0 的 PyPI 元数据与仓库 LICENSE；旧版是 AGPL-3.0——装旧版要另核）",
    "helmopc": "Apache-2.0（干净）",
    "loadn": "Apache-2.0（干净；helmopc 的曾用名）",
    "backtrader": "GPL-3.0（copyleft；2023-04-19 起没有再发版）",
    "backtesting": "AGPL-3.0（网络 copyleft：对外提供服务须开源）",
    "vectorbt": "Apache-2.0 + Commons Clause（不能卖，也不能提供价值主要来源于它的服务）",
    "lib-pybroker": "Apache-2.0 + Commons Clause（同上）",
    "rqalpha": "定制许可：非商业用途按 Apache-2.0，商业用途须米筐科技书面授权——"
                "PyPI 元数据写的是 Apache-2.0，以仓库 LICENSE 原文为准",
    "freqtrade": "GPL-3.0-only（copyleft；加密交易机器人，含实盘）",
    "nautilus_trader": "LGPL-3.0-or-later（动态链接一般可用；含实盘）",
    "FinancePy": "GPL-3.0-or-later（与 QuantMan 同款，但与 QuantLib 重叠，未引入）",
}
# 这些是「装了就要提醒」的：不是干净许可，或者已经不维护
LICENSE_WATCH = {"backtrader", "backtesting", "vectorbt", "lib-pybroker", "rqalpha", "Riskfolio-Lib"}


def probe_licenses(python: str | None = None) -> Probe:
    """已安装的数值/回测依赖的许可证（只读、零网络）。干净的不啰嗦，有坑的点名。"""
    py = python or analysis_python()
    found: list[tuple[str, str, str]] = []
    if py:
        code = ("import importlib.metadata as m, json\n"
                "names=" + repr(sorted(LICENSES)) + "\n"
                "out={}\n"
                "for n in names:\n"
                "    try: out[n]=m.version(n)\n"
                "    except Exception: pass\n"
                "print(json.dumps(out))\n")
        rc, out = _run([py, "-c", code], timeout=30)
        if rc == 0:
            try:
                import json as _json
                installed = _json.loads(out)
            except ValueError:
                installed = {}
            found = [(n, v, LICENSES.get(n, "")) for n, v in installed.items()]
    watch = [x for x in found if x[0] in LICENSE_WATCH]
    if watch:
        detail = "；".join(f"{n} {v}：{lic}" for n, v, lic in watch)
        return Probe("licenses", "warn", False, detail,
                     "这些许可在商业场景有约束：Commons Clause 不能卖、AGPL 对外提供服务要开源、"
                     "仅非商业直接不能用；选型前先看法务口径")
    if found:
        return Probe("licenses", "ok", False,
                     f"{len(found)} 个数值依赖已装，许可均干净（MIT/BSD/Apache）")
    return Probe("licenses", "warn", False, "没有装数值依赖（[lab] 可选依赖）",
                 "要跑定价 / 组合 / 波动率 / 归因，装 quantman[lab]")


# ------------------------------------------------------------------ 上游残留（白标）
# 旧版 `quantman serve` 每次启动都让上游控制面的启动引导往数据根写上游的岗位、技能与任务类型
# （现已由 quantman/server.py 的 OPC_SYNC_DISABLE_ENV 关掉）。这里只认「数据根里的名字与 QuantMan 包内
# 清单不符」：不读上游包的路径做依赖——上游装没装、装在哪、内置清单怎么变，都不影响这项判定。
# 上游往 registry.yaml 追加 team: 条目之前会先留一份备份，名字是固定的
UPSTREAM_TEAM_BAK_SUFFIX = ".pre-opc-team.bak"
# 详情里最多点名的名字数（再多只给数量）
RESIDUE_NAMES_SHOWN = 8
# 不加引号也安全的名字（汉字、字母、数字与这几个符号）；清理命令里其余名字按 shell 规则加引号
SAFE_SHELL_NAME = re.compile(r"[\w.@%+=:-]+")
# 清理办法的步骤编号
_STEP_MARKS = "①②③④⑤⑥"


def package_manifest() -> tuple[set[str], set[str]] | None:
    """QuantMan 包内的清单：(角色文件名 ``packs/agents/*.md``，技能目录名 ``packs/skills/<name>/``)。

    找不到 packs/ 返回 None——没有清单就谈不上「与清单不符」，调用方要如实说没法判定。
    """
    from .paths import packs_dir

    packs = packs_dir()
    if packs is None:
        return None
    agents_dir, skills_dir = packs / "agents", packs / "skills"
    agents = {p.name for p in agents_dir.glob("*.md")} if agents_dir.is_dir() else set()
    skills = (
        {p.name for p in skills_dir.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()}
        if skills_dir.is_dir()
        else set()
    )
    return agents, skills


def registry_has_team(path: Path) -> tuple[bool, str]:
    """``profiles/registry.yaml`` 里有没有 ``team:`` 任务类型；读不了返回 (False, 原因)。"""
    try:
        import yaml

        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except ImportError:  # pragma: no cover — helmopc[webui] 依赖 pyyaml，正常不会缺
        return False, "缺 pyyaml，registry.yaml 没查"
    except (OSError, yaml.YAMLError) as e:
        return False, f"registry.yaml 读不了：{e!r}"
    profiles = data.get("profiles") if isinstance(data, dict) else None
    return isinstance(profiles, dict) and "team" in profiles, ""


def upstream_residue(root: Path, manifest: tuple[set[str], set[str]]) -> dict:
    """数据根里的上游残留（只读）：包外的角色文件 ``agents``、包外的技能目录 ``skills``、registry 的 ``team``
    条目、追加时留下的 ``backups``；``note`` 是 registry 没能判定时的说明。"""
    pkg_agents, pkg_skills = manifest
    agents_dir = root / "engine_home" / "agents"
    skills_dir = root / "engine_home" / "skills"
    profiles = root / "profiles"
    registry = profiles / "registry.yaml"
    team, note = registry_has_team(registry) if registry.is_file() else (False, "")
    return {
        "agents": (
            sorted(p.name for p in agents_dir.glob("*.md") if p.name not in pkg_agents)
            if agents_dir.is_dir()
            else []
        ),
        "skills": (
            sorted(p.name for p in skills_dir.iterdir() if p.is_dir() and p.name not in pkg_skills)
            if skills_dir.is_dir()
            else []
        ),
        "team": team,
        "backups": (
            sorted(p.name for p in profiles.glob("*" + UPSTREAM_TEAM_BAK_SUFFIX))
            if profiles.is_dir()
            else []
        ),
        "note": note,
    }


def _named_count(label: str, names: list[str]) -> str:
    shown = "、".join(names[:RESIDUE_NAMES_SHOWN]) + (
        " …" if len(names) > RESIDUE_NAMES_SHOWN else ""
    )
    return f"{label} {len(names)} 个" + (f"（{shown}）" if names else "")


def _shell_name(text: str) -> str:
    """名字进清理命令时的写法：汉字 / 字母 / 数字与常见符号原样，其余按 shell 规则加引号。"""
    return text if SAFE_SHELL_NAME.fullmatch(text) else shlex.quote(text)


def residue_hint(root: Path, found: dict) -> str:
    """清理办法（只给文字与命令，一步都不执行）：先备份，再按点名的删，最后处理 ``registry.yaml`` 的 team 条目。

    命令按这个数据根现拼（名单就是 ``upstream_residue`` 查出来的那些）。一条命令一行、行里不挂说明文字——
    整行粘进 shell 就是这条命令本身；说明在前一行。备份包落在当前目录。
    """
    agents_dir, skills_dir = root / "engine_home" / "agents", root / "engine_home" / "skills"
    registry = root / "profiles" / "registry.yaml"
    backups = [root / "profiles" / n for n in found["backups"]]
    members = [
        m for m in ("engine_home/agents", "engine_home/skills", "profiles") if (root / m).exists()
    ]
    steps: list[tuple[str, list[str]]] = [
        (
            "先备份（备份包落在当前目录）",
            [
                "tar -czf quantman-upstream-residue-$(date +%Y%m%d-%H%M%S).tgz "
                f"-C {_shell_name(str(root))} " + " ".join(members)
            ],
        )
    ]
    if found["agents"]:
        steps.append(
            (
                "删上游角色文件",
                [
                    f"cd {_shell_name(str(agents_dir))} && rm -f -- "
                    + " ".join(_shell_name(n) for n in found["agents"])
                ],
            )
        )
    if found["skills"]:
        steps.append(
            (
                "删非 QuantMan 的技能目录（自己放的定制技能也在名单里，要留就把它从命令里去掉）",
                [
                    f"cd {_shell_name(str(skills_dir))} && rm -rf -- "
                    + " ".join(_shell_name(n) for n in found["skills"])
                ],
            )
        )
    pre_team = [b for b in backups if b.name == registry.name + UPSTREAM_TEAM_BAK_SUFFIX]
    if found["team"] and pre_team:
        steps.append(
            (
                "registry.yaml 的 team 条目：用追加前的原文还原，再删掉备份（备份之后手工改过 registry.yaml 的话"
                "别还原，只删文件末尾 `  team:` 起的那一段，再删备份）",
                [
                    f"cp -a {_shell_name(str(pre_team[0]))} {_shell_name(str(registry))}",
                    "rm -f " + " ".join(_shell_name(str(b)) for b in backups),
                ],
            )
        )
    elif found["team"]:
        steps.append(
            (
                f"registry.yaml 的 team 条目：上游追加在文件末尾，手工删掉 `  team:` 起的那一段"
                f"（{_shell_name(str(registry))}）",
                [],
            )
        )
    elif backups:
        steps.append(
            (
                "team 条目已不在，只剩备份——删掉它",
                ["rm -f " + " ".join(_shell_name(str(b)) for b in backups)],
            )
        )
    if found["note"]:
        steps.append(
            ("registry.yaml 解析不了，team 条目这次没查：先修好它，再跑一次 quantman doctor", [])
        )
    head = (
        "本修复之前的 quantman serve（已发布的 v0.1.1 就是；helmopc 0.9.4 与 0.9.13 实测都会写）启动时上游控制面"
        "写进来的，本版起不再写。体检只报不删；要清理就按下面的顺序做，清完重启 quantman serve："
    )
    lines = [head]
    for i, (prose, cmds) in enumerate(steps):
        lines.append(f"{_STEP_MARKS[i]} {prose}：")
        lines.extend("    " + c for c in cmds)
    return "\n".join(lines)


def probe_upstream_residue(root: Path | None = None) -> Probe:
    """数据根里的上游残留（可选，只报不删）：修掉本问题之前的 ``quantman serve`` 启动时上游控制面写进来的
    岗位 / 技能 / 任务类型。

    残留不影响现有功能，所以不是必需项；但研究员引擎按 ``engine_home/skills`` 发现技能，上游那批岗位技能
    它全都看得到——白标产品不该把它们留在数据根里。清不清理是用户的决定：这里写明数量、名字与命令，
    不删任何东西。
    """
    from .paths import data_root

    root = Path(root) if root is not None else data_root()
    name = "upstream_residue"
    agents_dir = root / "engine_home" / "agents"
    skills_dir = root / "engine_home" / "skills"
    registry = root / "profiles" / "registry.yaml"
    if not (agents_dir.is_dir() or skills_dir.is_dir() or registry.is_file()):
        return Probe(name, "ok", False, f"{root} 里没有 init 过的数据根内容，无上游残留可言")
    manifest = package_manifest()
    if manifest is None or not manifest[0] or not manifest[1]:
        return Probe(
            name,
            "warn",
            False,
            "packs/ 里的角色或技能清单缺失，没法按 QuantMan 包内清单比对上游残留",
            hint="安装不完整：源码检出形态在仓库 quantman/packs/，随包形态应随包分发；"
            "也可用 QUANTMAN_PACKS 指向一份 packs 目录",
        )
    found = upstream_residue(root, manifest)
    if not (
        found["agents"] or found["skills"] or found["team"] or found["backups"] or found["note"]
    ):
        return Probe(name, "ok", False, "没有上游残留：角色、技能与任务类型都只来自 QuantMan 包")
    parts = [
        s
        for s in (
            _named_count("上游角色文件", found["agents"]),
            _named_count("非 QuantMan 的技能", found["skills"]),
        )
        if not s.endswith(" 0 个")
    ]
    if found["team"]:
        parts.append("registry.yaml 有 team 条目")
    elif not found["note"] and parts:
        parts.append("registry.yaml 无 team 条目")
    if found["backups"]:
        parts.append("留有备份 " + "、".join(found["backups"]))
    if found["note"]:
        parts.append(found["note"])
    return Probe(name, "warn", False, "；".join(parts), residue_hint(root, found))
