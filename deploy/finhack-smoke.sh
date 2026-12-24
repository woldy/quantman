#!/bin/bash
# 容器内 finhack 实测（部署方式一：宿主的 finhack 环境与源码树只读挂进 QuantMan 容器）。
#
# 跑什么：容器里建自建 finhack 项目 → quantman doctor → finhack check --target=data → 一次真实回测（买入持有
# 600036.SH，两个月）→ 起 finhack 自带 HTTP 服务 → QuantMan 的只读反代取到 vendors 与回测列表。
# 数据根用容器里的临时目录，容器退出即丢；三个挂载都是只读。零 token（模型用 fake provider，实际不调）。
#
# 用法（仓库根目录）：deploy/finhack-smoke.sh <finhack 环境目录> <行情目录>
#   两个参数都必填——不猜任何一台机器上的路径，也不假定 finhack 源码树里有现成的行情目录。环境目录是 conda 环境的目录
#   （如 /opt/conda/envs/finhack-dev）；行情目录是你自己的 finhack 格式行情目录（如 /path/to/your/market/data）；
#   源码目录从环境里的 finhack.egg-link 读出来（finhack 是 egg-link 可编辑安装，源码树必须挂在容器里的同一路径）。
# 退出码：0 = 全部通过。
set -u
cd "$(dirname "$0")/.." || exit 2
ENV_DIR=${1:?用法：deploy/finhack-smoke.sh <finhack 环境目录> <行情目录>（conda 环境的目录，如 /opt/conda/envs/finhack-dev）}
SRC_DIR=$(dirname "$(head -n1 "$ENV_DIR"/lib/python3*/site-packages/finhack.egg-link 2>/dev/null | head -n1)")
MARKET=${2:?用法：deploy/finhack-smoke.sh <finhack 环境目录> <行情目录>（第二个参数给你的 finhack 格式行情目录，如 /path/to/your/market/data）}
[ -x "$ENV_DIR/bin/finhack" ] || { echo "找不到 finhack：$ENV_DIR/bin/finhack（第一个参数给 conda 环境目录）"; exit 2; }
[ -d "$SRC_DIR" ] || { echo "读不到 finhack 源码目录（$ENV_DIR 里的 finhack.egg-link）：$SRC_DIR"; exit 2; }
[ -d "$MARKET" ] || { echo "行情目录不存在：$MARKET（第二个参数给你的 finhack 格式行情目录）"; exit 2; }
docker compose build >/dev/null 2>&1 || { echo "镜像构建失败：先看 docker compose build 的输出"; exit 2; }
# 挂进去的 conda 环境可能只有 root 能进（例如在 /root 下），所以这次实测以 root 跑
exec docker compose run --rm --no-deps -T --user root --entrypoint sh \
  -v "$ENV_DIR:$ENV_DIR:ro" -v "$SRC_DIR:$SRC_DIR:ro" -v "$MARKET:/mnt/market:ro" \
  -v "$PWD/deploy/lib/finhack-smoke-in-container.sh:/check.sh:ro" \
  -e FINHACK_ENV="$ENV_DIR" -e FINHACK_SRC="$SRC_DIR" -e HELMOPC_PROVIDER=fake \
  quantman /check.sh
