# syntax=docker/dockerfile:1.7
# QuantMan 镜像：Python 3.12 + 已构建的 dashboard；缺省目标另带一份装在独立环境里的 finhack。
#
# 三个构建目标：
#   app       （缺省）QuantMan + finhack——回测类任务与 finhack 页面开箱即用，不需要宿主上有 finhack 环境
#   app-slim  只有 QuantMan——镜像小一半以上；33 个任务里 30 个不需要 finhack，照常能跑
#   finhack   独立的 finhack 镜像（finhack + Python 3.12）：
#             docker build --target finhack -t quantman-finhack:<标签> .
#             docker compose -f deploy/finhack/compose.yaml up -d --build
#
# finhack 与 QuantMan 的依赖装在两套环境里互不相干（/opt/fh 是独立 venv）：QuantMan 一直把 finhack 当外部程序，
# 经命令行与 HTTP 调用、不 import 它（ARCHITECTURE.md「两条硬边界」）——打进镜像不改变这层关系。
# 许可：finhack 是 GPL-3.0 / 商业双授权；app 与 finhack 两个目标的镜像里都含 finhack，再分发这类镜像
# 即意味着再分发 finhack，须随附对应源码（见 NOTICE 与 docs/deploy.md「许可」）。

# ---------------------------------------------------------------- dashboard
FROM node:22-bookworm-slim AS web
WORKDIR /src
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---------------------------------------------------------------- finhack（独立镜像）
# finhack 的 PyPI 版本是 2024 年的旧包，不能 pip install finhack——只能从源码装；Python 须在 3.11.5–3.13 之间（锁文件要求）。
# 源码来源（deploy/finhack/fetch-source.py）：
#   1. 构建机上的本地源码包 deploy/finhack/finhack-src.tar.gz（deploy/make-finhack-tarball.sh <commit> 生成，不入库）；
#   2. 否则从 GitHub 上钉住的公开提交下载源码包（FINHACK_REF / FINHACK_URL 可改）。
FROM python:3.12-slim-bookworm AS finhack
ARG FINHACK_REF=71e16e1cd56717284c8b32ff9e9debed68f3ac48
ARG FINHACK_URL=https://codeload.github.com/FinHackCN/finhack/tar.gz/${FINHACK_REF}
# 构建换 PyPI 镜像：docker compose build --build-arg PIP_INDEX_URL=https://…/simple（不传时是空值，pip 照旧走默认源）
ARG PIP_INDEX_URL=""
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
# lightgbm 的原生扩展要系统库 libgomp.so.1，精简基础镜像里没有：pip 装得干干净净，import 才崩
# （2026-12-14 实测：数据体检与回测都不碰 lightgbm 所以一路绿，到 `finhack server run` 才报缺库）。
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY deploy/finhack/fetch-source.py /tmp/fetch-source.py
RUN --mount=type=bind,source=deploy/finhack,target=/fh-dist \
    python /tmp/fetch-source.py --dist /fh-dist --url "${FINHACK_URL}" --out /src
COPY deploy/finhack/check-imports.py /tmp/check-imports.py
COPY deploy/finhack/entrypoint.sh /usr/local/bin/finhack-entrypoint
# 依赖按 finhack 仓库的锁文件（requirements.txt）精确安装；finhack 本体非 editable 安装进 /opt/fh。
# pip 安装时已逐文件编译字节码；运行期是非 root 用户，site-packages 只读。
# 装完把每个发行版的顶层模块都 import 一遍（check-imports.py）：再缺什么系统库在构建时就失败，不留到运行期。
RUN chmod 0755 /usr/local/bin/finhack-entrypoint \
    && python -m venv /opt/fh \
    && /opt/fh/bin/pip install --no-cache-dir -r /src/finhack/requirements.txt \
    && /opt/fh/bin/pip install --no-cache-dir --no-deps /src/finhack \
    && /opt/fh/bin/python /tmp/check-imports.py \
    && useradd --create-home --uid 10001 finhack \
    && mkdir -p /data && chown finhack:finhack /data \
    && rm -rf /src /tmp/fetch-source.py /tmp/check-imports.py
ENV PATH=/opt/fh/bin:$PATH \
    FINHACK_PROJECT_DIR=/data/finhack_project \
    PYTHONUNBUFFERED=1
