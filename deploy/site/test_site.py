#!/usr/bin/env python3
"""官网（quantman.cn）的两套断言，给本地和 CI 用；只依赖 Python 标准库。

    python3 deploy/site/test_site.py dist    # 构建产物：页面齐、没有死链、没有外链图片、没有某一台机器的路径
    python3 deploy/site/test_site.py nginx   # 站点配置：起一个独立的 nginx，对着产物逐项断言路由 / 404 / 缓存 / 压缩

都在仓库根目录执行。dist 需要 site/docs/.vitepress/dist 已经构建好（cd site && npm run build）；
nginx 需要机器上有 nginx（PATH 里的 nginx，或 /usr/local/nginx/sbin/nginx），没有就退出码 3 并说明。
"""
from __future__ import annotations

import gzip
import http.client
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DIST = REPO / "site" / "docs" / ".vitepress" / "dist"
CONF = REPO / "deploy" / "site" / "nginx-quantman.cn.conf"
ORIGIN = "https://quantman.cn"
ICP_NUMBER = "京ICP备2023035860号-7"
BADGES = ("release", "ci", "license", "python", "status")
# 不该出现在公开产物里的东西：某一台机器上的绝对路径。只认两种有明确含义的形态，清单里不写具体路径：
# - 用户目录里的用户名不是通用占位名（user / your-user / ubuntu）——多半是某台机器上的真实用户；
# - 数据盘或挂载点下跟着盘符别名（ssd / sata / nvme / nas / disk 加编号）——真实机器的硬件挂载点才会这么命名。
# 产品自己的约定与示例（/data/var/、/data/finhack_project/ 这类）不算；127.0.0.1 加端口是本机示例；
# 网址里带的 /data/ 之类不算（前面是域名里的字符）。
FORBIDDEN = (
    (re.compile(r"(?<![\w/.])/home/(?!user\b|your-user\b|ubuntu\b)[\w.-]+/"), "带真实用户名的用户目录"),
    (re.compile(r"(?<![\w/.])/(?:data|mnt)/(?:ssd|sata|nvme|nas|disk)[a-z0-9]*/"), "盘符别名下的路径"),
)
TEXT_EXT = (".html", ".js", ".css", ".json", ".xml", ".svg")

fails: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        fails.append(name)


# --------------------------------------------------------------------------- dist
class Refs(HTMLParser):
    """收集页面里的 src / href"""

    def __init__(self) -> None:
        super().__init__()
        self.src: list[str] = []
        self.href: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v for k, v in attrs if v is not None}
        if tag in ("img", "script") and a.get("src"):
            self.src.append(a["src"])
        if tag in ("a", "link") and a.get("href"):
            self.href.append(a["href"])


def to_file(dist: Path, url: str) -> Path | None:
    """站内地址 → 产物里的文件；找不到返回 None。与 nginx 的 try_files $uri $uri.html $uri/index.html 一致"""
    path = url.split("#", 1)[0].split("?", 1)[0]
    if not path.startswith("/"):
        return None  # 页内锚点或相对写法
    rel = path.lstrip("/")
    for cand in (dist / rel, dist / f"{rel}.html", dist / rel / "index.html"):
        if cand.is_file():
            return cand
    return None


