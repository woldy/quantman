"""从当前开发环境的包清单生成 constraints.txt（CI 与开发环境的依赖约束）。

排除：pip / setuptools（由安装流程自己管理）、quantman 本身、以及任何带直接引用（@ file://…）的包——
约束文件只钉 PyPI 上拿得到的版本，否则在别的机器上装不出来。
用法：python make_constraints.py <freeze 文件> <输出文件>
"""
import sys
from pathlib import Path

SKIP = {"pip", "setuptools", "quantman"}
rows = []
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or "==" not in line or line.startswith(("-e ", "#")):
        continue
    name, version = line.split("==", 1)
    if "@ file://" in line or name.lower() in SKIP or name.lower().startswith("__editable__"):
        continue
    rows.append((name, version))
rows.sort(key=lambda kv: kv[0].lower())
head = """# 持续集成与开发环境的依赖约束（2026-12-16 生成自全量实测通过的环境：Python 3.12、HelmOPC 0.9.4）
#
# 这是给**本仓库的开发与 CI** 的：`pip install -c constraints.txt -e ".[dev,…]"`，保证两次安装解析出同一套依赖。
# 不是给用户的——用户 `pip install quantman` 只受 pyproject 里的版本区间约束，解析到的是区间内的最新版本；
# 「区间内的最新版本还过不过」由 .github/workflows/nightly.yml 每天不带约束装一遍来回答。
#
# 怎么更新：本地装好全套可选依赖并跑绿全量测试，然后
#   python -m pip list --format=freeze > /tmp/freeze.txt
#   python scripts/make_constraints.py /tmp/freeze.txt constraints.txt
# 再提交。升级单个包时只改对应的行，并在变更记录里写明原因。
"""
body = "\n".join(f"{n}=={v}" for n, v in rows)
Path(sys.argv[2]).write_text(head + body + "\n", encoding="utf-8")
print(f"{len(rows)} 条约束 → {sys.argv[2]}")
