"""quantman serve：以 QuantMan 数据根启动 loadn-web 控制面（QuantMan 品牌）。

装配方式（发行版方案，不改 loadn 源码）：
- 控制面：直接复用 ``loadn_webui.api.app.app``（会话/turn/SSE/审批/调度/成本 + W0–W6 中间件）；
- 自有路由：``quantman.api:router`` 经 entry point 组 ``loadn.webui.routers`` 在装配期自动挂载；
- 前端：``config.yaml`` 的 ``server.frontend_dist`` 指向 QuantMan 产物（显式指定即不回落上游界面）；
- 白标：启动前设 ``HELMOPC_TEST_NO_OPC_SYNC``，上游控制面的启动引导不往数据根写上游的岗位 / 技能 / 任务类型
  （上游没有正式的白标开关，这是目前唯一的；见 :data:`OPC_SYNC_DISABLE_ENV`）。

隔离：``LOADN_WEBUI_HOME`` 与 ``LOADN_HOME`` 都落在 QuantMan 数据根内，与本机其他 loadn 实例互不相干。
**必须在 import loadn_webui 之前设置环境变量**（其配置在 import 期读取）。

引擎环境：loadn 起引擎子进程时环境走的是**白名单**（只放行 ``LOADN_`` 等前缀），本进程 ``os.environ`` 里的
``QUANTMAN_*`` 并不会被继承。所以这里把 :data:`LOADN_ENGINE_BIN` 指向引擎包装 ``quantman-engine``：它在 exec 真 loadn
之前按数据根补齐 :func:`quantman.agent.engine_env`（``quantman`` 命令行、finhack 服务地址、分析解释器……）——
dashboard 会话与命令行研究拿到的是同一套环境。2026-12-12 实测过：没有包装时 dashboard 会话里 ``QUANTMAN_HOME``
等全是未设置（宿主上因为数据根恰好是 ~/.quantman 才没暴露，容器里就错位）。
"""
from __future__ import annotations

import importlib
import logging
import os
import re
import stat
import sys
from pathlib import Path

from .agent import engine_env
from .bootstrap import (
    CONFIG_NAME,
    MISSING,
    ConfigError,
    ensure_required_keys,
    load_config_strict,
    missing_required_keys,
)
from .llm import mask_key
from .paths import DEFAULT_PORT, data_root, web_dist

# 上游控制面（helmopc_webui.api.app）的 lifespan 里有段启动引导 opc_bootstrap.bootstrap()：把包内的岗位主
# Skill 同步进引擎数据根、补齐上游的组织与角色定义文件、往数据根 profiles/registry.yaml 追加 team: 任务类型。
# 2026-12-20 实测（helmopc 0.9.4 与 0.9.13 各一次）：全新数据根 serve 一次，engine_home/agents/ 多出上游 5 个
# 角色、engine_home/skills/ 从 10 个涨到 34 个、registry.yaml 留下 team: 条目与 .pre-opc-team.bak。
# QuantMan 是白标产品——数据根里只能有 QuantMan 自己的品牌、角色与技能；研究员引擎按 engine_home/skills
# 发现技能，这些上游技能它全都看得到。上游没有正式的白标开关，HELMOPC_TEST_NO_OPC_SYNC 是目前唯一能关掉
# 这段引导的开关（任何非空值都关；名字里的 TEST 是上游自己拿它关测试树）。只设在 quantman serve 自己的进程
# 里：不进用户的全局环境 / shell 配置，也不写进引擎环境（引擎不读它，没必要跟着下发）。
# 上游哪天把它改名或拆掉，tests/test_white_label.py 会红——那时改这里，别去改上游，也别在用例里把开关补上。
OPC_SYNC_DISABLE_ENV = "HELMOPC_TEST_NO_OPC_SYNC"

# 访问日志一条里「名字像密钥」的查询参数：token / api_key / key / access_token / secret / password / sig / auth
_SECRET_IN_URL = re.compile(r"(?i)([?&][^&=#\s]*(?:token|key|secret|passw|sig|auth)[^&=#\s]*=)([^&\s\"]+)")


