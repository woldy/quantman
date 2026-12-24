"""外部工具注册表的用例：形状校验 fail-closed、各类探测的正反路径。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from quantman import tools as t


def _yaml(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "tools.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_real_registry_loads_and_names_are_unique():
    entries = t.load_registry()
    assert [e["name"] for e in entries] == ["finhack", "finhack-server", "panel", "unitrader", "qlib",
                                             "quantlab", "quantlib", "tushare",
                                             "empyrical", "quantstats", "alphalens", "skfolio", "ta-lib"]
    assert entries[0]["required"] is True and all(e.get("required") is False for e in entries[1:])
    assert t.probe(entries[0]).name == "finhack"


@pytest.mark.parametrize("text,needle", [
    ("tools: []\n", "非空列表"),
    ("tools:\n  - {name: a}\n", "type 非法"),
    ("tools:\n  - {name: a, type: plugin}\n  - {name: b, type: cli}\n", "type 非法"),
    ("tools:\n  - {name: a, type: cli}\n  - {name: a, type: http}\n", "重名"),
    ("other: 1\n", "非空列表"),
    ("tools:\n  - {name: a, type: file}\n", "path 或 resolver"),
    ("tools:\n  - {name: a, type: file, path: /x, resolver: panel}\n", "path 或 resolver"),
    ("tools:\n  - {name: a, type: file, resolver: nope}\n", "不认识的 resolver"),
])
def test_malformed_registry_is_rejected(tmp_path, text, needle):
    with pytest.raises(t.RegistryError, match=needle):
        t.load_registry(_yaml(tmp_path, text))


def test_missing_registry_file_is_an_error(tmp_path):
    with pytest.raises(t.RegistryError, match="找不到"):
        t.load_registry(tmp_path / "nope.yaml")


def test_file_probe(tmp_path):
    missing = t.probe({"name": "panel", "type": "file", "path": str(tmp_path / "x.parquet")})
    assert missing.status == "warn" and "不存在" in missing.detail
    real = tmp_path / "y.parquet"
    real.write_bytes(b"0" * 2048)
    ok = t.probe({"name": "panel", "type": "file", "path": str(real)})
    assert ok.status == "ok" and "0.00" in ok.detail


def test_bundled_panel_entry_resolves_from_local_config_and_never_guesses(tmp_path, monkeypatch):
    """随包的 panel 登记不写死路径：按本机配置解析；没配置就明说，不猜任何机器上的位置。"""
    panel = next(e for e in t.load_registry() if e["name"] == "panel")
    assert "path" not in panel and panel["resolver"] == "panel"
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))          # 数据根里没有挂接点
    monkeypatch.delenv("QUANTMAN_PANEL", raising=False)
    off = t.probe(panel)
    assert off.status == "warn" and "未配置" in off.detail and "QUANTMAN_PANEL" in off.detail
    assert "/data/" not in off.detail and "/home/" not in off.detail
    real = tmp_path / "p.parquet"
    real.write_bytes(b"0" * 1024)
    monkeypatch.setenv("QUANTMAN_PANEL", str(real))
    on = t.probe(panel)
    assert on.status == "ok" and str(real) in on.detail


def test_bundled_registry_carries_no_machine_path():
    """随包分发的注册表里不许出现任何人的机器路径（开源项目自检 F-06 的漏网点）。"""
    unitrader = next(e for e in t.load_registry() if e["name"] == "unitrader")
    assert unitrader["args"] == [], "unitrader 的服务脚本路径由使用者自己给"
    for e in t.load_registry():
        assert not re.search(r"/data/|/home/|/root/|/mnt/", json.dumps(e, ensure_ascii=False)), e["name"]
    gone = t.probe(unitrader)
    assert gone.status == "warn" and "MCP 服务脚本" in gone.detail


def test_http_probe_down_is_a_warning_with_fix_hint():
    st = t.probe({"name": "finhack-server", "type": "http", "url": "http://127.0.0.1:9",
                  "probe_path": "/api/vendors"})
    assert st.status == "warn" and "finhack server run" in st.detail


def test_cli_probe_missing_binary_and_failure(tmp_path):
    absent = t.probe({"name": "finhack", "type": "cli", "bin": "/nonexistent/finhack"})
    assert absent.status == "fail" and "未找到" in absent.detail
    failing = tmp_path / "fake"
    failing.write_text("#!/bin/sh\necho boom >&2\nexit 3\n", encoding="utf-8")
    failing.chmod(0o755)
    st = t.probe({"name": "finhack", "type": "cli", "bin": str(failing)})
    assert st.status == "fail" and "退出码 3" in st.detail and "boom" in st.detail


def _standin(tmp_path: Path, name: str, body: str) -> Path:
    """替身可执行文件：`#!/bin/sh` 加几行脚本。"""
    p = tmp_path / name
    p.write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
    p.chmod(0o755)
    return p


def test_tools_doctor_judges_finhack_by_the_same_rule_as_quantman_doctor(tmp_path, monkeypatch, capsys):
    """finhack 这一行与 `quantman doctor` 同一口径（2026-12-24 终验复验 F7-N1）：此前只看退出码——
    `QUANTMAN_FINHACK_BIN=/bin/true` 在这边 ✓、退出码 0，在 `quantman doctor` 里 ✗、退出码 1。"""
    import shutil

    from quantman import doctor
    from quantman.cli import main

    entry = next(e for e in t.load_registry() if e["name"] == "finhack")
    assert entry["bin"] == "auto" and entry["required"] is True
    monkeypatch.setattr(t, "load_registry", lambda path=None: [dict(entry)])
    not_version = _standin(tmp_path, "not-version", "echo 'true (GNU coreutils) 9.7'\n")
    failing = _standin(tmp_path, "failing", "echo boom >&2\nexit 3\n")
    true = shutil.which("true")
    cases = ([("/bin/true", true)] if true else []) + [
        ("退出码 0、打印的不是版本号", str(not_version)), ("退出码非 0", str(failing))]
    for label, path in cases:
        monkeypatch.setenv("QUANTMAN_FINHACK_BIN", path)
        d = doctor.probe_finhack()
        st = t.probe(entry)
        assert d.status == "fail" and st.status == "fail", f"{label}：tools doctor 判了 {st.status}——{st.detail}"
        assert st.required is True and st.detail == d.detail, f"{label}：与 quantman doctor 逐字同一句"
        assert main(["tools", "doctor"]) == 1 == doctor.exit_code([d]), f"{label}：必需项失败的退出码"
        assert "[✗] finhack" in capsys.readouterr().out
    # 命令行参数那条路、以及 --json：status / required / detail 都与 quantman doctor 对得上
    monkeypatch.setenv("QUANTMAN_FINHACK_BIN", str(failing))
    assert main(["tools", "doctor", "--finhack-bin", str(not_version)]) == 1
    assert "[✗] finhack" in capsys.readouterr().out
    assert main(["tools", "doctor", "--json", "--finhack-bin", str(not_version)]) == 1
    row = json.loads(capsys.readouterr().out)[0]
    d = doctor.probe_finhack(str(not_version))
    assert (row["name"], row["status"], row["required"], row["detail"]) == ("finhack", d.status, d.required, d.detail)
    # 版本号像 finhack 的替身：两个体检都 ✓（`quantman init` 另有一关——project create 建不出 .proj 就拒，见 test_bootstrap）
    monkeypatch.delenv("QUANTMAN_FINHACK_BIN")
    version_only = _standin(tmp_path, "version-only", "echo 'finhack 0.0.3.dev2'\n")
    st = t.probe(entry, finhack_bin=str(version_only))
    assert st.status == "ok" and st.detail == f"{version_only} → finhack 0.0.3.dev2"
    assert doctor.probe_finhack(str(version_only)).status == "ok"


def test_cli_entry_with_an_explicit_binary_is_still_judged_by_exit_code(tmp_path):
    """「版本号得像 finhack」只管 `bin: auto` 那一条（它就是 finhack）。登记表里写死了 `bin` 的别的 cli 条目照旧只看退出码——
    独立评审的变异 M2：把 `is_finhack and` 去掉后没有任何用例变红（2026-12-24，合并请求 #74）。"""
    ok = _standin(tmp_path, "prints-anything", "echo 'hello 1.0'\n")
    bad = _standin(tmp_path, "non-zero", "echo 'finhack 0.0.3.dev2'\nexit 3\n")
    plain = {"name": "some-cli", "type": "cli", "bin": str(ok), "access": "r", "required": False}
    st = t.probe(dict(plain))
    assert st.status == "ok" and st.detail == f"{ok} → hello 1.0"
    st = t.probe({**plain, "bin": str(bad)})
    assert st.status == "fail" and st.detail.startswith("退出码 3："), st.detail
    # 写死了 bin 的条目不受 QUANTMAN_FINHACK_BIN / --finhack-bin 影响
    st = t.probe(dict(plain), finhack_bin=str(bad))
    assert st.status == "ok"