def test_dist(dist: Path) -> None:
    print(f"== 产物断言：{dist}")
    for rel in ("index.html", "en/index.html", "404.html", "sitemap.xml", "logo.svg", "hashmap.json"):
        check(f"{rel} 存在", (dist / rel).is_file())
    for b in BADGES:
        p = dist / "badges" / f"{b}.svg"
        check(f"徽章 badges/{b}.svg 存在且是 SVG", p.is_file() and p.read_text(encoding="utf-8").lstrip().startswith("<svg"))

    for rel in ("index.html", "en/index.html"):
        html = (dist / rel).read_text(encoding="utf-8")
        check(f"{rel} 页脚有备案号与工信部的链接", ICP_NUMBER in html and "beian.miit.gov.cn" in html)
        check(f"{rel} 是中文/英文首页", "QuantMan" in html)
    # 404 页的正文是到浏览器里才渲染的，文案随站点数据打进了脚本模块：到所有脚本模块里找
    js = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (dist / "assets").rglob("*.js"))
    check("404 页文案是中文（站点数据里有「页面不存在」）", "页面不存在" in js and "回到首页" in js)
    check("搜索框文案是中文（「搜索文档」）", "搜索文档" in js)
    # 文档只有中文版：文档页上的语言切换不能指到不存在的 /en/docs/…
    stray = sorted(p.name for p in (dist / "docs").glob("*.html") if 'href="/en/docs/' in p.read_text(encoding="utf-8"))
    check("文档页的语言切换不指向不存在的 /en/docs/…", not stray, ", ".join(stray[:4]))

    # 文档区：docs/ 下每一篇都要有对应的页面
    docs_md = sorted(p for p in (REPO / "docs").glob("*.md"))
    missing = [p.name for p in docs_md if not (dist / "docs" / f"{p.stem}.html").is_file()]
    check(f"docs/ 的 {len(docs_md)} 篇文档都有页面", bool(docs_md) and not missing, ", ".join(missing))
    # 英文文档区（docs/en/，由 sync-docs.py 同步）：每一篇都有页面，语言标记是英文，带英文侧栏
    docs_en = sorted(p for p in (REPO / "docs" / "en").glob("*.md"))
    missing_en = [p.name for p in docs_en if not (dist / "en" / f"{p.stem}.html").is_file()]
    check(f"docs/en/ 的 {len(docs_en)} 篇英文文档都有页面", not missing_en, ", ".join(missing_en))
    for p in docs_en:
        html = (dist / "en" / f"{p.stem}.html").read_text(encoding="utf-8")
        check(f"en/{p.stem}.html 语言标记是英文、带英文侧栏", 'lang="en-US"' in html and "Install and troubleshoot" in html)
    # 英文文档里指向中文文档的链接要落到 /docs/ 下（不是站内不存在的 ../<名>）
    stray_en = sorted(p.name for p in (dist / "en").glob("*.html") if 'href="../' in p.read_text(encoding="utf-8"))
    check("英文文档页没有残留的相对上一级链接（../）", not stray_en, ", ".join(stray_en[:4]))

    # 站点地图
    locs = re.findall(r"<loc>([^<]+)</loc>", (dist / "sitemap.xml").read_text(encoding="utf-8"))
    bad = [u for u in locs if not u.startswith(f"{ORIGIN}/")]
    lost = [u for u in locs if to_file(dist, u[len(ORIGIN):] or "/") is None]
    check(f"站点地图 {len(locs)} 条，都以 {ORIGIN}/ 开头且各对应一个页面", bool(locs) and not bad and not lost,
          ", ".join((bad + lost)[:4]))

    # 没有死链、没有外链图片
    pages = sorted(dist.rglob("*.html"))
    dead: list[str] = []
    ext_imgs: list[str] = []
    n_refs = 0
    for page in pages:
        r = Refs()
        r.feed(page.read_text(encoding="utf-8"))
        for u in r.src:
            if u.startswith(("http://", "https://", "//")):
                ext_imgs.append(f"{page.relative_to(dist)} -> {u}")
        for u in r.href + r.src:
            if u.startswith("/") and not u.startswith("//") and u != "/":
                n_refs += 1
                if to_file(dist, u) is None:
                    dead.append(f"{page.relative_to(dist)} -> {u}")
    check(f"{len(pages)} 个页面里的 {n_refs} 处站内引用都能落到文件", not dead, "; ".join(dead[:5]))
    check("页面里没有外链图片（徽章与截图都随站点发布）", not ext_imgs, "; ".join(ext_imgs[:5]))

    # 不该出现的东西
    hits: list[str] = []
    for p in sorted(dist.rglob("*")):
        if p.is_file() and p.suffix in TEXT_EXT:
            text = p.read_text(encoding="utf-8", errors="replace")
            hits += [f"{p.relative_to(dist)} 含{label}（{m.group(0)}）" for pat, label in FORBIDDEN if (m := pat.search(text))]
    check("文本产物里没有某一台机器的绝对路径（数据盘 / 用户目录 / 挂载点）", not hits, "; ".join(hits[:5]))


# -------------------------------------------------------------------------- nginx
def find_nginx() -> str | None:
    return shutil.which("nginx") or ("/usr/local/nginx/sbin/nginx" if os.path.exists("/usr/local/nginx/sbin/nginx") else None)


def find_mime() -> str | None:
    for c in ("/etc/nginx/mime.types", "/usr/local/nginx/conf/mime.types"):
        if os.path.exists(c):
            return c
    return None


