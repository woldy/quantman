#!/usr/bin/env python3
"""干净环境里装上 wheel，核对「装完就能用」：界面与工具包都在、init 不落占位页、任务库读得出来。

为什么要它：第一次净室就撞到过「装完是占位页」（包里没有前端构建产物）；发布流水线在打标签时对**真的 wheel**
跑一遍，比在 pyproject 里写一句 package-data 可靠。
只用给定的解释器与一个临时数据根，不碰仓库与任何现有数据根。

用法：python scripts/check_install.py <wheel 路径> <用于安装的 python（会另建一个 venv）>
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main(argv: list[str]) -> int:
    assert len(argv) >= 1, "用法：python scripts/check_install.py <wheel 路径> [用于建 venv 的 python]"
    wheel = Path(argv[0]).resolve()
    base_python = argv[1] if len(argv) > 1 else sys.executable
    expected_tasks = len(list((REPO / "quantman" / "packs" / "tasks").glob("*.md")))
    with tempfile.TemporaryDirectory(prefix="qm-install-") as tmp:
        tmp = Path(tmp)
        r0 = subprocess.run([base_python, "-m", "venv", str(tmp / "venv")], capture_output=True, text=True,
                            timeout=300, check=False)
        assert r0.returncode == 0, f"建不了 venv：{r0.stderr[-800:]}"
        py = str(tmp / "venv" / "bin" / "python")
        exe = str(tmp / "venv" / "bin" / "quantman")
        env = {"PATH": f"{tmp / 'venv' / 'bin'}:/usr/bin:/bin", "HOME": str(tmp / "home"), "LANG": "C.UTF-8",
               "PIP_DISABLE_PIP_VERSION_CHECK": "1"}

        def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
            return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=900, check=False, **kw)

        r = run([py, "-m", "pip", "install", "-q", str(wheel)])
        if r.returncode != 0:
            print("安装失败：", (r.stdout + r.stderr)[-1500:])
            return 1
        r = run([py, "-c",
                 "import importlib.resources as r, quantman\n"
                 "root = r.files('quantman')\n"
                 "assert (root / 'static' / 'index.html').is_file(), '包里没有界面构建产物（装完会是占位页）'\n"
                 "assert (root / 'packs' / 'tools.yaml').is_file(), '包里没有工具包'\n"
                 "print('wheel 内容：界面与工具包都在')"])
        print(r.stdout.strip() or r.stderr.strip()[-800:])
        if r.returncode != 0:
            return 1
        r = run([exe, "--version"])
        print(r.stdout.strip() or r.stderr.strip())
        if r.returncode != 0:
            return 1
        home = tmp / "data"
        r = run([exe, "init", "--home", str(home), "--skip-finhack"])
        print((r.stdout + r.stderr).strip()[:800])
        if r.returncode != 0:
            return 1
        # config.yaml 是 YAML：这里不引 PyYAML（跑在只装了构建工具的解释器下），只取 frontend_dist 那一行
        text = (home / "config.yaml").read_text(encoding="utf-8")
        m = (re.search(r'^\s*frontend_dist:\s*"([^"\n]+)"', text, re.M)
             or re.search(r"^\s*frontend_dist:\s*([^\s#]+)", text, re.M))     # 值后面可能跟着行内注释
        assert m, f"config.yaml 里没有 frontend_dist：\n{text[:400]}"
        dist = m.group(1).strip()
        assert "web_placeholder" not in dist, f"init 落了占位页：frontend_dist={dist}"
        assert (Path(dist) / "index.html").is_file(), f"frontend_dist 指向的目录里没有 index.html：{dist}"
        print(f"init：界面指向 {dist}")
        r = run([exe, "task", "list", "--home", str(home)])
        listed = sum(1 for line in r.stdout.splitlines() if line[:1] not in ("", " ") and "｜门禁：" in line)
        assert r.returncode == 0 and listed == expected_tasks, f"任务库应列出 {expected_tasks} 个，实际 {listed}"
        print(f"任务库：{listed} 个任务（与仓库 packs/ 一致）")
    print("干净环境安装检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
