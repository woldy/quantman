#!/bin/sh
# QuantMan 容器入口：首次启动先建数据根，再交还给 quantman 命令行。
set -eu
if [ ! -f "$QUANTMAN_HOME/config.yaml" ]; then
  echo "[quantman] 首次启动：初始化数据根 $QUANTMAN_HOME"
  # shellcheck disable=SC2086  # INIT_FLAGS 允许带多个参数
  quantman init --skip-finhack ${QUANTMAN_INIT_FLAGS:-}
fi
exec quantman "$@"
