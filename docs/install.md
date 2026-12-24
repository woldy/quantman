# 安装与排错

四条路，按省事程度排。每条都写清「装完怎么确认」；出问题直接跳到文末的[排错](#排错按报错查)。

| 你的情况 | 走哪条 |
|---|---|
| 只想用，机器上有 Docker | 路一（一条命令，预构建镜像自带 finhack） |
| 只想用，想装进自己的 Python 环境 | 路二（pip 安装：PyPI，或发布页的 wheel；不用源码，也不用 Node） |
| 要改镜像里的东西，或需要 arm64 镜像 | 路三（从源码构建） |
| 要改代码 | 路四（源码检出 + 可编辑安装） |

**最省事的安装**：`pip install "quantman[lab,lab-quantlib,open-data]"`（Python 3.11+；方括号里是数值栈、QuantLib 与开源行情接口，不要的去掉）。
只装核心（不带方括号）也能用——配好模型端点就能对话、能跑研究——但没有数值栈（算不了指标、跑不了 `lab` 配方）、拉不了开源行情、
生成不了示例行情、跑不了研究基准（`bench`）；缺的时候命令会按你的安装形态提示该装哪一组。要改代码、要改镜像里的东西，用下面的路三 / 路四；
别的渠道出现的同名包不是本项目发布的。

## 路一：一键脚本（预构建镜像，最省事）

```bash
curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --with-demo
# 装完打开 http://127.0.0.1:8793；脚本最后打印访问地址、取访问令牌的命令与体检结果（令牌本身不打印）
```

脚本做四件事：检查 docker 与 compose；在 `~/quantman` 放一份 `compose.yaml`（拉 `ghcr.io/woldy/quantman` 的预构建镜像）与 `.env` 模板；
问你要模型端点写进 `.env`；`docker compose up -d`。装完打印访问地址与 `doctor` 的结果。预构建镜像是公开的，自带 finhack，宿主上不用另装；
拉不到时脚本回退到源码构建并明说。看脚本原文再跑：[install.sh](../install.sh)。

**装稳定版**：脚本缺省拉 `latest`，它每次往主分支推代码都会被重写（指向当时的开发版）。要最新正式版本就点名版本标签：

```bash
curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --image ghcr.io/woldy/quantman:0.1.7 --with-demo
```

- 确认：`docker compose -f ~/quantman/compose.yaml exec quantman quantman doctor`——`llm`、`engine`、`engine_seams`、`finhack` 四个必需项都 ✓。
  `llm` 那一项取决于你填的密钥：没填时它是 `!`（没有 api_key，研究任务会被网关 401），补好 `~/quantman/.env` 再 `docker compose -f ~/quantman/compose.yaml up -d`。

## 路二：pip 安装（PyPI；不用源码，也不用 Node）

界面与工具包都打在 wheel 里：装完 `quantman init` 不会报「未找到 packs/」，首页不是占位页。
**最省事**：`pip install "quantman[lab,lab-quantlib,open-data]"`（0.1.1 起已上 PyPI）。要核对校验和或装指定版本，从
[发布页](https://github.com/woldy/quantman/releases/tag/v0.1.7) 下载 `quantman-0.1.7-py3-none-any.whl` 与 `SHA256SUMS`，在下载目录里：

```bash
sha256sum -c SHA256SUMS --ignore-missing                       # 只下了 wheel：没下的源码包不报错。签名怎么核对见 docs/deploy.md
python3.12 -m venv .venv                                       # 要 Python 3.11–3.12；系统没有时怎么装见 README 快速开始第 0 步
.venv/bin/pip install "./quantman-0.1.7-py3-none-any.whl[lab,lab-quantlib,open-data]"   # 数值栈 / QuantLib / 开源数据接口；不要的从方括号里去掉
.venv/bin/quantman --version                                   # quantman 0.1.7
.venv/bin/quantman init && .venv/bin/quantman demo seed
.venv/bin/quantman model set --preset deepseek --api-key-stdin   # 这一行会提示你粘贴密钥，回车结束（不回显）；直接回车会报错退出，重新执行即可；也可以 echo 'sk-…' | 喂进去
.venv/bin/quantman doctor                                      # pip 安装没带 finhack：finhack 这一项是 ✗、退出码 1，属预期；上一步没配上密钥时 llm 也是 ✗
.venv/bin/quantman serve                                       # 端口被占：serve --port 18793
```

两处容易让人以为装坏了、其实属预期：没装 finhack 时 `quantman init` 会跳过建 finhack 项目（打一行 ⚠ 提示，退出码 0；
不想看到提示加 `--skip-finhack`）；`quantman serve` 启动时打印的是自动生成的访问令牌**文件的位置**，令牌本身不打到终端——原话是
「访问令牌已生成：<数据根>/var/server_token（0600；面板要令牌时在本机看它，不在这里打印）」；要看令牌：`cat ~/.quantman/var/server_token`。
本机回环访问在宽限期内不需要令牌，从别的机器访问时按页面提示输入它（宽限期是令牌文件生成后的 14 天；结束后本机访问也要令牌）。

<video controls src="assets/recordings/install-and-first-look.mp4" poster="assets/recordings/install-and-first-look.jpg" style="width: 100%; max-width: 960px"></video>

上面是从 pip 安装到面板打开的录屏（不到一分钟）。终端那一段是 2026-12-22 / 23 在 Debian 13 · Python 3.12 容器里**真实命令与输出的回放**
（密钥指纹以 `••••`、本机路径以 `~` 代替）；`doctor` 的 `finhack` 一项是 ✗、退出码 1，属预期；最后打开的面板是同一版本的真实界面。

<!-- github-only -->
![从安装到打开面板（GIF，3 帧 / 秒）](assets/recordings/install-and-first-look.gif)

（GitHub 的 Markdown 不内嵌视频：上面是 3 帧 / 秒的 GIF 动图；原画质视频在网页版 <https://quantman.cn/docs/install> 里内嵌播放，
原文件是 `assets/recordings/install-and-first-look.mp4`。）
<!-- /github-only -->

Windows：`python3.12` → `py -3.12`，`.venv/bin/` → `.venv\Scripts\`。要独立裁判或港美股数据，安装时把 extras 加进同一个方括号
（`lab-factor,lab-perf,lab-portfolio,lab-talib,open-data-yf`）。

## 路三：Docker Compose（从源码构建）

```bash
git clone https://github.com/woldy/quantman.git && cd quantman
cp .env.example .env            # 填模型端点（密钥只放 .env，不进仓库）
docker compose up -d --build
# 打开 http://127.0.0.1:8793
docker compose exec quantman quantman demo seed     # 可选：示例数据，先看看产品长什么样
```

- 缺省镜像自带 finhack（独立环境 `/opt/fh`），不需要宿主上另装；构建机要能访问 GitHub 与 PyPI。细节与离线包见 [部署](deploy.md)。
- 构建要从 PyPI 与 GitHub 拉几百 MB 的依赖，慢的网络要等很久——只是想用的话走路一（预构建镜像）。
- 确认：`docker compose exec quantman quantman doctor`——`llm`、`engine`、`engine_seams`、`finhack` 四个必需项都 ✓。
  `cp .env.example .env` 之后要把 `HELMOPC_API_KEY=REPLACE_ME` 换成你自己的密钥：不换的话 `llm` 是 ✗（占位值不是密钥），
  换完 `docker compose up -d` 让它生效。

## 路四：pip（源码检出，开发者）

```bash
git clone https://github.com/woldy/quantman.git && cd quantman
python3.12 -m venv .venv                                 # 要 Python 3.11–3.12；系统没有时怎么装见 README 快速开始第 0 步
.venv/bin/pip install -e ".[dev,lab,lab-quantlib,open-data]"     # 数值栈 / QuantLib / 开源数据接口；不需要的可以去掉。HelmOPC（>=0.9.4）作为依赖从 PyPI 一起装
(cd web && npm ci && npm run lint && npm run build)      # dashboard 是前端产物，源码检出要自己构建（需要 Node；约 10 秒）
.venv/bin/quantman init && .venv/bin/quantman demo seed && .venv/bin/quantman model set --preset deepseek --api-key-stdin   # 最后一段会停下来等你粘贴密钥（不回显）
.venv/bin/quantman doctor                                   # pip 安装没带 finhack：这一项是 ✗、退出码 1，属预期，不影响下一步
.venv/bin/quantman serve                                    # 端口被占：serve --port 18793
```

Windows：`python3.12` → `py -3.12`，`.venv/bin/` → `.venv\Scripts\`。

finhack 不随 pip 安装：要跑回测类任务，按 [finhack 环境准备](finhack-environment.md) 自建一个环境（Python 3.11.5–3.13，从源码装），
或直接用带 finhack 的 Docker 镜像。没有 finhack 时 33 个内置任务里 30 个不依赖 finhack（`quantman task list --no-finhack`；其中 13 个只要有开源行情就能跑：`quantman task list --data open`）；
其中哪些在你这台机器上跑得动，还取决于有没有对应的行情 / 面板 / 期权数据——任务清单每行的「需要：」写着它要什么，
只有开源数据时先 `quantman data fetch-open` 把日线拉到数据根。

## 升级与回滚

先备份数据根（路一 / 路三是数据卷，路二 / 路四是 `~/.quantman`）。`quantman init` 不会整份重写 `config.yaml`，但没有自动迁移——
回滚到旧版本之前，先对照两个版本的[变更记录](../CHANGELOG.md)里有没有改过配置或数据格式。

| 装法 | 升级 | 回滚 |
|---|---|---|
| 路一（一键脚本，预构建镜像） | 把 `~/quantman/compose.yaml` 里 `image:` 的标签改成新版本号，`docker compose -f ~/quantman/compose.yaml pull && docker compose -f ~/quantman/compose.yaml up -d` | 把标签改回旧版本号，再 `up -d` |
| 路二（wheel） | 下载新版本的 wheel，`pip install --upgrade "./quantman-<新版本>-py3-none-any.whl[…]"` | 装回旧版本的 wheel |
| 路三（源码构建） | `git pull && docker compose up -d --build` | `git checkout v<旧版本>` 后重新 `up -d --build` |
| 路四（源码检出） | `git pull && pip install -e ".[dev,lab,lab-quantlib,open-data]"`，再构建一次前端 | `git checkout v<旧版本>` 后同样重装、重建前端 |

回滚只认带版本号的标签或提交——`latest` 和 `main` 都会变。

## 卸载

卸载分两层：程序，和数据根。配置、密钥、研究记录都在数据根里，删了就没了——先确认里面没有要留的研报与导出包。

| 装法 | 卸载 |
|---|---|
| 路一（一键脚本，预构建镜像） | 在 `~/quantman` 里 `docker compose down -v`（`-v` 连数据卷一起删），再删 `~/quantman` 目录；镜像用 `docker image ls \| grep quantman` 找到后 `docker rmi` |
| 路二（PyPI / wheel） | `pip uninstall quantman`；引擎框架 HelmOPC 是独立安装的依赖，`pip uninstall helmopc` 才会一并卸掉——别的项目可能还在用它 |
| 路三 / 路四（源码） | 删掉检出目录；路四另外 `pip uninstall quantman` |
| 数据根（各条路都一样） | 删 `~/.quantman`，或你用 `QUANTMAN_HOME` 指定的目录 |

用 systemd 起的服务先停掉再卸：`systemctl disable --now <服务名>`。

## 环境变量一览

绝大多数设置在 `config.yaml` 里（`quantman init` 生成，所有子命令都读它）。下面这些是**环境变量**，设了就优先于配置文件；
每一行都写了不设时的行为。容器部署把其中几个写进 `.env`（模板是仓库根目录的 `.env.example`）。

| 变量 | 作用 | 不设时 | 说明 |
|---|---|---|---|
| `QUANTMAN_HOME` | 数据根 | `~/.quantman` | 配置、任务包、研究工作区都在这里 |
| `QUANTMAN_PORT` | 宿主端口（容器） | `8793` | 只用于 Compose 的端口映射；源码安装用 `quantman serve --port` |
| `QUANTMAN_INIT_FLAGS` | 首次启动的初始化参数（容器） | 无 | 只在容器的第一次启动读一次，见 [部署](deploy.md) |
| `QUANTMAN_BUILD_TARGET` | 构建哪个镜像目标（容器） | `app`（自带 finhack） | 不要 finhack 时设 `app-slim` |
| `QUANTMAN_FINHACK_AUTOSTART` | 入口脚本是否顺带起 finhack 服务（容器） | 起 | 设 `0` 关闭 |
| `QUANTMAN_FINHACK_MARKET` | 行情目录在容器里的位置（容器） | `/mnt/market` | 没挂这个目录就只告警 |
| `QUANTMAN_FINHACK_BIN` | finhack 可执行文件 | 自动探测常见的 conda 位置 | 用 `quantman init --finhack-bin` / `doctor --finhack-bin` 指定，写进配置后由它带出 |
| `QUANTMAN_FINHACK_SERVER` | finhack 自带 HTTP 服务的地址 | `http://127.0.0.1:5000` | 与配置里 `quantman:` 节的 `finhack_server` 同义，环境变量优先；`doctor` 与 `tools doctor` 按同一顺序解析。源码 `main` 装的 finhack `server run` 缺省端口是 `5555`（镜像钉住的 `0.0.3.dev2` 是 `5000`）：`doctor` 在 `5000` 不通时会顺手试 `5555` 并提示 |
| `HELMOPC_PROVIDER` / `HELMOPC_BASE_URL` / `HELMOPC_API_KEY` / `HELMOPC_MODEL`、`ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN`（或 `ANTHROPIC_API_KEY`）/ `ANTHROPIC_MODEL` | 模型端点 | `config.yaml` 里 `engines.helmopc` 那一节 | 同一个字段 `HELMOPC_*` 优先（`LOADN_` 前缀是旧名，同样认）；`ANTHROPIC_*` 是与 claude CLI 共用的名字，引擎也认、同样盖过配置。容器写在 `.env`；源码安装用 `quantman model set`。解析顺序见[模型端点配置](llm.md#解析顺序) |
| `QUANTMAN_MARKET` | 行情目录（只读） | 数据根里 `quantman init` 建的挂接点；没有挂接点时按配置里的 `finhack_market_readonly` | 指到不存在的路径＝「这台机器没有数据中枢」，行情改读开源数据 |
| `QUANTMAN_DB` | 数据中枢的 sqlite（只读） | `<数据中枢>/db/tushare.sqlite` | 要单独指定一个库文件时用 |
| `QUANTMAN_PANEL` | 面板目录（只读，私有数据） | 数据根里的挂接点 | 面板不属于开源发布；没有它，面板类任务跑不了 |
| `QUANTMAN_OPTIONS_DIR` | 期权行情的落盘目录 | `<数据根>/data/options` | `quantman data` 的期权采集写到这里 |
| `QUANTMAN_PACKS` | 任务包目录 | 随包的 `quantman/packs` | 非 editable 安装、或要换一份任务包时用 |
| `QUANTMAN_WEB_DIST` | 前端构建产物目录 | `<源码>/web/dist`，其次包内 `static` | 都没有时 `init` 落一个占位页 |
| `QUANTMAN_PYTHON` | 带 pandas / pyarrow 的解释器 | QuantMan 自己的解释器 | 面板分析用；探测不到就不设 |
| `QUANTMAN_LAB_PYTHON` | 数值栈解释器 | QuantMan 自己的解释器 | 装了 `[lab]` 就不必设 |
| `QUANTMAN_UNITRADER` | 交易网关（只读）的地址 | `http://127.0.0.1:8000` | 行情 / 持仓预览走它；QuantMan 不下单 |
| `QUANTMAN_IMAGE_FINHACK` | 容器入口脚本用哪个 finhack 可执行文件（容器） | `/opt/fh/bin/finhack`（镜像自带） | 调试镜像里的 finhack 环境时才设 |
| `QUANTMAN_MARKET_READONLY` | 行情目录（配置项带出） | 由配置里的 `finhack_market_readonly` 带出 | `quantman init --finhack-market` 写配置，启动引擎时注入；引擎子进程里按它找行情目录（挂接点不在时也能找到） |
| `QUANTMAN_PRIVATE_DIRS` | 研究员不许读的私有目录清单 | 由配置里的 `private_dirs` 带出 | **内部变量**：`quantman init --private-dir` 写配置，启动引擎时注入，不用手设 |
| `QUANTMAN_LAUNCH_REQUEST` | 下发端写的请求文件（JSON）的路径 | 无 | **内部变量**：控制面（网页 / MCP）下发任务时设；命令行用户用 `quantman task run --request <文件>` |
| `TUSHARE_TOKEN` | tushare 令牌 | 无 | 不落盘、不打印 |
| `QUANTMAN_TUSHARE_CONF` | 含 `[ts] token=…` 的 ini | 无 | 与 `TUSHARE_TOKEN` 二选一 |
| `ALPHALENS_PYTHON` / `QUANTSTATS_PYTHON` / `QLIB_PYTHON` | 对拍库、qlib 所在的解释器 | 自动探测 | 见 [工具接入](tool-integration.md) |
| `HELMOPC_ENGINE_BIN` | 引擎可执行文件 | `PATH` 上的 `helmopc`（旧命令名 `loadn` 也认） | 换一份引擎时才需要 |
| `HELMOPC_TASK_TIMEOUT_S` | 子代理的超时秒数 | 引擎缺省（3600） | 另有两个更高优先级的入口，见 [给它任务](tasks.md) |
| `FINHACK_RULE_MODE` | finhack 回测按哪套撮合规则（传给 finhack 子进程） | 研究工具发起的回测由 QuantMan 注入 `versioned`（按模拟当日有效的规则版本撮合） | 研究门禁要求这一口径；`quantman finhack -- …` 命令行透传时，设了就原样带过去，不设也补成 `versioned`——运行记录如实写下当时的环境 |
| `HELMOPC_SPEC` / `FINHACK_REF` | 构建参数：镜像里装哪个 HelmOPC、取 finhack 的哪个提交（容器构建） | `helmopc[webui]>=0.9.4,<0.10` / 钉住的上游提交 | 写进 `.env` 再 `docker compose build`；到不了 PyPI / GitHub 时指到本地源码包，见排错「`docker compose build` 拉不到东西」 |
| `QUANTMAN_UNIT` | 线上目录合并后自动重启时操作的服务单元（`deploy/restart-online.sh`） | `quantman.service` | 只在钩子脚本里读；怎么挂见[部署](deploy.md) |
| `QUANTMAN_SERVER_TOKEN` | 自动重启后核对健康用的访问令牌文件 | `~/.quantman/var/server_token` | 只读文件、不打印；读不到就不重启（重启之后没法核对） |
| `QUANTMAN_TRUST_PROXY` | 经反向代理访问时，按请求头 `X-Forwarded-For` 判定访问来源 | 不设：按连接的对端地址算 | 转发器在同一台机器上、会带这个头时才设（设成非 `0` 的值；`0` 等于不设）；不设时控制面只看得到代理的回环地址，分不出本机与外网 |

标「内部变量」的三行不面向用户：两行由 `quantman init` 写进配置、启动引擎时再注入，一行由控制面下发任务时设——列在这里只为源码读到的每个变量都有出处，不用手设。
这张表由用例守着（`tests/test_docs_consistency.py`）：源码或部署脚本里新读一个变量而没写进表，测试直接判红。

`quantman doctor --online` 会把必需项的真实状态列出来；改了环境变量不生效时先看它的「←」标注——每一项都写着值是从哪来的。

## 支持边界

| 平台 | 状态 |
|---|---|
| Linux（Ubuntu 22.04 / Debian 12） | 已实测：pip、Compose、镜像内 finhack 到真实回测 |
| macOS / Windows | 命令行与进程层做了适配，**没有真机验证**；Docker Desktop 可用镜像 |
| Python | 3.11–3.12（QuantMan）；finhack 的环境独立，3.11.5–3.13 |
| CPU 架构 | 镜像只发了 amd64；arm64 自己 `docker compose build` |
| 安装渠道 | PyPI（`pip install quantman`，0.1.1 起）、发布页的 wheel 与源码包、GHCR 镜像（`0.1.7` / `slim-0.1.7` 等版本标签） |

## 排错（按报错查）

**`docker compose up` 之后浏览器打不开 127.0.0.1:8793**
先看日志：`docker compose logs --tail=80 quantman`。最常见是首次启动还在初始化（建数据根、起 finhack 服务要十几秒）；
`docker compose ps` 显示 `Restarting` 时，日志里通常写着 `config.yaml` 解析失败或 `.env` 里的变量没填。

**`doctor` 说「未配置模型端点」**
这是必需项：QuantMan 靠大模型做研究，没配任何研究都跑不起来。容器里在 `.env` 写 `HELMOPC_PROVIDER / HELMOPC_BASE_URL / HELMOPC_API_KEY / HELMOPC_MODEL`
（二选一的协议形态见 `.env.example`），改完 `docker compose up -d`；pip 安装用 `quantman model set --preset <预设> --api-key-stdin`。
回落到 `~/.claude/settings.json` 的提示意思是「现在借用的是别的工具的配置，换机器就失效」。

**`model test` 报 401 / 404 / 429**
401：密钥错或没带；404：地址不对——OpenAI 兼容形态一般以 `/v1` 结尾、Anthropic 形态是 `…/api/anthropic`；模型名带 `[1m]` 这类客户端标记会被网关拒
（已自动剥掉）；429：账户速率限制或用量上限——在「设置 → 端点池」加一个别的网关做备用，被限流时会自动换端点续跑。

**`docker compose build` 拉不到东西**
构建要从 PyPI 装 HelmOPC、从 GitHub 取 finhack 的源码。到不了 GitHub 时用 finhack 的本地源码包（`deploy/make-finhack-tarball.sh <提交> <finhack 仓库路径>`，
要在有 finhack 检出的机器上跑），放进 `deploy/finhack/` 构建会自动优先用；到不了 PyPI 时用 HelmOPC 的本地源码包：
`deploy/make-helmopc-tarball.sh <提交> <HelmOPC 仓库路径>`，再在 `.env` 里写
`HELMOPC_SPEC=helmopc[webui] @ file:///tmp/helmopc-src/helmopc-<提交>.tar.gz`；finhack 的源码包放进 `deploy/finhack/` 构建会自动优先用。
PyPI 慢就给构建加镜像源：`docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`。
网络带宽实在不够（几百 MB 的依赖要跑很久）就别从源码构建了：走路一，用预构建镜像。

**`finhack server run` 起不来 / 页面显示 finhack 不可达（503）**
镜像里 `finhack check --target=data` 能过但服务起不来，多半是系统库：`finhack` 的 HTTP 服务会加载 lightgbm，需要 `libgomp.so.1`——
自己改 Dockerfile 时别把 `libgomp1` 省掉。日志在数据卷的 `/data/var/finhack-server.log`：`docker compose exec quantman tail -40 /data/var/finhack-server.log`。

**行情没挂上：`doctor` 或 init 提示「行情源不存在，未挂接：/mnt/market」**
把行情目录只读挂进容器（`compose.yaml` 里取消注释那一行，容器内路径缺省 `/mnt/market`）。已有数据根之后才挂的，补一条：
`docker compose run --rm quantman quantman init --finhack-market /mnt/market`。33 个内置任务里 30 个不依赖它。

**`pip install quantman` 报 `No matching distribution found`**
`pip install quantman` 需要 Python 3.11+（3.10 会报 `Could not find a version … (from versions: none)`）；要装指定版本用 `pip install quantman==0.1.7`。

**`pip install` 报 Python 版本不符**
QuantMan 要 3.11+；finhack 要 3.11.5–3.13（3.10 及以下、3.14 都不行）。两个解释器可以各用各的。
Ubuntu 22.04 自带的是 3.10，`python3.12` 找不到时先装：`sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt update && sudo apt install python3.12 python3.12-venv`。

**`quantman init` 之后打开的还是「Dashboard 尚未构建」的占位页**
源码检出要先构建前端（`cd web && npm ci && npm run build`），再跑一次 `quantman init`——它会把配置里的前端目录从占位页切到 `web/dist`
（输出里写着「config.yaml   已更新（前端目录：web_placeholder → dist → <检出>/web/dist）」）。旧版本的重跑 init 只打印新目录、不改配置，需要升级到含修复的版本。

**下发的任务一结束就停，详情页写着「模型端点拒绝了请求」**
徽标会直接写原因：「密钥无效」（HTTP 401）/「无权限」/「欠费」/「地址不对」/「被限流」/「连不上端点」。按提示改——多数是到「设置」页核对密钥
并点「测试连接」；改好后在那次研究的详情页带着要求续跑一轮。

**`quantman data fetch-open` 报「本机未装 akshare」**
开源数据接口是可选依赖：`pip install -e ".[open-data]"`（或 `pip install akshare`）。安装命令里带上这个 extra 就不会遇到。

**Windows / macOS 上 `quantman init` 说无法创建符号链接**
面板与行情是符号链接只读挂接：Windows 要开发者模式或管理员权限；创建不了就只是告警，配置里仍写源路径，agent 可以用 `--panel` 指定绝对路径。

**端口被占**
`8793`（dashboard）被占时在 `.env` 里写 `QUANTMAN_PORT=18793`。finhack 服务只在容器网络内的 `5000` 监听、不往宿主发布，
宿主的 5000 被占与它无关；`FINHACK_HOST_PORT` 只在单独部署 finhack 镜像时适用（见[部署](deploy.md#独立-finhack-镜像)）。

**远程访问要令牌**
容器内服务监听 `0.0.0.0`，非回环地址强制要访问令牌：`docker compose exec quantman cat /data/var/server_token`；
用域名或 IP 访问还要把它加进 `/data/config.yaml` 的 `server.extra_hosts`，改完重启容器。
经 nginx / caddy 这类反向代理转发时，控制面只看得到代理的回环地址——要让它分得清外网，给服务设 `QUANTMAN_TRUST_PROXY=1`（转发器须带 `X-Forwarded-For`）；不设的话宽限期（14 天）内从外网访问也会被当成本机放行。过了宽限期一律要令牌。

**想从自己的 IDE / agent 里用 QuantMan**
`quantman mcp` 把它作为 MCP stdio 服务暴露出去（只读 + 下发任务）：在客户端的 MCP 配置里写
`{"command": "quantman", "args": ["mcp"]}`（Docker 部署用 `docker compose exec -i quantman quantman mcp`）。见 [MCP](mcp.md)。

**其它**
`quantman doctor --online` 会把每个必需项的真实状态列出来；还是不行就带着 `doctor` 的输出提 issue。
