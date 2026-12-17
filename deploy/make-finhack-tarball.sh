#!/bin/sh
# 从本机 finhack 仓库导出指定提交的源码包，供镜像构建安装（构建里不 clone，也不往 finhack 工作树写任何文件）。
#
# 用法：deploy/make-finhack-tarball.sh [commit|HEAD] <finhack 仓库路径>
# 产物：deploy/finhack/finhack-src.tar.gz 与 finhack-src.tar.gz.sha256（不入库）。
#       放好后 docker compose build 自动优先用它（缺省是从 GitHub 上钉住的公开提交下载源码包）。
# 说明：git archive 只读仓库对象——工作树里未提交的改动不会进包；要打包谁就先提交谁。
#       仓库路径必须给——脚本不猜任何一台机器上的检出位置。
set -eu
commit="${1:-HEAD}"
repo="${2:?用法: deploy/make-finhack-tarball.sh [commit|HEAD] <finhack 仓库路径>}"
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$here/finhack"
if [ ! -d "$repo/.git" ]; then
  echo "不是 git 仓库：$repo（第二个参数给 finhack 的仓库路径）" >&2
  exit 2
fi
full="$(git -C "$repo" rev-parse --verify "$commit^{commit}")"
out="$here/finhack/finhack-src.tar.gz"
git -C "$repo" archive --format=tar.gz --prefix=finhack-src/ "$full" > "$out.tmp"
mv "$out.tmp" "$out"
( cd "$here/finhack" && sha256sum finhack-src.tar.gz > finhack-src.tar.gz.sha256 )
echo "finhack $full"
git -C "$repo" log -1 --format='提交：%h %ci %s' "$full" | cut -c1-160
echo "源码包：$out（$(du -h "$out" | cut -f1)）"
pushed="$(git -C "$repo" branch -r --contains "$full" 2>/dev/null | tr -s ' \n' ' ')"
if [ -n "$pushed" ]; then
  echo "远端分支：$pushed"
else
  echo "远端分支：没有——这个提交还没推上去，别人按 Dockerfile 复现不了它（只能用你 docker save 的镜像）"
fi
echo "sha256：$(cut -d' ' -f1 "$here/finhack/finhack-src.tar.gz.sha256")"
