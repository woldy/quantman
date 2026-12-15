# 安装与排错

三条路，按省事程度排。每条都写清「装完怎么确认」；出问题直接跳到文末的[排错](#排错按报错查)。

## 路一：Docker Compose（推荐）

```bash
git clone https://github.com/woldy/quantman.git && cd quantman
cp .env.example .env            # 填模型端点（密钥只放 .env，不进仓库）
docker compose up -d --build
# 打开 http://127.0.0.1:8793
docker compose exec quantman quantman demo seed     # 可选：示例数据，先看看产品长什么样
```

- 缺省镜像自带 finhack（独立环境 `/opt/fh`），不需要宿主上另装；构建机要能访问 GitHub 与 PyPI。细节与离线包见 [部署](deploy.md)。
- 确认：`docker compose exec quantman quantman doctor`——`llm`、`loadn_engine`、`loadn_seams`、`finhack` 四个必需项都 ✓。

## 路二：一键脚本（预构建镜像；镜像随第一个正式标签发布）

```bash
curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --with-demo
```

脚本做四件事：检查 docker 与 compose；在 `~/quantman` 放一份 `compose.yaml`（拉 `ghcr.io/woldy/quantman` 的预构建镜像）与 `.env` 模板；
问你要模型端点写进 `.env`；`docker compose up -d`。装完打印访问地址与 `doctor` 的结果。看脚本原文再跑：[install.sh](../install.sh)。

## 路三：pip（源码检出）

```bash
python3.12 -m venv .venv                                 # 要 Python 3.11–3.12；系统没有时怎么装见 README 快速开始第 0 步
.venv/bin/pip install "loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@f447907"   # 白标缝发版前钉源码提交；装不上见下方排错
.venv/bin/pip install -e ".[dev,lab,lab-quantlib,open-data]"     # 数值栈 / QuantLib / 开源数据接口；不需要的可以去掉
(cd web && npm ci && npm run lint && npm run build)      # dashboard 是前端产物，源码检出要自己构建（需要 Node；约 10 秒）
.venv/bin/quantman init && .venv/bin/quantman demo seed && .venv/bin/quantman model set --preset deepseek --api-key-stdin
.venv/bin/quantman doctor && .venv/bin/quantman serve    # 端口被占：serve --port 18793
```

Windows：`python3.12` → `py -3.12`，`.venv/bin/` → `.venv\Scripts\`。

finhack 不随 pip 安装：要跑回测类任务，按 [finhack 环境准备](finhack-environment.md) 自建一个环境（Python 3.11.5–3.13，从源码装），
或直接用带 finhack 的 Docker 镜像。没有 finhack 时 33 个内置任务里 30 个不依赖 finhack（`quantman task list --no-finhack`；其中 24 个只要有开源行情就能跑：`quantman task list --data open`）；
其中哪些在你这台机器上跑得动，还取决于有没有对应的行情 / 面板 / 期权数据——任务清单每行的「需要：」写着它要什么，
只有开源数据时先 `quantman data fetch-open` 把日线拉到数据根。

## 支持边界

| 平台 | 状态 |
|---|---|
| Linux（Ubuntu 22.04 / Debian 12） | 已实测：pip、Compose、镜像内 finhack 到真实回测 |
| macOS / Windows | 命令行与进程层做了适配，**没有真机验证**；Docker Desktop 可用镜像 |
| Python | 3.11–3.12（QuantMan）；finhack 的环境独立，3.11.5–3.13 |
| CPU 架构 | 镜像只发了 amd64；arm64 自己 `docker compose build` |

## 排错（按报错查）

**`docker compose up` 之后浏览器打不开 127.0.0.1:8793**
先看日志：`docker compose logs --tail=80 quantman`。最常见是首次启动还在初始化（建数据根、起 finhack 服务要十几秒）；
`docker compose ps` 显示 `Restarting` 时，日志里通常写着 `config.yaml` 解析失败或 `.env` 里的变量没填。

**`doctor` 说「未配置模型端点」**
这是必需项：QuantMan 靠大模型做研究，没配任何研究都跑不起来。容器里在 `.env` 写 `LOADN_PROVIDER / LOADN_BASE_URL / LOADN_API_KEY / LOADN_MODEL`
（二选一的协议形态见 `.env.example`），改完 `docker compose up -d`；pip 安装用 `quantman model set --preset <预设> --api-key-stdin`。
回落到 `~/.claude/settings.json` 的提示意思是「现在借用的是别的工具的配置，换机器就失效」。

**`model test` 报 401 / 404 / 429**
401：密钥错或没带；404：地址不对——OpenAI 兼容形态一般以 `/v1` 结尾、Anthropic 形态是 `…/api/anthropic`；模型名带 `[1m]` 这类客户端标记会被网关拒
（已自动剥掉）；429：账户速率限制或用量上限——在「设置 → 端点池」加一个别的网关做备用，被限流时会自动换端点续跑。

**`docker compose build` 拉不到东西**
构建要从 GitHub 取 loadn 与 finhack 的源码、从 PyPI 装依赖。到不了 GitHub 时用本地源码包：
`deploy/make-loadn-tarball.sh f447907` 与 `deploy/make-finhack-tarball.sh <提交>`（后者要在有 finhack 检出的机器上跑），再在 `.env` 里写
`LOADN_SPEC=loadn[webui] @ file:///tmp/loadn-src/loadn-<提交>.tar.gz`；finhack 的源码包放进 `deploy/finhack/` 构建会自动优先用。
PyPI 慢就给构建加镜像源：`docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`。

**`finhack server run` 起不来 / 页面显示 finhack 不可达（503）**
镜像里 `finhack check --target=data` 能过但服务起不来，多半是系统库：`finhack` 的 HTTP 服务会加载 lightgbm，需要 `libgomp.so.1`——
自己改 Dockerfile 时别把 `libgomp1` 省掉。日志在数据卷的 `/data/var/finhack-server.log`：`docker compose exec quantman tail -40 /data/var/finhack-server.log`。

**行情没挂上：`doctor` 或 init 提示「行情源不存在，未挂接：/mnt/market」**
把行情目录只读挂进容器（`compose.yaml` 里取消注释那一行，容器内路径缺省 `/mnt/market`）。已有数据根之后才挂的，补一条：
`docker compose run --rm quantman quantman init --finhack-market /mnt/market`。没有任何 finhack 格式的行情也能用：30/33 个任务不依赖它。

**`pip install` 报 Python 版本不符**
QuantMan 要 3.11+；loadn 白标缝发版前钉的源码提交要 3.11+；finhack 要 3.11.5–3.13（3.10 及以下、3.14 都不行）。三个解释器可以各用各的。
Ubuntu 22.04 自带的是 3.10，`python3.12` 找不到时先装：`sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt update && sudo apt install python3.12 python3.12-venv`。

**`pip install "loadn[webui] @ git+https://github.com/…"` 失败（`git clone … exit code 128`、TLS connection was non-properly terminated）**
这一步靠 git 走 HTTPS 拉 GitHub，网络到不了或中途被断就会这样。给 git 配上代理再试（`git config --global http.proxy http://127.0.0.1:7890`，端口换成你的），
或者换一个能访问 GitHub 的网络。**不要改用 GitHub 的「Download ZIP / tarball」再本地 pip install**：那个包里带着一个指向开发机路径的符号链接
（`vendor-refs`），pip 会直接拒绝——`ERROR: Invalid member in the tar file … 'vendor-refs' is a link to an absolute path`。
这是 loadn 上游仓库的已知问题，修复后这里会换成新的钉子。

**`quantman init` 之后打开的还是「Dashboard 尚未构建」的占位页**
源码检出要先构建前端（`cd web && npm ci && npm run build`），再跑一次 `quantman init`——它会把配置里的前端目录从占位页切到 `web/dist`
（输出里写着「config.yaml 已更新（前端目录：web_placeholder → dist）」）。旧版本的重跑 init 只打印新目录、不改配置，需要升级到含修复的版本。

**下发的任务一结束就停，详情页写着「模型端点拒绝了请求」**
徽标会直接写原因：「密钥无效」（HTTP 401）/「无权限」/「欠费」/「地址不对」/「被限流」/「连不上端点」。按提示改——多数是到「设置」页核对密钥
并点「测试连接」；改好后在那次研究的详情页带着要求续跑一轮。

**`quantman data fetch-open` 报「本机未装 akshare」**
开源数据接口是可选依赖：`pip install -e ".[open-data]"`（或 `pip install akshare`）。安装命令里带上这个 extra 就不会遇到。

**Windows / macOS 上 `quantman init` 说无法创建符号链接**
面板与行情是符号链接只读挂接：Windows 要开发者模式或管理员权限；创建不了就只是告警，配置里仍写源路径，agent 可以用 `--panel` 指定绝对路径。

**端口被占**
`8793`（dashboard）或 `5000`（finhack 服务）被占时在 `.env` 里写 `QUANTMAN_PORT=18793` / `FINHACK_HOST_PORT=15000`。

**远程访问要令牌**
容器内服务监听 `0.0.0.0`，非回环地址强制要访问令牌：`docker compose exec quantman cat /data/var/server_token`；
用域名或 IP 访问还要把它加进 `/data/config.yaml` 的 `server.extra_hosts`，改完重启容器。

**想从自己的 IDE / agent 里用 QuantMan**
`quantman mcp` 把它作为 MCP stdio 服务暴露出去（只读 + 下发任务）：在客户端的 MCP 配置里写
`{"command": "quantman", "args": ["mcp"]}`（Docker 部署用 `docker compose exec -i quantman quantman mcp`）。见 [MCP](mcp.md)。

**其它**
`quantman doctor --online` 会把每个必需项的真实状态列出来；还是不行就带着 `doctor` 的输出提 issue。
