"""外部工具注册表（packs/tools.yaml）：`quantman tools list` / `quantman tools doctor`。

ARTEX 的做法值得借鉴的一点是「工具贵在治理」：每条登记都有名称、类型、探测方式、读写属性，
以及 QuantMan 的哪个工具在用它。这里只做**只读探测**，不安装、不改配置。
"""
from __future__ import annotations

import importlib.util
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.request import ProxyHandler, build_opener

from . import __version__
from . import trade as tr
from .doctor import resolve_finhack_bin
from .paths import packs_dir

_TYPES = {"cli", "http", "file", "mcp", "adapter"}
# file 类登记可以不写 path、改成「按本机配置解析」：名字 → 解析办法。随包的登记只用这一种——不写死任何机器上的位置
_FILE_RESOLVERS = {"panel": "quantman.lab.paths.panel_path（QUANTMAN_PANEL > 数据根里的挂接点）"}


class RegistryError(ValueError):
    """注册表文件缺失或条目非法。"""


@dataclass
class ToolStatus:
    name: str
    type: str
    status: str  # ok | warn | fail
    required: bool
    access: str
    detail: str
    provides: list[str]


def registry_path() -> Path | None:
    root = packs_dir()
    return (root / "tools.yaml") if root is not None else None


def load_registry(path: str | Path | None = None) -> list[dict[str, Any]]:
    """读注册表并校验条目形状；非法即抛 RegistryError（配置错误不该被静默吞掉）。"""
    p = Path(path) if path is not None else registry_path()
    if p is None or not p.is_file():
        raise RegistryError(f"找不到工具注册表：{p}")
    import yaml  # PyYAML 随 helmopc[webui] 安装

    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    entries = data.get("tools")
    if not isinstance(entries, list) or not entries:
        raise RegistryError(f"{p}：tools 应为非空列表")
    seen = set()
    for e in entries:
        if not isinstance(e, dict) or not e.get("name") or e.get("type") not in _TYPES:
            raise RegistryError(f"{p}：条目缺少 name 或 type 非法（须为 {sorted(_TYPES)}）：{e!r}")
        if e["name"] in seen:
            raise RegistryError(f"{p}：工具重名 {e['name']!r}")
        seen.add(e["name"])
        if e["type"] == "file" and bool(e.get("path")) == bool(e.get("resolver")):
            raise RegistryError(f"{p}：file 类登记 {e['name']!r} 要给 path 或 resolver 之一（都给或都不给都不行）")
        if e.get("resolver") and str(e["resolver"]) not in _FILE_RESOLVERS:
            raise RegistryError(f"{p}：不认识的 resolver {e['resolver']!r}（可用：{sorted(_FILE_RESOLVERS)}）")
    return entries


def _command_exists(name: str) -> bool:
    """命令是否在 PATH 上；`python` 找不到时退 `python3`（只有 python3 的系统很常见）。"""
    if shutil.which(name):
        return True
    return name == "python" and bool(shutil.which("python3"))


def _http_get(url: str, timeout: float = 3.0) -> tuple[int, str]:
    try:
        with build_opener(ProxyHandler({})).open(url, timeout=timeout) as r:
            return r.status, f"HTTP {r.status}"
    except OSError as e:  # URLError 是 OSError 的子类；连接拒绝、超时、DNS 都落这里
        return 0, f"不可达：{e}"


def _file_target(entry: dict[str, Any]) -> Path | None:
    """file 类登记指向哪个文件：``path`` 是写死的（自定义登记与用例用），``resolver`` 按本机配置解析。

    本机没配置时返回 None——调用方据此明说，不猜任何机器上的位置。
    """
    if entry.get("resolver"):
        from .lab.paths import panel_path

        return panel_path() if str(entry["resolver"]) == "panel" else None
    return Path(str(entry.get("path", "")))


# 这几个适配器解析出的是「数值解释器」的路径（没解析到是空串）：对接的库就装在它里面
_INTERPRETER_ADAPTERS = (".quantlab", ".quantlib", ".qlib", ".quantstats", ".alphalens")


