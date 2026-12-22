# 按现象排错

> 读者：已经装好、服务也起来了，但某个环节不对的人。前提是你知道「看到的是什么」，不知道「该搜哪句报错」——
> 手上有报错原文的，去[安装与排错](install.md)的「排错（按报错查）」。

## 先找日志和诊断命令

| 想看什么 | 在哪 |
|---|---|
| 整体体检（引擎及其接缝、模型端点、finhack 及其服务、任务超时、分析用的 Python、许可证、数据根里的残留） | `quantman doctor`（九项；`--json` 逐项给名字） |
| 模型端点通不通 | `quantman model test`（真打一次：列模型 + 一条极短对话） |
| 研究在跑什么、跑过什么、花了多少 | `quantman status`、`quantman sessions`、`quantman cost` |
| 服务自己的输出 | 前台启动的看终端；systemd 起的用 `journalctl -u <服务名> -n 200 --no-pager`；Docker 部署用 `docker compose logs --tail=80 quantman` |
| 某一次研究里引擎的报错原文 | `<数据根>/research/<工作区>/work/stderr.log`；同一目录下的 `session.json`（会话记账）与 `stream.jsonl`（事件流） |
| 任务书下发的运行日志 | `<数据根>/var/task-runs/<令牌>.log` |

服务输出里，访问日志对 URL 里携带的令牌只显示指纹（`?token=xxxx…yyyy`），不要把完整令牌贴进议题。

## 按现象查

