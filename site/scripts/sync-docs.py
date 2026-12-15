#!/usr/bin/env python3
"""把仓库 docs/ 同步进站点（单一真源仍是 docs/）：vitepress build 之前跑。

- docs/<name>.md → site/docs/docs/<name>.md（站点「文档」区；首页是站点自己写的 index.md）；
- docs/assets/screenshots/* → site/docs/public/assets/screenshots/（文档里按站点根路径 /assets/… 引用）；
- 文档里指向仓库其他文件的相对链接（../web/…、../quantman/…）改写成 GitHub 的固定链接（跟着 main）；
- 文档里互链的 .md 保持相对（同在 docs/ 下，vitepress 会解析成站内路由）。

用法：python3 site/scripts/sync-docs.py            # 在仓库任意位置执行均可
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
REPO = SITE.parent
DOCS = REPO / "docs"
OUT = SITE / "docs" / "docs"
PUBLIC = SITE / "docs" / "public" / "assets"

# 「文档」区的顺序与标题（侧栏）；没列进来的文档也会被同步，但不上侧栏
NAV = [
    ("install.md", "安装"),
    ("llm.md", "模型端点"),
    ("tasks.md", "任务书与预算"),
    ("deploy.md", "部署（Docker / 云主机）"),
    ("libraries.md", "开源金融工具与许可证"),
    ("multi-asset.md", "多品种研究"),
    ("custom-tools.md", "自定义工具"),
    ("mcp.md", "作为 MCP 服务"),
    ("bench.md", "研究基准"),
    ("compatibility.md", "兼容性"),
    ("finhack-environment.md", "finhack 环境"),
    ("tool-integration.md", "工具接入约定"),
]

LINK = re.compile(r"\]\((\.\./(?P<path>[^)#\s]+))(?P<frag>#[^)]*)?\)")
BLOB_BASE = "https://github.com/woldy/quantman/blob/main/"   # 指向仓库其他文件的相对链接改写到这里


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    n = 0
    base = BLOB_BASE
    rewrite = lambda m: f"]({base}{m.group('path')}{m.group('frag') or ''})"   # noqa: E731
    for md in sorted(DOCS.glob("*.md")):
        text = md.read_text(encoding="utf-8")
        text = LINK.sub(rewrite, text)
        (OUT / md.name).write_text(text, encoding="utf-8")
        n += 1
    shots = DOCS / "assets" / "screenshots"
    if shots.is_dir():
        dst = PUBLIC / "screenshots"
        dst.mkdir(parents=True, exist_ok=True)
        for f in shots.iterdir():
            if f.is_file():
                shutil.copy2(f, dst / f.name)
    missing = [name for name, _ in NAV if not (OUT / name).is_file()]
    if missing:
        raise SystemExit(f"同步后缺文档：{missing}")
    print(f"synced {n} docs → {OUT.relative_to(REPO)}；截图 {len(list((PUBLIC / 'screenshots').glob('*')))} 张")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
