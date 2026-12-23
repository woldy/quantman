#!/bin/bash
# 镜像自带 finhack 的实测（部署方式二：不需要宿主上有 finhack 环境）。零 token（模型用 fake provider）。
#
#   A 完整镜像（Dockerfile 缺省目标 app），以镜像缺省用户在容器里跑，只读挂一个行情目录：
#     init（finhack 来自 /opt/fh）→ doctor 的 finhack 项 → finhack check → 真实回测走两条路径
#     （命令行透传 / 研究工具用的 fh.run_cli）→ 结果 pkl 读指标 → finhack 服务 + QuantMan 只读反代 →
#     没挂行情时只告警；外加守卫与 PATH 的两条反向检查
#   B 独立 finhack 镜像（docker build --target finhack）：首次启动自动建项目到卷 → /api/vendors 200 →
#     finhack --version → 只读挂行情后数据体检
#   C compose 一条命令路径：临时项目名 + 临时卷 + 临时端口 → docker compose up -d --build →
#     入口脚本自动用镜像里的 finhack 初始化 → 带访问令牌（容器里读 /data/var/server_token）经发布端口请求
#     /api/qm/health、/api/qm/finhack/vendors、/api/qm/finhack/backtests 200；不带令牌是 401 → down -v
#
# 用法（仓库根目录）：deploy/finhack-image-smoke.sh [完整镜像] [独立镜像] <行情目录>
#   镜像缺省 quantman:local 与 quantman-finhack:local（与两份 compose 文件同名）；行情目录必须给——行情在哪只有你自己知道，
#   脚本不猜任何机器上的位置。
#   C 段会按 compose.yaml 重新构建并覆盖 quantman:local 这个标签；引擎的源码包沿用 .env 里的 HELMOPC_SPEC。
# 退出码：0 = 全部通过。
set -u
cd "$(dirname "$0")/.." || exit 2
FULL=${1:-quantman:local}
STANDALONE=${2:-quantman-finhack:local}
MARKET=${3:?用法: deploy/finhack-image-smoke.sh [完整镜像] [独立镜像] <行情目录>（第三个参数给一个 finhack 行情目录）}
fail=0
section() { echo; echo "########## $*"; }

section "A 完整镜像 $FULL：容器内实测"
if ! docker image inspect "$FULL" >/dev/null 2>&1; then
  echo "没有镜像 $FULL：先 docker build -t $FULL .（第一个参数可换成别的标签）"
  exit 2
fi
if [ ! -d "$MARKET" ]; then
  echo "行情目录不存在：$MARKET（第三个参数给一个 finhack 行情目录）"
  exit 2
fi
LOG=/tmp/finhack-image-smoke-A.$$.log
docker run --rm --entrypoint sh \
  -v "$MARKET:/mnt/market:ro" \
  -v "$PWD/deploy/lib/finhack-image-smoke-in-container.sh:/check.sh:ro" \
  -e HELMOPC_PROVIDER=fake -e HELMOPC_API_KEY= -e HELMOPC_BASE_URL= -e HELMOPC_MODEL= \
  "$FULL" /check.sh > "$LOG" 2>&1
rcA=$?
cat "$LOG"
echo "A-exit=$rcA"
[ "$rcA" = 0 ] || fail=1

section "B 独立 finhack 镜像 $STANDALONE"
if ! docker image inspect "$STANDALONE" >/dev/null 2>&1; then
  echo "没有镜像 $STANDALONE：先 docker build --target finhack -t $STANDALONE ."
  fail=1