| 现象 | 可能的原因 | 怎么办 |
|---|---|---|
| 打开面板是 401，或页面提示「需要访问令牌」（没配 `server.token`） | 宽限期已过：机生令牌起服 14 天后，本机也要令牌 | 在数据根里看令牌：`cat <数据根>/var/server_token`，填进页头 |
| 带上 `cat <数据根>/var/server_token` 给出的令牌还是 401 | 你自己在 `config.yaml` 里配了 `server.token`：生效的是配置里那一枚，令牌文件里的不作数 | 用配置里那一枚；要换就改 `server.token` 再重启（这条路没有宽限期） |
| 从别的机器打开面板是 401，写着「远程访问要带访问令牌」 | 宽限期只对本机（回环地址）生效，远程访问从第一天起就要令牌 | 在跑着 QuantMan 的那台机器上 `cat <数据根>/var/server_token`，填进页头；配了 `server.token` 的用配置里那一枚 |
| 想换一枚令牌，或让旧令牌作废 | 服务只在启动时读一次令牌，重启前旧令牌一直有效 | 机生令牌：删掉 `<数据根>/var/server_token`（或写进一枚新的）再重启 `quantman serve`；配了 `server.token`：改配置再重启。`helmopc-web token rotate` 换的是 `~/.helmopc-data` 里那一枚，对 QuantMan 不起作用（详见[常见问题](faq.md)） |
| 打开面板是 403，写着 `forbidden host` | 用了不在白名单里的域名或 IP 访问（防 DNS 重绑定） | 本机用 `127.0.0.1`；远程访问按[部署](deploy.md)「远程访问」把域名写进 `server.extra_hosts` |
| 面板能开，一发研究就失败 | 模型端点没配，或者连不上 | `quantman model test`；再看那次研究的 `work/stderr.log` |
| `quantman model test` 报「连接失败：域名解析不到 …」 | `base_url` 的域名写错，或这台机器 / 容器的 DNS 解析不了它（内网域名常见） | 核对域名拼写；容器里确认 DNS 与网络；要走代理的设 `HTTPS_PROXY`；见[模型端点配置](llm.md)「常见报错」 |
| 一发研究就 401，`doctor` 的 `llm` 写着「api_key 还是模板里的占位值」 | 照安装页 `cp .env.example .env` 之后没换密钥（`REPLACE_ME` 不是密钥） | 把 `.env` 里的 `HELMOPC_API_KEY` 换成你自己的密钥，`docker compose up -d`；pip 安装用 `quantman model set --preset <预设> --api-key-stdin` |
| 研究跑了很久不停 | 任务书没写预算，或者预算给得太大 | 任务书里写 `max_turns` / `max_backtests` / `max_tokens`，见[给它任务](tasks.md)；运行中可以在详情页插话或取消 |
| 回测类工具报「finhack 服务不可达」 | finhack 自带的 HTTP 服务没起，或地址不对 | 在 finhack 项目目录执行 `finhack server run`，见[finhack 环境准备](finhack-environment.md)；地址用 `QUANTMAN_FINHACK_SERVER` 改 |
| `quantman serve` 报 `…/config.yaml 不存在：先执行 quantman init` | 数据根还没建，或者 `--home` 指到了别处 | 先 `quantman init`；不带 `--home` 时数据根是 `~/.quantman` 或 `QUANTMAN_HOME` |
| `quantman research` 报「未配置模型端点——研究任务打不出去，这次没有起引擎」（退出码 2） | 没配模型端点，环境里也没有 `HELMOPC_BASE_URL` / `HELMOPC_API_KEY` / `HELMOPC_MODEL`；数据根不存在时也是这一句（目录不会被建出来，不会报 `config.yaml 不存在`） | `quantman model set --preset <预设> --api-key-stdin`，见[模型端点配置](llm.md)；只想确认链路通不通用 `quantman research "冒烟" --provider fake`（它会就地建出数据根，只有 `engine_home` 与 `research`，没有 `config.yaml`） |
| 改了端点之后，设置页报错、`model show` 拒绝输出 | `config.yaml` 被手改坏了（不是合法 YAML，或端点池那一节的字段不齐） | QuantMan 会拒绝读写坏文件、原文件一个字节不动；先用 YAML 校验工具找出哪一行，修好再启动 |
| `quantman doctor` 报 `upstream_residue` | 数据根里残留了上游产品的角色、技能或任务类型（旧版本写进去的） | `doctor` 会列出清单与命令；先备份再按清单删，见[部署](deploy.md)「首次启动做了什么」 |
| 升级之后想确认改过名的配置还生效吗（本版不会报「不认识的配置键或环境变量」） | 多余的配置键与环境变量一律静默忽略、不报错；旧节名 `engines.loadn` 照样读得懂（`quantman model show` 的来源仍写 `config.yaml`），下一次 `quantman model set` 才搬成 `engines.helmopc`，多余的键原样留着 | 看下面「从 0.1.0 过来」核对改过名的键；`quantman model show` 会写明端点读自哪里 |
| 下载任务到了点没跑 | 常驻的 `quantman serve` 没在跑；或上一次运行就是这一轮之后开始的（失败的那次也算跑过） | `quantman data job history <名字>` 看原因；想马上再试就 `quantman data job run <名字>`；只用命令行的人用 cron 调 `--due`，见[数据与文件管理](data.md) |
| 「文件」页或 `quantman files` 里找不到某个文件 | 它不在白名单里：系统目录、配置与密钥、隐藏文件、符号链接、会话与研究的内部文件 | 这是有意的边界；开放了哪些位置见[数据与文件管理](data.md#文件-找得到-删错了能恢复) |

## 从 0.1.0 过来

0.1.1 起底层引擎从 loadn 改名 HelmOPC（同一个框架，1.0 之前兼容旧名）：

- 配置里 `engines.loadn` 那一节改叫 `engines.helmopc`。旧节名仍然读得懂，下一次 `quantman model set` 会自动搬过去。
- 环境变量 `LOADN_*` 改叫 `HELMOPC_*`；用 systemd 起服务的，单元文件里的 `Environment=LOADN_…` 也要跟着改
  （例如 `LOADN_STEALTH` → `HELMOPC_STEALTH`）。
- 命令行 `quantman loadn` 仍然可用，它是 `quantman helmopc` 的别名。

升级步骤（pip 安装）：备份数据根里的 `config.yaml` → `pip install -U quantman` → `quantman init`（幂等，会刷新数据根里的
任务包；已存在的 `config.yaml` 不覆盖）→ `quantman doctor` → 重启服务。容器部署按[部署](deploy.md)「备份与升级」。

体检项的名字与镜像构建参数的改名是**破坏性的**：照着旧名字写的脚本要改。

## 还是解决不了

开一个议题（缺陷模板），附上 `quantman --version`、`quantman doctor` 的输出和出问题那一步的日志片段。
不要贴模型密钥、访问令牌和别人未公开的研究内容——访问令牌在日志里已经是指纹，但 `config.yaml` 里是明文。
