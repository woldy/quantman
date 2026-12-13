# QuantMan 镜像：Python 3.12 + 已构建的 dashboard。
# finhack 不在镜像里——它是外部程序（命令行 + 自带 HTTP 接口），用宿主上的环境或另建容器接入；
# 见 docs/deploy.md。
# syntax=docker/dockerfile:1.7

FROM node:22-bookworm-slim AS web
WORKDIR /src
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS app
# loadn 的白标缝（server.frontend_dist / loadn.webui.routers）计划自 v0.7.94 起随 PyPI 发布；
# 发版前 PyPI 最新版（0.7.93）还没有这两条缝，所以缺省钉在含缝的源码提交上：
#   缺省：LOADN_SPEC="loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@f447907"（需要构建机能访问 github.com；
#         f447907 = v0.7.94 + 完工自检两类误判修复，发版后可换成 ">=0.7.95"）
#   a) 构建网络 clone 不稳时用本地源码包：deploy/make-loadn-tarball.sh <commit> 生成
#      deploy/loadn/loadn-<commit>.tar.gz，然后 .env 里写
#      LOADN_SPEC="loadn[webui] @ file:///tmp/loadn-src/loadn-<commit>.tar.gz"
#   b) 发版后：LOADN_SPEC="loadn[webui]>=0.7.94"
COPY deploy/loadn/ /tmp/loadn-src/
ARG LOADN_SPEC="loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@f447907"
# git 只在从 VCS 源装 loadn 时需要：装完即卸，不留在最终镜像
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && pip install --no-cache-dir "$LOADN_SPEC" \
    && apt-get purge -y --auto-remove git \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY quantman/ quantman/
COPY packs/ packs/
# editable 安装：包外的 packs/ 与 web/dist 才找得到（QUANTMAN_PACKS / QUANTMAN_WEB_DIST 已在 ENV 指路）
# 数值栈随镜像走（定价 / 资产定价 / 组合 / 波动率 / 期权）：[lab] 是 numpy 系，[lab-quantlib] 是 Heston / 美式 / 债券日程
RUN pip install --no-cache-dir --no-deps -e . \
    && pip install --no-cache-dir ".[lab,lab-quantlib]" \
    && useradd --create-home --uid 10001 quantman \
    && mkdir -p /data && chown quantman:quantman /data
COPY --from=web /src/dist /app/web/dist
COPY deploy/entrypoint.sh /usr/local/bin/quantman-entrypoint
RUN chmod 0755 /usr/local/bin/quantman-entrypoint
ENV QUANTMAN_HOME=/data \
    QUANTMAN_WEB_DIST=/app/web/dist \
    QUANTMAN_PACKS=/app/packs
VOLUME ["/data"]
EXPOSE 8793
USER quantman
ENTRYPOINT ["quantman-entrypoint"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8793"]