else
  NAME="fhimgsmoke${RANDOM}"
  VOL="fhimgsmoke${RANDOM}"
  docker run -d --name "$NAME" -v "$VOL:/data" "$STANDALONE" >/dev/null
  up=0
  for _ in $(seq 1 45); do
    if docker exec "$NAME" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/api/vendors', timeout=3)" >/dev/null 2>&1; then
      up=1
      break
    fi
    sleep 2
  done
  if [ "$up" = 1 ]; then echo "  ✓ 首次启动自动建项目，/api/vendors 200"; else echo "  ✗ 90 秒内 /api/vendors 没通"; fail=1; fi
  docker logs "$NAME" 2>&1 | head -n 14 | cut -c1-200 | sed 's/^/  日志｜/'
  docker exec "$NAME" sh -c 'id -un; ls -ld /data/finhack_project/.proj; command -v finhack' 2>&1 | sed 's/^/  /'
  docker exec "$NAME" finhack --version 2>&1 | sed 's/^/  /' || fail=1
  docker exec -w /data/finhack_project "$NAME" sh -c 'finhack check --target=data' > /tmp/finhack-image-smoke-B-nodata.$$.log 2>&1
  echo "  没有行情数据时 finhack check --target=data 退出码 $?（只记录，不断言）：$(tail -n 2 /tmp/finhack-image-smoke-B-nodata.$$.log | tr '\n' ' ' | cut -c1-200)"
  docker rm -f "$NAME" >/dev/null 2>&1
  docker volume rm "$VOL" >/dev/null 2>&1

  # 只读挂行情 → 在项目里挂接 → 数据体检应当通过
  NAME="fhimgsmoke${RANDOM}"
  VOL="fhimgsmoke${RANDOM}"
  docker run -d --name "$NAME" -v "$VOL:/data" -v "$MARKET:/mnt/market:ro" "$STANDALONE" >/dev/null
  sleep 12
  docker exec -w /data/finhack_project "$NAME" sh -c '[ -e data/market ] || ln -s /mnt/market data/market; finhack check --target=data' > /tmp/finhack-image-smoke-B-data.$$.log 2>&1
  rcB=$?
  tail -n 4 /tmp/finhack-image-smoke-B-data.$$.log | cut -c1-200 | sed 's/^/  /'
  if [ "$rcB" = 0 ]; then echo "  ✓ 只读挂行情后 finhack check --target=data 退出码 0"; else echo "  ✗ 退出码 $rcB"; fail=1; fi
  docker exec "$NAME" sh -c 'touch /mnt/market/.quantman-ro-probe' >/dev/null 2>&1 && { echo "  ✗ 行情挂载可写"; fail=1; } || echo "  ✓ 行情挂载只读"
  docker rm -f "$NAME" >/dev/null 2>&1
  docker volume rm "$VOL" >/dev/null 2>&1
fi

section "C compose 一条命令路径（临时项目名、临时卷、临时端口；会重建并覆盖 quantman:local）"
PROJ="qmfhsmoke${RANDOM}"
PORT=$(python3 -c "import socket; s=socket.socket(); s.bind(('127.0.0.1', 0)); print(s.getsockname()[1]); s.close()")
export HELMOPC_PROVIDER=fake HELMOPC_API_KEY= HELMOPC_BASE_URL= HELMOPC_MODEL= QUANTMAN_PORT="$PORT" QUANTMAN_BUILD_TARGET=app
CLOG=/tmp/finhack-image-smoke-C-$PROJ.log
if ! docker compose -p "$PROJ" up -d --build > "$CLOG" 2>&1; then
  echo "  ✗ docker compose up -d --build 失败："
  tail -n 30 "$CLOG" | cut -c1-220 | sed 's/^/  /'
  fail=1
