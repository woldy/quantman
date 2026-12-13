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
它们**自 loadn v0.7.94 起随 PyPI 发布**；但 v0.7.94 的完工自检有误判（交付齐全的任务被连续打回 8 次），所以镜像缺省把 loadn
钉在源码提交 `f447907` 上（= v0.7.94 + 该修复；`pip install "loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@f447907"`，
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

finhack 不在镜像里。两种方式：

1. **宿主环境只读挂进容器（已实测）**。三个挂载都必须落在**同一路径**上：
   - finhack 的 conda 环境（如 `/root/anaconda3/envs/finhack-dev`）——`finhack` 入口脚本的 shebang 是绝对路径，挪了就跑不起来；
   - finhack 源码树（环境里 `finhack.egg-link` 指向目录的上一级，如 `/mnt/ssd2/finhack-dev`）——包元数据在源码树里，路径不同会报「No package metadata」；
   - 行情目录挂到容器内的 `/mnt/market`。

   ```yaml
   # compose.yaml 的 quantman 服务里加：
   volumes:
     - /root/anaconda3/envs/finhack-dev:/root/anaconda3/envs/finhack-dev:ro
     - /mnt/ssd2/finhack-dev:/mnt/ssd2/finhack-dev:ro
     - /mnt/ssd2/finhack-dev/demo_project/data/market:/mnt/market:ro
   environment:
     QUANTMAN_INIT_FLAGS: --finhack-bin /root/anaconda3/envs/finhack-dev/bin/finhack --finhack-market /mnt/market
   ```

   首次启动时入口脚本用 `QUANTMAN_INIT_FLAGS` 初始化数据根（建自建 finhack 项目、只读挂接行情）；之后所有子命令
   （`doctor` / `finhack` 透传 / 研究任务）都从数据根的 `config.yaml` 读 finhack 路径，不必每次带 `--finhack-bin`。
   环境目录在 `/root` 下时容器要以 root 运行（`user: root`，或给那个目录遍历权限）——镜像缺省的 `quantman` 用户进不了 `/root`。

   一条命令实测（建项目 → 体检 → 数据体检 → 真实回测 → 自带 HTTP 服务 → dashboard 取数；零 token，数据根是容器里的临时目录）：

   ```bash
   deploy/finhack-smoke.sh            # 缺省读 /root/anaconda3/envs/finhack-dev；可传环境目录与行情目录
   ```

   实测记录（2026-12-12，Ubuntu 22.04 宿主 + Debian 12 容器）：finhack 0.0.3.dev2（Python 3.13.5）在容器里可运行；
   `finhack check --target=data` 退出码 0；买入持有 600036.SH 两个月的真实回测产出结果 pkl 与运行记录；
   容器内起 `finhack server run` 后，QuantMan 的只读反代 `/api/qm/finhack/vendors` 与 `/api/qm/finhack/backtests` 均 200；
   三个只读挂载都写不进去。

2. **独立 finhack 容器（未提供）**：另建一个镜像，从源码安装 finhack（Python 3.10–3.13），用同一网络提供命令行与
   HTTP 服务；QuantMan 容器里把 `finhack.bin` 指向 `docker exec` 包装脚本，或把回测类任务改为经 finhack 的 HTTP 接口触发。
   **本仓库尚未提供该镜像的构建文件，也未实测。**

## 备份与升级

- 数据都在命名卷里：`docker run --rm -v quantman_quantman-data:/data -v "$PWD":/backup alpine tar czf /backup/quantman-data.tgz -C /data .`
- 升级：`git pull && docker compose up -d --build`；回滚：切回旧镜像标签后 `docker compose up -d`。
