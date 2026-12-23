"""serve 的接线级用例：子进程真装配。

导入控制面包的 api.app（helmopc_webui / loadn_webui，经 quantman/engine.py 解析）会在 import 期读取数据根配置并装配中间件，所以必须在一个 env 隔离的
子进程里做（不能在本测试进程里 import，否则会读到跑测试的环境所指向的数据根）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from quantman import __version__, bootstrap, server
from quantman.bootstrap import init
from quantman.engine import ENGINE, pair

PROBE = r'''
import json
import os
from pathlib import Path
from importlib import import_module
from quantman.engine import webui
from fastapi.testclient import TestClient
app = import_module(f"{webui().__name__}.api.app").app
out = {}
# 研究工作区（命令行研究的落点）：产物预览只读它 artifacts/ 与 notes/ 下的文件和顶层 attestations.json
ws = Path(os.environ["QUANTMAN_HOME"]) / "research" / "20260101-000000-demo"
for sub in ("artifacts", "notes", "work"):
    (ws / sub).mkdir(parents=True)
(ws / "artifacts" / "report.md").write_text(
    "# 研报\n\n正文 <script>alert(1)</script>\n\n![图](equity.png)\n\n![越界](../secrets.yaml.png)\n",
    encoding="utf-8")
(ws / "artifacts" / "equity.png").write_bytes(b"\x89PNGfake")
(ws / "notes" / "review.md").write_text("# 复核意见\n", encoding="utf-8")
# 一轮已结束的会话记录（研究结果要出现在 dashboard 的「研究运行」里）+ 事件流里的一步工具调用
(ws / "work" / "session.json").write_text(json.dumps({
    "session_id": "probe-session", "idea": "探针研究", "started_at": "2026-01-01T00:00:00",
    "finished_at": "2026-01-01T00:10:00", "turns": 3}), encoding="utf-8")
(ws / "work" / "stream.jsonl").write_text(
    '{"type": "assistant", "message": {"id": "msg_20260101000005aaaa", "role": "assistant", "content": '
    '[{"type": "tool_use", "id": "call_1", "name": "Bash", "input": {"command": "ls -la", "description": "看目录"}}]}}\n'
    '{"type": "stream_event", "event": {"type": "content_block_delta"}}\n'
    '{"type": "result", "subtype": "success", "num_turns": 3, "duration_ms": 600000, "usage": {"input_tokens": 1200, "output_tokens": 300}}\n',
    encoding="utf-8")
(ws / "work" / "verdict.json").write_text(json.dumps({
    "verdict": "pass", "code": 0, "at": "2026-01-01T00:11:00+0800",
    "gates": [{"gate": "attestations", "passed": True, "detail": "三项声明齐全"},
              {"gate": "numbers", "passed": True, "detail": "核对 1 份研报"}]}), encoding="utf-8")
(ws / "secrets.yaml").write_text("token: nope\n", encoding="utf-8")
(ws / "attestations.json").write_text("{}", encoding="utf-8")
(ws / "artifacts" / "evil.md").symlink_to(ws / "secrets.yaml")
# Host 白名单（W0.2）拒 'testserver'：按真实访问形态用回环地址
with TestClient(app, base_url="http://127.0.0.1:8793") as c:
    r = c.get("/api/qm/health")
    out["health"] = [r.status_code, r.json()]
    r = c.get("/")
    out["index"] = [r.status_code, "QuantMan" in r.text, "powered by HelmOPC" in r.text, "loadn webui" in r.text]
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
    r = c.get("/api/qm/finhack/backtest_pkl")
    out["proxy_delete"] = r.status_code
    # 反代的三种状态（按「这台机器配没配引擎」分开，不靠跑测试的机器上有没有 finhack）：
    #   没配 → 200 + unavailable: true（不是 503：pip 安装不带引擎是常态，页面不该每次展开都出一条报错）；非只读路径照样 400
    #   配了、服务没起 → 503 并带修复提示
    from unittest.mock import patch as _patch

    from quantman import doctor

    with _patch.object(doctor, "resolve_finhack_bin", lambda *a, **k: None):
        r = c.get("/api/qm/finhack/vendors")
        out["proxy_unconfigured"] = [r.status_code, r.json()]
        r = c.get("/api/qm/finhack/data_coverage")
        out["proxy_unconfigured2"] = r.status_code
        r = c.get("/api/qm/finhack/run/backtest")
        out["proxy_write_unconfigured"] = r.status_code
    with _patch.object(doctor, "resolve_finhack_bin", lambda *a, **k: "/opt/fh/bin/finhack"):
        r = c.get("/api/qm/finhack/vendors")
        out["proxy_down"] = [r.status_code, "finhack server run" in r.text]
    # 建会话会渲染工作区宪法模板并解析角色档案：数据根必须自带这些行为类资产
    # （pip 安装的引擎不随包带 prompts/ 与 profiles/，缺了在这一步 500）
    r = c.post("/api/sessions", json={"title": "wiring probe", "first_message": "probe",
                                       "profile": "chat", "plan_mode": 0})
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    sess = body.get("session") if isinstance(body.get("session"), dict) else body
    out["create_session"] = [r.status_code, sess.get("id"), sess.get("profile")]
    sid = sess.get("id")
    r = c.get("/api/sessions")
    out["sessions"] = [r.status_code, len(r.json().get("sessions", []))]
    # 历史回看 / 审批 / 计划：控制面现成的面，挂在 QuantMan 装配下必须照常可用
    r = c.get(f"/api/sessions/{sid}")
    d = r.json()
    out["detail"] = [r.status_code, [m["role"] for m in d.get("messages", [])],
                      isinstance(d.get("messages_earlier"), int), isinstance(d.get("artifacts"), list),
                      [t["status"] for t in d.get("turns", [])]]
    first = (d.get("messages") or [{"id": 0}])[0]["id"]
    r = c.get(f"/api/sessions/{sid}/messages/page", params={"before_id": first, "limit": 50})
    out["page"] = [r.status_code, isinstance(r.json().get("earlier"), int)]
    r = c.get(f"/api/sessions/{sid}/approvals")
    out["approvals_empty"] = [r.status_code, r.json()]
    r = c.post(f"/api/sessions/{sid}/approvals",
               json={"action_type": "bash_allow", "params": {"prefix": ["ls", "-l"]}, "note": "probe"})
    ab = r.json()
    out["approval_create"] = [r.status_code, ab.get("status"), ab.get("summary")]
    aid = ab.get("id")
    r = c.get(f"/api/approvals/{aid}")
    out["approval_create"] = out["approval_create"] + [r.status_code, r.json().get("status"), r.json().get("action_type")]
    r = c.get(f"/api/sessions/{sid}/approvals")
    out["approval_listed"] = [a["id"] for a in r.json().get("approvals", [])] == [aid]
    r = c.post(f"/api/approvals/{aid}/decide", json={"approve": False})
    out["approval_deny"] = [r.status_code, r.json().get("ok"), r.json().get("status")]
    r = c.get(f"/api/sessions/{sid}/approvals")
    out["approval_gone"] = [a["status"] for a in r.json().get("approvals", [])]
    r = c.post(f"/api/approvals/{aid}/decide", json={"approve": True})
    out["approval_redecide"] = [r.status_code, r.json().get("ok"), bool(r.json().get("code"))]
    r = c.get(f"/api/sessions/{sid}/plan")
    out["plan_empty"] = [r.status_code, r.json()]
    from quantman.engine import webui

    from importlib import import_module

    db_mod = import_module(f"{webui().__name__}.db")
    with db_mod.conn() as kc:
        db_mod.kv_set(kc, f"plan:{sid}", json.dumps(
            {"goal": "目标 g", "steps": ["步骤一"], "files": [], "risks": [], "questions": [],
             "task": "t", "revision": 1}))
    r = c.get(f"/api/sessions/{sid}/plan")
    out["plan_read"] = [r.status_code, (r.json().get("plan") or {}).get("goal")]
    r = c.post(f"/api/sessions/{sid}/plan/decide", json={"action": "abort"})
    out["plan_abort"] = [r.status_code, r.json().get("action")]
    r = c.get(f"/api/sessions/{sid}/plan")
    out["plan_cleared"] = r.json()
    # 研究工作区产物：清单 / Markdown 预览 / 原始字节 / 越界一律 404
    base = "/api/qm/research/20260101-000000-demo"
    r = c.get(base + "/files")
    out["rfiles"] = [r.status_code, sorted(x["path"] for x in r.json().get("files", []))]
    r = c.get(base + "/file", params={"path": "artifacts/report.md", "render": "html"})
    out["rhtml"] = [r.status_code, r.headers.get("content-type", "").split(";")[0],
                    r.headers.get("content-security-policy"), "<script>alert(1)</script>" in r.text,
                    "data:image/png;base64," in r.text, "正文" in r.text, "nope" not in r.text]
    r = c.get(base + "/file", params={"path": "artifacts/equity.png"})
    out["rpng"] = [r.status_code, r.headers.get("content-type"), r.content == b"\x89PNGfake"]
    r = c.get(base + "/file", params={"path": "notes/review.md"})
    out["rnote"] = [r.status_code, r.headers.get("content-type").startswith("text/markdown"), "复核" in r.text]
    r = c.get(base + "/file", params={"path": "attestations.json"})
    out["rattest"] = [r.status_code, r.text == "{}"]
    bad = []
    for p in ("work/stream.jsonl", "secrets.yaml", "artifacts/evil.md", "artifacts/../../secrets.yaml",
              "../20260101-000000-demo/secrets.yaml", "artifacts/nope.md", "artifacts"):
        bad.append(c.get(base + "/file", params={"path": p}).status_code)
    out["rbad"] = bad
    out["rbad_slug"] = [c.get("/api/qm/research/nope/files").status_code,
                        c.get("/api/qm/research/..%2f..%2fetc/files").status_code,
                        c.get("/api/qm/research/20260101-000000-demo/file", params={"path": "notes/review.md", "render": "html"}, headers={"Host": "evil.example"}).status_code]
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
                       all("gate" in x and "slug" in x for x in rs.get("runs", []))]
    # dashboard 的展示对象：研究运行（任务标题 / 领域 / 头条结论 / 门禁）、一次研究的过程与证据、能力页
    r = c.get("/api/qm/runs?limit=5")
    rl = r.json()
    out["runs"] = [r.status_code, isinstance(rl.get("total"), int), isinstance(rl.get("runs"), list),
                   sorted(rl["runs"][0].keys()) if rl.get("runs") else []]
    r = c.get("/api/qm/runs/20260101-000000-demo")
    rd = r.json()
    out["run_detail"] = [r.status_code, rd.get("slug"), rd.get("has_report"), rd.get("report"),
                         isinstance(rd.get("steps"), list), isinstance(rd.get("gates"), list),
                         sorted(x["path"] for x in rd.get("files", [])), rd.get("attestations")]
    out["runs_first"] = rl["runs"][0] if rl.get("runs") else {}
    out["runs_steps"] = rd.get("steps")
    out["runs_gates"] = [[g["gate"], g["passed"]] for g in rd.get("gates", [])]
    out["run_detail_bad"] = [c.get("/api/qm/runs/nope").status_code, c.get("/api/qm/runs/..%2f..%2fetc").status_code,
                             c.get("/api/qm/runs/20260101-000000-demo", headers={"Host": "evil.example"}).status_code]
    r = c.get("/api/qm/capabilities")
    cp = r.json()
    out["capabilities"] = [r.status_code, [t["name"] for t in cp.get("tools", [])], len(cp.get("workflow", [])),
                           [g["gate"] for g in cp.get("gates", [])], isinstance(cp.get("skills"), list),
                           isinstance(cp.get("agents"), list), cp.get("data", {}).get("status"),
                           cp.get("env", {}).get("status")]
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
        **pair("WEBUI_HOME", str(home)),          # serve_env 的同义覆盖（两代名字都给：哪一代的控制面都读得到）
        **pair("HOME", str(home / "engine_home")),
        **pair("PROVIDER", "fake"),
        "QUANTMAN_HOME": str(home),                  # 与 serve --home 同义：/api/qm/* 读同一份数据根
        "QUANTMAN_FINHACK_SERVER": "http://127.0.0.1:9",   # 回环 discard 端口：finhack 服务视为不可达
        # 与 quantman serve 一致：关掉上游控制面的启动引导——否则这次装配会把上游的岗位 / 技能 / 任务类型写进数据根
        server.OPC_SYNC_DISABLE_ENV: "1",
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
    assert body["name"] == "QuantMan" and body["version"] == __version__
    # 正式字段是 engine / engine_version；loadn 给旧界面留一版（值同 engine_version）
    assert body["engine"] == ENGINE and body["engine_version"] and body["loadn"] == body["engine_version"]
    from quantman import api as qm_api

    mounted = wired["order"]["qm_route_paths"]
    assert mounted == [r.path for r in qm_api.router.routes], "装配顺序必须等于路由定义顺序"
    assert mounted[:2] == ["/api/qm/health", "/api/qm/config"]
    assert mounted.index("/api/qm/runs/compare") < mounted.index("/api/qm/runs/{slug}"), "compare 不能被当成 slug"
    for must in ("/api/qm/llm/pool", "/api/qm/llm/endpoints",            # 端点池：查看 / 增改
                 "/api/qm/runs/{slug}/steer", "/api/qm/runs/{slug}/context",   # 运行中插话 / 上下文构成
                 "/api/qm/lessons", "/api/qm/lessons/{lesson_id}/status",      # 教训库（影子模式）
                 "/api/qm/bench", "/api/qm/bench/run",                        # 研究基准
                 "/api/qm/topics", "/api/qm/topics/detail",                  # 问题（研究资产图）
                 "/api/qm/runs/{slug}/save-task", "/api/qm/research/{slug}/export"):
        assert must in mounted, must
    assert wired["order"]["qm_before_spa"] is True, "第三方路由必须早于 SPA 通配兜底，否则永远 404"
    assert wired["order"]["root_before_qm"] is True, "内建 GET / 必须先于第三方路由（遮蔽不了内建面）"
    assert wired["twice"] == 200
    assert wired["tasks"][0] == 200 and wired["tasks"][1] >= 5
    assert {"id", "title", "gate", "writes", "running"} <= set(wired["tasks"][2])
    # 任务库里没有的任务回 404（此前是 409 还把整个任务库列进 detail；同一任务已有一份在跑才是 409）——与 quantman/api.py 的下发路由、
    # tests/test_api_control.py 同一口径
    assert wired["tasks_unknown"] == [404, True], "只能下发任务库里的任务"
    assert wired["run"][0] == 202 and wired["run"][1] == "independent-review"
    assert wired["run"][2] == ["--max-turns", "2", "--timeout", "14400.0"], "网页下发缺省带 4 小时墙钟上限"
    assert wired["task_runs"][0] == 200 and wired["task_runs"][1] >= 1 and wired["task_runs"][2] in (True, False)
    assert wired["cancel"][0] == 200, "取消要幂等：进程已自己结束也算成功"
    assert wired["cancel_bad"] == [404, True], "token 只许安全字符"
    assert wired["research"][0] == 200 and wired["research"][1] is True and wired["research"][3] is True
    assert "domain" in wired["tasks"][2], "任务库条目要带领域（dashboard 分组用）"
    assert wired["runs"][0] == 200 and wired["runs"][1] is True
    assert {"slug", "task_id", "title", "domain", "headline", "verdict", "running", "points", "invalidated"} <= set(wired["runs"][3])
    d = wired["run_detail"]
    assert d[0] == 200 and d[1:3] == ["20260101-000000-demo", True] and d[3] == "artifacts/report.md"
    assert d[4:6] == [True, True] and d[6] == ["artifacts/equity.png", "artifacts/report.md", "notes/review.md"]
    assert wired["runs_steps"] == [{"kind": "tool", "name": "Bash", "summary": "看目录", "ts": "00:00:05"}], "逐 token 的流事件不进时间线"
    assert wired["runs_gates"] == [["attestations", True], ["numbers", True]]
    first = wired["runs_first"]
    assert first["slug"] == "20260101-000000-demo" and first["verdict"] == "通过" and first["task_id"] == "demo"
    assert first["turns"] == 3 and first["input_tokens"] == 1200 and first["has_report"] is True
    assert first["title"] == "探针研究" and first["domain"] == "ops" and first["running"] is False
    assert wired["run_detail_bad"] == [404, 404, 403], "不合法 / 不存在的 slug 404，伪造 Host 403"
    cap = wired["capabilities"]
    assert cap[0] == 200 and len(cap[1]) == 17 and cap[2] == 4 and cap[3] == ["attestations", "rule_mode", "universe", "lookahead", "numbers"]
    assert cap[4] and cap[5] and cap[6] in ("loading", "ready", "unavailable", "error") and cap[7] in ("loading", "ready")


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


def test_finhack_proxy_says_not_configured_instead_of_503(wired):
    """没配内置回测引擎（pip 安装的常态）：回 200 与一句说明，不去打必然失败的服务请求；非只读路径仍被拒。"""
    status, body = wired["proxy_unconfigured"]
    assert status == 200 and body.get("unavailable") is True and "没找到 finhack" in body["reason"] and "hint" in body
    assert wired["proxy_unconfigured2"] == 200 and wired["proxy_write_unconfigured"] == 400


def test_index_and_deeplink_serve_quantman_placeholder_never_upstream(wired):
    status, has_brand, has_powered, has_upstream = wired["index"]
    assert status == 200 and has_brand and has_powered
    assert has_upstream is False
    assert wired["deeplink"] == [200, True]


def test_builtin_control_plane_still_works(wired):
    assert wired["sessions"][0] == 200


def test_history_playback_endpoints_answer_under_quantman_mount(wired):
    # 历史回看靠控制面三件：详情尾窗 + 计数、更早分页、进行中快照
    status, roles, earlier, arts, turns = wired["detail"]
    assert status == 200 and roles[:1] == ["user"] and isinstance(earlier, bool | int) and arts is True
    assert len(turns) >= 1, wired["detail"]
    assert wired["page"][0] == 200 and wired["page"][1] is True


def test_approval_flow_works_and_denial_leaves_no_pending(wired):
    # 审批卡：发起（回执只有 id 与摘要，状态走详情）→ 列出 → 拒绝；非 pending 不可重复裁决、更不会带出确认码
    assert wired["approvals_empty"] == [200, {"approvals": []}]
    create = wired["approval_create"]
    assert create[0] == 200 and create[3:] == [200, "pending", "bash_allow"], create
    assert "ls -l" in str(wired["approval_create"][2]), "摘要必须带上要放行的命令，用户才知道在批什么"
    assert wired["approval_listed"] is True
    assert wired["approval_deny"] == [200, True, "denied"]
    assert wired["approval_gone"] == []
    assert wired["approval_redecide"] == [200, False, False]


def test_plan_card_read_and_abort(wired):
    assert wired["plan_empty"] == [200, {"plan": None}]
    assert wired["plan_read"] == [200, "目标 g"]
    assert wired["plan_abort"] == [200, "abort"]
    assert wired["plan_cleared"] == {"plan": None}


def test_research_workspace_artifacts_are_listable_and_previewable(wired):
    assert wired["rfiles"] == [200, ["artifacts/equity.png", "artifacts/report.md", "notes/review.md"]], \
        "work/ 与隐藏文件不列"
    status, ctype, csp, has_script, inlined, body, leaked = wired["rhtml"]
    assert status == 200 and ctype == "text/html" and "default-src 'none'" in csp
    assert has_script is False and inlined is True and body is True, "Markdown 消毒后渲染、同目录图片内联"
    assert leaked is True, "越界的图片引用不得把工作区外的文件带进预览"
    assert wired["rpng"] == [200, "image/png", True]
    assert wired["rnote"] == [200, True, True] and wired["rattest"] == [200, True]
    assert wired["rbad"] == [404] * 7, wired["rbad"]
    assert wired["rbad_slug"] == [404, 404, 403], "不存在 / 路径穿越 404，伪造 Host 仍被中间件拒"


def test_session_creation_works_with_data_root_behavior_assets(wired):
    # 建会话依赖工作区宪法模板（prompts/）与角色档案（profiles/）：pip 形态的引擎不带，init 必须补齐
    status, sid, profile = wired["create_session"]
    assert status == 200 and sid, wired["create_session"]
    assert profile == "chat", "显式指定的角色档案须生效"
    assert wired["sessions"] == [200, 1]


# ───────── serve 的配置预检（D8-02 / D8-03 / D8-11 / D8-14）─────────
DOC_MINIMAL = """\
server:
  host: 127.0.0.1
