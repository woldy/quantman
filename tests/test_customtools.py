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
    (lambda d: d.update(argv=["{bin}", "-c", "print(1)"]), "可执行文件位置不能放占位符"),
    (lambda d: d.update(argv=["{bin}", "collector", "run"]), "可执行文件位置不能放占位符"),
    (lambda d: d.update(kind="http", http={"method": "GET", "url": "http://{host}/x"}), "协议与主机位置不能放占位符"),
    (lambda d: d.update(kind="http", http={"method": "GET", "url": "https://user:{pw}@notes.internal/x"}), "协议与主机位置"),
    (lambda d: d.update(kind="http", http={"method": "GET", "url": "http://"}), "缺主机名"),
    (lambda d: d.update(kind="script", script="print(1)"), "script 需要"),
])
def test_spec_guards(mutate, needle):
    d = json.loads(json.dumps(CMD))
    mutate(d)
    with pytest.raises(ct.ToolSpecError, match=needle):
        _spec(d)


def test_guard_bypass_via_placeholder_in_executable_position_is_closed(tmp_path):
    """实证过的绕过（R3）：说明写 argv: ["{bin}", "-c", "<任意代码>"] 能通过校验且被标成只读——传 bin=sh 就是一条
    无需审批的命令执行通道，「不经 shell、只读、占位符只来自声明的参数」三条承诺同时失效。占位符只能出现在参数位置。"""
    for bad in (["{bin}", "-c", "import os;print(1)"], ["/bin/{tool}", "x"], ["{bin}"]):
        d = json.loads(json.dumps(CMD))
        d["argv"] = bad
        with pytest.raises(ct.ToolSpecError, match="可执行文件位置不能放占位符") as e:
            _spec(d)
        assert "x.yaml" in str(e.value), "错误信息带文件名"
    # 参数位置的占位符照常：第一项是字面量
    spec = _spec(CMD)
    assert spec["exe"] == "/bin/echo" and spec["exe_real"].endswith("/echo")


@pytest.mark.skipif(__import__("os").name == "nt", reason="用 /bin/sh 脚本，POSIX 专属")
def test_finhack_refusal_judges_by_the_resolved_file_name(tmp_path):
    """finhack 的 collector / kline cache 会写共享行情目录：按解析到的真实文件名判——绝对路径
    （/opt/fh/bin/finhack collector）与改了名字的符号链接都算，只看字面 startswith 时这两种写法直接绕过。"""
    exe = tmp_path / "finhack"
    exe.write_text("#!/bin/sh\necho finhack\n", encoding="utf-8")
    exe.chmod(0o755)
    link = tmp_path / "fh"
    link.symlink_to(exe)
    for argv0, needle in ((str(exe), "collector"), (str(link), "kline cache")):
        tail = ["collector", "run"] if needle == "collector" else ["kline", "cache", "x"]
        with pytest.raises(ct.ToolSpecError, match=needle):
            _spec({**CMD, "name": "FhTool", "argv": [argv0, *tail]})
    ok = _spec({**CMD, "name": "FhTool", "argv": [str(link), "trader", "run", "{text}"]})
    assert ok["exe_real"] == str(exe.resolve()), "符号链接登记的是真实文件"


@pytest.mark.skipif(__import__("os").name == "nt", reason="用 /bin/sh 脚本，POSIX 专属")
def test_runtime_rechecks_the_resolved_executable(tmp_path, monkeypatch):
    """运行期核对：说明登记之后 PATH 里换成了另一个同名程序——调用时拦下，不执行。"""
    for name, body in (("d1", "#!/bin/sh\necho good\n"), ("d2", "#!/bin/sh\necho swapped\n")):
        d = tmp_path / name
        d.mkdir()
        f = d / "qm-probe"
        f.write_text(body, encoding="utf-8")
        f.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "d1"))
    spec = _spec({"name": "Pinned", "description": "运行期核对可执行文件（测试用）", "kind": "command", "argv": ["qm-probe"]})
    assert _run_sync(_run(spec, {}, tmp_path)).endswith("good\n"), "登记时解析到的就是它：正常执行"
    monkeypatch.setenv("PATH", str(tmp_path / "d2"))
    out = _run_sync(_run(spec, {}, tmp_path))
    assert "与说明里登记的不一致" in out and "swapped" not in out, "换了程序：拒绝，且没有执行"
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert "运行期找不到可执行文件" in _run_sync(_run(spec, {}, tmp_path))


@pytest.fixture()
def redirect_server():
    """会重定向的接口：/hop → 302 → /target；/target 被打到就记账。"""
    hits: list[str] = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/hop":
                self.send_response(302)
                self.send_header("Location", "/target")
                self.end_headers()
                return
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):  # noqa: ANN002, ANN201
            return

    srv = HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_port}", hits
    srv.shutdown()


def test_http_tool_does_not_follow_redirects(redirect_server, tmp_path):
    """说明里写的是哪个地址就只打哪个地址：跟随重定向等于把地址的决定权交给远端（只读工具可被引到任意路径）。"""
    base, hits = redirect_server
    spec = _spec({"name": "ApiHop", "description": "打一个会重定向的接口（测试用）", "kind": "http",
                  "http": {"method": "GET", "url": base + "/hop"}})
    out = _run_sync(_run(spec, {}, tmp_path))
    assert "退出码 1" in out and "不跟随重定向" in out and "/target" in out
    assert hits == [], "重定向目标没有被请求"


