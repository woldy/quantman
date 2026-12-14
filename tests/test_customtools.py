"""声明式自定义工具的对赌用例：三种 kind 都能跑；每条守卫配一个「不该通过」的反向用例；坏文件不阻塞其余工具。零 token。"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from quantman import customtools as ct
from quantman.cli import main

CMD = {"name": "EchoTool", "description": "原样回显一段文字（测试用）", "kind": "command", "argv": ["/bin/echo", "-n", "{text}", "{n}"],
       "params": {"text": {"type": "string", "description": "要回显的文字"}, "n": {"type": "integer", "description": "重复次数", "default": 1}}}
SCRIPT = {"name": "SumTool", "description": "把两个数相加并回 JSON（测试用）", "kind": "script",
          "script": "import json, sys\np = json.load(sys.stdin)\nprint(json.dumps({'sum': p['a'] + p['b']}))\n",
          "params": {"a": {"type": "number", "description": "加数"}, "b": {"type": "number", "description": "被加数"}}}


def _run_sync(coro):
    return asyncio.run(coro)


def _spec(raw: dict) -> dict:
    return ct.parse_spec(raw, Path("tools.d/x.yaml"))


async def _run(spec: dict, args: dict, cwd: Path) -> str:
    tool = ct.build_tool(spec)
    return await tool.execute(args, SimpleNamespace(cwd=cwd, workspace=cwd))


def test_command_tool_renders_placeholders_without_shell(tmp_path):
    spec = _spec(CMD)
    assert spec["params"]["n"]["required"] is False and "default" in spec["params"]["n"]
    assert "text" in tool_schema_required(spec)
    out = _run_sync(_run(spec, {"text": "a; cat /etc/hosts", "n": 1}, tmp_path))
    assert out.endswith("a; cat /etc/hosts 1") and "退出码 0" in out, "分号只是参数的一部分：不经 shell"
    assert "/etc/hosts" not in out.replace("a; cat /etc/hosts", ""), "真的执行了 shell 语法才是事故"
    out = _run_sync(_run(spec, {"text": "x", "n": "3"}, tmp_path))
    assert out.endswith("x 3")
    assert "缺必填参数：text" in _run_sync(_run(spec, {"n": 2}, tmp_path))
    assert "参数 n 不是 integer" in _run_sync(_run(spec, {"text": "x", "n": "abc"}, tmp_path))
    assert "参数 n 不是 integer" in _run_sync(_run(spec, {"text": "x", "n": True}, tmp_path))


def tool_schema_required(spec: dict) -> set:
    tool = ct.build_tool(spec)
    return set(tool.input_schema["required"])


def test_script_tool_gets_params_on_stdin(tmp_path):
    out = _run_sync(_run(_spec(SCRIPT), {"a": 2, "b": 40.5}, tmp_path))
    assert '"sum": 42.5' in out and "退出码 0" in out
    assert not (tmp_path / "written.txt").exists(), "script 只拿到参数，不该在工作区留文件"


@pytest.fixture(scope="module")
def http_url():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = json.dumps({"path": self.path, "q": self.path.split("q=")[-1] if "q=" in self.path else ""}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            body = json.dumps({"got": json.loads(self.rfile.read(n) or b"{}")}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # noqa: ANN002, ANN201
            return

    srv = HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_http_tool_get_and_post(http_url, tmp_path):
    get = _spec({"name": "ApiGet", "description": "GET 一个接口（测试用）", "kind": "http", "writes": "none",
                 "http": {"method": "GET", "url": http_url + "/items/{code}"},
                 "params": {"code": {"type": "string", "description": "代码"}, "q": {"type": "string", "description": "关键词", "default": ""}}})
    out = _run_sync(_run(get, {"code": "600000.SH", "q": "a b"}, tmp_path))
    assert '"path": "/items/600000.SH?q=a+b"' in out and "退出码 0" in out
    post = _spec({"name": "ApiPost", "description": "POST 一个接口（测试用）", "kind": "http", "writes": "none",
                  "http": {"method": "POST", "url": http_url + "/eval"},
                  "params": {"x": {"type": "number", "description": "x"}, "flag": {"type": "boolean", "description": "开关", "default": False}}})
    out = _run_sync(_run(post, {"x": 1.5, "flag": "true"}, tmp_path))
    assert '"got": {"x": 1.5, "flag": true}' in out
    dead = _spec({"name": "ApiDead", "description": "打一个不存在的端口（测试用）", "kind": "http", "timeout_s": 3,
                  "http": {"method": "GET", "url": "http://127.0.0.1:9/x"}})
    out = _run_sync(_run(dead, {}, tmp_path))
    assert "退出码 1" in out and ("Connection refused" in out or "URLError" in out or "refused" in out)


@pytest.mark.parametrize("mutate, needle", [
    (lambda d: d.update(name="Bash"), "重名"),
    (lambda d: d.update(name="bad name"), "name 非法"),
    (lambda d: d.update(kind="shell"), "kind 须是"),
    (lambda d: d.update(description="短"), "description"),
    (lambda d: d.update(argv=["finhack", "collector", "run"]), "collector"),
    (lambda d: d.update(argv=["finhack", "kline", "cache", "{a}"]), "kline cache"),
    (lambda d: d.update(argv=["/no/such/bin", "{text}"]), "找不到可执行文件"),
    (lambda d: d.update(argv=["/bin/echo", "{undeclared}"]), "占位符 undeclared"),
    (lambda d: d.update(params={"text": {"type": "blob", "description": "x"}}), "type 须是"),
    (lambda d: d.update(params={"text": {"type": "string"}}), "缺 description"),
    (lambda d: d.update(params={"1bad": {"type": "string", "description": "x"}}), "参数名非法"),
    (lambda d: d.update(timeout_s=0), "timeout_s"),
    (lambda d: d.update(timeout_s=99999), "timeout_s"),
    (lambda d: d.update(writes="anywhere"), "writes 须是"),
    (lambda d: d.update(kind="http", http={"method": "GET", "url": "file:///etc/passwd"}), "http.url 必须"),
    (lambda d: d.update(kind="http", http={"method": "DELETE", "url": "http://x/"}), "GET / POST"),
    (lambda d: d.update(kind="script", script="print(1)"), "script 需要"),
])
def test_spec_guards(mutate, needle):
    d = json.loads(json.dumps(CMD))
    mutate(d)
    with pytest.raises(ct.ToolSpecError, match=needle):
        _spec(d)


def test_enum_and_too_many_params():
    d = json.loads(json.dumps(CMD))
    d["params"] = {f"p{i}": {"type": "string", "description": "x"} for i in range(21)}
    with pytest.raises(ct.ToolSpecError, match="超过 20 个"):
        _spec(d)
    d = json.loads(json.dumps(CMD))
    d["params"]["text"]["enum"] = ["a", "b"]
    spec = _spec(d)
    with pytest.raises(ct.ToolSpecError, match="参数 text 只能是 a / b"):
        ct._coerce(spec, {"text": "c"})
    assert ct._coerce(spec, {"text": "a"}) == {"text": "a", "n": 1}


def test_load_specs_bad_file_does_not_block_and_cli(tmp_path, capsys):
    d = tmp_path / ct.DIR
    d.mkdir()
    (d / "a.yaml").write_text(json.dumps(CMD) + "\n", encoding="utf-8")
    (d / "b.yaml").write_text("name: [unclosed\n", encoding="utf-8")
    (d / "c.yaml").write_text(json.dumps({**SCRIPT, "name": "EchoTool"}) + "\n", encoding="utf-8")      # 重名
    (d / "off.yaml").write_text(json.dumps({**CMD, "name": "OffTool", "enabled": False}) + "\n", encoding="utf-8")
    specs, problems = ct.load_specs(tmp_path)
    assert [s["name"] for s in specs] == ["EchoTool"], "重名的后者与停用的不注册"
    assert any("不是合法 YAML" in p for p in problems) and any("工具名重复" in p for p in problems)
    registered = []

    class Ext:
        def register_tool(self, tool):
            registered.append(tool)

    assert ct.register(Ext(), tmp_path) == ["EchoTool"] and registered[0].read_only is True
    assert registered[0].timeout_s == 300
    capsys.readouterr()
    assert main(["tools", "custom", "--home", str(tmp_path)]) == 1, "有写错的：退出码 1"
    out = capsys.readouterr().out
    assert "✓ EchoTool" in out and "✗" in out and "工具名重复" in out
    (d / "b.yaml").unlink()
    (d / "c.yaml").unlink()
    capsys.readouterr()
    assert main(["tools", "custom", "--home", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [t["name"] for t in data["tools"]] == ["EchoTool"] and data["problems"] == []
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["tools", "custom", "--home", str(empty)]) == 0 and "示例" in capsys.readouterr().out
