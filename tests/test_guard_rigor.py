"""命令守卫严格用例：env 解析走 monkeypatch 真实路径、引号/heredoc、扫描族边界、兄弟前缀互补集。

私有目录用虚构的 /data/secret，避免与真实仓库路径耦合；期望全部为字面量。
"""
from __future__ import annotations

import os

from quantman import guard

PRIVATE = ["/data/secret"]
DATA = ["/data/secret/panel.parquet"]


def test_private_dirs_env_strips_dedups_and_preserves_order(monkeypatch):
    monkeypatch.setenv(guard.PRIVATE_DIRS_ENV,
                       os.pathsep.join(["/a/b", " ", "", "/a/b", "/c/d", "  /e  "]))
    assert guard.private_dirs_from_env() == ["/a/b", "/c/d", "/e"]

    monkeypatch.delenv(guard.PRIVATE_DIRS_ENV, raising=False)
    assert guard.private_dirs_from_env() == []

    assert guard.private_dirs_from_env({"QUANTMAN_PRIVATE_DIRS": "/x:/y"}) == ["/x", "/y"]
    assert guard.private_dirs_from_env({}) == []


def test_data_files_env_resolves_symlink_and_missing(tmp_path):
    real = tmp_path / "panel.parquet"
    real.write_text("x")
    link = tmp_path / "link.parquet"
    link.symlink_to(real)

    assert guard.data_files_from_env({"QUANTMAN_PANEL": str(real)}) == [str(real)]
    assert guard.data_files_from_env({"QUANTMAN_PANEL": str(link)}) == [str(link), str(real)]
    assert guard.data_files_from_env({}) == []
    assert guard.data_files_from_env({"QUANTMAN_PANEL": "   "}) == []
    ghost = str(tmp_path / "ghost.parquet")
    assert guard.data_files_from_env({"QUANTMAN_PANEL": ghost}) == [ghost], "不存在的路径不虚增解析项"


def test_text_violation_quotes_data_ok_and_siblings():
    hit = guard.text_violation("cat '/data/secret/a.py'", PRIVATE)
    assert hit and "/data/secret" in hit and "别人的研究目录" in hit

    assert guard.text_violation('read "/data/secret/a.py"', PRIVATE), "双引号同样剥掉"
    assert guard.text_violation("hello world", PRIVATE) == ""

    ok = guard.text_violation("read /data/secret/panel.parquet now", PRIVATE, DATA)
    assert ok == "", "数据文件本身放行"
    assert guard.text_violation("ls /data/secret", PRIVATE, DATA), "目录本身不放行"
    assert guard.text_violation("read /data/secret2/x", PRIVATE) == "", "兄弟前缀（数字后缀）不误伤"
    assert guard.text_violation("read /data/secret-old/x", PRIVATE) == "", "兄弟前缀（连字符后缀）不误伤"


def test_scan_family_blocks_private_and_ancestors_not_siblings():
    blocked_scans = ["grep -rn x /data", "find /data -name '*.py'", "rg x /data/", "tree /data",
                     "du -sh /data", "fd x /data", "ag x /data", "ls -R /data", "ls -laR /data",
                     "ls -lRt /data", "cat ok.txt | grep x /data", "cd /tmp && find /data -maxdepth 1",
                     "egrep -r x /data", "fgrep -r x /data"]
    for cmd in blocked_scans:
        hit = guard.bash_violation(cmd, PRIVATE)
        assert hit and "递归扫描" in hit, cmd

    blocked_text = ["python3 -c \"import pandas; pandas.read_parquet('/data/secret/x.parquet')\"",
                    "cd /data/secret && ls"]
    for cmd in blocked_text:
        hit = guard.bash_violation(cmd, PRIVATE)
        assert hit and "别人的研究目录" in hit, cmd

    full_reason = guard.bash_violation("grep -rn x /data", PRIVATE)
    assert "一起扫" in full_reason and "别人的脚本" in full_reason, "拒绝理由要包含扫描与口径提示两段"

    with_data = guard.bash_violation("cat /data/secret/other.py", PRIVATE, DATA)
    assert with_data, "配了数据白名单也不放行同目录的其它文件"

    for cmd in ["ls -la /data",                       # 不带 R 的 ls 不算扫描
                "ls -R /data-secret",                 # 兄弟目录
                "grep -rn x $WORK_DIR",               # 变量路径不展开、不猜
                "find /home/u -name '*.py'"]:
        assert guard.bash_violation(cmd, PRIVATE) == "", cmd

    assert guard.bash_violation("grep -rn x /data", []) == "", "没配私有目录就什么都不拦"


