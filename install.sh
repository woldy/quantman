#!/bin/sh
# QuantMan 一键安装（预构建镜像）：检查 docker → 在 ~/quantman 放 compose.yaml 与 .env → 问模型端点（有终端就问）→ 起服务。
#
#   curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh
#   sh install.sh --dir ~/quantman --image ghcr.io/woldy/quantman:latest --no-start
#
# 脚本只写 --dir 这一个目录（缺省 ~/quantman），不动别的地方；密钥只写进 .env（0600），不进命令行参数、不打印。
# 看完原文再跑。镜像自带 finhack（GPL-3.0 / 商业双授权），用之前请确认 finhack 的许可条款。
set -eu

DIR="$HOME/quantman"
IMAGE="ghcr.io/woldy/quantman:latest"
WITH_DEMO=0
START=1
while [ "$#" -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    --image) IMAGE="$2"; shift 2 ;;
    --with-demo) WITH_DEMO=1; shift ;;
    --no-start) START=0; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "不认识的参数：$1（--help 看用法）" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1;34m[quantman]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[quantman]\033[0m %s\n' "$*" >&2; exit 1; }
# 有没有终端可以问：stdin 就是终端，或者 /dev/tty 打得开（curl … | sh 这样管道进来时 stdin 是脚本本身，终端还在）。
have_tty() { [ -t 0 ] && return 0; ( : </dev/tty ) 2>/dev/null; }
key_missing() { grep -q '^HELMOPC_API_KEY=$' "$DIR/.env"; }
# 问模型端点：一律从 /dev/tty 读，不经 stdin（stdin 可能是管道，读它读不到人敲的字）。
ask_endpoint() {
  say "填模型端点（直接回车跳过，之后手改 $DIR/.env）"
  printf '  OpenAI 兼容地址 [https://api.deepseek.com/v1]: '; read -r base </dev/tty || true
  printf '  模型名 [deepseek-chat]: '; read -r model </dev/tty || true
  stty -echo </dev/tty 2>/dev/null || true       # 先关回显再出提示：提示出现后敲的字不会被终端回显
  printf '  密钥（输入不回显）: '; read -r key </dev/tty || true; stty echo </dev/tty 2>/dev/null || true; printf '\n'
}

command -v docker >/dev/null 2>&1 || die "没有 docker：先装 Docker Engine（https://docs.docker.com/engine/install/）"
docker compose version >/dev/null 2>&1 || die "没有 docker compose 插件：docker compose version 看一下"
docker info >/dev/null 2>&1 || die "docker 守护进程没在跑，或当前用户不在 docker 组"

say "安装到 $DIR（镜像 $IMAGE）"
mkdir -p "$DIR"
if [ -f "$DIR/.env" ]; then
  say "$DIR/.env 已存在：保留它，不覆盖"
else
  cat > "$DIR/.env" <<'ENV'
# QuantMan 部署环境变量（密钥只放这里，不要提交到任何仓库）
# 模型端点二选一：
#   OpenAI 兼容（GLM / DeepSeek / 通义 / Moonshot / OpenAI / Ollama / vLLM）
HELMOPC_PROVIDER=openai_compat
HELMOPC_BASE_URL=https://api.deepseek.com/v1
HELMOPC_API_KEY=
HELMOPC_MODEL=deepseek-chat
#   Anthropic 形态
# HELMOPC_PROVIDER=anthropic
# HELMOPC_BASE_URL=https://open.bigmodel.cn/api/anthropic
# HELMOPC_API_KEY=
# HELMOPC_MODEL=glm-5.4
# 宿主端口（8793 被占时改）
# QUANTMAN_PORT=8793
ENV
  chmod 600 "$DIR/.env"
fi

cat > "$DIR/compose.yaml" <<'YAML'
# 由 install.sh 生成。镜像说明、数据卷、行情挂载见 docs/deploy.md。
services:
  quantman:
    image: __IMAGE__
    restart: unless-stopped
    ports:
      - "127.0.0.1:${QUANTMAN_PORT:-8793}:8793"
    environment:
      QUANTMAN_HOME: /data
      # v0.1.0 的 .env 里写的是 LOADN_*：没写新名时沿用旧名（过渡期）
      HELMOPC_PROVIDER: ${HELMOPC_PROVIDER:-${LOADN_PROVIDER:-}}
      HELMOPC_BASE_URL: ${HELMOPC_BASE_URL:-${LOADN_BASE_URL:-}}
      HELMOPC_API_KEY: ${HELMOPC_API_KEY:-${LOADN_API_KEY:-}}
      HELMOPC_MODEL: ${HELMOPC_MODEL:-${LOADN_MODEL:-}}
      QUANTMAN_FINHACK_MARKET: ${QUANTMAN_FINHACK_MARKET:-/mnt/market}
      QUANTMAN_INIT_FLAGS: ${QUANTMAN_INIT_FLAGS:-}
      QUANTMAN_FINHACK_AUTOSTART: ${QUANTMAN_FINHACK_AUTOSTART:-1}
    volumes:
      - quantman-data:/data
      # 行情目录只读挂载（按需取消注释）
      # - /path/to/market:/mnt/market:ro

volumes:
  quantman-data:
YAML
sed -i "s|__IMAGE__|$IMAGE|" "$DIR/compose.yaml"

if [ "$START" = 1 ]; then
  if grep -q '^HELMOPC_API_KEY=$' "$DIR/.env" && have_tty; then
    ask_endpoint
    [ -n "${base:-}" ] && sed -i "s|^HELMOPC_BASE_URL=.*|HELMOPC_BASE_URL=$base|" "$DIR/.env"
    [ -n "${model:-}" ] && sed -i "s|^HELMOPC_MODEL=.*|HELMOPC_MODEL=$model|" "$DIR/.env"
    [ -n "${key:-}" ] && sed -i "s|^HELMOPC_API_KEY=$|HELMOPC_API_KEY=$key|" "$DIR/.env"
  fi
  say "拉镜像并启动（第一次要几分钟）"
  if docker pull "$IMAGE" >/dev/null 2>&1; then
    ( cd "$DIR" && docker compose up -d )
  else
    # 预构建镜像拉不到（还没发布 / 包仍是私有 / 到不了 ghcr.io）：退到源码构建，别让人卡在一句 pull 失败上
    say "预构建镜像拉不到（$IMAGE）——改为从源码构建：要 git，第一次约 10–20 分钟（模型端点沿用你刚填的 .env）"
    rm -rf "$DIR/src"
    git clone --depth 1 https://github.com/woldy/quantman.git "$DIR/src" || die "源码也拉不下来：检查能不能访问 github.com，或手动下载 zip 后 docker compose up -d --build"
    cp "$DIR/.env" "$DIR/src/.env"
    DIR="$DIR/src"
    ( cd "$DIR" && docker compose up -d --build )
  fi
  if [ "$WITH_DEMO" = 1 ]; then
    say "放示例数据（合成行情 + 三份示例研究）"
    ( cd "$DIR" && docker compose exec -T quantman quantman demo seed ) || say "示例数据没放上：之后执行 docker compose exec quantman quantman demo seed"
  fi
  say "体检（必需项四个 ✓ 才算装好）"
  ( cd "$DIR" && docker compose exec -T quantman quantman doctor ) || true
  # .env 里没写 QUANTMAN_PORT（缺省就是这样）时上面那条命令替换的结果是空串、`|| echo` 不触发——打印出「打开 http://127.0.0.1:」
  # （2026-12-24 终验复验 F5-deploy-maint-N1）；生成的 compose 用的是 ${QUANTMAN_PORT:-8793}，这里跟它同一个兜底
  port=$(grep -E '^QUANTMAN_PORT=' "$DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d "[:space:]")
  say "打开 http://127.0.0.1:${port:-8793}"
  say "远程访问要令牌：docker compose -f $DIR/compose.yaml exec quantman cat /data/var/server_token"
  if key_missing; then say "模型端点没填：编辑 $DIR/.env 填上 HELMOPC_API_KEY，再 docker compose up -d"; fi
else
  say "没有启动（--no-start）。启动：cd $DIR && docker compose up -d"
  if key_missing; then say "模型端点没填：编辑 $DIR/.env 填上 HELMOPC_API_KEY，再 docker compose up -d"; fi
fi
