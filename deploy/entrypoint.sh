#!/bin/sh
# QuantMan 容器入口：首次启动先建数据根，再交还给 quantman 命令行。
#
# - 给了 QUANTMAN_INIT_FLAGS 就照它来（例如挂了宿主 finhack 环境时建自建 finhack 项目、只读挂接行情）；
#   没给时：镜像自带 finhack（完整镜像，装在独立环境 /opt/fh）就用它建自建项目；精简镜像没有 finhack，
#   用 --skip-finhack。
# - 行情目录只读挂进容器时（缺省挂在 /mnt/market，可用 QUANTMAN_FINHACK_MARKET 改）首次启动一并挂接；
#   没挂就只告警，任务照常起（30 个任务里 27 个不需要 finhack）。
# - 数据根里有自建 finhack 项目时，顺带在后台起它的只读 HTTP 服务——回测 / 因子 / 数据源页面的数据来源。
#   不需要（另起了独立服务）就设 QUANTMAN_FINHACK_AUTOSTART=0。
set -eu

# 镜像自带的 finhack（Dockerfile 的 finhack 阶段装的，完整镜像才有）
IMAGE_FINHACK="${QUANTMAN_IMAGE_FINHACK:-/opt/fh/bin/finhack}"

if [ ! -f "$QUANTMAN_HOME/config.yaml" ]; then
  echo "[quantman] 首次启动：初始化数据根 $QUANTMAN_HOME"
  if [ -n "${QUANTMAN_INIT_FLAGS:-}" ]; then
    # shellcheck disable=SC2086  # INIT_FLAGS 允许带多个参数
    quantman init ${QUANTMAN_INIT_FLAGS}
  elif [ -x "$IMAGE_FINHACK" ]; then
    echo "[quantman] 镜像自带 finhack：$IMAGE_FINHACK（行情目录 ${QUANTMAN_FINHACK_MARKET:-/mnt/market}，没挂就只告警）"
    quantman init --finhack-bin "$IMAGE_FINHACK" --finhack-market "${QUANTMAN_FINHACK_MARKET:-/mnt/market}"
  else
    quantman init --skip-finhack
  fi
fi

if [ "${QUANTMAN_FINHACK_AUTOSTART:-1}" != "0" ] && [ -f "$QUANTMAN_HOME/finhack_project/.proj" ]; then
  FB=$(python -c 'import sys, yaml; print(((yaml.safe_load(open(sys.argv[1])) or {}).get("quantman") or {}).get("finhack_bin") or "")' \
       "$QUANTMAN_HOME/config.yaml" 2>/dev/null || true)
  if [ -n "$FB" ] && [ -x "$FB" ]; then
    PORT=$(python -c 'import sys, yaml; from urllib.parse import urlsplit; u = ((yaml.safe_load(open(sys.argv[1])) or {}).get("quantman") or {}).get("finhack_server") or ""; print(urlsplit(u).port or 5000)' \
          "$QUANTMAN_HOME/config.yaml" 2>/dev/null || echo 5000)
    mkdir -p "$QUANTMAN_HOME/var"
    ( cd "$QUANTMAN_HOME/finhack_project" && PYTHONDONTWRITEBYTECODE=1 FINHACK_CACHE_TYPE=file \
        nohup "$FB" server run "port=$PORT" > "$QUANTMAN_HOME/var/finhack-server.log" 2>&1 < /dev/null & )
    echo "[quantman] finhack HTTP 服务在后台启动（端口 $PORT）：日志 $QUANTMAN_HOME/var/finhack-server.log"
    # 等它就绪（最多 20 秒）：dashboard 的回测 / 因子 / 数据源页面一打开就有数据
    python - "$PORT" <<'PY' || echo "[quantman] finhack HTTP 服务 20 秒内未就绪（页面会先显示不可达，稍后自动恢复）"
import sys, time, urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(40):
    try:
        with op.open(f"http://127.0.0.1:{sys.argv[1]}/api/vendors", timeout=2) as r:
            raise SystemExit(0 if r.status == 200 else 1)
    except OSError:
        time.sleep(0.5)
raise SystemExit(1)
PY
  fi
fi

exec quantman "$@"
