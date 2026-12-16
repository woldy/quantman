#!/usr/bin/env python3
"""类型检查门（mypy 基线棘轮）：错误不许比基线多；修掉了就提示收紧基线。

为什么是棘轮而不是「必须零错误」：代码是逐步加上类型注解的，一次性修完一百多处会掩盖真正的行为改动。
基线按「文件 + 错误信息 + 错误码」记，**不带行号**——代码挪动位置不算新增错误；同一条错误多出一次才算。

基线在**装了全套可选依赖的开发环境**里生成（`pip install -e ".[dev,ci,lab,lab-quantlib,…]"`）。持续集成的
types 作业环境更小（只有 dev, ci），mypy 把没装的数值库当成 Any，报出来的错误只会少、不会多——所以
「只在开发环境出现」的错误本地拦，「只在最小环境出现」的错误（如 Optional 没判空就被下标）持续集成拦。
两边是同一把尺：哪一边都不许比基线多。

用法：
    python scripts/typecheck_gate.py             # 门禁：有新增错误 → 退出码 1
    python scripts/typecheck_gate.py --update    # 把当前结果写进基线（修掉了错误之后收紧用）
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASELINE = REPO / ".mypy-baseline.txt"
LINE = re.compile(r"^(?P<path>[^:\n]+):(?P<line>\d+): (?P<kind>error|note): (?P<msg>.*)$")


def run_mypy() -> tuple[int, list[str], str]:
    """在仓库根跑 mypy（配置见 pyproject 的 [tool.mypy]），返回 (退出码, 归一化后的错误键, 原始输出)。"""
    with tempfile.TemporaryDirectory(prefix="qm-mypy-") as cache:
        p = subprocess.run(
            [sys.executable, "-m", "mypy", "quantman", "--no-error-summary", "--cache-dir", cache],
            cwd=str(REPO), capture_output=True, text=True, check=False)
    if p.returncode not in (0, 1) or (p.returncode == 1 and "error:" not in p.stdout and p.stderr.strip()):
        # 2 = mypy 自己没跑起来（用法错误、配置读不了、缺依赖）：这不是「类型错误」，是门坏了
        print(f"mypy 没能正常运行（退出码 {p.returncode}）：")
        print((p.stderr or p.stdout)[-2000:])
        raise SystemExit(2)
    keys = []
    for line in p.stdout.splitlines():
        m = LINE.match(line)
        if m and m.group("kind") == "error":
            keys.append(f"{m.group('path')}: error: {m.group('msg')}")
    return p.returncode, keys, p.stdout


def diff(now: Counter, base: Counter) -> tuple[Counter, Counter]:
    """比基线多出来的 / 比基线修掉的（按多重集合比：同一条错误多出一次也算新增）。"""
    return now - base, base - now


def main(argv: list[str]) -> int:
    update = "--update" in argv
    rc, keys, raw = run_mypy()
    now = Counter(keys)
    if update:
        BASELINE.write_text(
            "# mypy 基线（scripts/typecheck_gate.py --update 生成，别手改）：只许减少，不许增加。\n"
            + "\n".join(sorted(now.elements())) + "\n", encoding="utf-8")
        print(f"基线已更新：{sum(now.values())} 条（{len(now)} 种）")
        return 0
    if not BASELINE.is_file():
        print(f"缺基线文件 {BASELINE.name}：先跑 python scripts/typecheck_gate.py --update")
        return 2
    base = Counter(line.strip() for line in BASELINE.read_text(encoding="utf-8").splitlines()
                   if line.strip() and not line.startswith("#"))
    new, fixed = diff(now, base)
    if new:
        print(f"类型检查：比基线多出 {sum(new.values())} 条错误（基线 {sum(base.values())} 条）——新代码不许带入新的类型错误。")
        for key, n in sorted(new.items()):
            print(f"  {'（×' + str(n) + '）' if n > 1 else ''}{key}")
        print("\n修掉它们，或者（确认是误报时）说明理由后跑 python scripts/typecheck_gate.py --update")
        return 1
    print(f"类型检查：{sum(now.values())} 条错误，没有比基线（{sum(base.values())} 条）多。")
    if fixed:
        print(f"修掉了 {sum(fixed.values())} 条：跑 python scripts/typecheck_gate.py --update 收紧基线")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
