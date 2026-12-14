#!/bin/sh
# 独立 finhack 镜像的入口：数据卷里没有项目就先建一个，然后在项目目录里执行命令。
#
#   不带参数          finhack server run port=$FINHACK_PORT（自带 HTTP 接口与 /dashboard 页面）
#   带参数            在项目目录里执行：finhack check --target=data / finhack trader run … / sh
# 数据落在卷 /data：项目目录缺省 /data/finhack_project（FINHACK_PROJECT_DIR 可改）。
#   docker run -d -p 127.0.0.1:5000:5000 -v finhack-data:/data quantman-finhack:<标签>
#   docker run --rm quantman-finhack:<标签> finhack --version
#   docker run --rm -v /path/to/market:/mnt/market:ro quantman-finhack:<标签> finhack check --target=data
# 只想用命令行、不要自动建项目：设 FINHACK_AUTOCREATE=0。
set -eu
: "${FINHACK_PROJECT_DIR:=/data/finhack_project}"
: "${FINHACK_PORT:=5000}"
: "${FINHACK_AUTOCREATE:=1}"

if [ "$#" -eq 0 ]; then
  set -- finhack server run "port=$FINHACK_PORT"
fi

if [ ! -f "$FINHACK_PROJECT_DIR/.proj" ] && [ "$FINHACK_AUTOCREATE" = "1" ]; then
  if [ -e "$FINHACK_PROJECT_DIR" ]; then
    echo "[finhack] $FINHACK_PROJECT_DIR 已存在但不是 finhack 项目（缺 .proj）：自动建项目会失败，已停在这里。" >&2
    echo "[finhack] 挂进来的目录应当是空的或不挂；只想跑命令行就设 FINHACK_AUTOCREATE=0。" >&2
    exit 1
  fi
  if [ ! -w "$(dirname "$FINHACK_PROJECT_DIR")" ]; then
    echo "[finhack] $(dirname "$FINHACK_PROJECT_DIR") 不可写，建不了项目：把数据卷挂到 /data（见 deploy/finhack/compose.yaml），或设 FINHACK_AUTOCREATE=0。" >&2
    exit 1
  fi
  echo "[finhack] 首次启动：在 $FINHACK_PROJECT_DIR 新建项目"
  finhack project create -p "$FINHACK_PROJECT_DIR"
fi

if [ -f "$FINHACK_PROJECT_DIR/.proj" ]; then
  cd "$FINHACK_PROJECT_DIR"
fi
exec "$@"
