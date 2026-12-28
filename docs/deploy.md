# 部署：Docker Compose

QuantMan 独立部署，一条命令起服务。**缺省镜像（`app`）里有 Python 3.12、HelmOPC（曾用名 loadn）、QuantMan、已构建的 dashboard，
以及一份装在独立环境（`/opt/fh`）里的 finhack**——回测类任务与 finhack 页面开箱即用，不需要宿主上另装 finhack。
不想要 finhack 就构建精简镜像（`app-slim`）。构建与运行期实测见文末「实测记录」。

## 起服务

```bash
cp .env.example .env            # 填模型端点（密钥只放 .env，不进仓库）
docker compose up -d --build
# 打开 http://127.0.0.1:8793
docker compose logs -f quantman
```

- 数据落在命名卷 `quantman-data`（容器内 `/data`）：`config.yaml`、会话库、引擎数据根、自建 finhack 项目。
- **在本机打开 `http://127.0.0.1:8793` 也要先填访问令牌**：请求经 Docker 网桥进来，来源不算回环，控制面对它一律要令牌
  （不带令牌的接口请求回 401，界面提示「需要访问令牌」）。界面里提示的 `cat ~/.quantman/var/server_token` 在 Docker 部署下用不上——
  数据根在命名卷里，宿主上没有这个文件。取令牌填进左侧栏：

  ```bash
  docker compose exec quantman cat /data/var/server_token
  ```
- 首次启动时入口脚本初始化数据根（已有 `config.yaml` 则跳过），之后交还给 `quantman serve`。
- 端口默认只绑本机（`127.0.0.1:8793`，宿主端口被占就在 `.env` 里改 `QUANTMAN_PORT`）。对外服务请自行加反向代理与 HTTPS。
- **构建机需要能访问 GitHub 与 PyPI**（HelmOPC 从 PyPI 装、finhack 从上游取源码包）；到不了 GitHub 时两者都有本地源码包这条路
  （见下文「源码从哪来」）。

### 首次启动做了什么

入口脚本（`deploy/entrypoint.sh`）在数据根还没有 `config.yaml` 时，按这个顺序选一种初始化方式：

1. 给了 `QUANTMAN_INIT_FLAGS`：照它来（接入宿主 finhack 环境、或任何你想要的 `quantman init` 参数）。
2. 镜像自带 finhack（完整镜像）：`quantman init --finhack-bin /opt/fh/bin/finhack --finhack-market $QUANTMAN_FINHACK_MARKET`
   （缺省 `/mnt/market`）——建自建 finhack 项目，并把只读挂进来的行情目录以符号链接挂到项目的 `data/market`。
   **没挂行情目录就只告警，项目照常建**；告警点名的是你给的路径，不会退回某台开发机上的路径。
3. 精简镜像（没有 finhack）：`quantman init --skip-finhack`。

数据根里有自建 finhack 项目时，入口脚本顺带在后台起它的 HTTP 服务（端口 5000，只在容器网络内），
dashboard 的回测 / 因子 / 数据源页面靠它取数；不要这个行为就在 `.env` 里设 `QUANTMAN_FINHACK_AUTOSTART=0`
（仓库的 `compose.yaml` 与 `install.sh` 生成的 compose 都会把它传进容器）。

### 带上你的行情数据

finhack 回测读的是 finhack 格式的行情目录（数据中枢）。只读挂进容器，首次启动自动挂接：

```yaml
# compose.yaml 的 quantman 服务里取消注释或改成你的路径（容器内路径缺省 /mnt/market）：
volumes:
  - /path/to/your/market/data:/mnt/market:ro
```

数据根已经初始化过、之后才挂行情的，补一条（幂等；项目已存在时只补挂接。**第一次跑会把给的行情路径写进 `config.yaml`**——打印「config.yaml 已更新」——之后再跑才不动配置）：

```bash
docker compose run --rm quantman init --finhack-market /mnt/market    # run 后面不再写 quantman：镜像入口自己会接上（exec 形态照旧：docker compose exec quantman quantman …）
```

挂接点是符号链接，挂载是只读的：QuantMan 一律拒绝会往共享行情目录写的命令（`collector`、`kline cache`）。
没有任何 finhack 格式数据也能用：33 个内置任务里 30 个不需要 finhack（`quantman task list --no-finhack`），
开源数据走 `quantman data fetch-open`。

