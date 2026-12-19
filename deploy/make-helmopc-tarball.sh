#!/bin/sh
# 从本机 HelmOPC（曾用名 loadn）仓库导出指定提交的源码包，供镜像构建离线安装（不要在容器里 clone）。
# 用法：deploy/make-helmopc-tarball.sh [commit] <helmopc 仓库路径>
# 产物：deploy/helmopc/helmopc-<commit>.tar.gz（不入库）；随后在 .env 写：
#   HELMOPC_SPEC=helmopc[webui] @ file:///tmp/helmopc-src/helmopc-<commit>.tar.gz
# 说明：仓库里有一个指向开发机绝对路径的符号链接 vendor-refs，pip 解包会拒绝——
#       这里从归档里把它剔掉（不影响任何功能，它只是调研用的参考源码入口）；上游哪天删了它，这一步自动跳过。
#       仓库路径必须给——脚本不猜任何一台机器上的检出位置。
set -eu
commit="${1:-HEAD}"
repo="${2:?用法: deploy/make-helmopc-tarball.sh [commit] <helmopc 仓库路径>}"
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$here/helmopc"
short="$(git -C "$repo" rev-parse --short "$commit")"
out="$here/helmopc/helmopc-$short.tar.gz"
if [ -n "$(git -C "$repo" ls-tree "$commit" vendor-refs)" ]; then
  git -C "$repo" archive --format=tar --prefix=helmopc/ "$commit" \
    | tar --delete 'helmopc/vendor-refs' \
    | gzip -9 > "$out"
else
  git -C "$repo" archive --format=tar.gz --prefix=helmopc/ "$commit" > "$out"
fi
echo "已生成 $out"
echo "请在 .env 设置：HELMOPC_SPEC=helmopc[webui] @ file:///tmp/helmopc-src/helmopc-$short.tar.gz"