def test_mcp_probe_flags_trading_switch(tmp_path):
    script = tmp_path / "server.py"
    script.write_text("", encoding="utf-8")
    bad = t.probe({"name": "unitrader", "type": "mcp", "command": "python",
                   "args": [str(script)], "env": {"UNITRADER_MCP_TRADE": "1"}})
    assert bad.status == "fail" and "UNITRADER_MCP_TRADE" in bad.detail
    ok = t.probe({"name": "unitrader", "type": "mcp", "command": "python",
                  "args": [str(script)], "env": {"UNITRADER_MCP_TRADE": "0"}})
    assert ok.status == "ok" and "交易工具未开启" in ok.detail
    gone = t.probe({"name": "unitrader", "type": "mcp", "command": "python", "args": []})
    assert gone.status == "warn" and "MCP 服务脚本" in gone.detail


def test_adapter_probe_reports_uninstalled_tool_honestly():
    st = t.probe({"name": "qlib", "type": "adapter", "module": "quantman.adapters.qlib"})
    # 本机没装 qlib → warn（不是 ok，也不是崩）
    assert st.status in ("ok", "warn")
    if st.status == "warn":
        assert "未安装" in st.detail
    missing = t.probe({"name": "x", "type": "adapter", "module": "quantman.adapters.nope"})
    assert missing.status == "fail" and "不存在" in missing.detail