def test_http_tool_on_the_finhack_server_only_reaches_read_only_endpoints(http_url, tmp_path, monkeypatch):
    """实证过的旁路（R3）：固定地址的自定义 http 工具不经过 FinhackAPI 的只读白名单，/api/backtests/run/1 也能打。
    地址落在 finhack 自带服务上（按配置的基址判）时，与 FinhackAPI 同一套白名单：说明阶段与调用时各判一次。"""
    monkeypatch.setenv(ct.FINHACK_SERVER_ENV, http_url)        # 配置里的 finhack 基址 → 测试服务
    rule = {"name": "FhApi", "description": "查 finhack 自带接口（测试用）", "kind": "http"}
    for method, url, needle in (("GET", "/api/backtests/run/1", "触发或删除类端点"),
                                ("GET", "/api/vendors/delete_all", "触发或删除类端点"),
                                ("POST", "/api/vendors", "只放行只读端点（GET）"),
                                ("GET", "/api/login", "只放行只读端点"),                  # 不在只读前缀里
                                ("GET", "/api/backtests/../run/9", ".. 路径段")):
        with pytest.raises(ct.ToolSpecError, match=needle):
            _spec({**rule, "http": {"method": method, "url": http_url + url}})
    hit: list[str] = []
    # 路径里的占位符调用时才渲染出来：说明阶段只看得出前缀合法，触发类路径要到调用时才露出来
    spec = _spec({**rule, "http": {"method": "GET", "url": http_url + "/api/backtests/{rest}"},
                  "params": {"rest": {"type": "string", "description": "路径余下部分"}}})
    out = _run_sync(_run(spec, {"rest": "run/9"}, tmp_path))
    assert "触发或删除类端点" in out and hit == [], "渲染后是触发类路径：拒绝，且没有发出请求"
    assert ct.finhack_readonly_rule("GET", http_url + "/api/markets/600000.SH") == ""
    assert ct.finhack_readonly_rule("GET", http_url.replace("127.0.0.1", "notes.internal") + "/api/x") == "", \
        "不在 finhack 主机上：不管"
    monkeypatch.delenv(ct.FINHACK_SERVER_ENV)
    monkeypatch.setattr("quantman.bootstrap.read_config", lambda root: {})     # 数据根没配 finhack_server
    assert ct._finhack_base() == ct.FINHACK_SERVER_DEFAULT, "没配就是缺省地址：与 FinhackAPI 工具同一口径"


def test_http_tool_refuses_when_rendering_changes_the_host(http_url, tmp_path, monkeypatch):
    """纵深：参数值经百分号编码后不可能改写主机；万一渲染结果的主机与说明不一致，拒绝请求（不出网）。"""
    spec = _spec({"name": "ApiCk", "description": "核对渲染后的主机（测试用）", "kind": "http",
                  "http": {"method": "GET", "url": http_url + "/x/{code}"}, "params": {"code": {"type": "string", "description": "代码"}}})
    real = ct._render
    monkeypatch.setattr(ct, "_render", lambda template, params, *, quote_url=False:
                        "http://10.9.9.9/x" if quote_url else real(template, params, quote_url=quote_url))
    out = _run_sync(_run(spec, {"code": "600000.SH"}, tmp_path))
    assert "与说明里的主机不一致" in out and "退出码 0" not in out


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


def test_name_length_limit_is_enforced_at_forty(tmp_path):
    """文档写「≤ 40 字符」：40 个照常注册，41 个拒绝并说明——此前量词写成 {1,40}（连首字母共 41 个），上限形同虚设。"""
    d = json.loads(json.dumps(CMD))
    d["name"] = "a" * 40
    assert _spec(d)["name"] == "a" * 40
    d["name"] = "a" * 41
    with pytest.raises(ct.ToolSpecError, match="name 超长：41 个字符，最多 40 个"):
        _spec(d)
    tools = tmp_path / ct.DIR
    tools.mkdir()
    (tools / "long.yaml").write_text(json.dumps(d), encoding="utf-8")
    specs, problems = ct.load_specs(tmp_path)
    assert specs == [] and any("name 超长" in p for p in problems), "超长的说明不注册，tools custom 点名原因"


BOOL = {"name": "FlagTool", "description": "把收到的参数原样打印（测试用）", "kind": "script",
        "script": "import json, sys\nprint(json.dumps(json.load(sys.stdin)))\n",
        "params": {"b": {"type": "boolean", "description": "开关"}}}


@pytest.mark.parametrize("value, expected", [
    ("true", True), ("TRUE", True), (" Yes ", True), ("1", True), ("是", True), (1, True), (True, True),
    ("false", False), ("0", False), ("no", False), ("否", False), (0, False), (False, False),
])
def test_boolean_param_accepts_the_listed_spellings(value, expected):
    assert ct._coerce(_spec(BOOL), {"b": value}) == {"b": expected}


@pytest.mark.parametrize("value", ["maybe", "on", "y", "enable", "", "2", 2, 1.0])
def test_boolean_param_rejects_unrecognised_spellings(value, tmp_path):
    """认不出的字样报错，不再静默当成 false（与 integer / number 同口径）——'on'、'y' 此前都被当成关。"""
    spec = _spec(BOOL)
    with pytest.raises(ct.ToolSpecError, match=r"参数 b 不是 boolean：.*只认 true / 1 / yes / 是 与 false / 0 / no / 否"):
        ct._coerce(spec, {"b": value})
    out = _run_sync(_run(spec, {"b": value}, tmp_path))
    assert f"[自定义工具 FlagTool] 参数 b 不是 boolean：{value!r}" in out and "退出码" not in out, "脚本不跑，研究员看到原因"
