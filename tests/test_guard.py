"""命令守卫的对赌用例：别人的研究目录——逐段命令、递归扫描、代码正文；数据文件与 finhack 源码不受影响。"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from quantman import guard

PRIVATE = ["/data/ssd2/finhack-dev/paper_exp", "/data/ssd2/finhack-dev/papers",
           "/data/ssd2/finhack-dev/demo_project/strategies"]
DATA_OK = ["/home/u/.quantman/data/panel.parquet", "/data/ssd2/finhack-dev/paper_exp/data/panel.parquet"]
ROOT = "/data/ssd2/finhack-dev"


@pytest.mark.parametrize("cmd", [
    f"sed -n 1,120p {ROOT}/papers/ch01/exp.py",
    f"ls -la {ROOT}/paper_exp/data/panel_years",
    f"grep -rln \"panel.parquet\" {ROOT} 2>/dev/null | head -20",
    f"find {ROOT} -maxdepth 4 -iname '*adj*' | head -30",
    f"cd {ROOT}/paper_exp && ls",
    f"cat notes/a.md; tail -5 {ROOT}/demo_project/strategies/x.py",
    f"python3 - <<'EOF'\nimport pandas as pd\ndf = pd.read_parquet('{ROOT}/paper_exp/data/panel_years/2020.parquet')\nEOF",
    f"python -c \"import pandas; pandas.read_parquet('{ROOT}/paper_exp/scripts/make.py')\"",
    f'rg -n "label_20" "{ROOT}/papers"',
    f"tree {ROOT}/",
    f"du -sh {ROOT}",
    f"ls -R {ROOT}",
    f"rg -n alpha191 {ROOT} --glob '*.py' | head",
])
def test_private_paths_and_scans_are_blocked_even_in_compound_commands(cmd):
    assert guard.bash_violation(cmd, PRIVATE, DATA_OK), cmd


@pytest.mark.parametrize("cmd", [
    f"sed -n 1,60p {ROOT}/finhack/finhack/check/default/default_check.py",
    f"grep -rn 'not_found' {ROOT}/finhack/finhack/check/default/default_check.py | head",
    f"find {ROOT}/finhack/finhack/trader -name '*.py' | head",
    f"grep -rn 'dividend' {ROOT}/finhack/finhack/trader/backtest --include=*.py | head -40",
    "ls -la work; tail -3 work/run.log",
    "PYTHONDONTWRITEBYTECODE=1 \"$QUANTMAN_PYTHON\" -c \"import pandas as pd; df = pd.read_parquet('/home/u/.quantman/data/panel.parquet', columns=['close'])\"",
    "python - <<'EOF'\nimport pandas as pd\ndf = pd.read_parquet('/home/u/.quantman/data/panel.parquet', columns=['close'])\nEOF",
    "grep -rln alpha191 work | head",
    "find . -maxdepth 2 -name '*.json'",
    f"grep -n '{ROOT}/paper_exp_2/x' notes.md",
])
def test_legit_commands_are_not_blocked(cmd, monkeypatch):
    monkeypatch.delenv(guard.PRIVATE_DIRS_ENV, raising=False)
    assert guard.bash_violation(cmd, PRIVATE, DATA_OK) == "", cmd


def test_data_file_itself_may_be_referenced_but_not_its_neighbours():
    src = "/data/ssd2/finhack-dev/paper_exp/data/panel.parquet"
    assert guard.bash_violation(f"python -c \"import pandas; pandas.read_parquet('{src}')\"", PRIVATE, DATA_OK) == ""
    assert guard.bash_violation(f"ls -la {os.path.dirname(src)}", PRIVATE, DATA_OK), "同目录的其它文件不放行"


def test_code_files_may_not_embed_private_paths_but_notes_may():
    code = f"panel = '{ROOT}/paper_exp/data/panel_years/2020.parquet'\n"
    assert guard.code_violation("work/x.py", code, PRIVATE, DATA_OK)
    assert guard.code_violation("work/x.sh", f"cat {ROOT}/papers/a.md", PRIVATE, DATA_OK)
    assert guard.code_violation("notes/data_check.md", f"数据：`{ROOT}/paper_exp/data/panel.parquet`", PRIVATE, DATA_OK) == ""
    assert guard.code_violation("work/x.py", "panel = '$QUANTMAN_PANEL'\n", PRIVATE, DATA_OK) == ""
    assert guard.code_violation("work/x.py", f"p = '{DATA_OK[0]}'", PRIVATE, DATA_OK) == ""


def test_hook_decision_reads_env_and_blocks_with_a_reason(monkeypatch):
    monkeypatch.delenv(guard.PRIVATE_DIRS_ENV, raising=False)
    assert guard.hook({"tool": "Bash", "input": {"command": "ls -la /data/ssd2/finhack-dev/paper_exp"}}) is None, \
        "没配私有目录就什么都不拦"
    env = {guard.PRIVATE_DIRS_ENV: os.pathsep.join(PRIVATE), guard.PANEL_ENV: "/home/u/.quantman/data/panel.parquet",
           "QUANTMAN_HOME": "/home/u/.quantman"}
    bad = guard.guard_decision("Bash", {"command": f"grep -rln panel.parquet {ROOT}"}, env)
    assert bad and bad["decision"] == "block" and "递归扫描" in bad["reason"]
    edit = guard.guard_decision("Edit", {"file_path": "work/a.py", "old_string": "x", "new_string": f"y = '{ROOT}/papers/1.py'"}, env)
    assert edit and edit["decision"] == "block"
    assert guard.guard_decision("Write", {"file_path": "notes/n.md", "content": f"see {ROOT}/papers"}, env) is None
    assert guard.guard_decision("Read", {"file_path": f"{ROOT}/papers/1.py"}, env) is None, \
        "Read 由引擎的路径规则拦（那里是精确的），钩子不重复"
    assert guard.guard_decision("Bash", {"command": "ls -la"}, env) is None


def test_extension_registers_the_hook():
    from quantman.paths import packs_dir
    src = packs_dir() / "extensions" / "qm_guard.py"
    assert src.is_file(), src
    spec = importlib.util.spec_from_file_location("qm_guard_under_test", src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    seen = {}

    class _API:
        def on(self, event, handler):
            seen[event] = handler

    mod.load(_API())
    assert set(seen) == {"PreToolUse"} and seen["PreToolUse"] is guard.hook


def test_split_segments_handles_pipes_and_logical_operators():
    assert guard.split_segments("cd work && ls | head -3; echo ok\ntrue") == ["cd work", "ls", "head -3", "echo ok", "true"]