class RedactAccessLog(logging.Filter):
    """访问日志里 URL 携带的令牌只留指纹。

    上游控制面留着 ``?token=`` 这条兼容通道（EventSource 这类带不了请求头的客户端用的老办法），uvicorn 的访问日志
    会把整条 URL 原样记下来——2026-12-21 金丝雀实测：``GET /api/qm/health?token=<令牌> HTTP/1.1`` 一字不差进了日志，
    而日志（journal、docker logs）能读的人比 0600 的令牌文件多。不关访问日志（运维要看），记的时候掩掉。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        # 只改路径那一个参数，不动 args 的结构：uvicorn 的 AccessFormatter 按「地址、方法、整条路径、协议版本、状态码」
        # 五元组拆 args——把 msg 换成整句、args 置空会让它拆包失败，那条访问日志就整条丢了（2026-12-21 实测踩到）。
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path = _SECRET_IN_URL.sub(lambda m: m.group(1) + mask_key(m.group(2)), args[2])
            if path != args[2]:
                record.args = (args[0], args[1], path, args[3], args[4])
        return True


def quiet_server_token(root: Path) -> bool:
    """首次启动不把访问令牌打到标准输出；这次新建了令牌文件返回 True。

    上游只在「第一次生成机生令牌」时把令牌整串打印一次，之后 stdout 去哪儿（journal、docker logs、nohup.out），
    令牌就在哪儿。这里抢在它前面把 ``<数据根>/var/server_token`` 建好（同样是 ``secrets.token_urlsafe(32)``、0600）：
    上游看到文件已存在就直接读、不再打印，宽限期照旧从文件修改时间起算 14 天。
    已有令牌文件、或 ``config.yaml`` 里人配了 ``server.token``（上游对它不打印）时不做任何事。
    """
    import secrets

    token_file = root / "var" / "server_token"
    if token_file.exists():
        return False
    cfg = root / CONFIG_NAME
    if cfg.is_file():
        import yaml

        try:
            data = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            data = {}
        if isinstance(data.get("server"), dict) and str(data["server"].get("token") or "").strip():
            return False
    token_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = token_file.with_name(token_file.name + ".tmp")
    tmp.write_text(secrets.token_urlsafe(32) + "\n", encoding="utf-8")
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)          # 0600：与上游自己生成时一致
    os.replace(tmp, token_file)
    return True


def serve_env(root: Path) -> dict[str, str]:
    """serve 进程所需的环境覆盖（控制面数据根 + 引擎数据根 + 引擎包装 + 引擎共用增量）。

    ``LOADN_ENGINE_BIN`` 只在包装已安装时才设；``config.yaml`` 的 ``engines.loadn.bin`` 显式给了则被控制面优先采用。
    """
    from .engine import legacy_prefix, pair, prefix
    from .enginewrap import wrapper_path

    env = {
        **pair("WEBUI_HOME", str(root)),
        **pair("HOME", str(root / "engine_home")),
        **engine_env(root),
    }
    # 模型端点不往 serve 进程里灌：控制面起引擎时自己会读 config.yaml 的 engines.loadn 段，
    # 灌进来只会让 `quantman model show` 的「来源」显示成环境变量，掩盖「用户到底配在哪」。
    for p in (prefix(), legacy_prefix()):
        for k in ("PROVIDER", "BASE_URL", "API_KEY", "MODEL"):
            env.pop(p + k, None)
    wrapper = wrapper_path()
    if wrapper is not None:
        env.update(pair("ENGINE_BIN", str(wrapper)))
    return env


def apply_serve_env(root: Path) -> None:
    from .agent import strip_host_session

    # 先摘掉宿主平台会话的标识变量（从平台会话里起 serve 时它们在环境里，会经白名单传给引擎），
    # 再给 QuantMan 自己的那一份——顺序不能反：清单里有 WEBUI_HOME，后摘会把自己刚设的控制面数据根也摘掉
    strip_host_session(os.environ)
    os.environ.update(serve_env(root))


def preflight_config(root: Path) -> tuple[dict, list[str]]:
    """serve 的配置预检（必须在导入上游控制面**之前**：它在 import 期读这份文件，坏了自己不报）。返回 (整份配置, 要打印的说明)。

    1. 语法坏了 → 抛 :class:`ConfigError`（带行列号）。此前 serve 一声不吭地按上游缺省起在 127.0.0.1:8792、端出上游界面，
       而 doctor / model show 只说「未配置模型端点」（2026-12-22 实测）；
    2. 缺 ``server.port`` / ``server.frontend_dist`` → 补上（端口用 QuantMan 的 8793，界面按当前安装形态），说明改了什么；
    3. 前端目录指着一个不在的目录 → 回退到包内自带的界面；本机没有可回退的 → 抛 :class:`ConfigError`，
       不带坏路径启动（上游会端出 api-only 的上游界面，/docs 标题也是上游名）。
    """
    data = load_config_strict(root)
    notes: list[str] = []
    missing = missing_required_keys(data, root)
    if any(key == "frontend_dist" and why != MISSING for _, key, why in missing) and web_dist() is None:
        fe = str((data.get("server") or {}).get("frontend_dist") or "")
        raise ConfigError(
            f"server.frontend_dist 指着 {fe}，里面没有界面文件（index.html），本机也没有可回退的 QuantMan 界面"
            "（web/dist 或包内 static）——带着它启动会露出上游产品的界面，拒绝启动。"
            "构建前端（cd web && npm ci && npm run build）后重跑 `quantman init`，或 `quantman init` 改回落占位页")
    for sec, key, val in ensure_required_keys(root, port=DEFAULT_PORT):
        notes.append(f"config.yaml 缺 QuantMan 必需的键，已按当前安装补上：{sec}.{key} = {val}")
    return (load_config_strict(root) if notes else data), notes


def serve_lock_path(root: Path, config_mod: object) -> Path:
    """上游单实例闸的锁文件：<控制面的运行目录>/serve.lock（它的 PATHS["run"]，缺省是 <数据根>/var/run）。"""
    run = (getattr(config_mod, "PATHS", None) or {}).get("run")
    return Path(run) / "serve.lock" if run else root / "var" / "run" / "serve.lock"


def serve_lock_held(path: Path) -> bool:
    """另一个实例是否正持有这把锁。探不了（开不了文件、没有 fcntl）就不拦，交给上游那一层。

    flock 认的是「打开文件描述」：同一进程里再开一次也拿不到，所以探到没被持有就立刻放手——锁由随后启动的上游控制面自己拿。
    放手到它上锁之间挤进来第三个实例的可能性交给上游兜底（它拿不到锁照样干净退出）。"""
    try:
        import fcntl
    except ImportError:                                 # 没有 flock 的平台
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "a")
    except OSError:
        return False
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        fh.close()
    return False


def serve(root: Path | None = None, *, host: str | None = None, port: int | None = None) -> int:
    """启动服务（阻塞）。没 init 过 / 配置读不了 / 缺的键补不上：一句话说清、退出码 2，不带坏配置去用上游缺省。
    已有实例在跑（单实例锁被持有）：不打印地址、退出码 6，不说成服务起来了。"""
    root = Path(root) if root is not None else data_root()
    if not (root / CONFIG_NAME).exists():
        print(f"{root / CONFIG_NAME} 不存在：先执行 `quantman init`", flush=True)
        return 2
    try:
        data, notes = preflight_config(root)
    except ConfigError as e:
        print(f"quantman serve：{e}", file=sys.stderr)
        return 2
    for n in notes:
        print(f"[QuantMan] {n}", flush=True)
    apply_serve_env(root)
    (root / "engine_home").mkdir(parents=True, exist_ok=True)
    # 关掉上游控制面的启动引导（白标）：必须在导入控制面包、跑 lifespan 之前设，原因见 OPC_SYNC_DISABLE_ENV
    os.environ[OPC_SYNC_DISABLE_ENV] = "1"

    import uvicorn

    from .engine import webui

    # 必须在设好环境变量之后再导入控制面包（它的配置在导入期读取）；用正式包名、不经兼容壳
    ui = webui()
    config_mod = importlib.import_module(f"{ui.__name__}.config")
    # 单实例闸抢在打印地址之前。上游在启动期对 serve.lock 取排他锁，拿不到就「干净退出」且退出码 0（配 systemd 的
    # Restart=on-failure 用）——此前第二个实例先打印「QuantMan → http://…」再一行 WARNING 退出，人和脚本看到 0 与那行地址，
    # 以为服务起来了（2026-12-22 文档验证 D15-11）。
    lock = serve_lock_path(root, config_mod)
    if serve_lock_held(lock):
        print(f"已有 quantman serve 在跑（{lock} 正被另一个实例持有）：本实例不启动，没有起第二个服务。", file=sys.stderr)
        return 6
    app = importlib.import_module(f"{ui.__name__}.api.app").app
    # /docs 与 openapi.json 的标题是上游 FastAPI 应用自带的产品名：这里装配的是 QuantMan，改这个应用对象的标题
    # （不动上游源码）；schema 按标题缓存，清掉让它按新标题重生成
    if isinstance(getattr(app, "title", None), str) and app.title != "QuantMan":
        app.title = "QuantMan"
        app.openapi_schema = None
    CONFIG, ensure_dirs = config_mod.CONFIG, config_mod.ensure_dirs

    ensure_dirs()
    # 端口：命令行 > 配置里的 server.port（预检保证这个键在；缺省是 QuantMan 的 8793，不是上游的 8792）
    bind_host = host or CONFIG.server.host
    bind_port = port or CONFIG.server.port
    print(f"QuantMan → http://{bind_host}:{bind_port}（数据根 {root}）", flush=True)
    token_is_new = quiet_server_token(root)
    logging.getLogger("uvicorn.access").addFilter(RedactAccessLog())
    if token_is_new:
        print(f"访问令牌已生成：{root / 'var' / 'server_token'}（0600；面板要令牌时在本机看它，不在这里打印）", flush=True)
    # 数据下载任务的到期检查：每分钟看一眼，到期的在数值解释器的子进程里跑（守护线程，进程退出即停）
    from . import datajobs

    datajobs.start_scheduler(root)
    auth = _UpstreamAuth(app_module=importlib.import_module(f"{ui.__name__}.api.app"), ui=ui)
    # 自己配了 server.token 时，令牌就是那一枚：不指向不会生成的 var/server_token，401 提示给真实路径而不是占位符
    own_token = str(((data.get("server") or {}) if isinstance(data.get("server"), dict) else {}).get("token") or "").strip()
    token_file = root / "var" / "server_token"
    remote_hint, enforce = remote_token_policy(data, token_file)
    if not _is_loopback(bind_host):
        where = "用的是 config.yaml 里 server.token 配的那一枚" if own_token else f"本机看 {token_file}"
        print(f"监听 {bind_host}：非回环地址访问要带访问令牌（{where}）", flush=True)
    uvicorn.run(TokenForRemote(app, auth, hint=remote_hint, enforce=enforce), host=bind_host, port=bind_port,
                log_level="info")
    return 0


def remote_token_policy(data: dict, token_file: Path) -> tuple[str, bool]:
    """非回环来源不带令牌时的 401 提示，以及 QuantMan 这层要不要抢在上游前面回 401。返回 (提示, 是否直接拦)。

    自己配了 ``server.token``：上游没有宽限期、对谁都要令牌，而它的 401 正文只有 ``{"error": "unauthorized"}``，一句提示都没有——
    文档却写「401 提示写明用的是这一枚」（2026-12-22 文档验证 D13-N3）。提示由这层给（写明用的是配置里的那一枚，
    不指向不会生成的 var/server_token），并直接拦：状态码与上游相同，只多一句下一步。
    机生令牌：宽限期内由 TokenForRemote 拦并给真实路径；宽限结束归上游。
    """
    own = str(((data.get("server") or {}) if isinstance(data.get("server"), dict) else {}).get("token") or "").strip()
    if own:
        return "远程访问要带访问令牌：就是 config.yaml 里 server.token 配的那一枚", True
    return f"远程访问要带访问令牌：在跑着 QuantMan 的那台机器上执行 cat {token_file}", False


# ───────── 宽限期内：非回环来源也要令牌 ─────────
# 上游 W0 中间件在「机生令牌 14 天宽限」期内对任何来源的匿名请求都放行（它的 _in_grace 不看请求来自哪里）。
# 2026-12-22 净室实测：容器里 serve --host 0.0.0.0、宿主经发布端口打开——没有令牌门，直接进面板。
# 文档写的是「本机回环访问在宽限期内不需要令牌，从别的机器访问时按页面提示输入它」。这里在上游应用外再包一层，
# 只补这一处：宽限期内 + 非回环来源 + 受保护路径 + 没有有效令牌 / 登录会话 → 401。
# 宽限结束后上游自己就会要令牌（那时本机也要），这层不再拦；已登录的 cookie 会话、SPA 静态资源照常放行。
TRUST_PROXY_ENV = "QUANTMAN_TRUST_PROXY"


def _is_loopback(ip: str) -> bool:
    ip = (ip or "").strip().strip("[]").lower()
    if ip.startswith("::ffff:"):                      # IPv4 映射的 IPv6 地址（双栈监听时 uvicorn 给的是这种）
        ip = ip[7:]
    return ip == "::1" or ip.startswith("127.")


def _client_ip(scope: dict) -> str:
    """请求来源地址。设了 QUANTMAN_TRUST_PROXY（反向代理在同一台机器上、请求头带 X-Forwarded-For）时以它为准——
    否则上游只看得到代理的回环地址，分不出本机与外网。没设时一律按连接的对端地址算。"""
    client = scope.get("client") or ()
    ip = str(client[0]) if client else ""
    if os.environ.get(TRUST_PROXY_ENV, "").strip() not in ("", "0"):
        for key, value in scope.get("headers") or []:
            if key == b"x-forwarded-for":
                first = value.decode("latin-1").split(",")[0].strip()
                if first:
                    return first
    return ip


def _protected_path(path: str) -> bool:
    """与上游 W0 的「受保护面」同一口径：/api 与接口文档；登录 / 建号接口本身、SPA 静态资源与 /share 不在其中。"""
    if path.startswith("/api/auth/"):
        return False
    return path.startswith("/api") or path in ("/docs", "/openapi.json") or path.startswith(("/docs", "/redoc"))


class _UpstreamAuth:
    """把上游 W0 用到的三样东西收在一处：宽限是否生效、令牌是否有效、有没有登录会话。名字对不上（更老的上游）时偏严：按宽限生效处理。"""

    def __init__(self, app_module, ui) -> None:
        self.app_module = app_module
        try:
            userauth = importlib.import_module(f"{ui.__name__}.security.userauth")
        except ImportError:                              # 没有账号体系的老版本：没有 cookie 会话这条路
            userauth = None
        self.userauth = userauth

    def grace_active(self) -> bool:
        fn = getattr(self.app_module, "_in_grace", None)
        return bool(fn()) if callable(fn) else True

    def authenticated(self, scope: dict) -> bool:
        from starlette.requests import Request

        if self.userauth is not None:
            cookie_name = getattr(self.userauth, "COOKIE_NAME", "")
            for key, value in scope.get("headers") or []:
                if key == b"cookie" and cookie_name:
                    jar: dict[str, str] = {}
                    try:
                        from http.cookies import SimpleCookie

                        parsed = SimpleCookie(value.decode("latin-1"))
                        if cookie_name in parsed:
                            jar[cookie_name] = parsed[cookie_name].value
                    except Exception:  # noqa: BLE001  坏 cookie 当没登录
                        jar = {}
                    if jar and self.userauth.session_user(jar[cookie_name]) is not None:
                        return True
        check = getattr(self.app_module, "check_auth", None)
        return bool(check(Request(scope))) if callable(check) else True


class TokenForRemote:
    """ASGI 外层：宽限期内，非回环来源访问受保护路径必须带有效令牌或登录会话。其余原样交给上游。

    ``hint`` 是 401 里给用户的下一步：serve 按数据根拼真实路径（或说明用的是配置里的 server.token），缺省文案只给直接拿这层做用例的人。
    """

    def __init__(self, app, auth: _UpstreamAuth, *, hint: str = "远程访问要带访问令牌：在跑着 QuantMan 的那台机器上执行 cat <数据根>/var/server_token",
                 enforce: bool = False) -> None:
        self.app, self.auth, self.hint, self.enforce = app, auth, hint, enforce

    async def __call__(self, scope, receive, send) -> None:
        # enforce：自己配了 server.token（上游没有宽限期、对谁都要令牌）——这层照样拦，为的是 401 里带上提示
        if scope.get("type") == "http" and _protected_path(str(scope.get("path") or "")) \
                and not _is_loopback(_client_ip(scope)) and (self.enforce or self.auth.grace_active()) \
                and not self.auth.authenticated(scope):
            from starlette.responses import JSONResponse

            res = JSONResponse({"error": "unauthorized", "hint": self.hint}, status_code=401)
            await res(scope, receive, send)
            return
        await self.app(scope, receive, send)
