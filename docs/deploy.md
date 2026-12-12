# 部署：Docker Compose

QuantMan 独立部署，一条命令起服务。镜像里有 Python 3.12、loadn、QuantMan 与已构建的 dashboard；
**finhack 不在镜像里**——它是外部程序（命令行 + 自带 HTTP 接口），见下文「接入 finhack」。

## 起服务

```bash
cp .env.example .env            # 填模型端点（密钥只放 .env，不进仓库）
docker compose up -d --build
# 打开 http://127.0.0.1:8793
docker compose logs -f quantman
```

- 数据落在命名卷 `quantman-data`（容器内 `/data`）：`config.yaml`、会话库、引擎数据根、自建 finhack 项目。
- 首次启动时入口脚本自动执行 `quantman init --skip-finhack`（已有 `config.yaml` 则跳过）。
- 端口默认只绑本机（`127.0.0.1:8793`）。对外服务请自行加反向代理与 HTTPS。

### loadn 的版本

QuantMan 依赖 loadn 的两条白标缝（`server.frontend_dist`、entry point 组 `loadn.webui.routers`）。
它们**计划自 loadn v0.7.94 起随 PyPI 发布**；发版前 PyPI 最新版（0.7.93）还没有这两条缝，所以镜像缺省把 loadn
钉在含缝的源码提交 `2b585c8` 上（`pip install "loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@2b585c8"`，
构建机需要能访问 github.com）。

构建网络里 clone 不稳时，改用本地产出的源码包（不要反复重试 clone）：

```bash
deploy/make-loadn-tarball.sh <commit>            # 生成 deploy/loadn/loadn-<commit>.tar.gz（不入库）
# 在 .env 里写（脚本会打印这一行）：
#   LOADN_SPEC=loadn[webui] @ file:///tmp/loadn-src/loadn-<commit>.tar.gz
docker compose up -d --build
```

发版后在 `.env` 里写 `LOADN_SPEC=loadn[webui]>=0.7.94` 即可改用 PyPI 版本。

### 远程访问

容器内服务监听 `0.0.0.0`，loadn 对非回环地址强制要求访问令牌：

```bash
docker compose exec quantman cat /data/var/server_token
```

浏览器首次打开时在左侧栏填入令牌（只存浏览器本地）。用域名或 IP 访问还要把它加进
`/data/config.yaml` 的 `server.extra_hosts`（防 DNS 重绑定），改完重启容器。

## 接入 finhack

两种方式，任选其一：

1. **宿主环境（最省事）**：`docker compose run --rm -v /root/anaconda3/envs/finhack-dev:/opt/finhack:ro quantman quantman doctor --finhack-bin /opt/finhack/bin/finhack`
   ——仅当宿主与容器的基础环境兼容（glibc、Python 版本一致）时可行；回测所需行情目录按 `compose.yaml`
   里的注释只读挂载，并在 `config.yaml` 的 `quantman.finhack_market_readonly` 写容器内路径。
2. **独立 finhack 容器（推荐用于生产）**：另建一个镜像，从源码安装 finhack（Python 3.10–3.13），
   用同一网络提供命令行与 HTTP 服务；QuantMan 容器里把 `finhack.bin` 指向 `docker exec` 包装脚本，
   或把回测类任务改为经 finhack 的 HTTP 接口触发。**本仓库尚未提供该镜像的构建文件，也未实测。**

> 实测记录：本机的 `docker compose up` 验证结果见项目交付物里的验收记录；未验证的部分在那里如实标注。

## 备份与升级

- 数据都在命名卷里：`docker run --rm -v quantman_quantman-data:/data -v "$PWD":/backup alpine tar czf /backup/quantman-data.tgz -C /data .`
- 升级：`git pull && docker compose up -d --build`；回滚：切回旧镜像标签后 `docker compose up -d`。