def _not_ready_detail(entry: dict[str, Any], where: str) -> str:
    """适配器模块在、但对接的工具没装 / 没配置：尽量点名缺的是什么。

    此前一律是同一句「未配置 / 未安装它对接的工具」，不点名（2026-12-22 文档验证 D9-03）。
    """
    name = str(entry["name"])
    if str(entry.get("module", "")).endswith(_INTERPRETER_ADAPTERS):
        if not where:
            return (f"没解析到数值解释器（QUANTMAN_LAB_PYTHON、finhack 的解释器、QuantMan 自己的都不行），未配置 / 未安装它对接的工具"
                    f"（{name}）——跳过并如实标注")
        from .lab import runtime

        missing = runtime.missing_libs(where)
        if missing is None:
            return (f"数值解释器 {where} 起不来（不存在、不可执行，或不是 Python），未安装 / 未配置它对接的工具"
                    f"（{name}）——跳过并如实标注")
        if missing:
            return f"数值解释器 {where} 未安装 {'、'.join(missing)}"
        return f"数值解释器 {where} 里未安装它对接的库（{name}）"
    if where:
        return where            # 适配器自己给了原因（empyrical / skfolio / TA-Lib：未装或 import 失败（…））
    return f"适配器在，但本机未配置 / 未安装它对接的工具（{name}）——跳过并如实标注"


