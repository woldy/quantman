#!/bin/sh
# 把官网（quantman.cn）的构建产物同步到服务器。
#
#   deploy/site/deploy.sh user@host [目标目录]
#
# 例：deploy/site/deploy.sh ubuntu@62.234.213.205
# 前提：本机有 Node 22 与 rsync；对目标机有 SSH 权限，且目标目录可写（见 README.md 的首次准备）。
# 只动目标目录里的文件（--delete 会移走服务器上多出来的旧产物），不碰 nginx 配置与证书。
set -eu

HOST=${1:?用法: deploy/site/deploy.sh user@host [目标目录]}
DEST=${2:-/var/www/quantman.cn}
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

cd "$ROOT/site"
npm ci --no-audit --no-fund
npm run build

DIST="$ROOT/site/docs/.vitepress/dist"
[ -f "$DIST/index.html" ] || { echo "构建产物缺失：$DIST/index.html" >&2; exit 1; }

# 先传到临时目录再原子切换，避免传到一半时访问到半截站点
rsync -az --delete "$DIST/" "$HOST:$DEST.new/"
ssh "$HOST" "rm -rf '$DEST.old' && mv '$DEST' '$DEST.old' 2>/dev/null; mv '$DEST.new' '$DEST' && rm -rf '$DEST.old'"
echo "已发布到 $HOST:$DEST —— 用外部视角核对：curl -sI https://quantman.cn/ | head -3"
