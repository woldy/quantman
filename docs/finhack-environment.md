# finhack 环境准备

QuantMan **不 import** finhack：它把 finhack 当外部程序，经命令行与 HTTP 接口调用。本仓库也不分发 finhack 源码——
但 Docker 镜像会在构建时把 finhack 从上游钉住的提交装进独立环境。`quantman doctor` 会探测 finhack 是否可用；
三条拿到 finhack 的路，按省事程度排：

| 路 | 适用 | finhack 在哪 |
|---|---|---|
| **镜像自带**（最省事） | 用 Docker Compose 部署 | 容器内 `/opt/fh/bin/finhack`（独立 venv，Python 3.12）；入口脚本首次启动自动写进数据根配置 |
| 自建环境（从源码装） | 源码检出、不用容器 | 你自己的 venv / conda 环境 |
| 复用已有环境 | 本机已装 finhack | `quantman doctor` 的候选路径，或 `--finhack-bin` 显式指定 |

`quantman doctor` 找 finhack 的顺序：命令行显式指定 > 环境变量 `QUANTMAN_FINHACK_BIN` > 数据根 `config.yaml` 里 **`quantman:` 节下的
`finhack_bin`**（不是 `finhack.bin`）> conda 环境候选 > 镜像自带的 `/opt/fh/bin/finhack` > `PATH`。容器里初始化时会把它写进数据根配置，
之后 `doctor` / `finhack` 透传 / 研究工具都从配置读，不必每次带参数。手改配置时是这样写：

```yaml
quantman:
  finhack_bin: "/path/to/.venv-finhack/bin/finhack"
```

## 1. 用镜像里的 finhack（Docker 部署）

什么都不用配：`docker compose up -d --build` 起的是带 finhack 的完整镜像（[部署](deploy.md)）。

```bash
docker compose exec quantman quantman doctor                 # finhack 项应当是 ✓
docker compose exec quantman /opt/fh/bin/finhack --version   # finhack 0.0.3.dev2
```

镜像里的 finhack 是从上游源码提交装的（提交号见 `Dockerfile` 的 `FINHACK_REF`），依赖按 finhack 仓库的锁文件精确安装，
**不是 editable 安装**——源码在 site-packages 里、对运行用户只读。要打包别的提交：
`deploy/make-finhack-tarball.sh <commit> <仓库路径>` 生成 `deploy/finhack/finhack-src.tar.gz`，构建自动优先用它。

只想单独跑 finhack（不带 QuantMan）：`docker compose -f deploy/finhack/compose.yaml up -d --build`。

## 2. 自建环境（源码检出、不用容器）

finhack 的 PyPI 版本是 2024 年的旧版，**必须从源码安装**；Python 版本须在 **3.11.5 到 3.13** 之间（finhack 的
`python_requires`，3.10 及以下已不支持，3.14 的预编译包还没齐）。

这一步的前置条件（精简镜像 / 最小系统里常缺）：`git`（或改用「下载源码包解压到 `third_party/finhack`」）、能访问 `github.com` 与
`pypi.org` 的网络、系统库 `libgomp1`（finhack 依赖的 LightGBM 要 `libgomp.so.1`；Debian / Ubuntu：`apt install libgomp1`，
不装的话 `finhack server run` 起不来，见第 5 节）。Docker 路线不受影响。

```bash
git clone https://github.com/FinHackCN/finhack.git third_party/finhack
# 缺省检出的是 main：`server run` 的缺省端口是 5555。要与镜像一致（端口 5000）就钉到镜像用的那个提交：
# git -C third_party/finhack checkout 71e16e1
python3.12 -m venv .venv-finhack
.venv-finhack/bin/pip install --upgrade pip
.venv-finhack/bin/pip install -e third_party/finhack            # 可选数据源：pip install -e "third_party/finhack[akshare]"
quantman doctor --finhack-bin "$PWD/.venv-finhack/bin/finhack"
quantman init --finhack-bin "$PWD/.venv-finhack/bin/finhack"    # 写进数据根配置，之后不用再带参数
```

`quantman init --finhack-bin` 认的是「可用的 finhack」，与 `quantman doctor` 同一口径：`--version` 的输出不像 finhack 的版本号
（`/bin/true` 一类），或对 `project create` 回退出码 0 却没建出项目（只会回显版本号的脚本），`init` 都拒绝——不把这条路径写进
配置、不建项目，回 `failed：不是可用的 finhack（…）：…` 并以退出码 1 结束，不会写成「finhack 项目 created」。装好真的 finhack
后重跑同一条命令即可。

