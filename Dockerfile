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
# loadn 的白标缝（server.frontend_dist / loadn.webui.routers）自 v0.7.94 起随 PyPI 发布；
# 发版前用源码提交装：--build-arg LOADN_SPEC="loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@<commit>"
ARG LOADN_SPEC="loadn[webui]>=0.7.94"
# 从 git 提交安装时需要 git（python:slim 不带）；装完即卸，不留在最终层
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && pip install --no-cache-dir "$LOADN_SPEC" \
    && { apt-get purge -y git; apt-get autoremove -y; rm -rf /var/lib/apt/lists/*; }
WORKDIR /app
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY quantman/ quantman/
COPY packs/ packs/
RUN pip install --no-cache-dir --no-deps . \
    && useradd --create-home --uid 10001 quantman \
    && mkdir -p /data && chown quantman:quantman /data
COPY --from=web /src/dist /app/web/dist
COPY deploy/entrypoint.sh /usr/local/bin/quantman-entrypoint
RUN chmod 0755 /usr/local/bin/quantman-entrypoint
ENV QUANTMAN_HOME=/data \
    QUANTMAN_WEB_DIST=/app/web/dist
VOLUME ["/data"]
EXPOSE 8793
USER quantman
ENTRYPOINT ["quantman-entrypoint"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8793"]
