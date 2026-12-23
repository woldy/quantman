#!/usr/bin/env python3
"""把仓库 docs/ 同步进站点（单一真源仍是 docs/）：vitepress build 之前跑。

- docs/<name>.md → site/docs/docs/<name>.md（站点「文档」区；首页是站点自己写的 index.md）；
- docs/en/<name>.md → site/docs/en/<name>.md（英文文档区：目前译了上手三篇；英文首页 index.md 是站点自己写的，不覆盖）；
- docs/assets/screenshots/* → site/docs/public/assets/screenshots/（文档里按站点根路径 /assets/… 引用）；
- docs/assets/recordings/ 里的 mp4 与封面 jpg → site/docs/public/assets/recordings/（GIF 只给 GitHub 看——GitHub 不内嵌 <video>，
  仓库里给的是 3 帧 / 秒的 GIF 动图——站点只用 mp4，不复制 .gif，站点里旧的 gif 一并清掉）；
  文档里的 <video> 在仓库里按相对路径写（assets/recordings/…），同步时改写成站点根路径 /assets/recordings/…；
  仓库里另给的「只给 GitHub 看」的 GIF 块（<!-- github-only --> … <!-- /github-only -->）站点上整段去掉；
- 文档里指向仓库其他文件的相对链接（../web/…、../quantman/…）改写成 GitHub 的固定链接（跟着 main）；
- 中文文档里互链的 .md 保持相对（同在 docs/ 下，vitepress 会解析成站内路由）；
  英文文档里指向中文文档的相对链接（../install.md）改成站点上的 ../docs/install.md。

用法：python3 site/scripts/sync-docs.py            # 在仓库任意位置执行均可
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
REPO = SITE.parent
DOCS = REPO / "docs"
DOCS_EN = DOCS / "en"
OUT = SITE / "docs" / "docs"
OUT_EN = SITE / "docs" / "en"
PUBLIC = SITE / "docs" / "public" / "assets"

# 「文档」区的顺序与标题（侧栏）；没列进来的文档也会被同步，但不上侧栏
NAV = [
    ("install.md", "安装"),
    ("faq.md", "常见问题"),
    ("troubleshooting.md", "按现象排错"),
    ("cli.md", "命令行参考"),
    ("llm.md", "模型端点"),
    ("tasks.md", "任务书与预算"),
    ("data.md", "数据与文件管理"),
    ("configuration.md", "配置参考"),
    ("api.md", "HTTP 接口参考"),
    ("deploy.md", "部署（Docker / 云主机）"),
    ("libraries.md", "开源金融工具与许可证"),
    ("multi-asset.md", "多品种研究"),
    ("custom-tools.md", "自定义工具"),
    ("mcp.md", "作为 MCP 服务"),
    ("bench.md", "研究基准"),
    ("compatibility.md", "兼容性"),
    ("finhack-environment.md", "finhack 环境"),
    ("tool-integration.md", "工具接入约定"),
    ("maintainers.md", "维护者指南"),
]
# 英文文档区的顺序与标题：docs/en 下每一篇都要在这里（tests/test_docs_consistency.py 会核对两边一致）
NAV_EN = [
    ("install.md", "Install and troubleshoot"),
    ("llm.md", "Model endpoint"),
    ("tasks.md", "Give it a task"),
]

LINK = re.compile(r"\]\((\.\./(?P<path>[^)#\s]+))(?P<frag>#[^)]*)?\)")
BLOB_BASE = "https://github.com/woldy/quantman/blob/main/"   # 指向仓库其他文件的相对链接改写到这里
GITHUB_ONLY = re.compile(r"<!-- github-only -->.*?<!-- /github-only -->\n*", re.S)   # 只给 GitHub 看的 GIF 块
ASSET = re.compile(r"""(src|poster|href)="(assets/)""")      # 录屏在仓库里按相对路径写，站点上在 public/ 下
# 录屏目录里不带去站点的后缀：GIF 是给 GitHub 看的降帧动图（3 帧 / 秒），站点内嵌的是原画质 mp4
RECORDING_SKIP = (".gif",)


def _for_site(raw: str) -> str:
    return ASSET.sub(r'\1="/\2', GITHUB_ONLY.sub("", raw))


def _github(m: re.Match) -> str:
    return f"]({BLOB_BASE}{m.group('path')}{m.group('frag') or ''})"


def sync_assets(src: Path, dst: Path, skip: tuple[str, ...] = ()) -> tuple[set[str], list[str]]:
    """把 src 里的文件复制到 dst（后缀在 skip 里的不复制），返回（复制了的文件名，清掉的旧文件名）。

    目标目录里源目录已经没有的文件删掉（改过文件名的旧录屏 / 旧截图、带上过站点的 gif）：文档不再引用，留着只会白占站点体积。
    """
    dst.mkdir(parents=True, exist_ok=True)
    names: set[str] = set()
    for f in src.iterdir():
        if f.is_file() and not f.name.endswith(skip):
            shutil.copy2(f, dst / f.name)
            names.add(f.name)
    stale = [f.name for f in dst.iterdir() if f.is_file() and f.name not in names]
    for name in stale:
        (dst / name).unlink()
    return names, stale


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    n = 0
    for md in sorted(DOCS.glob("*.md")):
        text = _for_site(LINK.sub(_github, md.read_text(encoding="utf-8")))
        (OUT / md.name).write_text(text, encoding="utf-8")
        n += 1

    # 英文文档区：先清掉上一次生成的页面（英文首页 index.md 是手写的，不动），再逐篇同步
    OUT_EN.mkdir(parents=True, exist_ok=True)
    for old in OUT_EN.glob("*.md"):
        if old.name != "index.md":
            old.unlink()
    n_en = 0

    def rewrite_en(m: re.Match) -> str:
        name = m.group("path")
        if (DOCS / name).is_file():          # 指向中文文档：站点上它们在 /docs/ 下
            return f"](../docs/{name}{m.group('frag') or ''})"
        return _github(m)

    for md in sorted(DOCS_EN.glob("*.md")):
        text = LINK.sub(rewrite_en, md.read_text(encoding="utf-8"))
        (OUT_EN / md.name).write_text(text, encoding="utf-8")
        n_en += 1
    missing = [name for name, _ in NAV if not (OUT / name).is_file()]
    missing += [f"en/{name}" for name, _ in NAV_EN if not (OUT_EN / name).is_file()]
    if missing:
        raise SystemExit(f"同步后缺文档：{missing}")
    counts = []
    for kind, skip in (("screenshots", ()), ("recordings", RECORDING_SKIP)):
        src = DOCS / "assets" / kind
        if not src.is_dir():
            continue
        names, stale = sync_assets(src, PUBLIC / kind, skip)
        counts.append(f"{kind} {len(names)} 个" + (f"（清掉旧文件 {len(stale)} 个）" if stale else ""))
    print(f"synced {n} docs → {OUT.relative_to(REPO)}，{n_en} 篇英文 → {OUT_EN.relative_to(REPO)}；"
          + "，".join(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