def test_exit_code_only_required_failure_is_fatal():
    def st(status, required):
        return t.ToolStatus("n", "cli", status, required, "r", "", [])
    assert t.exit_code([st("warn", False), st("ok", True)]) == 0
    assert t.exit_code([st("fail", False)]) == 0
    assert t.exit_code([st("fail", True)]) == 1


def test_tools_doctor_marks_where_the_finhack_server_url_came_from(monkeypatch, capsys):
    """``tools doctor`` 的 finhack-server 行与 ``quantman doctor`` 同一口径标来源（此前不标——2026-12-22 文档验证 D13-N1）。"""
    from quantman.cli import main

    monkeypatch.setenv("QUANTMAN_FINHACK_SERVER", "http://127.0.0.1:9")
    monkeypatch.setattr(t, "load_registry", lambda path=None: [
        {"name": "finhack-server", "type": "http", "url": "http://127.0.0.1:5000", "probe_path": "/api/vendors", "access": "r"}])
    assert main(["tools", "doctor"]) == 0
    line = [ln for ln in capsys.readouterr().out.splitlines() if "finhack-server" in ln][0]
    assert "http://127.0.0.1:9/api/vendors" in line and "（地址 ← QUANTMAN_FINHACK_SERVER）" in line, line


def test_adapter_probe_names_what_is_missing(monkeypatch):
    """缺库时点名缺的是什么（此前 quantlab / quantlib / 五个裁判一律同一句「未配置 / 未安装」，不点名——
    2026-12-22 文档验证 D9-03）。"""
    import quantman.adapters.quantlab as ql
    import quantman.adapters.quantlib as qllib
    from quantman.lab import runtime

    entry = {"name": "quantlab", "type": "adapter", "module": "quantman.adapters.quantlab"}
    monkeypatch.setattr(ql, "_resolved", lambda explicit=None: (False, "/opt/nope/bin/python"))
    monkeypatch.setattr(runtime, "missing_libs", lambda py: ("numpy", "pandas"))
    st = t.probe(entry)
    assert st.status == "warn" and st.detail == "数值解释器 /opt/nope/bin/python 未安装 numpy、pandas", st.detail
    monkeypatch.setattr(runtime, "missing_libs", lambda py: None)
    st = t.probe(entry)
    assert st.status == "warn" and "起不来" in st.detail and "/opt/nope/bin/python" in st.detail, st.detail
    monkeypatch.setattr(runtime, "missing_libs", lambda py: ())
    monkeypatch.setattr(qllib, "_probe", lambda name: (False, "/opt/nope/bin/python"))
    st = t.probe({"name": "quantlib", "type": "adapter", "module": "quantman.adapters.quantlib"})
    assert st.status == "warn" and st.detail == "数值解释器 /opt/nope/bin/python 里未安装它对接的库（quantlib）", st.detail
    # 连解释器都没解析到
    monkeypatch.setattr(ql, "_resolved", lambda explicit=None: (False, ""))
    st = t.probe(entry)
    assert st.status == "warn" and "数值解释器" in st.detail, st.detail
    # 独立裁判一类（skfolio / empyrical / TA-Lib）：适配器自己给了原因（含 import 的报错）——原样带上，不再被统一的一句盖掉
    import quantman.adapters.skfolio as sk

    monkeypatch.setattr(sk, "resolved", lambda: (False, "未装或 import 失败（ModuleNotFoundError: No module named 'skfolio'）"))
    st = t.probe({"name": "skfolio", "type": "adapter", "module": "quantman.adapters.skfolio"})
    assert st.status == "warn" and st.detail.startswith("未装或 import 失败") and "skfolio" in st.detail, st.detail
    # 没有更多信息可点的（tushare 没配令牌）：照旧是那一句如实标注
    import quantman.adapters.tushare as ts

    monkeypatch.setattr(ts, "_source", lambda: None)
    st = t.probe({"name": "tushare", "type": "adapter", "module": "quantman.adapters.tushare"})
    assert st.status == "warn" and st.detail.endswith("（tushare）——跳过并如实标注"), st.detail


def test_gate_says_both_execution_paths_leave_run_records():
    """门禁的失败说明不再写「回测必须经 FinhackCLI 工具执行才会留记录」：命令行 ``quantman finhack -- …`` 在研究工作区目录下
    同样留 work/finhack_runs/（2026-12-22 文档验证 D13-N7）。"""
    from quantman import gates

    res = gates.gate_rule_mode([], None)
    assert not res.passed and "quantman finhack" in res.detail and "work/" in res.detail, res.detail
    assert "必须经 QuantMan 的 FinhackCLI" not in res.detail
