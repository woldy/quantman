#!/usr/bin/env bash
# 构建可分发的 wheel：先构建 dashboard，再把它塞进包内（quantman/static），
# 这样 `pip install quantman-*.whl` 的人拿到的就是带界面的完整产品，而不是占位页。
#
#   ./scripts/build_wheel.sh            # 产物在 dist/
#   SKIP_WEB=1 ./scripts/build_wheel.sh # 跳过前端（只验证打包）
#
# 为什么需要它：pip 安装形态下包外没有 web/dist，`quantman init` 只能落占位页。
# Docker 镜像走另一条路（多阶段构建里 npm run build 后 COPY 进 /app/web/dist）。
set -euo pipefail

cd "$(dirname "$0")/.."

if [ "${SKIP_WEB:-0}" != "1" ]; then
  echo "==> 构建 dashboard"
  if [ ! -d web/node_modules ]; then
    (cd web && npm ci --no-audit --no-fund)
  fi
  (cd web && npm run lint && npm run build)
  echo "==> 把 web/dist 放进包内 quantman/static"
  rm -rf quantman/static
  cp -r web/dist quantman/static
  touch quantman/static/.gitignore
  echo '*' > quantman/static/.gitignore
fi

echo "==> 构建 wheel"
python -m pip wheel --no-deps -w dist .
ls -lh dist/*.whl
echo
echo "验包：wheel 里应含 quantman/packs/** 与 quantman/static/index.html"
python - <<'PY'
import glob, zipfile
w = sorted(glob.glob("dist/*.whl"))[-1]
names = zipfile.ZipFile(w).namelist()
packs = [n for n in names if "/packs/" in n]
print(f"{w}\n  packs 文件 {len(packs)} 个；static/index.html {'有' if 'quantman/static/index.html' in names else '无'}")
PY
