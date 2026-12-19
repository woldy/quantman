"""quantman serve：以 QuantMan 数据根启动 loadn-web 控制面（QuantMan 品牌）。

装配方式（发行版方案，不改 loadn 源码）：
- 控制面：直接复用 ``loadn_webui.api.app.app``（会话/turn/SSE/审批/调度/成本 + W0–W6 中间件）；
- 自有路由：``quantman.api:router`` 经 entry point 组 ``loadn.webui.routers`` 在装配期自动挂载；
- 前端：``config.yaml`` 的 ``server.frontend_dist`` 指向 QuantMan 产物（显式指定即不回落上游界面）。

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
import os
from pathlib import Path

from .agent import engine_env
from .bootstrap import CONFIG_NAME
from .paths import data_root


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


def serve(root: Path | None = None, *, host: str | None = None, port: int | None = None) -> int:
    """启动服务（阻塞）。未 init 过则提示并返回 2。"""
    root = Path(root) if root is not None else data_root()
    if not (root / CONFIG_NAME).exists():
        print(f"{root / CONFIG_NAME} 不存在：先执行 `quantman init`", flush=True)
        return 2
    apply_serve_env(root)
    (root / "engine_home").mkdir(parents=True, exist_ok=True)

    import uvicorn

    from .engine import webui

    # 必须在设好环境变量之后再导入控制面包（它的配置在导入期读取）；用正式包名、不经兼容壳
    ui = webui()
    app = importlib.import_module(f"{ui.__name__}.api.app").app
    config_mod = importlib.import_module(f"{ui.__name__}.config")
    CONFIG, ensure_dirs = config_mod.CONFIG, config_mod.ensure_dirs

    ensure_dirs()
    bind_host = host or CONFIG.server.host
    bind_port = port or CONFIG.server.port
    print(f"QuantMan → http://{bind_host}:{bind_port}（数据根 {root}）", flush=True)
    uvicorn.run(app, host=bind_host, port=bind_port, log_level="info")
    return 0