## 三个构建目标

| 目标 | 内容 | 实测大小（2026-12-23） | 给谁 |
|---|---|---|---|
| `app`（缺省，compose 用的就是它） | QuantMan + finhack（独立环境 `/opt/fh`） | 2.60 GB | 想 `docker compose up` 一次把 33 个任务都跑起来的人 |
| `app-slim` | 只有 QuantMan | 1.63 GB | 不需要 finhack 回测（30/33 个任务照常），或磁盘 / 拉取速度敏感 |
| `finhack` | 独立的 finhack 镜像（finhack 0.0.3.dev2 + Python 3.12） | 1.12 GB | 只想单独跑 finhack（命令行 + 自带 HTTP 接口与 `/dashboard`） |

大小是 2026-12-23 在分支提交 `c905ade` 上按下面三条命令构建后 `docker image inspect` 量的（十进制 GB，2,604,346,415 / 1,631,123,377 /
1,120,051,378 字节）；随缺省上游提交（`FINHACK_REF`）与依赖版本变，以本机 `docker images` 为准。

```bash
docker build -t quantman:local .                                  # 缺省目标 app
docker build --target app-slim -t quantman:slim .                 # 精简
docker build --target finhack -t quantman-finhack:local .         # 独立 finhack 镜像
```

compose 里换目标：`.env` 写 `QUANTMAN_BUILD_TARGET=app-slim`。

**finhack 与 QuantMan 的依赖装在两套环境里互不相干**：finhack 在 `/opt/fh` 这个独立 venv，QuantMan 从不 `import` 它，
只经命令行与 HTTP 调用（[ARCHITECTURE.md](../ARCHITECTURE.md)「两条硬边界」）——打进镜像不改变这层关系。
`/opt/fh/bin` 刻意不放进 `PATH`：引擎也在这个容器里跑，裸 `finhack` 命令会绕开 `quantman finhack` 的守卫；
要直接用就写全路径（`docker compose exec quantman /opt/fh/bin/finhack …`）。

### 为什么不是「另起一个 finhack 容器」

QuantMan 调 finhack 的方式是「在自建项目目录里起子进程 + 共享文件系统」（回测结果 pkl、运行记录都落在同一个数据根），
finhack 自带的 HTTP 接口只有读端点，没有「触发一条命令」的能力。拆成两个容器就得再造一层远程执行协议
（命令、环境变量、超时、取消、取回结果文件），攻击面和维护成本都上去了，换来的只是镜像小一点——
所以选择把 finhack 隔离装进同一个镜像。独立镜像（`--target finhack`）只服务于「单独跑 finhack」的场景，
**不与 QuantMan 容器联动**。

## 独立 finhack 镜像

```bash
docker compose -f deploy/finhack/compose.yaml up -d --build     # 从仓库根执行
# 打开 http://127.0.0.1:5000/dashboard（宿主端口被占时设 FINHACK_HOST_PORT）
docker compose -f deploy/finhack/compose.yaml exec finhack finhack check --target=data
```

- 数据落在命名卷 `finhack_finhack-data`（容器内 `/data`）；项目目录 `/data/finhack_project`，首次启动自动建。
- 入口脚本不带参数时起 `finhack server run port=5000`；带参数就在项目目录里执行那条命令
  （`docker run --rm quantman-finhack:local finhack --version`）。
- 行情目录只读挂进 `/mnt/market` 后，到项目里挂接一次：`ln -s /mnt/market /data/finhack_project/data/market`。
- **只绑本机**：finhack 自带接口含触发类端点且没有鉴权，不要直接对外暴露。

## 源码从哪来

两个上游都**不在本仓库里**，构建时取：能访问 GitHub 就直接建；到不了就用本地源码包（都由脚本从你自己的检出导出，
不入库）。

