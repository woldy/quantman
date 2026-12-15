#!/bin/sh
# 把官网（quantman.cn）的构建产物发布到服务器。
#
#   deploy/site/deploy.sh user@host [目标目录]
#
# 例：deploy/site/deploy.sh ubuntu@your-server
# 环境变量：
#   SKIP_BUILD=1   不重新构建，直接发布现成的 site/docs/.vitepress/dist
#   REMOTE_SUDO=1  服务器上的切换命令用 sudo -n 执行（目标目录不归登录用户所有时）
# 前提：本机有 Node 22 与 rsync；能 SSH 到目标机（Linux，有 sha256sum）。见 README.md 的「一次性准备」。
# 只动目标目录，不碰 nginx 配置与证书。
#
# 流程：构建 → 传到 <目标目录>.new → 在服务器上逐文件核对 sha256 → 当前版本换到 <目标目录>.prev →
# 新版本就位。校验不过或任何一步失败，都停在切换之前。切换之后上一版一直留在 .prev，回滚只需两个 mv。
set -eu

HOST=${1:?用法: deploy/site/deploy.sh user@host [目标目录]}
DEST=${2:-/var/www/quantman.cn}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DIST=$ROOT/site/docs/.vitepress/dist
SSH=${SSH:-ssh}

if [ "${SKIP_BUILD:-0}" != 1 ]; then
    (cd "$ROOT/site" && npm ci --no-audit --no-fund && npm run build)
fi
[ -f "$DIST/index.html" ] || { echo "构建产物缺失：$DIST/index.html（先构建：cd site && npm run build）" >&2; exit 1; }

# 清单按相对路径记 sha256；传完后在服务器上逐个核对，传输不完整就不会切换
MANIFEST=$(mktemp)
trap 'rm -f "$MANIFEST"' EXIT
(cd "$DIST" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) > "$MANIFEST"
COUNT=$(wc -l < "$MANIFEST" | tr -d ' ')

$SSH "$HOST" "mkdir -p '$DEST.new'"
rsync -az --delete -e "$SSH" "$DIST/" "$HOST:$DEST.new/"
rsync -az -e "$SSH" "$MANIFEST" "$HOST:$DEST.new/.manifest.sha256"

SUDO=""
[ "${REMOTE_SUDO:-0}" = 1 ] && SUDO="sudo -n "
$SSH "$HOST" "set -eu
    cd '$DEST.new' && sha256sum --quiet -c .manifest.sha256 && rm .manifest.sha256
    echo '服务器上 $COUNT 个文件与本地逐个一致'
    $SUDO rm -rf '$DEST.prev'
    if [ -e '$DEST' ]; then $SUDO mv '$DEST' '$DEST.prev'; fi
    $SUDO mv '$DEST.new' '$DEST'
    echo '已发布到 $DEST（上一版在 $DEST.prev）'"

echo "从外网核对（不要在服务器上 curl 自己的域名）："
echo "  curl -sI https://quantman.cn/ | head -1              # HTTP/2 200"
echo "  curl -s  https://quantman.cn/docs/install | head -1  # 文档页，不是首页"
echo "  curl -sI https://quantman.cn/no-such-page | head -1  # HTTP/2 404"