WORKDIR /data
VOLUME ["/data"]
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/api/vendors', timeout=3)"]
USER finhack
ENTRYPOINT ["finhack-entrypoint"]
CMD ["finhack", "server", "run", "port=5000"]

# ---------------------------------------------------------------- QuantMan（不带 finhack）
FROM python:3.12-slim-bookworm AS app-slim
# HelmOPC（曾用名 loadn，2026-12 更名）全系都带白标缝（server.frontend_dist / helmopc.webui.routers）、
# 完工自检修复与可配的 Task 子代理超时（--task-timeout）；>=0.9.4 是老装迁移过渡期修复之后的第一个版本。
#   缺省：HELMOPC_SPEC="helmopc[webui]>=0.9.4,<0.10"（从 PyPI 装；上界与 pyproject 的依赖声明同一口径）
#   构建网络到不了 PyPI 时用本地源码包：deploy/make-helmopc-tarball.sh <commit> 生成
#      deploy/helmopc/helmopc-<commit>.tar.gz，然后 .env 里写
#      HELMOPC_SPEC="helmopc[webui] @ file:///tmp/helmopc-src/helmopc-<commit>.tar.gz"
COPY deploy/helmopc/ /tmp/helmopc-src/
ARG HELMOPC_SPEC="helmopc[webui]>=0.9.4,<0.10"
# 构建换 PyPI 镜像：docker compose build --build-arg PIP_INDEX_URL=https://…/simple（不传时是空值，pip 照旧走默认源）
ARG PIP_INDEX_URL=""
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
# git 只在从 VCS 源装引擎时需要：装完即卸，不留在最终镜像
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && pip install --no-cache-dir "$HELMOPC_SPEC" \
    && apt-get purge -y --auto-remove git \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY quantman/ quantman/
# packs/ 已随包分发（quantman/packs），editable 安装后包内即可见；web/dist 仍在包外，由 QUANTMAN_WEB_DIST 指路
# 数值栈随镜像走（定价 / 资产定价 / 组合 / 波动率 / 期权 / 因子 / 绩效 / 指标）：[lab] 是 numpy 系，[lab-quantlib] 是
# Heston / 美式 / 债券日程；[lab-factor,lab-perf,lab-portfolio,lab-talib] 是独立裁判（alphalens / empyrical+quantstats /
# skfolio / TA-Lib），[open-data,open-data-yf] 是开源数据（akshare / yfinance）。裁判与数据源都是可选依赖，缺了如实报。
# TA-Lib 走预编译 wheel（自带 C 库）：linux x86_64 / macOS arm64 / Windows x86_64 的 cp312 都有；其它平台会退回源码编译而失败。
RUN pip install --no-cache-dir --no-deps -e . \
    && pip install --no-cache-dir ".[lab,lab-quantlib,lab-factor,lab-perf,lab-portfolio,lab-talib,open-data,open-data-yf]" \
    && python -c "import alphalens, empyrical, quantstats, skfolio, talib, yfinance, akshare, QuantLib, cvxpy, arch" \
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

# ---------------------------------------------------------------- QuantMan + finhack（缺省目标）
# 整套 finhack 环境（同一个基础镜像里的 venv，解释器路径一致）原样拷进来；不把 /opt/fh/bin 放进 PATH——
# 引擎也在这个容器里跑，裸 finhack 命令会绕开 `quantman finhack` 的守卫（collector / kline cache）。
# 调用层照旧：入口脚本首次启动 `quantman init --finhack-bin /opt/fh/bin/finhack` 写进数据根配置，
# 之后 doctor / 透传 / 研究工具都从配置读（doctor 另把 /opt/fh/bin/finhack 列为候选）。
FROM app-slim AS app
COPY --from=finhack /opt/fh /opt/fh
COPY --chown=quantman:quantman deploy/finhack/check-imports.py /tmp/check-imports.py
# COPY 只搬了 /opt/fh：finhack 阶段装进系统目录的 libgomp1（lightgbm 要用）不在这里，最终镜像里得再装一次
# （2026-12-14 实测：finhack 阶段的自检全绿，拷进来的镜像 `finhack server run` 照样崩——自检必须在发出去的那个镜像里跑）。
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
USER quantman
# 以运行用户、在最终镜像里再把 finhack 环境的每个顶层模块 import 一遍：缺系统库就地失败
RUN /opt/fh/bin/python /tmp/check-imports.py \
    && rm -f /tmp/check-imports.py
