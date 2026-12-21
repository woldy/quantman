"""serve 的访问控制外层：上游「机生令牌 14 天宽限」期内，非回环来源访问受保护路径也要令牌。

2026-12-22 净室实测（干净容器，PyPI 安装，serve --host 0.0.0.0）：宿主经发布端口打开，没有令牌门，直接进面板——
而文档写的是「从别的机器访问时按页面提示输入令牌」。上游 W0 中间件的宽限不看请求来自哪里；这里在上游应用外补一层。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from quantman import server as srv


def _scope(path: str, ip: str, headers: list[tuple[bytes, bytes]] | None = None) -> dict:
    return {"type": "http", "path": path, "headers": headers or [], "client": (ip, 40000) if ip else None,
            "query_string": b"", "method": "GET"}


class _Auth:
    """测试用的替身：宽限是否生效、是否已认证都由用例说了算。"""

    def __init__(self, grace: bool = True, authed: bool = False) -> None:
        self.grace, self.authed, self.asked = grace, authed, 0

    def grace_active(self) -> bool:
        return self.grace

    def authenticated(self, scope: dict) -> bool:
        self.asked += 1
        return self.authed


class _Inner:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __call__(self, scope, receive, send) -> None:
        self.calls.append(scope.get("path", ""))


async def _run(wrapper: srv.TokenForRemote, scope: dict) -> tuple[int, dict]:
    sent: list[tuple] = []
    receive = _noop_receive

    async def send(message) -> None:
        sent.append(message)
    await wrapper(scope, receive, send)  # type: ignore[arg-type]
    status = next((m["status"] for m in sent if m["type"] == "http.response.start"), 0)
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, json.loads(body) if body else {}


async def _noop_receive() -> dict:
    return {"type": "http.request", "body": b"", "more_body": False}


def test_loopback_and_client_ip():
    assert srv._is_loopback("127.0.0.1") and srv._is_loopback("127.8.8.8") and srv._is_loopback("::1")
    assert srv._is_loopback("::ffff:127.0.0.1") and srv._is_loopback("[::1]") and not srv._is_loopback("")
    assert not srv._is_loopback("0.0.0.0") and not srv._is_loopback("10.0.0.1") and not srv._is_loopback("::ffff:10.0.0.1")
    assert srv._client_ip(_scope("/x", "10.0.0.5")) == "10.0.0.5"
    fwd = [(b"x-forwarded-for", b"203.0.113.9, 10.0.0.1")]
    assert srv._client_ip(_scope("/x", "127.0.0.1", fwd)) == "127.0.0.1", "没设 QUANTMAN_TRUST_PROXY 时不信转发头（谁都能写这个头）"
    os.environ[srv.TRUST_PROXY_ENV] = "1"
    try:
        assert srv._client_ip(_scope("/x", "127.0.0.1", fwd)) == "203.0.113.9"
    finally:
        os.environ.pop(srv.TRUST_PROXY_ENV, None)


def test_protected_path_matches_the_upstream_surface():
    assert srv._protected_path("/api/qm/health") and srv._protected_path("/api/sessions/x") and srv._protected_path("/docs") \
        and srv._protected_path("/openapi.json") and srv._protected_path("/redoc")
    assert not srv._protected_path("/") and not srv._protected_path("/assets/index.js") and not srv._protected_path("/api/auth/login") \
        and not srv._protected_path("/share/abc")


@pytest.mark.parametrize(
    ("path", "ip", "grace", "authed", "blocked"),
    [
        ("/api/qm/health", "10.0.0.5", True, False, True),     # 宽限期内、外网、没带令牌 → 拦（就是实测到的那个洞）
        ("/api/qm/health", "127.0.0.1", True, False, False),   # 本机回环：宽限照旧
        ("/api/qm/health", "10.0.0.5", True, True, False),     # 外网带了有效令牌
        ("/api/qm/health", "10.0.0.5", False, False, False),   # 宽限已结束：上游自己会要令牌，这层不重复判
        ("/", "10.0.0.5", True, False, False),                 # SPA 本身要能加载，否则令牌输入页都出不来
        ("/api/auth/login", "10.0.0.5", True, False, False),   # 登录接口本身
    ],
)
def test_only_remote_anonymous_requests_during_grace_are_blocked(path, ip, grace, authed, blocked):
    import asyncio

    inner = _Inner()
    status, body = asyncio.run(_run(srv.TokenForRemote(inner, _Auth(grace, authed)), _scope(path, ip)))
    if blocked:
        assert status == 401 and body.get("error") == "unauthorized" and "server_token" in body.get("hint", ""), body
        assert inner.calls == [], "被拦时请求没有到达上游"
    else:
        assert status == 0 and inner.calls == [path]


def test_non_http_scopes_pass_through():
    calls = []
    import asyncio

    async def app(scope, receive, send) -> None:
        calls.append(scope["type"])
    asyncio.run(srv.TokenForRemote(app, _Auth(True, False))({"type": "lifespan"}, _noop_receive, None))  # type: ignore[arg-type]
    assert calls == ["lifespan"]


def test_serve_wraps_the_control_plane_with_the_remote_token_layer(tmp_path):
    """子进程里真装配（控制面包在 import 期读数据根配置，不能在本进程里 import）：uvicorn.run 拿到的是包过一层的应用，
    内层就是上游控制面；监听非回环地址时启动横幅多说一句。"""
    probe = r'''
import json, sys, uvicorn
from pathlib import Path
import quantman.server as s
seen = {}
def fake_run(app, **kw):
    seen["outer"] = type(app).__name__
    seen["inner"] = type(getattr(app, "app", None)).__name__
    seen["host"], seen["port"] = kw.get("host"), kw.get("port")
uvicorn.run = fake_run
s.serve(Path(sys.argv[1]), host="0.0.0.0", port=18793)
print("PROBE_JSON" + json.dumps(seen))
'''
    home = tmp_path / "data"
    subprocess.run([sys.executable, "-m", "quantman.cli", "init", "--home", str(home), "--skip-finhack"], check=True,
                   capture_output=True, timeout=120)
    env = {**os.environ, "QUANTMAN_HOME": str(home), "HELMOPC_WEBUI_HOME": str(home), "HELMOPC_HOME": str(home / "engine_home"),
           "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-c", probe, str(home)], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    seen = json.loads(r.stdout.split("PROBE_JSON")[1].splitlines()[0])
    assert seen["outer"] == "TokenForRemote" and seen["inner"] in ("FastAPI", "Starlette"), seen
    assert "非回环地址访问要带访问令牌" in r.stdout


def _non_loopback_ip() -> str | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.254", 9))                   # 不发包：只为拿到默认路由上的本机地址
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def test_real_sockets_loopback_is_free_but_remote_needs_a_token(tmp_path):
    """真起一次 serve（监听 0.0.0.0）：从本机的非回环地址访问 /api 要令牌（宽限期内也一样），回环照旧不要。"""
    ip = _non_loopback_ip()
    if not ip or ip.startswith("127."):
        pytest.skip("这台机器没有非回环地址可连")
    home = tmp_path / "data"
    subprocess.run([sys.executable, "-m", "quantman.cli", "init", "--home", str(home), "--skip-finhack"], check=True,
                   capture_output=True, timeout=120)
    port = 28700 + (os.getpid() % 200)
    env = {**os.environ, "QUANTMAN_HOME": str(home), "HELMOPC_WEBUI_HOME": str(home), "HELMOPC_HOME": str(home / "engine_home"),
           "HELMOPC_PROVIDER": "fake", "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.Popen([sys.executable, "-m", "quantman.cli", "serve", "--home", str(home), "--host", "0.0.0.0", "--port", str(port)],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(base: str, headers: dict | None = None) -> int:
        try:
            with opener.open(urllib.request.Request(base + "/api/qm/health", headers=headers or {}), timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except OSError:
            return 0
    try:
        deadline = time.time() + 60
        while time.time() < deadline and get(f"http://127.0.0.1:{port}") == 0:
            time.sleep(0.5)
        assert get(f"http://127.0.0.1:{port}") == 200, "回环地址：宽限期内不要令牌"
        remote = f"http://{ip}:{port}"
        assert get(remote) == 401, "非回环地址：宽限期内也要令牌"
        token = (home / "var" / "server_token").read_text().strip()
        # 上游另有 Host 白名单（用 IP / 域名访问要写进 server.extra_hosts，见 docs/install.md）：这里只验令牌这一层，Host 按回环写
        assert get(remote, {"Authorization": "Bearer " + token, "Host": f"127.0.0.1:{port}"}) == 200, "带了令牌就放行"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