def probe(entry: dict[str, Any], *, finhack_bin: str | None = None) -> ToolStatus:
    """对一条登记做只读探测。探测本身出错按 fail 处理，不抛。"""
    st = ToolStatus(name=str(entry["name"]), type=str(entry["type"]), status="fail",
                    required=bool(entry.get("required")), access=str(entry.get("access", "?")),
                    detail="", provides=[str(x) for x in entry.get("provides") or []])
    try:
        t = entry["type"]
        if t == "cli":
            # auto = quantman.doctor 的候选路径，再退 PATH：这一条就是 finhack，判定与 `quantman doctor` 同一口径
            is_finhack = entry.get("bin", "auto") == "auto"
            binary = (finhack_bin or resolve_finhack_bin()) if is_finhack else str(entry["bin"])
            probe_cmd = entry.get("probe") or ["{bin}", "--version"]
            if not binary:
                st.detail = "未找到可执行文件（见 docs/finhack-environment.md）"
            elif not Path(binary).exists():
                st.detail = f"未找到可执行文件：{binary}"
            elif not os.access(binary, os.X_OK):
                st.detail = f"无权执行：{binary}"
            elif is_finhack and probe_cmd == ["{bin}", "--version"]:
                # 与 `quantman doctor` / `quantman init` 共用同一口径（doctor.finhack_version_problem）：退出码 0 不够，
                # 打印的还得像 finhack 的版本号。此前只看退出码——`QUANTMAN_FINHACK_BIN=/bin/true` 在这边 ✓、退出码 0，
                # 在 `quantman doctor` 里 ✗、退出码 1（2026-12-24 终验复验 F7-N1）
                from .doctor import finhack_version_problem

                problem, out = finhack_version_problem(binary)
                if problem:
                    st.detail = problem
                else:
                    st.status = "ok"
                    st.detail = f"{binary} → {out}"
            else:
                cmd = [str(binary) if x == "{bin}" else x for x in probe_cmd]
                from .doctor import _run

                rc, out = _run(cmd, timeout=30)
                st.status = "ok" if rc == 0 else "fail"
                st.detail = f"{binary} → {out}" if rc == 0 else f"退出码 {rc}：{out}"
        elif t == "http":
            url = str(entry.get("url", "")).rstrip("/")
            code, note = _http_get(url + str(entry.get("probe_path", "/")))
            st.status = "ok" if code == 200 else "warn"
            # 地址来自哪一层（命令行 / 环境变量 / config.yaml / 缺省）：与 `quantman doctor` 同一口径标出来。来源由调用方解析后写进
            # url_source；登记表里写死的地址没有来源（2026-12-22 文档验证 D13-N1）
            source = str(entry.get("url_source") or "")
            st.detail = (f"{url}{entry.get('probe_path', '')} {note}" + (f"（地址 ← {source}）" if source else "")
                         + ("" if code == 200 else "；在 finhack 项目目录执行 `finhack server run`"))
        elif t == "file":
            p = _file_target(entry)
            if p is None:
                st.status = "warn"
                st.detail = "本机未配置（quantman init --panel <parquet>，或设 QUANTMAN_PANEL）——不猜任何机器上的位置"
            elif p.is_file():
                st.status = "ok"
                st.detail = f"{p}（{p.stat().st_size / 1e9:.2f} GB）"
            else:
                st.status = "warn"
                st.detail = f"文件不存在：{p}"
        elif t == "mcp":
            args = [str(a) for a in entry.get("args") or []]
            script = next((a for a in args if a.endswith(".py")), None)
            problems = tr.guard_mcp_config({"mcpServers": {entry["name"]: entry}})
            if problems:
                st.detail = "；".join(problems)
            elif script is None:
                st.status = "warn"
                st.detail = ("MCP 服务脚本未配置：把你的 unitrader 检出目录里的 mcp/server.py 写进 args"
                             "（或用 quantman tools custom 另行声明）；交易工具默认不注册")
            elif script and not Path(script).is_file():
                st.status = "warn"
                st.detail = f"MCP 服务脚本不存在：{script}"
            elif not _command_exists(str(entry.get("command", "python"))):
                st.detail = f"找不到命令：{entry.get('command')}"
            else:
                st.status = "ok"
                st.detail = f"{entry.get('command')} {' '.join(args)}（交易工具未开启）"
        elif t == "adapter":
            mod = str(entry.get("module", ""))
            ok = importlib.util.find_spec(mod) is not None if mod else False
            if not ok:
                st.detail = f"适配器模块不存在：{mod}"
            else:
                m = importlib.import_module(mod)
                resolved = getattr(m, "resolved", None)
                if callable(resolved):
                    # 执行用的是适配器解析出的解释器（如 QLIB_PYTHON），体检也得看同一个
                    ok, where = resolved()
                    if ok:
                        st.status = "ok"
                        st.detail = f"适配器可用：{mod} → {where}"
                    else:
                        st.status = "warn"
                        st.detail = _not_ready_detail(entry, where)
                else:
                    avail = getattr(m, "available", None)
                    if callable(avail) and not avail():
                        st.status = "warn"
                        st.detail = _not_ready_detail(entry, "")
                    else:
                        st.status = "ok"
                        st.detail = f"适配器可用：{mod}"
        else:  # pragma: no cover — load_registry 已校验
            st.detail = f"未知类型 {t}"
    except Exception as e:  # noqa: BLE001 — 探测不该炸
        st.detail = f"探测异常：{e!r}"
    return st


def doctor(entries: list[dict[str, Any]] | None = None, *, finhack_bin: str | None = None) -> list[ToolStatus]:
    entries = load_registry() if entries is None else entries
    return [probe(e, finhack_bin=finhack_bin) for e in entries]


def exit_code(statuses: list[ToolStatus]) -> int:
    return 1 if any(s.status == "fail" and s.required for s in statuses) else 0


_MARK = {"ok": "✓", "warn": "!", "fail": "✗"}


def render(statuses: list[ToolStatus], *, show_version: bool = False) -> str:
    lines = [f"QuantMan {__version__} · 外部工具 {len(statuses)} 项"] if show_version else []
    for s in statuses:
        tag = "必需" if s.required else "可选"
        lines.append(f"[{_MARK[s.status]}] {s.name:15s} {s.type:7s} {s.access:2s} {tag}  {s.detail}")
        if s.provides:
            lines.append(f"      ↳ 供工具：{', '.join(s.provides)}")
    return "\n".join(lines)


def to_json(statuses: list[ToolStatus]) -> str:
    import json

    return json.dumps([asdict(s) for s in statuses], ensure_ascii=False, indent=2)
