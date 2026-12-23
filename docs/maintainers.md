# 维护者指南：发一个版本

> 读者：有仓库写权限、负责发版的维护者（名单见 [MAINTAINERS.md](../MAINTAINERS.md)）。一键发只需要仓库网页上的操作；
> 手工发是后备路径，需要本机有仓库的写权限，并且本地环境按[贡献指南](../CONTRIBUTING.md)装好了开发依赖。

版本号遵循语义化版本；1.0 之前只递增补丁号（0.1.x），每个补丁版本都可以直接替换上一个。正式发布以**标签**为准：
发布工作流（`release.yml`）在标签上依次跑——预检 → Python 包（wheel、源码包、校验和、物料清单、签名）
→ 镜像（完整 / 精简 / 独立 finhack）→ 发布页 → PyPI（可信发布）。

## 一键发（推荐）

仓库页 → Actions → 左侧「一键发版」→ Run workflow，填两样东西：

- **新版本号**：比当前版本号大一个补丁号（只递增补丁号；升次版本号走下面的手工步骤）。
- **这一版含什么**：一段话。它原样写进变更记录的引言，第一行用作合并请求的标题与标签说明。

前置：仓库的 Settings → Actions → General → Workflow permissions 里要勾着「Allow GitHub Actions to create and
approve pull requests」（缺省令牌权限保持只读即可）——发版请求是由流程自己开的，没勾时停在开请求那一步并指路。

点下去之后流程自己做：

1. **改版本号**：`scripts/release.py bump` 把「当前版本」的写法按清单整体换成新版本号（逐文件报告出现次数），
   把 `CHANGELOG.md` 的 `[Unreleased]` 收成新版本并写上引言；徽章与站点的文档副本重新生成。
2. **核对与测试**：上一个版本号在非历史文件里一处不剩、这次提交只动了该动的文件；`ruff`、文档口径用例、打包用例、类型门。
3. **开合并请求。**
4. **等你点一下**（原因见下面），之后：等主分支的五道必需检查全绿 → 压缩合并 → 在合并提交上打附注标签
   → 把发布工作流派发到这个标签上 → 等它跑完。
5. **发完核对**：发布页五个附件齐、PyPI 上的文件摘要与发布页校验和逐条相同、PyPI 项目页说明与标签上的 README 相同、镜像标签在。

### 为什么要多点一下

流程用的是工作流自带的令牌。GitHub 的规定是：这种令牌开的合并请求，检查会停在「等待批准」，要有仓库写权限的人在请求页点
「批准并运行」（Approve workflows to run）才跑——正好把改动的版本号与变更记录看一眼。等不到（缺省约 3 小时 20 分）流程就停，
请求还开着，什么都没合并。

同一个令牌打的标签不会再触发别的工作流，所以发布由流程显式派发到标签上；合并后主分支也不会有由推送触发的持续集成与
`latest` 镜像构建——必需检查在请求头上跑过，带版本号的镜像由发布工作流产出。

### 停住了怎么办

| 现象 | 原因 | 怎么办 |
|---|---|---|
| 第一步就停：`没有可发布的内容` | `CHANGELOG.md` 的 `[Unreleased]` 是空的 | 没有要发的就别发；有就先按贡献指南把变化记进去、合并，再点 |
| 第一步就停：`这些文件也提到当前版本，却不在清单里` | 新写的地方提到了版本号，`scripts/release.py` 的清单里没有它 | 是历史提法就加进 `HISTORY_FILES`，是要跟着改的就加进 `CURRENT_FILES`（各带一句理由）。合并后再点一次发版（这一步停在开请求之前：没有请求可关、分支也没推）。看第 1 步不再停、第 2 步的「上一个版本号在非历史文件里一处不剩」也过 |
| `标签 v… 已经存在` 或 `远端已有分支 …` | 这个版本号用过，或上一次没走完 | 确认没发过：关掉上一次留下的请求、删掉分支，再点 |
| 一直停在「检查在等人批准」 | 还没人到请求页点「批准并运行」 | 去点；超过等待时限流程会自己停 |
| `有必需检查没过，不合并` | 请求头上的必需检查有红的 | 看红的那个作业；修完并合并后，关掉这个请求、删分支，再点一次（版本号还没被占用） |
| `合并被拒` | 多半是主分支刚有了别的合并、产生了冲突，或有要先解决的评审意见 | 关掉请求重新点 |
| 标签打好后 `发布流水线没有全绿` | 打包、镜像、发布页、上传里有一个作业红了 | 其余产物保留——到那次发布运行里**只重跑失败的作业**；不要重新派发（已在 PyPI 上的版本会被预检拦下，不重发） |
| 想中途取消 | — | 还没合并时关掉合并请求即可；标签一旦打了，发布不可撤回，只能按「出问题怎么办」处理 |

