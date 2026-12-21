#!/bin/sh
# 线上目录的主分支动了之后重启服务并核对健康。由 .git/hooks/post-merge 调用，也可以手工跑。
#
#   deploy/restart-online.sh            # 重启 + 核对（45 秒内健康接口不回 200 就报错退出，不自动回滚）
#   deploy/restart-online.sh --dry-run  # 只说不做
#
# 只在线上目录里动手：当前检出必须就是 quantman.service 的工作目录，且在 main 上。别的检出（测试工作树、
# 别的机器上的克隆）跑它只会说一句「不是线上目录」然后退出 0。
# 健康检查带访问令牌：令牌文件 0600，只经 curl 的 @头文件读入——不进命令行参数、不打印。
set -u

UNIT=${QUANTMAN_UNIT:-quantman.service}
PORT=${QUANTMAN_PORT:-8793}
DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

say() { printf '[restart-online] %s\n' "$*"; }

top=$(git rev-parse --show-toplevel 2>/dev/null) || { say "不在 git 检出里"; exit 0; }
branch=$(git symbolic-ref --short HEAD 2>/dev/null)
[ "$branch" = "main" ] || { say "当前在 ${branch:-游离头} 上，不是 main：不动服务"; exit 0; }
workdir=$(systemctl show -p WorkingDirectory --value "$UNIT" 2>/dev/null)
if [ -z "$workdir" ] || [ "$(cd "$workdir" 2>/dev/null && pwd -P)" != "$(cd "$top" && pwd -P)" ]; then
    say "这个检出不是 $UNIT 的工作目录（${workdir:-查不到单元}）：不动服务"
    exit 0
fi
active=$(systemctl is-active "$UNIT" 2>/dev/null)
[ "$active" = "active" ] || { say "$UNIT 现在是 $active：不重启（起停由人来定）"; exit 0; }
at=$(git rev-parse --short HEAD)
token_file=${QUANTMAN_SERVER_TOKEN:-"$HOME/.quantman/var/server_token"}
if [ ! -r "$token_file" ]; then
    say "读不到访问令牌文件 $token_file：不重启（重启之后没法核对健康）"
    exit 1
fi
if [ "$DRY" = 1 ]; then
    say "（预演）会在 $at 上重启 $UNIT，再核对 127.0.0.1:$PORT 的健康接口"
    exit 0
fi

if [ "$(id -u)" = 0 ]; then
    systemctl restart "$UNIT"
else
    sudo -n systemctl restart "$UNIT"
fi || { say "重启命令失败（需要 root 或免密 sudo）"; exit 1; }

hdr=$(mktemp) || exit 1
chmod 600 "$hdr"
trap 'rm -f "$hdr"' EXIT INT TERM
printf 'Authorization: Bearer %s\n' "$(cat "$token_file")" > "$hdr"
code=000
i=0
while [ "$i" -lt 45 ]; do
    code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 3 -H @"$hdr" "http://127.0.0.1:$PORT/api/qm/health")
    [ "$code" = "200" ] && break
    i=$((i + 1))
    sleep 1
done
rm -f "$hdr"
trap - EXIT INT TERM
if [ "$code" != "200" ]; then
    say "重启后 45 秒内健康接口没有回 200（最后一次是 $code）。看日志：journalctl -u $UNIT -n 80 --no-pager"
    say "要回到重启前的代码：git checkout -B main $at 之后把 $UNIT 再重启一次。本脚本不自动回滚。"
    exit 1
fi
say "$UNIT 已在 $at 上重启，健康接口 200（约 ${i} 秒）。"
