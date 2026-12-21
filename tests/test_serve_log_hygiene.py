"""serve 的日志卫生：访问日志里 URL 携带的令牌只留指纹；首次启动不把访问令牌打到标准输出。

2026-12-21（全面测试·敏感信息班）金丝雀实测：``GET /api/qm/health?token=<令牌>`` 被 uvicorn 的访问日志一字不差记下；
首次启动时上游把新生成的访问令牌整串打印到 stdout（之后进 journal / docker logs）。
"""
from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
import sys

TOKEN = "sk-canaryTOKEN3b1d9f7a5c0e2b8d6f4a"

# 子进程里真装配：走到 uvicorn.run 之前看三件事——过滤器挂上了没、令牌文件建好没、stdout 里有没有令牌。
# 控制面包在 import 期读数据根配置，所以不能在本测试进程里 import（见 tests/test_server_wiring.py 的说明）。
PROBE = r'''
import json, logging, os, stat, sys
from pathlib import Path
import uvicorn
import quantman.server as s
seen = {}
def fake_run(app, **kw):
    seen["filters"] = [type(f).__name__ for f in logging.getLogger("uvicorn.access").filters]
    tf = Path(os.environ["HELMOPC_WEBUI_HOME"]) / "var" / "server_token"
    seen["token_exists"] = tf.is_file()
    seen["token_mode"] = oct(stat.S_IMODE(tf.stat().st_mode)) if tf.is_file() else None
    seen["token_len"] = len(tf.read_text().strip()) if tf.is_file() else 0
    seen["host"], seen["port"] = kw.get("host"), kw.get("port")
uvicorn.run = fake_run
s.serve(Path(sys.argv[1]))
print("PROBE_JSON" + json.dumps(seen))
'''


def _record(path: str) -> logging.LogRecord:
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                             ("127.0.0.1:40000", "GET", path, "1.1", 200), None)


def _format(record: logging.LogRecord) -> str:
    """用 uvicorn 自己的访问日志格式器出那一行：它按五元组拆 args，过滤器不许把这个结构弄坏。"""
    from uvicorn.logging import AccessFormatter

    return AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False).format(record)


def test_access_log_filter_fingerprints_token_in_url():
    from quantman.server import RedactAccessLog

    r = _record(f"/api/qm/health?token={TOKEN}")
    assert RedactAccessLog().filter(r) is True
    out = _format(r)
    assert TOKEN not in out and "token=sk-c" in out, out
    assert out == '127.0.0.1:40000 - "GET /api/qm/health?token=sk-c…6f4a HTTP/1.1" 200 OK'


def test_access_log_filter_also_covers_key_like_parameters():
    from quantman.server import RedactAccessLog

    r = _record(f"/api/qm/llm?api_key={TOKEN}&x=1")
    RedactAccessLog().filter(r)
    out = _format(r)
    assert TOKEN not in out and "&x=1" in out


def test_access_log_filter_leaves_ordinary_requests_alone():
    from quantman.server import RedactAccessLog

    r = _record("/api/qm/runs?limit=40&page=2")
    before = r.getMessage()
    assert RedactAccessLog().filter(r) is True
    assert r.getMessage() == before and isinstance(r.args, tuple), "没有令牌的记录原样放行"
    assert _format(r) == '127.0.0.1:40000 - "GET /api/qm/runs?limit=40&page=2 HTTP/1.1" 200 OK'


def test_access_log_filter_survives_records_without_uvicorn_shaped_args():
    from quantman.server import RedactAccessLog

    for args in (None, (1,), ("GET", "/x"), ("a", "b", 3, "d", 5)):
        r = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "msg %s", args, None)
        assert RedactAccessLog().filter(r) is True and r.args is args


def test_existing_token_file_and_human_configured_token_are_left_alone(tmp_path):
    from quantman.bootstrap import CONFIG_NAME
    from quantman.server import quiet_server_token

    (tmp_path / "var").mkdir()
    (tmp_path / "var" / "server_token").write_text("keep-me-0123456789\n", encoding="utf-8")
    assert quiet_server_token(tmp_path) is False
    assert (tmp_path / "var" / "server_token").read_text(encoding="utf-8") == "keep-me-0123456789\n"
    other = tmp_path / "human"
    other.mkdir()
    (other / CONFIG_NAME).write_text("server:\n  token: human-set-token-9876543210\n", encoding="utf-8")
    assert quiet_server_token(other) is False
    assert not (other / "var" / "server_token").exists(), "人配了 server.token 就不要再造一个没人用的令牌文件"


def test_serve_installs_the_filter_and_prepares_the_token_before_the_control_plane_starts(tmp_path):
    from quantman import bootstrap

    env = {"HOME": str(tmp_path / "home"), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "HELMOPC_PROVIDER": "fake", "HELMOPC_BACKUP_ROOT": str(tmp_path / "backup")}
    fresh = tmp_path / "fresh"
    bootstrap.init(fresh, skip_finhack=True)
    p = subprocess.run([sys.executable, "-c", PROBE, str(fresh)], env=env, capture_output=True, text=True, timeout=300)
    line = next((x for x in p.stdout.splitlines() if x.startswith("PROBE_JSON")), "")
    assert line, (p.returncode, p.stdout[-800:], p.stderr[-1500:])
    seen = json.loads(line[len("PROBE_JSON"):])
    assert "RedactAccessLog" in seen["filters"], seen
    assert seen["token_exists"] and seen["token_mode"] == "0o600" and seen["token_len"] == 43, seen
    token = (fresh / "var" / "server_token").read_text(encoding="utf-8").strip()
    assert token not in p.stdout + p.stderr, "令牌不进标准输出 / 错误输出"
    assert "访问令牌已生成" in p.stdout and "不在这里打印" in p.stdout
    # 第二次启动：令牌文件原样保留（轮换交给上游命令），stdout 里照旧没有令牌
    before = (fresh / "var" / "server_token").read_text(encoding="utf-8")
    p2 = subprocess.run([sys.executable, "-c", PROBE, str(fresh)], env=env, capture_output=True, text=True, timeout=300)
    assert (fresh / "var" / "server_token").read_text(encoding="utf-8") == before
    assert "访问令牌已生成" not in p2.stdout and token not in p2.stdout + p2.stderr
    assert stat.S_IMODE((fresh / "var" / "server_token").stat().st_mode) == 0o600
