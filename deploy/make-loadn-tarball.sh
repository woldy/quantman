#!/bin/sh
# 从本机 loadn 仓库导出指定提交的源码包，供镜像构建离线安装（不要在容器里 clone）。
# 用法：deploy/make-loadn-tarball.sh [commit] <loadn 仓库路径>
# 产物：deploy/loadn/loadn-<commit>.tar.gz（不入库）；随后在 .env 写：
#   LOADN_SPEC=loadn[webui] @ file:///tmp/loadn-src/loadn-<commit>.tar.gz
# 说明：loadn 仓库里有一个指向开发机绝对路径的符号链接 vendor-refs，pip 解包会拒绝，
#       这里从归档里把它剔掉（不影响任何功能，它只是调研用的参考源码入口）。
#       仓库路径必须给——脚本不猜任何一台机器上的检出位置。
set -eu
commit="${1:-HEAD}"
repo="${2:?用法: deploy/make-loadn-tarball.sh [commit] <loadn 仓库路径>}"
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$here/loadn"
short="$(git -C "$repo" rev-parse --short "$commit")"
out="$here/loadn/loadn-$short.tar.gz"
git -C "$repo" archive --format=tar --prefix=loadn/ "$commit" \
  | tar --delete 'loadn/vendor-refs' \
  | gzip -9 > "$out"
echo "已生成 $out"
echo "请在 .env 设置：LOADN_SPEC=loadn[webui] @ file:///tmp/loadn-src/loadn-$short.tar.gz"
