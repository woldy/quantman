"""serve 的接线级用例：子进程真装配。

导入 loadn_webui.api.app 会在 import 期读取数据根配置并装配中间件，所以必须在一个 env 隔离的
子进程里做（不能在本测试进程里 import，否则会读到跑测试的环境所指向的数据根）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from quantman import __version__, bootstrap
from quantman.bootstrap import init

PROBE = r'''
import json
from loadn_webui.api.app import app
from fastapi.testclient import TestClient
out = {}
# Host 白名单（W0.2）拒 'testserver'：按真实访问形态用回环地址
with TestClient(app, base_url="http://127.0.0.1:8793") as c:
    r = c.get("/api/qm/health")
    out["health"] = [r.status_code, r.json()]
    r = c.get("/")
    out["index"] = [r.status_code, "QuantMan" in r.text, "powered by loadn" in r.text, "loadn webui" in r.text]
    r = c.get("/research/some/deep/link")
    out["deeplink"] = [r.status_code, "QuantMan" in r.text]
    r = c.get("/api/sessions")
    out["sessions"] = r.status_code
    r = c.get("/api/qm/health")
    out["twice"] = r.status_code
    r = c.get("/api/qm/health", headers={"Host": "evil.example"})
    out["bad_host"] = r.status_code
    r = c.get("/api/qm/config")
    out["config"] = [r.status_code, r.json().get("trading")]
    r = c.get("/api/qm/finhack/run/backtest")
    out["proxy_write"] = r.status_code
    r = c.get("/api/qm/finhack/vendors")
    out["proxy_down"] = [r.status_code, "finhack server run" in r.text]
    r = c.get("/api/qm/finhack/backtest_pkl")
    out["proxy_delete"] = r.status_code
    # 建会话会渲染工作区宪法模板并解析角色档案：数据根必须自带这些行为类资产
    # （pip 安装的 loadn 不随包带 prompts/ 与 profiles/，缺了在这一步 500）
    r = c.post("/api/sessions", json={"title": "wiring probe", "first_message": "probe",
                                       "profile": "chat", "plan_mode": 0})
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    sess = body.get("session") if isinstance(body.get("session"), dict) else body
    out["create_session"] = [r.status_code, sess.get("id"), sess.get("profile")]
    r = c.get("/api/sessions")
    out["sessions"] = [r.status_code, len(r.json().get("sessions", []))]
    # 研究任务控制台：任务库 / 受控下发 / 运行记录 / 取消 / 研究运行
    r = c.get("/api/qm/tasks")
    tb = r.json()
    out["tasks"] = [r.status_code, len(tb.get("tasks", [])), sorted(tb.get("tasks", [{}])[0].keys())]
    r = c.post("/api/qm/tasks/nope/run", json={"yolo": True})
    out["tasks_unknown"] = [r.status_code, "没有" in r.text]
    r = c.post("/api/qm/tasks/independent-review/run", json={"yolo": False, "max_turns": 2})
    out["run"] = [r.status_code, r.json().get("task_id"), r.json().get("args")]
    token = r.json().get("token", "")
    r = c.get("/api/qm/task-runs")
    out["task_runs"] = [r.status_code, len(r.json().get("runs", [])), r.json()["runs"][0].get("running")]
    r = c.post(f"/api/qm/task-runs/{token}/cancel")
    out["cancel"] = [r.status_code, r.json().get("cancel_requested"), bool(r.json().get("finished_at"))]
    r = c.post("/api/qm/task-runs/bad%20token%21/cancel")
    out["cancel_bad"] = [r.status_code, "没有这次下发" in r.text]
    r = c.get("/api/qm/research?limit=3&gate=1")
    rs = r.json()
    out["research"] = [r.status_code, isinstance(rs.get("total"), int), [x.get("name") for x in rs.get("runs", [])],
                       all("gate" in x for x in rs.get("runs", []))]
import quantman.api as qa
paths = [getattr(x, "path", None) for x in app.routes]
i_spa = paths.index("/{full_path:path}")
i_root = paths.index("/")
i_qm = [i for i, x in enumerate(app.routes) if getattr(x, "original_router", None) is qa.router][0]
out["order"] = {"qm_before_spa": i_qm < i_spa, "root_before_qm": i_root < i_qm,
                "qm_route_paths": [r.path for r in qa.router.routes], "total": len(paths)}
print("PROBE_JSON=" + json.dumps(out, ensure_ascii=False))
'''


def _probe(home: Path) -> dict:
    env = {
        "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
        "HOME": str(home),
        "LOADN_WEBUI_HOME": str(home),          # serve_env 的同义覆盖
        "LOADN_HOME": str(home / "engine_home"),
        "LOADN_PROVIDER": "fake",
        "QUANTMAN_FINHACK_SERVER": "http://127.0.0.1:9",   # 回环 discard 端口：finhack 服务视为不可达
    }
    p = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True,
                       timeout=240, cwd=str(home))
    assert p.returncode == 0, (p.stderr or "")[-2500:]
    line = [x for x in p.stdout.splitlines() if x.startswith("PROBE_JSON=")]
    assert line, (p.stdout or "")[-1500:]
    return json.loads(line[0][len("PROBE_JSON="):])


@pytest.fixture(scope="module")
def wired(tmp_path_factory) -> dict:
    home = tmp_path_factory.mktemp("qmhome")
    # 这里固定验证占位页（落点可预期）；真实构建的 SPA 由 tests/e2e/test_ui_smoke.py 用真浏览器覆盖
    with patch.object(bootstrap, "web_dist", lambda: None):
        init(home, skip_finhack=True)
    return _probe(home)


def test_qm_health_is_mounted_ahead_of_spa_fallback(wired):
    status, body = wired["health"]
    assert status == 200
    assert body["name"] == "QuantMan" and body["version"] == __version__ and body["loadn"]
    assert wired["order"]["qm_route_paths"] == [
        "/api/qm/health", "/api/qm/config", "/api/qm/finhack/{path:path}",
        "/api/qm/tasks", "/api/qm/tasks/{task_id}/run", "/api/qm/task-runs",
        "/api/qm/task-runs/{token}/cancel", "/api/qm/research"]
    assert wired["order"]["qm_before_spa"] is True, "第三方路由必须早于 SPA 通配兜底，否则永远 404"
    assert wired["order"]["root_before_qm"] is True, "内建 GET / 必须先于第三方路由（遮蔽不了内建面）"
    assert wired["twice"] == 200
    assert wired["tasks"][0] == 200 and wired["tasks"][1] >= 5
    assert {"id", "title", "gate", "writes", "running"} <= set(wired["tasks"][2])
    assert wired["tasks_unknown"] == [409, True], "只能下发任务库里的任务"
    assert wired["run"][0] == 202 and wired["run"][1] == "independent-review"
    assert wired["run"][2] == ["--max-turns", "2", "--timeout", "14400.0"], "网页下发缺省带 4 小时墙钟上限"
    assert wired["task_runs"][0] == 200 and wired["task_runs"][1] >= 1 and wired["task_runs"][2] in (True, False)
    assert wired["cancel"][0] == 200, "取消要幂等：进程已自己结束也算成功"
    assert wired["cancel_bad"] == [404, True], "token 只许安全字符"
    assert wired["research"][0] == 200 and wired["research"][1] is True and wired["research"][3] is True


def test_host_guard_still_covers_third_party_routes(wired):
    # 中间件栈对第三方路由同样生效：伪造 Host 一律 403（防 DNS rebinding）
    assert wired["bad_host"] == 403


def test_runtime_config_declares_read_only_trading(wired):
    assert wired["config"] == [200, "read-only"]


def test_finhack_proxy_is_read_only_and_gives_fix_hint(wired):
    # 触发类、删除类端点一律 400；服务不可达 503 并带修复提示
    assert wired["proxy_write"] == 400
    assert wired["proxy_delete"] == 400
    assert wired["proxy_down"] == [503, True]


def test_index_and_deeplink_serve_quantman_placeholder_never_upstream(wired):
    status, has_brand, has_powered, has_upstream = wired["index"]
    assert status == 200 and has_brand and has_powered
    assert has_upstream is False
    assert wired["deeplink"] == [200, True]


def test_builtin_control_plane_still_works(wired):
    assert wired["sessions"][0] == 200


def test_session_creation_works_with_data_root_behavior_assets(wired):
    # 建会话依赖工作区宪法模板（prompts/）与角色档案（profiles/）：pip 形态的 loadn 不带，init 必须补齐
    status, sid, profile = wired["create_session"]
    assert status == 200 and sid, wired["create_session"]
    assert profile == "chat", "显式指定的角色档案须生效"
    assert wired["sessions"] == [200, 1]
