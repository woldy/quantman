# 常见问题（FAQ）

> 读者：刚装上 QuantMan、或者第一次跑研究的人。按「安装失败 / 权限 / 性能 / 兼容性 / 研究与模型」分组。
> 已有报错原文的，去[安装与排错](install.md)的「排错（按报错查）」更快；这里回答的是「还没报错，但不确定」的那类问题。

## 安装失败

**`pip install quantman` 说 `Could not find a version that satisfies the requirement quantman`**
多数是 Python 版本不够：包要求 3.11 或更新，Python 3.10 上报的就是这一句（不是网络问题）。Ubuntu 22.04 自带 3.10，
装 3.12 的办法与各系统的安装方式见[安装与排错](install.md)。

**一键安装脚本报「预构建镜像拉不到」**
脚本会自己退到从源码构建（需要 `git`，第一次约 10–20 分钟）。这一步也失败时，按[部署](deploy.md)的构建排错查；
常见原因是 `docker compose build` 阶段拉不到基础镜像。

**`quantman init` 提示没找到 finhack（有 ⚠，但退出码是 0）**
这一步只是跳过了「建 finhack 项目」。QuantMan 里不依赖回测的研究照常能跑；要回测时按
[finhack 环境准备](finhack-environment.md)配好，再跑一次 `quantman init`（幂等，不会动已有的配置与密钥）。

**`quantman serve` 起来了，浏览器打不开**
先看 `serve` 自己的输出：写着 `config.yaml 不存在：先执行 quantman init` 就是还没建数据根；端口被占时，pip 安装用
`quantman serve --port <端口>`，容器部署在 `.env` 里改 `QUANTMAN_PORT`。其余情况按[部署](deploy.md)「起服务」看日志。

## 权限

**打开面板全是 401，页面上提示要访问令牌**
令牌在 `<数据根>/var/server_token`（缺省数据根是 `~/.quantman`），`quantman serve` 首次启动会打印它的路径。把令牌填进页头即可；
要换一枚用 `helmopc-web token rotate`。全新部署起服后的 14 天内不带令牌也能进（宽限期，日志里有告警）。

**Docker 相关命令报权限错误**
一键脚本在开头用 `docker info` 检查过：报错通常是当前用户没有操作 Docker 守护进程的权限。把用户加进 `docker` 组后
重新登录，或者用能操作 Docker 的用户重跑安装脚本。

**接入宿主上的 finhack 环境，容器起不来或读不到文件**
finhack 环境目录只有 root 可读时，容器要以 root 运行——在 `compose.yaml` 的 `quantman` 服务里加 `user: root`。
三个挂载必须是同路径，详见[部署](deploy.md)「接入宿主上的 finhack 环境」。

**报文件权限错误**
QuantMan 的全部落盘都在数据根（`~/.quantman` 或你用 `QUANTMAN_HOME` 指定的目录）。换用户、或用 `sudo` 跑过一次命令，
都会让里面的文件归属混掉：先 `ls -la <数据根>` 看归属，把属于别的用户的文件改回来，或者换一个新的数据根。

## 性能

**一次研究要多久、花多少 token**
取决于任务书。预算（轮数、回测次数、token 上限）写在任务书里，见[给它任务](tasks.md)；已经花了多少用 `quantman cost` 看。
只想确认链路通不通、不想花 token：`quantman research "冒烟" --provider fake`。

**需要显卡吗**
QuantMan 自己不做推理，模型在你的端点那一侧。只有把本机的 Ollama / vLLM 当端点时才取决于本机算力，
配法见[模型端点配置](llm.md)。

**面板的数据曲线 / 实时流不刷新**
看[兼容性](compatibility.md)的「dashboard 接实时流要注意」。

## 兼容性

**支持哪些操作系统、哪些 Python 版本**
Linux 实测过 pip、Docker Compose 与镜像内的 finhack；macOS / Windows 做了命令行与进程层适配，没有真机验证。
Python 要求 3.11–3.12。完整表格见[安装与排错](install.md)「支持边界」与[版本兼容矩阵](compatibility.md)。

**pip 装到的 HelmOPC 版本，和文档里写的不一样**
`pip` 会装依赖范围内的最新版 HelmOPC（`pip show helmopc` 看装到了哪一版）；仓库的 `constraints.txt` 钉的是逐项验证过的那一版。
两端都在夜间回归里跑。

**loadn 和 HelmOPC 是什么关系**
同一个框架的新旧名字：2026-12-18 起改名 HelmOPC，1.0 之前兼容旧名。旧配置里的 `engines.loadn` 与 `LOADN_*` 环境变量仍然读得懂。

**能接 qlib 这类开源工具吗**
能。约定见[工具接入](tool-integration.md)，多品种研究的用法见[多品种研究](multi-asset.md)。

## 研究与模型

**`quantman research` 退出码是 124**
墙钟超时：这一轮没做完。原因与续跑办法见[给它任务](tasks.md)；终端上 `[原因]` 那一行说的是这一轮为什么没成。

**`quantman model test` 报 401 / 404 / 429**
401 是密钥错或没带；404 多半是地址不对；429 是账户限速或用量上限——按[模型端点配置](llm.md)「常见报错」处理。

**研报说「完成」，内容却是空的或乱码**
这是引擎空转，门禁会判出来（记录里标 `degenerate`），不会算作通过。看那次研究的 `work/stderr.log` 与
[研究门禁](tasks.md)的说明。

**`quantman archive export` 导出的包里为什么没有 `secrets.yaml`**
导出包缺省不带各工作区的密钥文件——包会被拷走、发给别人。确实要带（比如做冷备份）加 `--include-secrets`；
清理归档前的核对会同步跳过它。