engines:
  default: helmopc
  helmopc:
    provider: openai_compat
    base_url: https://api.deepseek.com/v1
    api_key: "sk-keep-me"
    model: deepseek-chat
quantman:
  finhack_server: http://127.0.0.1:6001
"""
BROKEN = "server:\n  host: 127.0.0.1\n  port: 8793\n  host: 127.0.0.1: extra\n"


def _serve_fake(monkeypatch, home: Path, config_text: str, *, bundled: Path | None = None) -> tuple[int, dict, object]:
    """在本进程里跑一遍 serve（控制面用假模块顶替、uvicorn.run 不真跑）：看它对配置做了什么、交出去的是什么。"""
    import types

    import quantman.datajobs as J
    import quantman.engine as engine

    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(config_text, encoding="utf-8")
    app = types.SimpleNamespace(title="loadn webui")
    cfg = types.ModuleType("qm_fake_ui.config")
    cfg.CONFIG = types.SimpleNamespace(server=types.SimpleNamespace(host="127.0.0.1", port=8793))
    cfg.ensure_dirs = lambda: None
    app_mod = types.ModuleType("qm_fake_ui.api.app")
    app_mod.app = app
    ui, api = types.ModuleType("qm_fake_ui"), types.ModuleType("qm_fake_ui.api")
    for name, mod in (("qm_fake_ui", ui), ("qm_fake_ui.api", api), ("qm_fake_ui.api.app", app_mod), ("qm_fake_ui.config", cfg)):
        monkeypatch.setitem(sys.modules, name, mod)
    seen: dict = {}
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=lambda a, **k: seen.update(app=a, **k)))
    monkeypatch.setattr(engine, "webui", lambda: types.SimpleNamespace(__name__="qm_fake_ui"))
    monkeypatch.setattr(J, "start_scheduler", lambda root: None)
    monkeypatch.setattr(server, "apply_serve_env", lambda root: None)
    monkeypatch.setenv(server.OPC_SYNC_DISABLE_ENV, "1")
    dist = (lambda: None) if bundled is None else (lambda: bundled)
    monkeypatch.setattr(server, "web_dist", dist)
    monkeypatch.setattr(bootstrap, "web_dist", dist)
    return server.serve(home, host="0.0.0.0"), seen, app


def test_serve_refuses_a_broken_config_instead_of_silently_using_upstream_defaults(tmp_path, capsys):
    """语法坏了的 config.yaml：此前 serve 一声不吭按上游缺省起在 127.0.0.1:8792、端出上游界面。现在说清哪一行、退出码 2。"""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(BROKEN, encoding="utf-8")
    assert server.serve(home) == 2
    err = capsys.readouterr().err
    assert "第 4 行" in err and "config.yaml" in err and "上游缺省" in err, err


def test_serve_fills_the_keys_a_hand_written_config_lacks_before_importing_the_control_plane(tmp_path, monkeypatch, capsys):
    rc, seen, app = _serve_fake(monkeypatch, tmp_path / "home", DOC_MINIMAL)
    assert rc == 0
    out = capsys.readouterr().out
    assert "[QuantMan] config.yaml 缺 QuantMan 必需的键" in out and "server.frontend_dist" in out and "server.port = 8793" in out, out
    cfg = bootstrap.load_config_strict(tmp_path / "home")
    assert cfg["server"]["port"] == 8793 and (Path(cfg["server"]["frontend_dist"]) / "index.html").is_file()
    assert cfg["engines"]["helmopc"]["api_key"] == "sk-keep-me", "别的键不动"
    assert app.title == "QuantMan", "/docs 与 openapi 的标题不再带上游产品名"
    assert seen["port"] == 8793 and seen["app"].hint == f"远程访问要带访问令牌：在跑着 QuantMan 的那台机器上执行 cat {tmp_path / 'home' / 'var' / 'server_token'}"


def test_serve_falls_back_to_the_bundled_ui_when_the_configured_dir_is_gone(tmp_path, monkeypatch, capsys):
    built = tmp_path / "static"
    built.mkdir()
    (built / "index.html").write_text("<title>QuantMan</title>", encoding="utf-8")
    rc, _seen, _app = _serve_fake(monkeypatch, tmp_path / "home", 'server:\n  port: 8793\n  frontend_dist: "/nope/gone"\n', bundled=built)
    assert rc == 0
    assert bootstrap.load_config_strict(tmp_path / "home")["server"]["frontend_dist"] == str(built), "回退到包内自带的界面"
    assert f"server.frontend_dist = {built}" in capsys.readouterr().out


def test_serve_refuses_to_start_when_the_ui_is_gone_and_nothing_to_fall_back_to(tmp_path, capsys):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text('server:\n  port: 8793\n  frontend_dist: "/nope/gone"\n', encoding="utf-8")
    with patch.object(server, "web_dist", lambda: None), patch.object(bootstrap, "web_dist", lambda: None):
        assert server.serve(home) == 2
    err = capsys.readouterr().err
    assert "拒绝启动" in err and "上游" in err and "/nope/gone" in err, err


def test_remote_token_hint_and_banner_do_not_point_at_a_token_file_that_will_not_exist(tmp_path, monkeypatch, capsys):
    """自己配了 server.token：启动行不指向不会生成的 var/server_token，401 提示也不再是字面 <数据根>。"""
    own = DOC_MINIMAL.replace("  host: 127.0.0.1\n", '  host: 127.0.0.1\n  token: " configured-secret "\n')
    rc, seen, _app = _serve_fake(monkeypatch, tmp_path / "own", own)
    assert rc == 0
    out = capsys.readouterr().out
    assert "用的是 config.yaml 里 server.token 配的那一枚" in out and "server_token" not in out, out
    assert seen["app"].hint == "远程访问要带访问令牌：就是 config.yaml 里 server.token 配的那一枚"
    assert not (tmp_path / "own" / "var" / "server_token").exists(), "配了令牌就不该再机生一枚"


def test_serve_refuses_to_be_the_second_instance_without_printing_an_address(tmp_path, monkeypatch, capsys):
    """已有一个 serve 在跑时再起一个：此前先打印「QuantMan → http://…」、再一行 WARNING「serve.lock 已被持有」、退出码 0——
    脚本和人看到 0 与那行地址，以为服务起来了（2026-12-22 文档验证 D15-11）。上游拿不到锁时 os._exit(0)，这道闸得抢在它前面。"""
    import fcntl

    home = tmp_path / "home"
    lock = home / "var" / "run" / "serve.lock"
    lock.parent.mkdir(parents=True)
    with open(lock, "w") as held:                       # 另一个实例正持有上游那把锁
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc, seen, _app = _serve_fake(monkeypatch, home, DOC_MINIMAL)
    assert rc == 6 and seen == {}, "退出码非 0，且没有走到 uvicorn.run（没起第二个服务）"
    out, err = capsys.readouterr()
    assert "QuantMan → http://" not in out and "访问令牌已生成" not in out, out
    assert "已有 quantman serve 在跑" in err and str(lock) in err, err
    assert not (home / "var" / "server_token").exists(), "没启动就不该顺手生成令牌文件"
    rc, seen, _app = _serve_fake(monkeypatch, tmp_path / "free", DOC_MINIMAL)
    assert rc == 0 and seen, "锁空着时照常启动"


def test_serve_lock_is_the_control_plane_run_dir(tmp_path):
    import types

    elsewhere = tmp_path / "elsewhere"
    assert server.serve_lock_path(tmp_path, types.SimpleNamespace(PATHS={"run": elsewhere})) == elsewhere / "serve.lock"
    assert server.serve_lock_path(tmp_path, types.ModuleType("cfg")) == tmp_path / "var" / "run" / "serve.lock"
    assert server.serve_lock_held(tmp_path / "nope" / "serve.lock") is False, "探完就放手：不留一把自己持着的锁"
    assert server.serve_lock_held(tmp_path / "run" / ".." / "x" / "serve.lock") is False
