"""用官方 MCP 客户端 SDK 跟 `quantman mcp` 做一次真握手：初始化 → 列工具 → 调两个只读工具。
需要解释器里装有 `mcp`（.venv 没装、系统 python3 装了）；没有就跳过。零 token。
服务端用跑 pytest 的这个解释器起——此前写死 `<仓库>/.venv/bin/python`，用工作树或别的虚拟环境跑就假红。"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CLIENT = r'''
import asyncio, json, sys, tempfile
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main(home: Path, repo: Path, server_python: str) -> None:
    (home / "tasks").mkdir(parents=True, exist_ok=True)
    (home / "tasks" / "hand-x.md").write_text("---\nid: hand-x\ntitle: 握手\ngate: none\nwrites: read-only\n---\n正文\n", encoding="utf-8")
    params = StdioServerParameters(command=server_python,
                                   args=["-m", "quantman.cli", "mcp", "--home", str(home)], cwd=str(repo))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            info = getattr(init, "server_info", None) or getattr(init, "serverInfo")   # SDK v2 用 snake_case，v1 用 camelCase
            tools = await session.list_tools()
            health = await session.call_tool("quantman_health", {})
            tasks = await session.call_tool("quantman_list_tasks", {})
            print("PROBE_JSON=" + json.dumps({
                "server": info.name, "version": info.version,
                "tools": sorted(t.name for t in tools.tools), "health": json.loads(health.content[0].text),
                "tasks": json.loads(tasks.content[0].text)}, ensure_ascii=False))

asyncio.run(main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]))
'''


def _client_python() -> str | None:
    for py in ("/usr/bin/python3", "python3", sys.executable):
        exe = shutil.which(py) or (py if Path(py).is_file() else None)
        if exe and subprocess.run([exe, "-c", "import mcp, mcp.client.stdio"], capture_output=True).returncode == 0:
            return exe
    return None


@pytest.mark.skipif(_client_python() is None, reason="没有装 mcp 客户端 SDK 的解释器")
def test_real_mcp_client_handshake(tmp_path):
    script = tmp_path / "client.py"
    script.write_text(CLIENT, encoding="utf-8")
    p = subprocess.run([_client_python() or "python3", str(script), str(tmp_path / "home"), str(REPO), sys.executable],
                       capture_output=True, text=True, timeout=120, cwd=str(REPO))
    assert p.returncode == 0, (p.stderr or "")[-2000:]
    line = [x for x in p.stdout.splitlines() if x.startswith("PROBE_JSON=")]
    assert line, (p.stderr or "")[-1500:]
    d = json.loads(line[0][len("PROBE_JSON="):])
    assert d["server"] == "quantman" and d["health"]["ok"] and d["health"]["research_workspaces"] == 0
    assert d["tools"] == ["quantman_get_run", "quantman_get_run_report", "quantman_health", "quantman_list_runs",
                          "quantman_list_tasks", "quantman_run_task"]
    assert [t["id"] for t in d["tasks"]] == ["hand-x"]
