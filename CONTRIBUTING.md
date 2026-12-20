# 贡献指南

谢谢你想让 QuantMan 变得更好。这个仓库的规矩不多，但每一条都是踩坑换来的。

## 开发环境

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev,lab]"          # HelmOPC（agent 框架，曾用名 loadn）作为依赖从 PyPI 一起装
.venv/bin/quantman init          # 建数据根（~/.quantman）
.venv/bin/quantman model set --preset <预设> --api-key-stdin
cd web && npm ci                 # dashboard
```

没配模型密钥也能改代码：`quantman research "…" --provider fake` 是零 token 冒烟，
测试套件（`pytest`）默认强制 fake provider，不会连真实端点。

数据根同样有硬闸：`HOME` 下有真实数据目录（`~/.quantman`，或 HelmOPC 平台自己的 `~/.helmopc-data`——
审计账本落在那里）、或环境里的 `QUANTMAN_HOME` / `HELMOPC_WEBUI_HOME` 不在临时目录时，整个套件拒绝开跑
（退出码 4），一条用例都不跑。本机装过 QuantMan（或跑着 HelmOPC 平台）时这样跑：

```bash
HOME=/tmp/qm-test-home .venv/bin/python -m pytest tests/ -q           # 单元 + 集成
# 端到端要用真实的 HOME（浏览器装在 ~/.cache）：两处数据根都钉到临时目录
QUANTMAN_HOME=/tmp/qm-test-root HELMOPC_WEBUI_HOME=/tmp/qm-test-webui .venv/bin/python -m pytest tests/e2e -q
```

## 测试

```bash
.venv/bin/ruff check .                                   # lint
.venv/bin/python -m pytest tests/ -q                     # 单元 + 集成（零 token）
.venv/bin/python -m pytest tests/e2e -q                  # 真浏览器冒烟（需要 playwright）
.venv/bin/python scripts/typecheck_gate.py               # 类型基线不退化（mypy 在 [ci] 里，按 constraints.txt 钉版本）
```

三条纪律：

1. **每个判定门至少一个反向用例。** 只测「应该通过」的用例等于没测——它证明不了门在拦东西。
   本仓库的对赌用例都长这样：`test_xxx_fails_closed_when_yyy`。
2. **改 UI 必须真浏览器确认元素存在。** 有过 build 全绿、按钮压根没渲染的事故（字符串替换没命中）。
   `tests/e2e/test_ui_smoke.py` 会真的点一遍。
3. **数值模块用「手算得出」的数当真值。** 不许拿「跑通了」代替「算对了」。
   例：`tests/test_lab_attribution.py` 里两行业的 Brinson 三效应是 0.003 / 0.005 / 0.003。

还有一条不针对代码：**文档里的数字不靠记忆。** 任务数、工具数这类会变的数字，改了源头就同步改文档——
`tests/test_docs_consistency.py` 会拿任务库的实际数量去对 README、部署文档与镜像文件里的写法，不一致直接判红。
改了命令行（新增或改名子命令）就重新生成 `docs/cli.md` 的命令树（`python scripts/gen_cli_reference.py`）——
用例会拿它和实际的命令树逐条对。

## 提交

- 格式：`type(scope): 一句话说清改了什么`，`type` 用 `feat / fix / docs / test / refactor / chore`。
  正文写**为什么**，不是复述 diff。
- 一次提交只做一件事。分而治之，别把五个修复塞进一个 commit。
- 每个提交带一行 `Signed-off-by`（`git commit -s`，[DCO 1.1](https://developercertificate.org/)）：你声明有权提交这段代码。
  能签名就签名（`git commit -S`，GPG / SSH 均可）——不是必需，但欢迎。
- 改了行为就更新 `CHANGELOG.md` 的 `[Unreleased]`。
- 新增依赖要说明理由，并尽量放进 optional extras（`[lab]` `[open-data]` …）——
  最小安装不应该被迫拖进 pandas/scipy。

## PR

1. 先开 issue 说清楚问题与方案；**会改架构的先开设计提案**（模板见下一节）。
2. PR 描述按模板写：解决什么问题、怎么验证的（跑了什么、看到什么）、有什么没做。
3. 五道必需检查必须全绿才能合并：`python`（ruff + 零 token 全量测试 + 覆盖率 ≥ 80% + 依赖审计）、`types`、`web`、`e2e`、`docker`。
   涉及数值的改动请附上对赌用例。
4. 主分支要求线性历史：合并时用 **Squash and merge**（或先变基）——一个 PR 在主分支上是一条提交，
   所以 PR 标题要写清改了什么，正文写清为什么。
5. **评审时限**：维护者的目标是 7 天内给出首次回应；超时你可以在 PR 里 @ 维护者催一下。
   「请求修改」后两周没有回应的 PR 会被标成 `stale`，再两周关闭——随时可以重开。

## 提案（会改架构的改动）

新依赖、新的一层、改数据流、改许可或安全边界、改门禁的裁决规则——先用
[设计提案模板](https://github.com/woldy/quantman/issues/new?template=proposal.md) 开一个 `rfc` issue：
要解决什么问题、方案、不做什么、怎么验证（可判定的验收）、风险与回滚。判定规则见 [GOVERNANCE.md](GOVERNANCE.md)「决策」。

## 边界（不要提的 PR）

- **不要 `import finhack`。** 它是外部程序，只能 CLI/HTTP 调用（`tests/test_license_boundary.py` 会拦）。
- **不要改 HelmOPC 源码来解决 QuantMan 的问题。** 用公开缝（entry point 组、`server.frontend_dist`）。
- **不要把私有数据路径带进代码或文档。** 开源发布不含任何本地数据。
- **不要提交密钥。** `.env` 在 `.gitignore` 里，但 `config.yaml` 也可能在你的工作区——提交前看一眼 `git status`。

## 行为与安全

参与本项目即同意 [行为准则](CODE_OF_CONDUCT.md)。安全问题**不要**开公开 issue：按 [SECURITY.md](SECURITY.md)「报告漏洞」
走私密渠道（优先用仓库页的 **Security → Report a vulnerability**）。

## 报告问题

提 issue 时请给：`quantman doctor` 的输出、`quantman model show` 的输出（密钥是指纹，安全）、
复现步骤、`quantman --version` 与引擎版本（`quantman doctor` 里有）。涉及某次研究跑坏了，把工作区的 `work/stderr.log`
尾部贴上（注意别贴私有数据）。仓库页的 **New issue** 里有缺陷报告、需求、设计提案三种模板。
