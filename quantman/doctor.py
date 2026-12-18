"""quantman doctor：只读环境体检（零 token、不写任何文件）。

四项探测，各有「必需 / 可选」属性：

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
4. ``finhack_server``（可选）——finhack 自带 HTTP 服务的探活，离线只告警；
5. ``analysis_python``（可选）——带 pandas / pyarrow 的解释器（面板上的因子分析用），没有只告警。

退出码：必需项失败 → 1；仅可选项告警 → 0；全部正常 → 0。

体检拉起的一切子进程都不写字节码缓存（``PYTHONDONTWRITEBYTECODE=1``）：finhack 多为 editable
安装，源码树对当前用户可写，而 finhack-dev 是只读约定——不给它留下任何写入。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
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
    """finhack 可执行文件：显式指定 > 环境变量 ``QUANTMAN_FINHACK_BIN`` > 数据根 ``config.yaml`` 的 ``finhack.bin``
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


def probe_finhack(finhack_bin: str | None = None, root: Path | None = None) -> Probe:
    hint = ("安装 finhack（Python 3.11.5–3.13，从源码）：见 docs/finhack-environment.md；"
            "或在 quantman 配置里指定 finhack.bin")
    path = resolve_finhack_bin(finhack_bin, root)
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


def probe_llm(root: Path | None = None, *, online: bool = False) -> Probe:
    """模型端点是否配好（必需）。没配 = 研究任务根本打不出去，比 finhack 缺失更靠前。

    ``online=True`` 时再真打一次 ``GET /models``（短超时），把网络/密钥问题也查出来；
    缺省只查配置——doctor 要能离线跑。
    """
    from .llm import mask_key, resolve, test_endpoint

    cfg = resolve(root)
    if not cfg.configured:
        detail = "未配置模型端点" + ("（会回落到 ~/.claude/settings.json）" if cfg.fallback else "")
        from .engine import var

        return Probe("llm", "fail", True, detail,
                     f"quantman model set --preset <预设> --api-key-stdin；或设 "
                     f"{var('BASE_URL')} / {var('API_KEY')} / {var('MODEL')}")
    where = "，".join(f"{k}←{v}" for k, v in cfg.sources.items() if v) or "config.yaml"
    detail = f"{cfg.provider or '未指定'} {cfg.base_url} [{cfg.model or '未指定'}] key {mask_key(cfg.api_key) or '无'}"
    if not cfg.model:
        return Probe("llm", "fail", True, detail, "quantman model set --model <模型名>")
    if not cfg.api_key:
        return Probe("llm", "warn", True, detail, "没有 api_key：公网网关都会 401；本地 Ollama/vLLM 可忽略")
    if not online:
        return Probe("llm", "ok", True, f"{detail}（{where}）")
    res = test_endpoint(cfg, timeout=6.0, chat=False)
    if not res.ok:
        return Probe("llm", "warn", True, f"{detail}；端点不通：{res.detail}", res.hint)
    return Probe("llm", "ok", True, f"{detail}；端点可达（{res.latency_ms} ms）")


def run_all(finhack_bin: str | None = None,
            finhack_server: str = DEFAULT_FINHACK_SERVER, root: Path | None = None,
            *, online: bool = False) -> list[Probe]:
    """跑全部探测，单项异常降级为 fail（探测本身不该炸）。``root`` 给了就从它的 config.yaml 取 finhack 路径。"""
    probes: list[Probe] = []
    calls = [
        ("engine", True, lambda: probe_engine()),
        ("engine_seams", True, lambda: probe_seams()),
        ("task_timeout", False, probe_task_timeout),
        ("llm", True, lambda: probe_llm(root, online=online)),
        ("finhack", True, lambda: probe_finhack(finhack_bin, root)),
        ("finhack_server", False, lambda: probe_finhack_server(finhack_server)),
        ("analysis_python", False, probe_analysis_python),
        ("licenses", False, probe_licenses),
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
