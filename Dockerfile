# QuantMan 镜像：Python 3.12 + 已构建的 dashboard。
# finhack 不在镜像里——它是外部程序（命令行 + 自带 HTTP 接口），用宿主上的环境或另建容器接入；
# 见 deploy/README.md。
# syntax=docker/dockerfile:1.7

FROM node:22-bookworm-slim AS web
WORKDIR /src
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS app
# loadn 的白标缝（server.frontend_dist / loadn.webui.routers）自 v0.7.94 起随 PyPI 发布。
# 发版前的两种装法（都不要在容器里 git clone——大仓库的部分克隆在构建网络里会断）：
#   a) 本地源码包：deploy/make-loadn-tarball.sh <commit> 生成 deploy/loadn/loadn-<commit>.tar.gz，然后
#      .env 里写 LOADN_SPEC="loadn[webui] @ file:///tmp/loadn-src/loadn-<commit>.tar.gz"
#   b) 已发布版本：LOADN_SPEC="loadn[webui]>=0.7.94"
COPY deploy/loadn/ /tmp/loadn-src/
ARG LOADN_SPEC="loadn[webui]>=0.7.94"
RUN pip install --no-cache-dir "$LOADN_SPEC"
WORKDIR /app
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY quantman/ quantman/
COPY packs/ packs/
# editable 安装：包外的 packs/ 与 web/dist 才找得到（QUANTMAN_PACKS / QUANTMAN_WEB_DIST 已在 ENV 指路）
RUN pip install --no-cache-dir --no-deps -e . \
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
