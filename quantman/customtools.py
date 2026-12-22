"""声明式自定义工具：在数据根 ``tools.d/*.yaml`` 里写一份说明，研究员就多一个可调用的工具——不用写 Python。

为什么要它：QuantMan 的工具是 Python 类（``packs/extensions/quant_tools.py``），想插一个自己的脚本 / 命令行 / HTTP 接口
得改代码。对标 ARTEX 的自定义工具（command / script / http 三类，带 schema、启用开关）：这里把「接一个工具」降到
「写十几行 YAML」——数据源适配、自家因子库的命令行、内部研报接口，都该这么接。

三种 ``kind``：
- ``command``：argv 模板（``["mytool", "{code}", "--start", "{start}"]``），不经 shell，占位符只能来自声明的参数；
- ``script``：一段 Python，参数以 JSON 从标准输入进去，脚本把结果打印出来（在研究工作区里跑）；
- ``http``：GET / POST 一个 HTTP 接口（JSON 入 JSON 出），只允许 http(s)。

守卫（与内置工具同一口径）：名字不得与内置工具重名；占位符必须是声明过的参数，且**只能出现在参数位置**——可执行文件位置
（``argv[0]``）与 HTTP 地址的协议、主机位置一律不放（研究员能借它把工具换成任意程序、把请求打到任意地址）；可执行文件
必须解析得到，调用时再核对一遍还是说明里登记的那一个；会写共享行情目录的命令（finhack 的 collector / kline cache）照样拒绝
（按解析到的真实文件名判）；HTTP 工具不跟随重定向，地址落在 finhack 自带服务上时只放行只读端点；超时与输出长度有上限；
``enabled: false`` 的不注册。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPError, HTTPRedirectHandler, ProxyHandler, Request, build_opener

DIR = "tools.d"
KINDS = ("command", "script", "http")
TYPES = ("string", "integer", "number", "boolean")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]+$")     # 长度另判（MAX_NAME_LEN）：量词写在正则里时上限差一位，41 个字符照过
MAX_NAME_LEN = 40
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
REFUSED = {"collector": "采集行情会写入共享的只读挂接目录", ("kline", "cache"): "构建 K 线缓存会写入共享的只读挂接目录"}
MAX_TIMEOUT_S = 3600
TAIL = 6000
RESERVED = {"Bash", "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "Task", "Skill", "TodoWrite", "WebFetch"}
FINHACK_SERVER_ENV = "QUANTMAN_FINHACK_SERVER"
FINHACK_SERVER_DEFAULT = "http://127.0.0.1:5000"


class ToolSpecError(ValueError):
    """工具说明不合法（文件、字段、占位符、可执行文件）。信息里带文件名与原因。"""


def _err(path: Path, msg: str) -> ToolSpecError:
    return ToolSpecError(f"{path.name}：{msg}")


def _placeholders(obj: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(obj, str):
        out.update(PLACEHOLDER_RE.findall(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            out |= _placeholders(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= _placeholders(v)
    return out


def _exe(argv0: str) -> str | None:
    """``argv[0]`` 解析到的可执行文件（PATH 里找，或绝对路径）；找不到返回 None。"""
    return shutil.which(argv0) or (argv0 if Path(argv0).is_absolute() and Path(argv0).is_file() else None)


def _finhack_names(argv0: str) -> list[str]:
    """``argv[0]`` 可能对应的 finhack 文件名：字面文件名 + 解析后的真实文件名（符号链接、绝对路径都算）。

    只看字面 ``startswith("finhack")`` 时，``/opt/fh/bin/finhack collector`` 这种写法直接绕过守卫。
    """
    real = os.path.realpath(_exe(argv0) or argv0)
    return [Path(argv0).name.lower(), Path(real).name.lower()]


def _finhack_base() -> str:
    """finhack 自带服务的基址：环境变量 > 数据根 config.yaml 的 quantman.finhack_server > 缺省（与 FinhackAPI 工具同一口径）。"""
    base = os.environ.get(FINHACK_SERVER_ENV, "").strip()
    if base:
        return base
    from .bootstrap import read_config
    from .paths import data_root

    return str(read_config(data_root()).get("finhack_server") or "").strip() or FINHACK_SERVER_DEFAULT


def finhack_readonly_rule(method: str, url: str) -> str:
    """地址落在 finhack 自带服务上时，只放行与 ``FinhackAPI`` 工具同一套只读端点；返回拒绝理由，合规返回空串。

    自定义 HTTP 工具不经过 :func:`quantman.finhack.api_get`——没有这一道，一份固定地址的说明就能打到
    ``/api/backtests/run/1`` 这类触发类端点（实证），「只读白名单」被旁路。路径先做百分号解码再判，``..`` 路径段一律不接。
    """
    if urlsplit(url).netloc.lower() != urlsplit(_finhack_base()).netloc.lower():
        return ""
    if method != "GET":
        return "finhack 自带服务只放行只读端点（GET）：写接口不接"
    path = unquote(urlsplit(url).path) or "/"
    if ".." in path.split("/"):
        return "finhack 自带服务的只读端点不接受 .. 路径段"
    from . import finhack as fh

    if not path.startswith(fh.API_READ_PREFIXES):
        return f"finhack 自带服务只放行只读端点（{'、'.join(fh.API_READ_PREFIXES[:4])} …），拒绝：{path}"
    bare = path.lower()
    if "/run/" in bare or "delete" in bare:
        return f"只读通道不接受触发或删除类端点：{path}"
    return ""


def parse_spec(raw: Any, path: Path) -> dict[str, Any]:
    """校验一份说明并补缺省值。有问题抛 ToolSpecError，一个字段都不放过。"""
    if not isinstance(raw, dict):
        raise _err(path, "说明必须是映射")
    name = str(raw.get("name") or "")
    if not NAME_RE.fullmatch(name):
        raise _err(path, f"name 非法（字母开头，后接字母 / 数字 / _ / -）：{name!r}")
    if len(name) > MAX_NAME_LEN:
        raise _err(path, f"name 超长：{len(name)} 个字符，最多 {MAX_NAME_LEN} 个")
    if name.lower() in {r.lower() for r in RESERVED}:
        raise _err(path, f"name 非法或与内置工具重名：{name!r}")
    kind = str(raw.get("kind") or "")
    if kind not in KINDS:
        raise _err(path, f"kind 须是 {' / '.join(KINDS)}（现为 {kind!r}）")
    desc = str(raw.get("description") or "").strip()
    if len(desc) < 8:
        raise _err(path, "description 至少写八个字：研究员靠它判断什么时候用这个工具")
    params = raw.get("params") if isinstance(raw.get("params"), dict) else {}
    if len(params) > 20:
        raise _err(path, "参数超过 20 个：太多了，研究员记不住")
    norm: dict[str, dict] = {}
    for k, v in params.items():
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k):
            raise _err(path, f"参数名非法：{k!r}")
        v = v if isinstance(v, dict) else {"type": "string", "description": str(v)}
        t = str(v.get("type") or "string")
        if t not in TYPES:
            raise _err(path, f"参数 {k} 的 type 须是 {' / '.join(TYPES)}")
        if str(v.get("description") or "").strip() == "":
            raise _err(path, f"参数 {k} 缺 description")
        norm[k] = {"type": t, "description": str(v["description"]).strip(),
                   "required": bool(v.get("required", True))}
        if v.get("default") is not None:
            norm[k]["default"] = v["default"]
            norm[k]["required"] = False
        if isinstance(v.get("enum"), list) and v["enum"]:
            norm[k]["enum"] = v["enum"]
    timeout = raw.get("timeout_s", 300)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= float(timeout) <= MAX_TIMEOUT_S:
        raise _err(path, f"timeout_s 须在 1–{MAX_TIMEOUT_S} 之间")
    writes = str(raw.get("writes") or "none")
    if writes not in ("none", "workspace"):
        raise _err(path, "writes 须是 none / workspace")
    spec: dict[str, Any] = {"name": name, "kind": kind, "description": desc, "params": norm, "timeout_s": int(timeout),
                            "writes": writes, "enabled": bool(raw.get("enabled", True)), "source": str(path)}
    if kind == "command":
        argv = raw.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
            raise _err(path, "command 需要 argv（字符串列表，第一项是可执行文件）")
        if PLACEHOLDER_RE.search(argv[0]):
            # 实证：argv: ["{bin}", "-c", "<任意代码>"] 能通过校验，且工具被标成只读——传 bin=sh 就是一条无需审批的命令执行通道
            raise _err(path, f"可执行文件位置不能放占位符：{argv[0]!r}——研究员就能把它换成任何程序，"
                             "「不经 shell、只读、占位符只来自声明的参数」三条承诺同时失效")
        if any(n.startswith("finhack") for n in _finhack_names(argv[0])) and any(
                a == "collector" or a == "cache" for a in argv[1:3]):
            raise _err(path, "会写共享行情目录的 finhack 命令不接（collector / kline cache）")
        exe = _exe(argv[0])
        if not exe:
            raise _err(path, f"找不到可执行文件：{argv[0]!r}")
        spec["argv"] = argv
        # 登记解析结果：调用时再解析一遍，必须还是这一个（PATH 变了、文件被换成别的程序，都在调用时拦下）
        spec["exe"] = exe
        spec["exe_real"] = os.path.realpath(exe)
    elif kind == "script":
        code = str(raw.get("script") or "").strip()
        if len(code) < 10 or "\n" not in code:
            raise _err(path, "script 需要一段 Python（至少几行；参数从标准输入读 JSON）")
        spec["script"] = code
    else:
        http = raw.get("http") if isinstance(raw.get("http"), dict) else {}
        url = str(http.get("url") or "")
        method = str(http.get("method") or "GET").upper()
        if method not in ("GET", "POST"):
            raise _err(path, "http.method 须是 GET / POST")
        if not url.startswith(("http://", "https://")):
            raise _err(path, "http.url 必须是 http(s) 地址")
        parts = urlsplit(url)
        if PLACEHOLDER_RE.search(f"{parts.scheme}://{parts.netloc}"):
            # 实证：http://{host}/… 通过校验，host=127.0.0.1 就把请求打到了内网地址
            raise _err(path, "http.url 的协议与主机位置不能放占位符（研究员能借此把请求打到任意地址）；"
                             "占位符只能出现在路径与查询串里")
        if not parts.netloc:
            raise _err(path, "http.url 缺主机名")
        rule = finhack_readonly_rule(method, url)
        if rule:
            raise _err(path, rule)
        spec["http"] = {"method": method, "url": url, "headers": {str(k): str(v) for k, v in (http.get("headers") or {}).items()}}
    used = _placeholders({k: v for k, v in spec.items() if k in ("argv", "http")})
    unknown = used - set(norm)
    if unknown:
        raise _err(path, f"占位符 {'、'.join(sorted(unknown))} 没有在 params 里声明")
    return spec


def load_specs(root: Path | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """数据根 tools.d/*.yml|yaml 里启用的工具说明 + 坏文件的原因列表（坏一个不影响其余）。"""
    from .paths import data_root

    d = (Path(root) if root is not None else data_root()) / DIR
    specs: list[dict[str, Any]] = []
    problems: list[str] = []
    seen: set[str] = set()
    if not d.is_dir():
        return [], []
    try:
        import yaml
    except ImportError:  # pragma: no cover
        return [], ["需要 pyyaml 才能读 tools.d/"]
    for p in sorted([*d.glob("*.yml"), *d.glob("*.yaml")]):
        try:
            raw = yaml.safe_load(p.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001 — yaml 的异常类型随版本变
            problems.append(f"{p.name}：不是合法 YAML：{e}")
            continue
        items = raw if isinstance(raw, list) else [raw]
        for item in items:
            try:
                spec = parse_spec(item, p)
            except ToolSpecError as e:
                problems.append(str(e))
                continue
            if spec["name"] in seen:
                problems.append(f"{p.name}：工具名重复：{spec['name']}")
                continue
            seen.add(spec["name"])
            if spec["enabled"]:
                specs.append(spec)
    return specs, problems


# ------------------------------------------------------------------ 执行
BOOL_TRUE = ("true", "1", "yes", "是")
BOOL_FALSE = ("false", "0", "no", "否")


def _as_bool(name: str, v: Any) -> bool:
    """boolean 参数认的写法：``true / 1 / yes / 是`` 与 ``false / 0 / no / 否``（不分大小写、首尾空白不算），其余报错。

    此前不在「真」名单里的一律当成 false——``maybe``、``on``、``y`` 都被静默当成关（2026-12-22 实测）；
    现在与 integer / number 同口径：认不出就报错，不替研究员猜。
    """
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in BOOL_TRUE:
        return True
    if s in BOOL_FALSE:
        return False
    raise ToolSpecError(f"参数 {name} 不是 boolean：{v!r}"
                        f"（只认 {' / '.join(BOOL_TRUE)} 与 {' / '.join(BOOL_FALSE)}，不分大小写）")


def _coerce(spec: dict[str, Any], args: dict) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, p in spec["params"].items():
        v = args.get(k)
        if v is None:
            if "default" in p:
                v = p["default"]
            elif p["required"]:
                raise ToolSpecError(f"缺必填参数：{k}")
            else:
                continue
        if p["type"] == "boolean":
            v = _as_bool(k, v)          # 认不出的字样报错——此前一律当成 false（'on'、'y'、'maybe' 都被静默当成关）
        else:
            try:
                if p["type"] == "integer":
                    if isinstance(v, bool):
                        raise ValueError("布尔不是整数")
                    v = int(v)
                elif p["type"] == "number":
                    v = float(v)
                else:
                    v = str(v)
            except (TypeError, ValueError):
                raise ToolSpecError(f"参数 {k} 不是 {p['type']}：{v!r}") from None
        if "enum" in p and v not in p["enum"]:
            raise ToolSpecError(f"参数 {k} 只能是 {' / '.join(map(str, p['enum']))}（现为 {v!r}）")
        out[k] = v
    return out


def _render(template: str, params: dict[str, Any], *, quote_url: bool = False) -> str:
    def sub(m: re.Match) -> str:
        v = params.get(m.group(1), "")
        s = str(v).lower() if isinstance(v, bool) else str(v)
        return quote(s, safe="") if quote_url else s
    return PLACEHOLDER_RE.sub(sub, template)


class _NoRedirect(HTTPRedirectHandler):
    """自定义 HTTP 工具不跟随重定向：说明里写的是哪个地址就只打哪个地址（跟随重定向 = 把地址的决定权交给远端）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201 — 与基类签名一致
        return None


def _runtime_exe_problem(spec: dict[str, Any], argv0: str) -> str:
    """调用时核对可执行文件：解析结果必须还是说明里登记的那一个。合规返回空串。"""
    registered = str(spec.get("exe_real") or "")
    if not registered:
        return ""      # 说明不是经 parse_spec 登记的旧结构：没有可比对的基准，不误拦
    now = _exe(argv0)
    if not now:
        return f"运行期找不到可执行文件：{argv0!r}（说明里登记的是 {spec.get('exe')}）"
    if os.path.realpath(now) != registered:
        return f"运行期解析到的可执行文件与说明里登记的不一致：{now}（登记的是 {spec.get('exe')}）——改好说明再跑"
    return ""


def _run(spec: dict[str, Any], params: dict[str, Any], cwd: Path) -> tuple[int, str, float]:
    import time

    t0 = time.monotonic()
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env["QUANTMAN_HOME"] = str(cwd)
    if spec["kind"] == "command":
        cmd = [_render(a, params) for a in spec["argv"]]
        problem = _runtime_exe_problem(spec, cmd[0])
        if problem:
            raise ToolSpecError(problem)
        p = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=spec["timeout_s"], check=False)
        return p.returncode, (p.stdout or "") + (p.stderr or ""), time.monotonic() - t0
    if spec["kind"] == "script":
        py = os.environ.get("QUANTMAN_PYTHON") or sys.executable
        p = subprocess.run([py, "-I", "-c", spec["script"]], input=json.dumps(params), cwd=str(cwd), env=env,
                           capture_output=True, text=True, timeout=spec["timeout_s"], check=False)
        return p.returncode, (p.stdout or "") + (p.stderr or ""), time.monotonic() - t0
    http = spec["http"]
    url = _render(http["url"], params, quote_url=True)
    if urlsplit(url).netloc != urlsplit(http["url"]).netloc:
        raise ToolSpecError("渲染后的地址与说明里的主机不一致，拒绝请求")
    rule = finhack_readonly_rule(http["method"], url)
    if rule:
        raise ToolSpecError(rule)
    headers = dict(http["headers"])
    data = None
    if http["method"] == "POST":
        data = json.dumps(params, ensure_ascii=False).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    else:
        extra = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in params.items() if "{" + k + "}" not in http["url"]}
        if extra:
            url += ("&" if "?" in url else "?") + urlencode(extra)
    req = Request(url, data=data, headers=headers, method=http["method"])
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(req, timeout=spec["timeout_s"]) as r:
            return 0, r.read(1 << 20).decode("utf-8", "replace"), time.monotonic() - t0
    except HTTPError as e:
        if 300 <= e.code < 400:
            return 1, (f"HTTP {e.code} 重定向到 {(e.headers or {}).get('Location') or '?'}："
                       "自定义工具不跟随重定向（说明里写最终地址）"), time.monotonic() - t0
        body = getattr(e, "read", lambda: b"")()
        return 1, f"{e}{('：' + body[:500].decode('utf-8', 'replace')) if body else ''}", time.monotonic() - t0
    except OSError as e:
        body = getattr(e, "read", lambda: b"")()
        return 1, f"{e}{('：' + body[:500].decode('utf-8', 'replace')) if body else ''}", time.monotonic() - t0


def _schema(spec: dict[str, Any]) -> dict:
    props = {k: {"type": {"integer": "integer", "number": "number", "boolean": "boolean"}.get(p["type"], "string"),
                 "description": p["description"], **({"enum": p["enum"]} if "enum" in p else {})}
             for k, p in spec["params"].items()}
    return {"type": "object", "properties": props, "required": [k for k, p in spec["params"].items() if p["required"]]}


def build_tool(spec: dict[str, Any]):
    """把一份说明变成引擎工具实例（基类随装的是哪一代引擎：helmopc.tools.base / loadn.tools.base）。"""

    from .engine import tools_base

    Tool: Any = tools_base().Tool

    class DeclarativeTool(Tool):
        name = spec["name"]
        description = spec["description"]
        input_schema = _schema(spec)
        timeout_s = int(spec["timeout_s"])
        read_only = spec["writes"] == "none"

        async def execute(self, args: dict, ctx) -> str:  # noqa: ANN001 — 与基类签名一致
            cwd = Path(ctx.workspace or ctx.cwd)
            try:
                params = _coerce(spec, args if isinstance(args, dict) else {})
                rc, out, dur = _run(spec, params, cwd)
            except ToolSpecError as e:
                return f"[自定义工具 {spec['name']}] {e}"
            except subprocess.TimeoutExpired:
                return f"[自定义工具 {spec['name']}] 超时（>{spec['timeout_s']}s）"
            except OSError as e:
                return f"[自定义工具 {spec['name']}] 无法执行：{e}"
            tail = out[-TAIL:] if len(out) > TAIL else out
            head = f"[自定义工具 {spec['name']}] 退出码 {rc} ｜ 耗时 {dur:.2f}s"
            if len(out) > TAIL:
                head += f"（输出 {len(out)} 字符，只留末尾 {TAIL}）"
            return head + "\n" + tail

    return DeclarativeTool()


def register(ext, root: Path | None = None) -> list[str]:
    """loadn.ext 入口用：注册数据根 tools.d 里的工具；返回注册了的名字。坏文件不阻塞引擎——原因在 `quantman tools custom` 里看。"""
    specs, _problems = load_specs(root)
    names = []
    for spec in specs:
        ext.register_tool(build_tool(spec))
        names.append(spec["name"])
    return names


EXAMPLE = """示例（tools.d/mytool.yaml）：

  name: MyDataProbe
  description: 看一眼我的数据目录里有哪些表、各多少行
  kind: command
  argv: ["/usr/local/bin/mytool", "tables", "--dir", "{dir}"]
  params:
    dir: {type: string, description: 数据目录的绝对路径}
  timeout_s: 60
  writes: none

另外两种：kind: script（一段 Python，参数从标准输入读 JSON）、kind: http（GET / POST 一个接口）。
研究员重启会话后就能看到它；写错了这里会点名。"""


def render_cli(specs: list[dict[str, Any]], problems: list[str]) -> str:
    lines: list[str] = []
    if not specs and not problems:
        return f"没有自定义工具。在数据根的 {DIR}/ 下放一个 yaml 就能接一个工具（不经 shell；占位符只能来自声明的参数）。\n" + EXAMPLE
    for s in specs:
        ps = "、".join(f"{k}{'*' if p['required'] else ''}" for k, p in s["params"].items()) or "（无参数）"
        lines.append(f"✓ {s['name']:<24} {s['kind']:<8} {'只读' if s['writes'] == 'none' else '写工作区'}  参数 {ps}  ← {Path(s['source']).name}")
        lines.append(f"{'':<28}{s['description']}")
    lines.extend(f"✗ {p}" for p in problems)
    if problems:
        lines.append("写错的不会注册（研究员看不到它）；改好后再跑一次。带 * 的是必填参数。")
    return "\n".join(lines)