### 演练

勾上「演练」再点：只走到开请求——开一个标题带「【演练】」的草稿请求（分支名带 `dryrun`），不合并不打标签。
想确认检查会不会跑，到草稿请求页点「批准并运行」；看完关掉请求、删分支。

### 发完还要手工做的两件事

- **官网重发**：按 `deploy/site/deploy.sh` 的办法（先确认本地主工作树与远端主分支是同一提交），再从外面看一眼安装页的版本号。
- **线上实例升级**：在线上目录 `git pull`（合并后钩子会自动重启并核对健康）；容器部署的按[部署](deploy.md#备份与升级)切到新的镜像标签。

## 手工发（后备路径）

一键发版的流程停住又补不完、或要升次版本号时，按下面五步走；每一步都可以单独做。

### 1. 改版本号（一个分支）

从最新的主分支开 `release/vX.Y.Z`。前两件事可以交给脚本：把这一版含什么写进一个文本文件，然后跑
`python scripts/release.py bump --version X.Y.Z --summary-file <文件> --write`（版本号按清单整体替换，变更记录收口并写引言；
不带 `--write` 只报告要改什么），再跑 `python site/scripts/make_badges.py` 与 `python site/scripts/sync-docs.py`，
最后用 `python scripts/release.py check` 核对。手工改的话：改 `pyproject.toml` 与 `quantman/__init__.py` 里的版本号，然后跑：

```bash
.venv/bin/python site/scripts/sync-docs.py                      # 站点的文档副本是生成物，先刷新
.venv/bin/python -m pytest tests/test_docs_consistency.py -p no:cacheprovider
```

最后一条命令会把**所有要跟着改的地方逐行点出来**——每一条红都是一处。已知要跟的位置：

| 位置 | 改什么 |
|---|---|
| `CITATION.cff` | `version` 与 `date-released` |
| `README.md`、`README.en.md` | 「最新版本」行与日期、发布页链接、wheel 文件名、`--version` 后的注释 |
| `docs/install.md`、`docs/en/install.md` | 「装稳定版」的镜像标签、pip 以外各条路里的 wheel 文件名与链接、渠道表、排错里的 `quantman==X` |
| `site/docs/index.md`、`site/docs/en/index.md` | 当前版本、发布页链接、wheel 文件名 |
| `docs/deploy.md` | 镜像标签示例、签名核对示例里的 `refs/tags/vX` |
| `docs/compatibility.md`、`GOVERNANCE.md`、`SECURITY.md` | 版本行、支持窗口的「当前 vX」、最新正式版本 |
| `site/docs/public/badges/release.svg` | `.venv/bin/python site/scripts/make_badges.py`（量字宽要用 DejaVu Sans：`apt install fonts-dejavu-core`，或加 `--font` 指一份；漏了它徽章用例会红） |

`CHANGELOG.md`：把 `## [Unreleased]` 改成 `## [X.Y.Z] — <发版日期>`，顶上加一段引言说明这一版含什么，再留一个空的 `[Unreleased]`。

**主分支上这一刻的 `README.md` 就是 PyPI 项目页的说明**——PyPI 的说明是发版时的快照，发出去改不了，只有下一个版本能覆盖。
打标签之前先读一遍。

### 2. 验证并合并

```bash
.venv/bin/python -m pytest tests/ --ignore=tests/e2e -p no:cacheprovider      # 隔离环境全量，0 失败
.venv/bin/ruff check . && .venv/bin/python scripts/typecheck_gate.py
git commit -s -am "release: vX.Y.Z——<一句话说明>" && git push -u origin release/vX.Y.Z
```

开合并请求 → 必需检查全绿 → 压缩合并（分支保护要求线性历史）。

### 3. 打标签

```bash
git fetch origin && git checkout main && git merge --ff-only origin/main
git show HEAD:README.md | grep -n "最新版本"                  # 必须已经是新版本号
.venv/bin/python -m pytest tests/test_docs_consistency.py -p no:cacheprovider
git tag -a vX.Y.Z -m "vX.Y.Z：<一句话说明>" && git push origin vX.Y.Z
```

流水线由标签触发。进度可以匿名查（公开仓库）：

```bash
curl -s "https://api.github.com/repos/woldy/quantman/actions/workflows/release.yml/runs?per_page=3" \
  | python3 -c "import json,sys; [print(r['id'], r['status'], r['conclusion'], r['head_branch']) for r in json.load(sys.stdin)['workflow_runs']]"
```

某个作业之前因故没跑、要补：到**原来那次发布运行**里只重跑那个作业（Actions 页 → release → 那次运行 → Re-run failed jobs）。
不要对着标签重新 Run workflow：一键发版上线之后打的标签上这样跑会先预检（已经在 PyPI 上的版本不重发）；
更早的标签上跑的是那个提交里的旧版流程——不建发布页、不上传，但会用同一个提交重新构建并覆盖镜像标签
（对着已发布的旧标签这样跑过一次，镜像被同源码的构建覆盖；发布页与 PyPI 没动）。

### 4. 发完核对

一键发版的流程会自动做前三条；手工发时自己核：

1. **PyPI 的版本与文件摘要**对得上发布页的 `SHA256SUMS`：`https://pypi.org/pypi/quantman/json` 里每个文件的 `digests.sha256`，
   与发布页附件逐条比。
2. **PyPI 说明 == 标签上的 README**：`https://pypi.org/pypi/quantman/json` 的 `info.description`，与 `git show vX.Y.Z:README.md` 对比。
3. **镜像标签在**：`docker pull ghcr.io/woldy/quantman:X.Y.Z`。
4. **全新环境装得上**：新建一个虚拟环境 `pip install quantman==X.Y.Z`，跑 `quantman --version`、`quantman init`、
   `quantman research "冒烟" --provider fake` 三条。PyPI 的索引在流水线跑完后约两分钟内才刷出新版本，第一次装不到别急着判发布失败。
5. **官网**：按 `deploy/site/deploy.sh` 的办法重发（先确认本地主工作树与远端主分支是同一提交），再从外面看一眼安装页的版本号。

## 5. 出问题怎么办

- **PyPI 不允许重传同一个版本号**，发出去的文件也不能删：有问题就在 pypi.org 的管理页把这一版 **yank** 掉，修完发下一个补丁版本。
  yank 只能在网页端登录操作（可信发布只管上传），提前确认自己有项目的管理权限。
- 镜像标签与发布页的附件可以删掉后重打——这是删除类操作，先确认再动。
- 流水线某个作业红了：其余产物保留，修好后只重跑那个作业。

## 回滚一个已发布的版本

已发布的版本撤不回来，所谓回滚是：yank 坏版本 + 发一个修好的补丁版本；线上实例按[部署](deploy.md#备份与升级)切回上一个镜像标签
或 `pip install quantman==<上一个版本>`，数据根的配置向后兼容（旧节名、旧环境变量名在 1.0 之前都读得懂）。
这一条说的是「旧配置给新版本读」；反方向只在相邻版本之间成立：回滚到改名前（≤ 0.1.0）的版本时，现版本写进 `config.yaml` 新节
（`engines.helmopc`）的模型端点旧版读不到（`doctor` 报「未配置模型端点」），回滚后要重新 `quantman model set`。
