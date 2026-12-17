#!/usr/bin/env python3
"""生成首页用的静态徽章（shields.io 的 flat 样式），输出到 site/docs/public/badges/。

为什么要自己画：首页原来直接引用 img.shields.io 与 github.com 的徽章图片，这两处对中国大陆的访客
经常很慢或超时，徽章位置长时间空白，还拖住页面的 load 事件。静态 SVG 跟着站点一起发布，没有外部依赖。
CI 徽章不写死「passing」——那是会变的状态，写死就是撒谎；徽章链到 GitHub Actions 页面看实时结果。

用法: python3 site/scripts/make_badges.py        （改了徽章上的文字或颜色后重跑，产物入库）
"""
import os

from PIL import ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "docs", "public", "badges")
FONT = "Verdana"  # shields.io 用的就是它；没有时退到 DejaVu Sans（多数 Linux 发行版自带）
HEIGHT = 20
PAD = 5
LEFT_BG = "#555"


def release_version():
    """徽章上的版本跟着包元数据走（pyproject.toml 的 version）。改了版本号要重跑本脚本——
    tests/test_docs_consistency.py 会拿徽章里的文字和 pyproject 对。"""
    import re

    pyproject = os.path.join(HERE, "..", "..", "pyproject.toml")
    with open(pyproject, encoding="utf-8") as fh:
        m = re.search(r'^version\s*=\s*"([^"]+)"', fh.read(), re.M)
    if not m:
        raise SystemExit("pyproject.toml 里找不到 version")
    return "v" + m.group(1)


def badges():
    return [
        ("release", "release", release_version(), "#2ea44f"),
        ("license", "license", "GPL-3.0-or-later", "#007ec6"),
        ("python", "python", "3.11 | 3.12", "#007ec6"),
        ("status", "status", "pre-alpha", "#fe7d37"),
        ("ci", "CI", "GitHub Actions", "#2088ff"),
    ]


def font():
    for name in (FONT, "DejaVu Sans"):
        try:
            return ImageFont.truetype(name, 11)
        except OSError:
            continue
    raise SystemExit("找不到 Verdana / DejaVu Sans 字体，无法量字宽")


def segment_width(f, text):
    return round(f.getlength(text)) + 2 * PAD


def svg(uid, left, right, right_bg, f):
    lw, rw = segment_width(f, left), segment_width(f, right)
    w = lw + rw
    # shields 的画法：文字按 0.1 缩放画在 10 倍坐标系里（11px 字写作 110），带 1px 的暗色投影
    def text(x_center, s, length, shadow):
        y = 150 if shadow else 140
        extra = ' fill="#010101" fill-opacity=".3"' if shadow else ""
        return (f'    <text x="{x_center}" y="{y}"{extra} transform="scale(.1)" '
                f'textLength="{length * 10}">{s}</text>')
    lc, rc, ll, rl = (lw // 2) * 10, (lw + rw // 2) * 10, lw - 2 * PAD, rw - 2 * PAD
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{HEIGHT}" role="img" aria-label="{left}: {right}">
  <title>{left}: {right}</title>
  <clipPath id="r-{uid}"><rect width="{w}" height="{HEIGHT}" rx="3" fill="#fff"/></clipPath>
  <g clip-path="url(#r-{uid})">
    <rect width="{lw}" height="{HEIGHT}" fill="{LEFT_BG}"/>
    <rect x="{lw}" width="{rw}" height="{HEIGHT}" fill="{right_bg}"/>
  </g>
  <g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="110">
{text(lc, left, ll, True)}
{text(lc, left, ll, False)}
{text(rc, right, rl, True)}
{text(rc, right, rl, False)}
  </g>
</svg>
"""


def main():
    os.makedirs(OUT, exist_ok=True)
    f = font()
    for name, left, right, color in badges():
        path = os.path.join(OUT, f"{name}.svg")
        open(path, "w", encoding="utf-8").write(svg(name, left, right, color, f))
        print(f"{os.path.relpath(path, os.path.join(HERE, '..', '..'))}  {left} | {right}")


if __name__ == "__main__":
    main()