| 上游 | 缺省 | 本地源码包 |
|---|---|---|
| HelmOPC（曾用名 loadn；Apache-2.0） | PyPI `helmopc[webui]>=0.9.4,<0.10`（含白标缝、完工自检两类误判修复与可配的 Task 子代理超时；到不了 PyPI 时用源码包，见 install.md 排错） | `deploy/make-helmopc-tarball.sh [commit] <HelmOPC 仓库路径>`（仓库路径必给）→ `.env` 里 `HELMOPC_SPEC=helmopc[webui] @ file:///tmp/helmopc-src/helmopc-<commit>.tar.gz` |
| finhack（GPL-3.0 / 商业双授权） | GitHub 上游 `new` 分支的公开提交 `71e16e1`（Dockerfile 的 `FINHACK_REF`；可用 `.env` 改） | `deploy/make-finhack-tarball.sh <commit> <仓库路径>` → 生成 `deploy/finhack/finhack-src.tar.gz`，构建自动优先用它 |

finhack 的 PyPI 版本是 2024 年的旧包，只能从源码装；镜像里是 **finhack 0.0.3.dev2、Python 3.12.16、非 editable 安装**，
依赖按 finhack 仓库的锁文件（`requirements.txt`）精确安装。源码包旁带 `.sha256` 时构建会核对，对不上直接失败。

> **缺省的公开提交比实测过的旧**：下表的实测用的是 finhack 源码提交 `f06219a`（还没推到上游 GitHub）。公开提交 `71e16e1`
> 的锁文件没钉 duckdb / QuantStats / yfinance（实测装到 2.0.1 / 0.0.86 / 1.7.0，生产是 1.3.2 / 0.0.76 / 0.2.65）。
> 它能构建、能起服务、数据体检通过，但依赖版本与实测过的不是同一套。要同一套就推上去再改 `FINHACK_REF`。

### 构建期自检：装得上不等于跑得起来

装完依赖后会把环境里每个发行版的顶层模块都 `import` 一遍（`deploy/finhack/check-imports.py`），任何一个导入失败就
终止构建。起因是一次实测：数据体检与回测都不碰 lightgbm，一路是绿的，到 `finhack server run` 才报
`OSError: libgomp.so.1`——精简基础镜像里没有这个系统库。现在镜像里装了 `libgomp1`，再缺别的库也会在构建时暴露。

这个自检跑两遍：一遍在 finhack 阶段，一遍在最终的 `app` 镜像里、以运行用户身份。第二遍是实测逼出来的——阶段之间
`COPY --from` 只搬 `/opt/fh`，finhack 阶段装进系统目录的 `libgomp1` 不会跟过来：finhack 阶段自检全绿，拷进来的镜像
起服务照样崩。**自检要在发出去的那个镜像里跑。**

## 许可：镜像里有 finhack