else
  up=0
  # 宿主经发布端口的请求是「非回环来源」（经 Docker 网桥进来）：控制面要访问令牌，不带令牌是 401——此前这里不带令牌等 200，必红。
  # 令牌从容器里读（/data/var/server_token；serve 起来之后才有），只经环境变量 TOKEN 交给探针：不进命令行参数、不打印。
  TOKEN=""; export TOKEN
  for _ in $(seq 1 45); do
    code=$(python3 - "$PORT" <<'PY'
import os, sys, urllib.error, urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
req = urllib.request.Request(f"http://127.0.0.1:{sys.argv[1]}/api/qm/finhack/vendors")
if os.environ.get("TOKEN"):
    req.add_header("Authorization", "Bearer " + os.environ["TOKEN"])
try:
    with op.open(req, timeout=6) as r:
        print(r.status)
except urllib.error.HTTPError as e:
    print(e.code)
except OSError:
    print(0)
PY
)
    if [ "$code" = "200" ]; then up=1; break; fi
    [ -n "$TOKEN" ] || TOKEN=$(docker compose -p "$PROJ" exec -T quantman cat /data/var/server_token 2>/dev/null | tr -d '\n')
    sleep 2
  done
  if [ "$up" = 1 ]; then echo "  ✓ 入口脚本自动初始化并起 finhack 服务，带令牌 /api/qm/finhack/vendors 200"; else echo "  ✗ 90 秒内 /api/qm/finhack/vendors 没通（最后状态码 ${code:-无}）"; fail=1; fi
  for p in /api/qm/health /api/qm/finhack/vendors /api/qm/finhack/backtests; do
    out=$(python3 - "$PORT" "$p" <<'PY'
import os, sys, urllib.error, urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
req = urllib.request.Request(f"http://127.0.0.1:{sys.argv[1]}{sys.argv[2]}")
req.add_header("Authorization", "Bearer " + os.environ.get("TOKEN", ""))
try:
    with op.open(req, timeout=40) as r:
        print(r.status, len(r.read()))
except urllib.error.HTTPError as e:
    print(e.code, "HTTPError")
except OSError as e:
    print(0, repr(e)[:80])
PY
)
    echo "  带令牌 $p → $out"
    case "$out" in 200*) ;; *) fail=1 ;; esac
  done
  # 宿主这一侧核两件事：发布端口通不通（界面外壳不要令牌）、令牌门在不在（接口不带令牌必须 401）
  host=$(python3 - "$PORT" <<'PY'
import sys, urllib.error, urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def code(path):
    try:
        with op.open(f"http://127.0.0.1:{sys.argv[1]}{path}", timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0
print(code("/"), code("/api/qm/health"))
PY
)
  echo "  宿主经发布端口：/ → ${host% *}；不带令牌 /api/qm/health → ${host#* }（应为 401：非回环来源要令牌）"
  case "$host" in "200 401") echo "  ✓ 发布端口可达，接口对不带令牌的请求回 401" ;; *) echo "  ✗ 期望「/ 200、接口 401」，实际「$host」"; fail=1 ;; esac
  docker compose -p "$PROJ" logs --no-log-prefix quantman 2>&1 | grep -E "^\[quantman\]" | head -n 6 | cut -c1-200 | sed 's/^/  入口日志｜/'
  docker compose -p "$PROJ" exec -T quantman quantman doctor --json 2>/dev/null > /tmp/finhack-image-smoke-C-doctor.$$.json
  python3 - /tmp/finhack-image-smoke-C-doctor.$$.json <<'PY'
import json, sys
try:
    probes = {p["name"]: p for p in json.load(open(sys.argv[1]))}
except (OSError, ValueError):
    probes = {}
fh = probes.get("finhack") or {}
print(f"  compose 容器里 doctor 的 finhack 项：{fh.get('status', '缺失')} {str(fh.get('detail', ''))[:150]}")
raise SystemExit(0 if fh.get("status") == "ok" else 1)
PY
  [ $? = 0 ] && echo "  ✓ compose 容器里 doctor 的 finhack 项 ok" || { echo "  ✗ compose 容器里 doctor 的 finhack 项不是 ok"; fail=1; }
  docker compose -p "$PROJ" exec -T quantman sh -c 'command -v finhack; ls -d /data/finhack_project/.proj; readlink /data/finhack_project/data/market 2>/dev/null' 2>&1 | sed 's/^/  /'
  docker compose -p "$PROJ" down -v > /dev/null 2>&1
fi
rm -f "$CLOG"

echo
echo "finhack-image-smoke rc=$fail（A=$rcA）"
exit $fail