## 3. 复用已有环境

`quantman doctor` 会自动探测常见的 conda 环境路径；也可以在命令行显式指定：

```bash
quantman doctor --finhack-bin /opt/conda/envs/finhack-dev/bin/finhack
```

在容器里用宿主环境的做法（三个挂载必须同路径只读）见 [部署 · 接入宿主上的 finhack 环境](deploy.md#接入宿主上的-finhack-环境可选)。

配好之后，命令行透传 `quantman finhack -- <子命令>` 与研究工具走同一套守卫；运行记录（`work/finhack_runs/`）只在**研究工作区目录**
（当前目录下有 `work/`）里执行时才留，在别的目录执行会打印一行说明、不留记录（见[工具接入指南](tool-integration.md)）。

## 禁止事项

- **不要**对 finhack 的源码目录执行 `pip install -e`：会向只读源码树写入 `egg-info`。
  需要自建环境时先复制源码（见上），`third_party/` 已在 `.gitignore` 中。
- **不要**修改 finhack 安装目录里自带的策略 / 模板文件（finhack 源码里没有叫 `demo_project` 的目录）。QuantMan 的策略与回测写在
  `quantman init` 创建的自建项目 `<数据根>/finhack_project/` 里（`strategies/`、`trader/`、`data/` 等子目录，根下有 `.proj`）。
- **不要**往共享的行情目录写：`collector` 与 `kline cache` 在 QuantMan 里一律被拒。

## 4. finhack 的许可

finhack 采用 GPL-3.0 与商业双授权（见其仓库 README「项目许可」）。使用与分发前请自行确认授权条款；
QuantMan 不代为授予任何 finhack 权利。

两点与镜像有关的说明：

- 本仓库不分发 finhack 源码，但带 finhack 的镜像（Dockerfile 的 `app` 与 `finhack` 目标）里**有 finhack 的二进制**。
  再分发这类镜像就是再分发 finhack：按 GPL-3.0 须随附对应源码（`FINHACK_REF` 指向的上游提交，或你本地源码包
  对应的提交）。只要精简镜像（`app-slim`）就不涉及 finhack。
- 镜像里 finhack 装在独立环境 `/opt/fh`，与 QuantMan 自己的依赖互不相干；QuantMan 对 finhack 的调用方式不变
  （子进程 + HTTP，不 import），见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

## 5. HTTP 服务（可选）

dashboard 的量化页面与部分工具经 finhack 自带的 HTTP 接口取数。「finhack 项目目录」指 **`quantman init` 建出来的那个**
（`<数据根>/finhack_project`，根下有 `.proj`），不是源码检出目录——在源码目录里执行会报「当前目录非项目目录」。在项目目录下启动：

```bash
cd "$(python3 -c 'import quantman.paths as p; print(p.data_root())')/finhack_project"
finhack server run port=5000    # --port 5000 也认；起完 `quantman doctor` 的可选项（finhack_server）转为 ✓
```

缺省端口以上游 `finhack server run --help` 为准，两处源码不一样：源码 `main` 是 **5555**，镜像钉住的提交 `71e16e1` 是 **5000**
（容器入口脚本会显式传端口，Docker 路线不受影响）。QuantMan 缺省找 `http://127.0.0.1:5000`：按上一节装 main 源码、又没写端口时，
服务会起在 5555——`quantman doctor` 会提示「`http://127.0.0.1:5555` 应答——finhack 服务起在另一个端口」。对上端口的两种办法：
启动时写 `finhack server run port=5000`，或把 QuantMan 指到 5555（`QUANTMAN_FINHACK_SERVER=http://127.0.0.1:5555`，
或 `quantman init --finhack-server http://127.0.0.1:5555`）。

系统库前置：`python:3.12-slim` 这类精简环境里没有 `libgomp1`，起服务会报 `OSError: libgomp.so.1: cannot open shared object file`
——先 `apt install libgomp1`（见第 2 节）。

容器里不用手动起：入口脚本发现数据根里有自建 finhack 项目时，会顺带在后台起它（`QUANTMAN_FINHACK_AUTOSTART=0` 关闭）。
