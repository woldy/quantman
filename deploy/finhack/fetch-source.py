#!/usr/bin/env python3
"""镜像构建时取 finhack 源码（构建早期运行，只用标准库）。

优先级：
  1. ``--dist`` 目录里的 ``finhack-src.tar.gz``（deploy/make-finhack-tarball.sh 在构建机上生成，不入库）；
  2. ``--url`` 指向的源码包（缺省是 GitHub codeload 上钉住的公开提交）。
同目录有 ``finhack-src.tar.gz.sha256`` 就核对，对不上直接失败——不装来路不明的包。

解包后把包里唯一的顶层目录（名字随来源不同：git archive 是 finhack-src/，codeload 是 finhack-<sha>/）
挪到 ``<--out>/finhack``，并打印版本与来源，让构建日志能对账。

用法：fetch-source.py --dist DIR --url URL --out DIR
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
import tarfile
import urllib.request
from typing import NoReturn

NAME = "finhack-src.tar.gz"


def _fail(msg: str) -> NoReturn:
    print(f"[finhack-source] {msg}", file=sys.stderr)
    raise SystemExit(1)


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify(path: str) -> None:
    side = path + ".sha256"
    if not os.path.isfile(side):
        return
    want = open(side, encoding="utf-8").read().split()[0].strip().lower()
    got = _sha256(path)
    if want != got:
        _fail(f"源码包校验和不符：{side} 期望 {want}，实际 {got}——重新生成，不要带着错包构建")
    print(f"[finhack-source] 校验和通过 {got}")


def _download(url: str, dest: str) -> None:
    # 构建网络直连（白名单）；需要代理时由 docker 的代理 build-arg 注入环境，这里不自己猜
    req = urllib.request.Request(url, headers={"User-Agent": "quantman-image-build"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, open(dest + ".part", "wb") as out:
            shutil.copyfileobj(resp, out, 1 << 20)
    except OSError as e:
        _fail(
            f"下载 finhack 源码包失败：{url}（{e}）。\n"
            "  三条路：① 在能访问 GitHub 的机器上构建；② 用 deploy/make-finhack-tarball.sh <commit> <仓库路径> 生成\n"
            "  本地源码包放到 deploy/finhack/；③ 在 .env 里写 QUANTMAN_BUILD_TARGET=app-slim，\n"
            "  构建不带 finhack 的镜像（33 个任务里 30 个照常能跑）。"
        )
    os.replace(dest + ".part", dest)


def _version(src: str) -> str:
    try:
        text = open(os.path.join(src, "finhack", "__init__.py"), encoding="utf-8").read()
    except OSError:
        return "?"
    m = re.search(r"^__version__\s*=\s*['\"]([^'\"]+)['\"]", text, re.M)
    return m.group(1) if m else "?"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", required=True, help="本地源码包所在目录（没有就下载）")
    ap.add_argument("--url", default="", help="源码包地址（codeload tar.gz）")
    ap.add_argument("--out", required=True, help="解包目录；源码落在 <out>/finhack")
    a = ap.parse_args()

    local = os.path.join(a.dist, NAME)
    tmp = os.path.join(a.out, "_dl")
    os.makedirs(tmp, exist_ok=True)
    if os.path.isfile(local):
        _verify(local)
        archive, origin = local, f"本地源码包 {local}"
    else:
        if not a.url:
            _fail(f"{a.dist} 里没有 {NAME}，也没给 --url")
        archive = os.path.join(tmp, NAME)
        _download(a.url, archive)
        origin = f"下载 {a.url}"
    size_mb = os.path.getsize(archive) / 1048576
    unpack = os.path.join(tmp, "unpacked")
    os.makedirs(unpack, exist_ok=True)
    try:
        with tarfile.open(archive, "r:gz") as tf:
            tf.extractall(unpack, filter="data")
    except (tarfile.TarError, OSError, ValueError) as e:
        _fail(f"源码包解不开：{archive}（{e!r}）")
    tops = [d for d in os.listdir(unpack) if os.path.isdir(os.path.join(unpack, d))]
    if len(tops) != 1 or not os.path.isfile(os.path.join(unpack, tops[0], "setup.py")):
        _fail(f"源码包里应当只有一个带 setup.py 的顶层目录，实际：{tops}")
    dest = os.path.join(a.out, "finhack")
    if os.path.exists(dest):
        shutil.rmtree(dest)
    shutil.move(os.path.join(unpack, tops[0]), dest)
    shutil.rmtree(tmp)
    print(f"[finhack-source] 来源：{origin}")
    print(f"[finhack-source] finhack {_version(dest)}，源码包 {size_mb:.1f} MB → {dest}")


if __name__ == "__main__":
    main()
