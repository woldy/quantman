#!/usr/bin/env python3
"""生成首页用的静态徽章（shields.io 的 flat 样式），输出到 site/docs/public/badges/。

为什么要自己画：首页原来直接引用 img.shields.io 与 github.com 的徽章图片，这两处对中国大陆的访客
经常很慢或超时，徽章位置长时间空白，还拖住页面的 load 事件。静态 SVG 跟着站点一起发布，没有外部依赖。
CI 徽章不写死「passing」——那是会变的状态，写死就是撒谎；徽章链到 GitHub Actions 页面看实时结果。

用法: python3 site/scripts/make_badges.py [--font <DejaVuSans.ttf 的路径>] [--out <目录>]
     （改了徽章上的文字或颜色后重跑，产物入库）

量字宽只用 DejaVu Sans，而且只认文件路径——不按字体族名找：按名字找在各台机器上结果不同（开发机装了 Verdana
就用 Verdana，GitHub 的运行机两种都找不到），字宽一变五个徽章的 SVG 全部跟着变，发版时「这次提交只动了该动的文件」
就会拦下。只认路径，谁跑出来都一样。没有这个字体文件就装一份（Debian / Ubuntu：apt install fonts-dejavu-core），
或用 --font 指一份。
"""
import os

from PIL import ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "docs", "public", "badges")
FONT_FILES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",   # Debian / Ubuntu
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",            # Fedora
    "/usr/share/fonts/TTF/DejaVuSans.ttf",               # Arch
)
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


def font(path=""):
    """量字宽的字体：--font 指定的那一份，否则常见安装路径里的 DejaVu Sans。找不到就停，不换别的字体凑。"""
    for candidate in ([path] if path else list(FONT_FILES)):
        if os.path.isfile(candidate):
            return ImageFont.truetype(candidate, 11)
    raise SystemExit("找不到 DejaVu Sans（量徽章的字宽用）：apt install fonts-dejavu-core，"
                     "或用 --font 指一份 DejaVuSans.ttf 的路径")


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


def main(argv=None):
    import argparse

    p = argparse.ArgumentParser(description="生成首页用的静态徽章")
    p.add_argument("--font", default="", help="量字宽用的 DejaVuSans.ttf（缺省在常见安装路径里找）")
    p.add_argument("--out", default=OUT, help="输出目录（缺省 site/docs/public/badges）")
    a = p.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    f = font(a.font)
    for name, left, right, color in badges():
        path = os.path.join(a.out, f"{name}.svg")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(svg(name, left, right, color, f))
        shown = os.path.relpath(path, os.path.join(HERE, "..", "..")) if a.out == OUT else path
        print(f"{shown}  {left} | {right}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