def test_scan_covers_ancestors_only_through_slash_boundary():
    near = ["/data2/secret"]
    assert guard.bash_violation("find /data -name '*.py'", near) == "", \
        "/data 只是 /data2/secret 的非斜杠前缀，不算祖先"
    assert guard.bash_violation("find /data2 -name '*.py'", near), "真正的祖先要拦"
    assert guard.bash_violation("grep -r x ~/notes", ["~/notes"]), "~ 开头的私有目录要拦"
    assert guard.bash_violation("grep -r x ./rel/dir", ["./rel/dir"]), "相对私有目录要拦"
    assert guard.bash_violation("cat /data/secret/a.py", ["/data/secret/"]), \
        "env 里带尾斜杠的私有目录仍要拦"


def test_code_violation_suffixes_and_complements():
    code = "p = '/data/secret/a.py'\n"
    for path in ("work/x.py", "run.sh", "n.bash", "q.r", "s.jl", "t.sql", "n.ipynb"):
        hit = guard.code_violation(path, code, PRIVATE)
        assert hit and "/data/secret" in hit, path

    assert guard.code_violation("notes/x.md", code, PRIVATE) == "", "笔记不拦"
    assert guard.code_violation("work/x.txt", code, PRIVATE) == "", "非代码后缀不拦"
    assert guard.code_violation("work/x.py", "", PRIVATE) == ""
    assert guard.code_violation("work/x.py", "p = '/data/secret2/a.py'\n", PRIVATE) == "", "兄弟前缀不误伤"
    assert guard.code_violation("work/x.py", code, []) == ""
    assert guard.code_violation("work/x.py", "p = '/data/secret/panel.parquet'\n", PRIVATE, DATA) == ""


def test_guard_decision_shapes_and_tools():
    env = {"QUANTMAN_PRIVATE_DIRS": "/data/secret", "QUANTMAN_PANEL": "/data/secret/panel.parquet"}
    no_private = {"QUANTMAN_PRIVATE_DIRS": ""}
    bad = guard.guard_decision("Bash", {"command": "grep -rn x /data"}, env)
    assert bad and bad["decision"] == "block" and "递归扫描" in bad["reason"]

    assert guard.guard_decision("Bash", {"command": "grep -rn x /data"}, no_private) is None
    assert guard.guard_decision("Read", {"file_path": "/data/secret/a.py"}, env) is None, \
        "Read 归引擎的精确路径规则管"
    assert guard.guard_decision("Write", {"file_path": "notes/n.md",
                                          "content": "see /data/secret"}, env) is None

    edit = guard.guard_decision("Edit", {"file_path": "work/a.py", "old_string": "/data/secret",
                                         "new_string": "x"}, env)
    assert edit and edit["decision"] == "block", "old_string 里的私有路径同样要拦"
    multi = guard.guard_decision("MultiEdit", {"file_path": "work/a.py", "new_string": "/data/secret"}, env)
    assert multi and multi["decision"] == "block"
    write = guard.guard_decision("Write", {"file_path": "work/x.py",
                                           "content": "p = '/data/secret/a.py'\n"}, env)
    assert write and write["decision"] == "block", "Write 的 content 正文要查"

    for tool, args in (("Bash", None), ("Bash", "not-a-dict"), ("Write", None),
                       ("UnknownTool", {"command": "grep -rn x /data"}),
                       ("Write", {"file_path": None, "content": None})):
        assert guard.guard_decision(tool, args, env) is None, (tool, args)


def test_relative_private_hits_lists_only_real_hits():
    assert guard.relative_private_hits(
        "cat /data/secret/a.py then /data/secret-old/b.py",
        ["/data/secret", "/data/other"]) == ["/data/secret"]
    assert guard.relative_private_hits("' /data/secret '", ["/data/secret"]) == ["/data/secret"]
    assert guard.relative_private_hits("hello", ["/data/secret"]) == []


def test_hook_reads_os_environ_and_never_crashes_on_sparse_payload(monkeypatch):
    monkeypatch.delenv(guard.PRIVATE_DIRS_ENV, raising=False)
    assert guard.hook({"tool": "Bash", "input": {"command": "grep -rn x /data/secret"}}) is None
    monkeypatch.setenv(guard.PRIVATE_DIRS_ENV, "/data/secret")
    hit = guard.hook({"tool": "Bash", "input": {"command": "grep -rn x /data/secret"}})
    assert hit and hit["decision"] == "block"
    assert guard.hook({}) is None
    assert guard.hook({"tool": "Bash"}) is None


def test_split_segments_literal():
    assert guard.split_segments("a && b || c | d; e\nf\r\ng") == \
        ["a", "b", "c", "d", "e", "f", "g"]
    assert guard.split_segments("   ") == []
