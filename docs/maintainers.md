# 维护者指南：发一个版本

> 读者：有仓库写权限、负责发版的维护者（名单见 [MAINTAINERS.md](../MAINTAINERS.md)）。前置：本机有仓库的写权限，
> 并且本地环境按[贡献指南](../CONTRIBUTING.md)装好了开发依赖。

版本号遵循语义化版本；1.0 之前只递增补丁号（0.1.x），每个补丁版本都可以直接替换上一个。发布靠主分支上的附注标签触发，
流水线一共四个作业：Python 包（wheel、源码包、校验和、物料清单、签名）→ 镜像（完整 / 精简 / 独立 finhack）→ 发布页 → PyPI（可信发布）。

## 1. 改版本号（一个分支）

从最新的主分支开 `release/vX.Y.Z`，改 `pyproject.toml` 与 `quantman/__init__.py` 里的版本号，然后跑：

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
| `site/docs/public/badges/release.svg` | `.venv/bin/python site/scripts/make_badges.py`（漏了它徽章用例会红） |

`CHANGELOG.md`：把 `## [Unreleased]` 改成 `## [X.Y.Z] — <发版日期>`，顶上加一段引言说明这一版含什么，再留一个空的 `[Unreleased]`。

**主分支上这一刻的 `README.md` 就是 PyPI 项目页的说明**——PyPI 的说明是发版时的快照，发出去改不了，只有下一个版本能覆盖。
打标签之前先读一遍。

## 2. 验证并合并

```bash
.venv/bin/python -m pytest tests/ --ignore=tests/e2e -p no:cacheprovider      # 隔离环境全量，0 失败
.venv/bin/python -m ruff check . && .venv/bin/python scripts/typecheck_gate.py
git commit -s -am "release: vX.Y.Z——<一句话说明>" && git push -u origin release/vX.Y.Z
```

开合并请求 → 必需检查全绿 → 压缩合并（分支保护要求线性历史）。

## 3. 打标签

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

## 4. 发完核对

1. **PyPI 的版本与文件摘要**对得上发布页的 `SHA256SUMS`：`https://pypi.org/pypi/quantman/json` 里每个文件的 `digests.sha256`，
   与发布页附件逐条比。
2. **PyPI 说明 == 标签上的 README**：`https://pypi.org/pypi/quantman/json` 的 `info.description`，与 `git show vX.Y.Z:README.md` 对比。
3. **全新环境装得上**：新建一个虚拟环境 `pip install quantman==X.Y.Z`，跑 `quantman --version`、`quantman init`、
   `quantman research "冒烟" --provider fake` 三条。PyPI 的索引在流水线跑完后约两分钟内才刷出新版本，第一次装不到别急着判发布失败。
4. **镜像标签在**：`docker pull ghcr.io/woldy/quantman:X.Y.Z`。
5. **官网**：按 `deploy/site/deploy.sh` 的办法重发（先确认本地主工作树与远端主分支是同一提交），再从外面看一眼安装页的版本号。

## 5. 出问题怎么办

- **PyPI 不允许重传同一个版本号**，发出去的文件也不能删：有问题就在 pypi.org 的管理页把这一版 **yank** 掉，修完发下一个补丁版本。
  yank 只能在网页端登录操作（可信发布只管上传），提前确认自己有项目的管理权限。
- 镜像标签与发布页的附件可以删掉后重打——这是删除类操作，先确认再动。
- 流水线某个作业红了：其余产物保留，修好后只重跑那个作业。

## 回滚一个已发布的版本

已发布的版本撤不回来，所谓回滚是：yank 坏版本 + 发一个修好的补丁版本；线上实例按[部署](deploy.md#备份与升级)切回上一个镜像标签
或 `pip install quantman==<上一个版本>`，数据根的配置向后兼容（旧节名、旧环境变量名在 1.0 之前都读得懂）。