本仓库不分发 finhack 源码；但 `app` 与 `finhack` 两个目标的镜像**包含 finhack 的二进制**（构建时从上游钉住的提交安装）。
再分发这类镜像就是再分发 finhack：按 GPL-3.0 须随附对应源码（即 `FINHACK_REF` 指向的上游提交，或你本地源码包
对应的提交）并遵守 finhack 的许可条款（它同时提供商业授权）。只分发精简镜像（`app-slim`）不涉及 finhack。
详见 [NOTICE](../NOTICE) 与 [docs/finhack-environment.md](finhack-environment.md#4-finhack-的许可)。

## 接入宿主上的 finhack 环境（可选）

镜像自带 finhack 之后，这条路只在你想用宿主上那份（例如带未提交改动的开发版）时才需要。三个挂载都必须落在**同一路径**上：

- finhack 的 conda 环境（如 `/opt/conda/envs/finhack-dev`，换成你的路径）——`finhack` 入口脚本的 shebang 是绝对路径，挪了就跑不起来；
- finhack 源码树（环境里 `finhack.egg-link` 指向目录的上一级，如 `/path/to/finhack-dev`）——包元数据在源码树里，路径不同会报「No package metadata」；
- 行情目录挂到容器内的 `/mnt/market`。

```yaml
# compose.yaml 的 quantman 服务里加：
volumes:
  - /opt/conda/envs/finhack-dev:/opt/conda/envs/finhack-dev:ro
  - /path/to/finhack-dev:/path/to/finhack-dev:ro
  - /path/to/your/market/data:/mnt/market:ro
environment:
  QUANTMAN_INIT_FLAGS: --finhack-bin /opt/conda/envs/finhack-dev/bin/finhack --finhack-market /mnt/market
```

`QUANTMAN_INIT_FLAGS` 只在首次启动生效；之后所有子命令都从数据根的 `config.yaml` 读 finhack 路径（数据根配置优先于
镜像自带的那份）。环境目录在 `/root` 下时容器要以 root 运行（`user: root`，或给那个目录遍历权限）。

一条命令实测这条路：`deploy/finhack-smoke.sh <finhack 环境目录> <行情目录>`（两个参数都必填——脚本不猜任何一台机器上的路径，
也不假定 finhack 源码树里有现成的行情目录）。行情目录改成必填之后，这个写法已在 v0.1.7 的导出上**整跑复验**（2026-12-25：不带参数、只给环境目录、
行情目录不存在、环境目录不存在四种都被参数校验拦住；镜像构建成功；建自建项目、数据体检、真实回测、
自带 HTTP 服务与只读反代取数全部通过）。

## 实测记录

```bash
deploy/finhack-image-smoke.sh          # 缺省测 quantman:local 与 quantman-finhack:local；前两个参数换镜像标签，第三个参数是行情目录（必给）
                                       # 副作用：C 段按 compose.yaml 重新构建并覆盖 quantman:local 标签（要几分钟），建删临时卷与临时项目
```

零 token（模型用 fake provider），三段：

- **A 完整镜像**（容器内，以镜像缺省用户运行，只读挂一个行情目录）：`quantman init`（finhack 来自 `/opt/fh`）→
  `doctor` 的 finhack 项 → `finhack check --target=data` → 真实回测走两条路径（命令行透传 / 研究工具用的 `fh.run_cli`）→
  结果 pkl 经 finhack 自己的解释器读出指标 → finhack 服务 + QuantMan 只读反代 → 没挂行情时只告警。
  反向检查：`PATH` 上没有裸 `finhack`、`collector` 被拒、`/opt/fh` 对运行用户只读。
- **B 独立 finhack 镜像**：首次启动自动建项目到卷 → `/api/vendors` 200 → `finhack --version` → 只读挂行情后数据体检。
- **C compose 一条命令路径**：临时项目名 + 临时卷 + 临时端口 → `docker compose up -d --build`（会重建并覆盖 `quantman:local` 标签）→
  入口脚本自动用镜像里的 finhack 初始化 → 带上访问令牌（从容器里读 `/data/var/server_token`）经发布端口请求 `/api/qm/health`、
  `/api/qm/finhack/vendors`、`/api/qm/finhack/backtests`，三条 200；界面 200、不带令牌的接口 401（非回环来源要令牌，见「远程访问」）→ `down -v`。

实测环境：Ubuntu 22.04 宿主，Docker 29.1.3 / Compose v2.27.1，32 核；构建网络直连 PyPI 约 13–37 MB/s。

| 记录 | 结论 |
|---|---|
| 2026-12-14（finhack 源码提交 `f06219a`，loadn `f447907`） | 三段全过。A：`/opt/fh/bin/finhack → finhack 0.0.3.dev2；Python 3.12.16`；买入持有 600036.SH 两个月（2024-01-02 ~ 2024-02-29）真实回测两条路径各出结果 pkl 与运行记录；三条只读接口 200。B：独立镜像自动建项目、`/api/vendors` 200、挂行情后数据体检退出码 0。C：compose 起服务后三条接口 200，容器里 `doctor` 的 finhack 项 ok |
| 同日对照：镜像 vs 宿主 | 同一笔回测分别用镜像里的 finhack（`f06219a`，Python 3.12）与宿主的 conda finhack（Python 3.13.5，含未提交改动）跑，数字逐位一致：`total_return=0.000427`、`annual_return=0.002913`、`max_drawdown=-0.000112`，超额收益 −1.74%、跟踪误差 21.73%、信息比率 −0.08 |
| 同日：公开源码路径 | 把本地源码包挪走、按 Dockerfile 缺省从 codeload 取公开提交 `71e16e1` 构建 finhack 目标：构建内下载成功、自检 110 个模块通过；容器起服务 200、数据体检退出码 0。但那个提交的锁文件没钉 duckdb / QuantStats / yfinance（见上文提示） |
| 2026-12-14 第二遍 | finhack 阶段已修好，拷进 `app` 镜像后 `finhack server run` 照样崩在 `libgomp.so.1`——`COPY --from` 只搬 `/opt/fh`，系统库没跟过来；修法：`app` 阶段再装一次 + 自检在最终镜像里以运行用户重跑 |
| 2026-12-14 第一遍（修之前） | `finhack server run` 崩在 `import lightgbm`（缺 `libgomp.so.1`）——数据体检与回测全绿，所以此前没发现；修法：镜像装 `libgomp1` + 构建期全量 import 自检 |
| 2026-12-12（接入宿主环境） | finhack 0.0.3.dev2（Python 3.13.5）可运行；`finhack check --target=data` 退出码 0；回测出 pkl；只读反代 200；三个只读挂载都写不进去 |

## 远程访问

容器内服务监听 `0.0.0.0`，控制面对**非回环来源**强制要求访问令牌——从别的机器访问算，在宿主机上经发布端口打开也算
（请求经 Docker 网桥进来，不算回环）。取令牌：

```bash
docker compose exec quantman cat /data/var/server_token
```

浏览器首次打开时在左侧栏填入令牌（只存浏览器本地）。用域名或 IP 访问还要把它加进 `/data/config.yaml` 的
`server.extra_hosts`（防 DNS 重绑定；没列进去的 Host 头回 403）。它是一个字符串列表，`init` 生成的 `server` 节里没有这个键：
**加在原有的 `server` 节里面**，原有的键一个都别动——

```yaml
server:
  host: 0.0.0.0                       # ← 原有的键照旧
  extra_hosts: [qm.example.com, 10.0.0.8]   # ← 只加这一行
```

不要照着另起一个顶格的 `server:` 追加到文件末尾：YAML 里两个同名节时后一个盖住前一个，`host` / `port` / `frontend_dist` 全没了，
服务预检会报「自动补不上 server.frontend_dist, server.port」并拒绝启动（2026-12-24 终验复验 F5-deploy-maint-N3）。

改数据卷里的 `config.yaml`：`docker compose cp quantman:/data/config.yaml .`，改完
`docker compose cp config.yaml quantman:/data/config.yaml && docker compose restart quantman`。其余键见[配置参考](configuration.md)。

## 研究子进程能拿到哪些环境变量

`quantman research` / `quantman task run` 拉起的研究引擎（连同它跑的每一个工具子进程、研究员执行的每一条命令）
拿到的是**白名单**，不是启动 QuantMan 的那个终端的全部环境：

| 透传 | 例子 |
|---|---|
| `HELMOPC_*` / `QUANTMAN_*` / `WORKDADDY_*` 前缀 | 模型端点、数据根、finhack 服务地址、面板挂接点 |
| 进程与语言环境 | `PATH` `HOME` `LANG` `LC_ALL` `TZ` `TERM` `USER` `TMPDIR` … |
| 代理与证书 | `HTTPS_PROXY` `NO_PROXY` `SSL_CERT_FILE` `REQUESTS_CA_BUNDLE` …（出网访问模型端点与开源数据要用） |
| 外部工具指针 | `QLIB_PYTHON` `ALPHALENS_PYTHON` `QUANTSTATS_PYTHON` `TUSHARE_TOKEN` |

为什么是白名单：从带第三方令牌的终端启动 `quantman serve` 或 `task run` 时，`--yolo` 下的研究员读得到控制面进程里的
每一个密钥——与这项研究无关的也在内。完整清单见 `quantman/agent.py` 的 `PASS_ENV_NAMES`。

确需透传的（SSH 代理、内部工具的令牌），在 `config.yaml` 里点名——名字，或以 `_` 结尾的前缀：

```yaml
engines:
  helmopc:
    pass_env: [SSH_AUTH_SOCK, MYAPP_]
```

写错的项（空格、分号、不以 `_` 结尾的前缀写法）会在起研究时直接报错，不会被静默忽略。
这项只管**研究子进程**；dashboard 会话由控制面起引擎，走的是控制面自己的环境白名单。

## 备份与升级

- 数据都在命名卷里。卷名是 `<Compose 项目名>_quantman-data`，项目名缺省取 `compose.yaml` 所在目录的名字（`install.sh` 装在 `~/quantman`，
  所以是 `quantman_quantman-data`；源码检出在别的目录下就不叫这个）。先查实际卷名：`docker volume ls --filter name=quantman-data`，再备份：
  `docker run --rm -v <卷名>:/data -v "$PWD":/backup alpine tar czf /backup/quantman-data.tgz -C /data .`
- 升级（源码构建）：`git pull && docker compose up -d --build`。
- 升级（预构建镜像，含 `install.sh` 装的）：把 `compose.yaml` 里 `image:` 的标签改成新版本号，`docker compose pull && docker compose up -d`；
  回滚：把标签改回旧版本号再 `up -d`（只认带版本号的标签——`latest` 会变）。
- 升级前先备份。数据根里的 `config.yaml` 由 `init` 生成，新版本不会整份重写它，但没有自动迁移——
  回滚到旧版本前先对照两个版本的变更记录。
- 离线搬运：`docker save quantman:local quantman-finhack:local | gzip > quantman-images.tgz`，对端 `docker load`。

## 预构建镜像与一键安装

打 `v*` 标签会触发 `.github/workflows/release.yml`：构建三个镜像（`app` / `app-slim` / `finhack`，amd64）推到
`ghcr.io/woldy/quantman` 与 `ghcr.io/woldy/quantman-finhack`。别人不用构建：

```bash
curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --with-demo
```

`install.sh` 只写 `~/quantman` 一个目录（`compose.yaml` + `.env`，密钥 0600），问一次模型端点（有终端就问——照上面这条
`curl … | sh` 管道执行也会问；没有终端就跳过，并在结尾提醒去哪填），起服务，跑一次 `doctor`。
v0.1.0 起有预构建镜像：`ghcr.io/woldy/quantman:0.1.7`（版本标签，稳定版）、`:latest` 与 `:slim`、`:slim-0.1.7`，
以及 `ghcr.io/woldy/quantman-finhack:latest`。**`latest` 不是「最新正式版本」**：每次往主分支推代码它都会被重写，指向当时的
开发版；要稳定版就用带版本号的标签（`install.sh --image ghcr.io/woldy/quantman:0.1.7`）。想用源码的最新提交、或要改镜像里的东西，
仍可 `docker compose up -d --build` 自己构建。

### 核对发布产物的签名

发布页上的 `SHA256SUMS.sigstore.json` 是 `SHA256SUMS` 的 Sigstore bundle（签名、证书链、透明日志凭证都在里面），
由本仓库的发布工作流以 GitHub 上的工作流身份签出。装了 [cosign](https://github.com/sigstore/cosign)（v3 及以上）的机器可以核对：

```bash
cosign verify-blob --bundle SHA256SUMS.sigstore.json \
  --certificate-identity 'https://github.com/woldy/quantman/.github/workflows/release.yml@refs/tags/v0.1.7' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS
```

身份里的标签换成你下载的那个版本。核对通过后，再 `sha256sum -c SHA256SUMS` 确认 wheel 与源码包没被动过。

## 线上目录：合并后自动重启

线上目录如果是 git 检出（本仓库自己的部署就是：服务的工作目录是检出本身、以可编辑安装运行），可以挂一个钩子，
让主分支每次合并（`git pull`、`git merge --ff-only`）之后自动重启服务并核对健康。在线上目录执行一次：

```bash
ln -s ../../deploy/hooks/post-merge .git/hooks/post-merge
```

钩子只做一件事：调用 `deploy/restart-online.sh`。这个脚本只在「当前检出就是服务的运行目录、且在 `main` 上」时才动手——
所以挂在共享的 `.git/hooks` 上，同一仓库的测试工作树里合并不会误触发；服务本来停着的时候它也不起服务。
重启后 45 秒内健康接口（带访问令牌）不回 200 就报错退出并给出回滚命令，不自动回滚。

**为什么只有重启是自动的，发版不是**：重启失败可以当场回到上一个提交；发出去的包撤不回来（PyPI 不许重传、不许删），
每个版本还要有变更记录和逐处跟上的版本号。发版按[维护者指南](maintainers.md)走，由人来按。

## 示例数据

```bash
quantman demo seed            # 或 docker compose exec quantman quantman demo seed
```

在新装的数据根里放确定性的合成行情（300 只、五年）、三份标明「示例」的研究（研报顶部写明数字来自合成数据）、两条待采纳的教训。
它让 dashboard 不再是一片空白；示例不冒充真实的门禁裁决（裁决文件里写明是占位）。README 的截图就来自这个数据根。