def get(port: int, path: str, gz: bool = False) -> tuple[int, dict, bytes]:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path, headers={"Accept-Encoding": "gzip"} if gz else {})
    r = c.getresponse()
    body = r.read()
    raw = r.getheaders()
    h: dict = {k.lower(): v for k, v in raw}
    h["_raw"] = raw
    c.close()
    return r.status, h, body


def all_of(h: dict, name: str) -> list[str]:
    return [v for k, v in h["_raw"] if k.lower() == name]


def title(body: bytes) -> str:
    m = re.search(rb"<title>([^<]*)", body)
    return m.group(1).decode() if m else ""


def run_block(ngx: str, mime: str, block: list[str], root: Path, run: Path) -> tuple[int, subprocess.Popen]:
    drop = ("listen [::]:443", "listen 443 ssl", "listen [::]:80", "listen 80;", "http2 on",
            "include snippets/tf-waf.conf", "ssl_certificate", "ssl_certificate_key",
            "include /etc/letsencrypt/options-ssl-nginx.conf", "ssl_dhparam",
            "access_log /", "error_log /", "error_log  /")  # 后三类与环境相关：日志路径
    kept = [ln for ln in block if not ln.strip().startswith(drop)]
    kept.insert(1, "    listen 127.0.0.1:PORT;")
    roots = [i for i, ln in enumerate(kept) if ln.strip().startswith("root ")]
    if len(roots) != 1:
        sys.exit(f"站点配置里 root 行命中 {len(roots)} 次（应为 1）")
    kept[roots[0]] = f"    root {root};"
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    conf = run / f"test-{port}.conf"
    conf.write_text(
        f"worker_processes 1;\npid {run}/nginx-{port}.pid;\nerror_log {run}/error-{port}.log warn;\n"
        f"events {{ worker_connections 128; }}\nhttp {{\n    include {mime};\n    default_type application/octet-stream;\n"
        f"    access_log off;\n    sendfile on;\n" + "\n".join(kept).replace("PORT", str(port)) + "\n}\n",
        encoding="utf-8",
    )
    t = subprocess.run([ngx, "-p", str(run) + "/", "-c", str(conf), "-t"], capture_output=True, text=True)
    if t.returncode != 0:
        sys.exit("nginx -t 没过：\n" + (t.stderr or t.stdout)[-1500:])
    proc = subprocess.Popen([ngx, "-p", str(run) + "/", "-c", str(conf), "-g", "daemon off;"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    return port, proc


def test_nginx(conf_path: Path, dist: Path) -> None:
    ngx, mime = find_nginx(), find_mime()
    if not ngx or not mime:
        print("没有找到 nginx（PATH 里的 nginx 或 /usr/local/nginx/sbin/nginx）——跳过站点配置的行为断言")
        sys.exit(3)
    print(f"== 站点配置断言：{conf_path.relative_to(REPO)}（{ngx}）")
    src = conf_path.read_text(encoding="utf-8").split("\n")
    starts = [i for i, ln in enumerate(src) if ln.startswith("server {")]
    if len(starts) != 2:
        sys.exit(f"站点配置里应有 80 与 443 两个 server 块，实际 {len(starts)} 个")
    run = Path(tempfile.mkdtemp(prefix="qm-site-test-"))
    # mkdtemp 建的目录是 700；以 root 起 nginx 时（比如 CI 的容器里）工作进程是另一个用户，进不去就全是 404
    os.chmod(run, 0o755)
    # 断言跑在产物的一份副本上：副本里多放一个超过压缩阈值的 JSON，验证 application/json 会被压缩
    # （产物自带的 hashmap.json 很小，低于 gzip_min_length，本来就不压缩）
    root = run / "dist"
    shutil.copytree(dist, root)
    big = root / "big-test.json"
    big.write_text("[" + ",".join(f'{{"k{i}":"v{i}"}}' for i in range(120)) + "]")
    big_len = big.stat().st_size
    style = sorted(p for p in (dist / "assets").glob("style.*.css"))[0]
    app = sorted(p for p in (dist / "assets").glob("app.*.js"))[0]
    style_len = style.stat().st_size
    try:
        for s in starts:
            e = next(i for i in range(s, len(src)) if src[i].startswith("}"))
            block = src[s:e + 1]
            full = any(ln.strip().startswith("listen 443") for ln in block)
            port, proc = run_block(ngx, mime, block, root, run)
            try:
                print(f"-- {'443（HTTPS）' if full else '80（签证书之前）'} 的 server 块")
                st, h, b = get(port, "/")
                check("/ → 200 首页", st == 200 and "QuantMan" in title(b), f"{st} {title(b)}")
                check("/ 页脚有备案号", ICP_NUMBER.encode() in b)
                st, h, b = get(port, "/en")
                check("/en → 200（目录索引）", st == 200 and "QuantMan" in title(b), str(st))
                st, h, b = get(port, "/docs/install")
                check("/docs/install → 200 文档页（cleanUrls，不是首页）", st == 200 and "安装与排错" in title(b), f"{st} {title(b)}")
                st, h, b = get(port, "/docs/install.html")
                check("/docs/install.html → 200", st == 200, str(st))
                for p in ("/no-such-page", "/docs/no-such-doc", "/docs"):
                    st, h, b = get(port, p)
                    check(f"{p} → 404 且是站点的 404 页", st == 404 and b"404" in b, str(st))
                st, h, b = get(port, "/assets/no-such-file.abc.js")
                check("/assets/ 下不存在的文件 → 404", st == 404, str(st))
                st, h, b = get(port, "/badges/ci.svg")
                check("/badges/ci.svg → 200 image/svg+xml", st == 200 and "svg" in h.get("content-type", ""), str(st))
                if not full:
                    continue
                st, h, b = get(port, "/.hidden-file")
                check("/.hidden → 403", st == 403, str(st))
                st, h, b = get(port, "/")
                check("/ 安全头", h.get("x-content-type-options") == "nosniff"
                      and h.get("referrer-policy") == "strict-origin-when-cross-origin")
                check("/ HTML 不带长缓存（没有 Cache-Control）", "cache-control" not in h, h.get("cache-control", ""))
                st, h, b = get(port, "/", gz=True)
                check("/ gzip 压缩", h.get("content-encoding") == "gzip" and b"QuantMan" in gzip.decompress(b))
                for name, path, want in (("带哈希的脚本", f"/assets/{app.name}", 31536000),
                                         ("带哈希的样式", f"/assets/{style.name}", 31536000),
                                         ("截图", "/assets/screenshots/overview.jpg", 600),
                                         ("logo.svg", "/logo.svg", 2592000),
                                         ("vp-icons.css", "/vp-icons.css", 2592000)):
                    st, h, b = get(port, path)
                    check(f"{name} → 200，max-age={want}，只有一个 Cache-Control",
                          st == 200 and all_of(h, "cache-control") == [f"max-age={want}"], str(all_of(h, "cache-control")))
                check("截图不被压缩", get(port, "/assets/screenshots/overview.jpg", gz=True)[1].get("content-encoding") is None)
                st, h, b = get(port, f"/assets/{style.name}", gz=True)
                check("样式表 gzip", st == 200 and h.get("content-encoding") == "gzip" and len(b) < style_len * 0.5,
                      f"{len(b)}B (原 {style_len}B)")
                st, h, b = get(port, "/sitemap.xml", gz=True)
                check("/sitemap.xml → 200 且 gzip", st == 200 and h.get("content-encoding") == "gzip", str(st))
                st, h, b = get(port, "/hashmap.json", gz=True)
                check("/hashmap.json → 200；很小，低于压缩阈值不压缩", st == 200 and h.get("content-encoding") is None)
                st, h, b = get(port, "/big-test.json", gz=True)
                check("超过阈值的 JSON → gzip", st == 200 and h.get("content-encoding") == "gzip" and len(b) < big_len * 0.5)
            finally:
                proc.terminate()
                proc.wait(timeout=10)
    finally:
        shutil.rmtree(run, ignore_errors=True)


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "dist":
        if not (DIST / "index.html").is_file():
            sys.exit(f"没有构建产物：{DIST}/index.html（先 cd site && npm run build）")
        test_dist(DIST)
    elif mode == "nginx":
        if not (DIST / "index.html").is_file():
            sys.exit(f"没有构建产物：{DIST}/index.html（先 cd site && npm run build）")
        test_nginx(CONF, DIST)
    else:
        sys.exit(__doc__)
    print("\n" + ("全部通过" if not fails else f"{len(fails)} 项失败：" + ", ".join(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
