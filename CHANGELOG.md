# Changelog

本文件记录 QuantMan 的全部值得注意的变更，格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循语义化版本。QuantMan 依赖 loadn（agent 框架），直接从 PyPI 安装 `loadn[webui]>=0.7.96`。

## [Unreleased]

### Fixed — 2026-12-17：夜间回归的「loadn 上界之外」作业从第一次运行起就必红

工作流 12-16 进入主分支后，第一次真实排期运行发生在 12-17 00:55 UTC（比排期晚约五个半小时）：三个作业里
「依赖漏洞每日一查」与「不带约束装最新依赖」通过，「loadn · 上界之外的新版本」失败——但它不是兼容性问题。
这个作业先按要求删掉 pyproject 里 loadn 的上界再跑全量，而全量里有两个打包用例专门断言「上界写着」
（依赖声明带兼容上界、wheel 的元数据里有依赖声明）：删了上界它们必然红。那次运行（https://github.com/woldy/quantman/actions/runs/49945925677 ）
2 失败 / 691 过，失败的就是这两条；
实际装到的是 loadn 0.7.101（还在区间内——上界之外的版本尚未出现）。

- 这两个用例验的是声明而不是兼容性，在这个作业里排除（常规持续集成照跑它们）；排除名单里的用例名核对过真实存在。
- 本地照作业的做法复现：删上界后 2 失败（与线上同一对）、按排除名单跑通过、没删上界的原样树照跑通过。
- 说明：自检报告里「夜间回归一次都没被排期触发」是 12-17 01:00（UTC）之前的现状，之后它自己触发了。

### Security — 2026-12-16：代码扫描的 74 条告警——路径与命令行两类由代码改动消除，余下 5 条核对后加带理由的源码注记

拿到管理员令牌后第一次读到代码扫描结果：74 条未处理告警，四类规则。逐条追了数据流的起点与落点
（起点全部是接口参数或请求正文），**没有一条能越出工作区**——守卫一直都在，只是 68 条用的是
`pathlib` 的 `resolve()` + `is_relative_to()`，这条规则不认（它只认 `os.path.normpath` / `abspath` /
`realpath` 加 `startswith` 守卫）。在本机用同版本的 CodeQL 2.27.7 跑整套代码扫描查询，与线上逐条对上
（74 条）；每一步改写都先在实验树上量出结果，再落到分支：

- **路径穿越（68 条）→ 0**：三道守卫换成它认的写法，语义不变——工作区解析（必须是研究根目录的直接子目录）、
  工作区内相对路径解析（解析后必须仍在白名单子树里、子树根本身不能是符号链接）、经验条目 id 与证据路径。
  相关 157 个用例全过，没有新增告警。
- **命令行注入（1 条，critical）→ 0**：下发时任务 id 与 provider 先按白名单字符集核验（id 与任务库同一口径）；
  **用户给的参数不再进命令行**——写进一份 0600 的下发请求文件，路径经环境变量交给子进程，命令行里只有
  `--request` 开关与数据根。这同时修掉一个真实的泄露面：此前用户写的补充要求出现在子进程的参数里，
  同机其他人 `ps` 就能看到；以连字符开头的值也到不了参数解析那一步。命令行侧 `task run --request`
  逐项核对键与类型。日志与请求文件共用一个落点，解析后再核一次前缀（文件名由任务 id 拼成）。
  传路径用的内部变量 `QUANTMAN_LAUNCH_REQUEST` 写进了安装页的环境变量表——#20 新加的守卫用例在两个请求叠在一起时点名了它。
- **明文记录密钥（3 条）与异常文本（2 条）**：核对后是按设计的行为——打印的是密钥指纹（首尾各 4 位 / 3 位），
  带回的是任务书解析错误与缺失文件的原因（不含堆栈），面向登进控制面的本机用户。在这五处加了带理由的
  源码注记（实测：注记必须独占一行、紧贴落点的上一行才被识别）。注记在线上是否生效，以合并后
  Security → Code scanning alerts 为准；不生效就按同样的理由在页面上关闭并留话，不假装它不存在。

验证：`tests/test_launcher.py` 27 例（新增 13 例，含反向验证：去掉加固就红）；全量用例（不含端到端）退出码 0；
本机整套代码扫描查询 74 → 5 条（带上压制查询再跑，这 5 条被标为已压制）。

### Security — 2026-12-17：官网站点的构建依赖离开 Vite 5（对应「安全」页的 9 条依赖漏洞告警）

- 仓库「安全」页出现 9 条依赖漏洞告警，全部在 `site/package-lock.json`：Vite 5.4.21（8 条，都是开发服务器与
  `launch-editor` 的问题，其中 1 条高危）与 esbuild 0.21.5（1 条）。它们只在构建时用到，不进发布产物，但告警挂在那里
  就是「已知漏洞未处理」。
- 依赖更新机器人修不了（它的日志：`vitepress@1.6.4 requires vite@^5.4.14`）——VitePress 最新的稳定版把 Vite 写死在 5.4，
  而 5.x 没有不含漏洞的版本。处理：`site/package.json` 用 `overrides` 把 `vite` 钉到 6.4.6（Vite 6 这条线还在出安全修复，
  6.4.6 发布于 2026-11-09），锁文件里随之变化的是 esbuild（0.25.12，连同各平台的二进制包）与 Vite 6 多出来的三个小包
  （`fdir` / `picomatch` / `tinyglobby`），其余 148 个包没动。
- 验证：站点构建通过，产物断言全过（18 个页面、554 处站内引用、无外链图片、无某一台机器的路径）。
  这一条写进主分支时，9 条告警还挂在「安全」页上——合并后依赖图重新计算，它们应自动关闭，以「安全」页读回为准。
  解除条件写在 `deploy/site/README.md`：VitePress 2.0 出稳定版后删掉这个 `overrides`。

### Changed — 2026-12-17：行情目录与面板不再有写死的缺省路径（开源项目自检 F-06）

源码里有两条维护者机器上的路径被当作缺省值到处用：行情目录 `/data/ssd2/…/demo_project/data/market` 与面板
`/data/ssd2/…/paper_exp/data/panel.parquet`。后果不只是示例不好看——没配面板的机器上，每次研究下发的任务书里都写着
面板在那个路径上（并不存在），研究员会白跑几轮；在镜像里直接跑 `quantman init` 也会提示一个别人机器上的行情路径。

- 两个常量删除。`quantman init` 的 `--finhack-market` / `--panel` 不传就**不挂**，配置里留空，输出里不再出现任何机器路径；
  要挂就显式给参数，或设 `QUANTMAN_MARKET` / `QUANTMAN_PANEL`。显式给了但不存在的行情源仍然告警（行为不变）。
- 面板工具（`QuantPanel`）在本机没配置时返回一句人话，不再去读示例文件；`finhack.panel_info` 必须显式传路径。
- 任务书：没配面板就明说「本机未配置面板」，不再把那个路径写给研究员（与 #20 是同一处改动，两边先后合并不冲突；用例在 #20）。
- 已有安装不受影响：`init` 不整份重写配置，数据根里已挂好的行情与面板照常。
- 依赖「本机恰好有那份数据」的三个用例改成从数据中枢的解析结果取路径（`market_root()` / `panel_path()`），没有就如实跳过。

独立评审又找出两处同一类的漏网点（都不在上面的改动里），一并处理：

- **随包分发的工具注册表**（`quantman/packs/tools.yaml`）里，面板一行还写着维护者机器上的路径——`quantman tools doctor` 在任何一台
  没配面板的机器上都会把它原样打给用户。改成「按本机配置解析」（`resolver: panel`）：配了就显示真实位置与大小，没配就明说并给出配置办法。
  unitrader 一行也不再带任何人的检出目录（本仓库不随带它，服务脚本路径由使用者自己给）。
- `trade.mcp_snippet()` 的缺省服务脚本路径是维护者机器上的路径——改成必须由调用方传入。
- 一条既有用例此前靠「本机恰好配了面板」才通过（干净机器上的持续集成把它判红）——改为显式给面板位置，并真的调一次工具核对返回。
- 另一条对目录布局的隐式依赖：真握手用例（`tests/e2e/test_mcp_handshake.py`）写死用 `<检出目录>/.venv/bin/python` 起服务端，
  用工作树或别的虚拟环境跑就报找不到文件——改成用跑 pytest 的那个解释器。
- 新增 6 个用例（另加 3 组非法登记的反例）守住「不猜路径」，其中一条直接扫随包注册表：出现任何 `/data/`、`/home/`、`/root/`、`/mnt/`
  开头的路径就判红。

### Fixed — 2026-12-17：开源项目自检——照抄安装页会断在 `doctor && serve`；环境变量第一次有了完整的表

- **安装页照抄会断**：`docs/install.md` 的 pip 路径把体检和启动写成一行 `quantman doctor && quantman serve`。pip 安装不带 finhack，
  体检里 finhack 一项是 ✗、退出码 1，`&&` 后面的 `serve` 根本不会执行——全新环境按文档首装时实测确认。
  改成两行，并写明这一项 ✗ 属预期（33 个内置任务里 30 个不需要 finhack）；README 中英的注释同步说明。
- **环境变量一览**（安装页新增一节，中英都有）：此前有 4 个变量全仓文档都没提（`QUANTMAN_DB`、`QUANTMAN_OPTIONS_DIR`、`QUANTMAN_UNITRADER`、
  `QUANTMAN_WEB_DIST`），另有几个只出现在变更记录里；独立评审又点出 3 个读源码才知道的（容器入口脚本的 `QUANTMAN_IMAGE_FINHACK`，与两个由
  `quantman init` 写配置、启动引擎时注入的内部变量 `QUANTMAN_MARKET_READONLY` / `QUANTMAN_PRIVATE_DIRS`）。现在每个变量一行：作用、不设时的行为、
  说明——这个请求落地时共 21 个，并由一道用例守着（代码新读一个变量而文档没跟上，测试判红；后续请求再引入变量就得跟着补表——#18 就补了 1 个）。只在开发用的浏览器门禁脚本 `web/e2e/ui_gate.py` 里出现的
  `QM_GATE_TOKEN` 不面向用户，不进这张表（写在该脚本自己的用法说明里）。
- **过时内容**：安装页还在教「`pip install "loadn[webui] @ git+https://…"` 失败怎么办」——loadn 早已从 PyPI 装，这条排错删掉；
  「一键脚本的预构建镜像随第一个正式标签发布」改成实际情况（镜像公开，`latest` 跟随主分支，每次推送另带提交号标签，拉不到时回退源码构建）。
- **示例与脚本里的作者机器路径**：部署、finhack 环境、工具接入三篇文档与 `.env.example` 里的维护者机器路径（root 用户目录下的 anaconda 环境）
  改成中性的 `/opt/conda/envs/finhack-dev`；`deploy/finhack-smoke.sh` 的 finhack 环境目录从「缺省读某一台机器上的路径」改为必填参数。
  独立评审又找出同一类残留，一并去掉：镜像实测脚本的行情目录、两个源码打包脚本的仓库路径都改成必填参数（文档与提示里的用法同步），
  独立 finhack 的编排示例换成中性路径。
- **密钥扫描**：gitleaks 8.30.1（`gitleaks git --log-opts='-n 500'`，覆盖全部历史）在主分支报 123 个提交、命中 6 条，全是测试里的假密钥
  （`sk-test-…` 一类，逐条核过）。加 `.gitleaksignore`（按提交指纹，文件头写明每条的来历）并在那 6 行标注 `gitleaks:allow`——
  同一命令在本分支 0 条（扫描到的提交数随分支增长，这里不写会漂移的数）；只扫当前提交全部文件的目录模式也是 0 条。

验证：全新环境（遮掉本机数据、空 HOME、`env -i`）按文档从 pip 走到 dashboard 与零 token 冒烟，各步退出码都有记录；
同一环境全量测试 701 过、0 失败（装到的是 loadn 0.7.101）；文档一致性 8 例、站点构建与产物断言全过。
独立评审之后补丁的复验：隔离 HOME（没配任何数据）全量 696 过、0 失败；三个脚本不给参数时只报用法、不碰任何路径；
变量表的守卫在「补这三行之前」的安装页上会点名那 3 个漏掉的变量，补后为空。

### Changed — 2026-12-16：依赖更新机器人开出的请求逐个核过，七个合并、一个挡回；约束文件开始覆盖全部可选依赖

依赖更新机器人（`dependabot.yml`）上线后开出的请求逐个处置，这是主分支**第一批经合并请求进来的改动**
（此前全部是直接推送）：

- **合并七个**：soupsieve 补丁级（#9）；`actions/setup-python` 5 → 7（#5）与 `actions/setup-node` 4 → 7（#3）——
  这两个请求自己的检查就是用新版本跑的；`docker/login-action` 3 → 4（#1）——合并后主分支的镜像工作流会真跑这一步；
  前端开发依赖 TypeScript 6 → 7、`@types/node` 24 → 26（#8）——不进运行产物，前端检查、构建与真浏览器冒烟都用新版本跑过。
- **两个只有发布流程才用到的动作，按发布说明逐个大版本核过再合**（持续集成跑不到它们）：
  `actions/download-artifact` 4 → 8（#2）——v5 只改「按编号取产物」的路径，v7 换到 Node 24，v8 改成 ESM 且校验和不符
  从告警改为报错；本仓库按名称取 `dist`、跑在托管运行机上，输入项没变。`softprops/action-gh-release` 2 → 3（#11）——
  3.0.0 只是把运行时从 Node 20 换到 Node 24；3.0.5 起重跑时替换自动生成的说明而不是重复追加。第一次打标签时会真跑一次。
- **挡回一个**：peewee 3.17.3 → 4.5.3（#10）。它的五道检查全绿，但那是假绿——对拍库 `empyrical-reloaded` 0.7.3 要求
  `peewee<3.17.4`，按约束文件装 `[lab-perf]` / `[open-data-yf]` 直接解析失败；持续集成装的几组可选依赖里没有对拍库。
  机器人暂时不再提 peewee（`dependabot.yml` 里写明原因与解除条件）；约束里的 3.17.3 已经是它允许的最高版。
- **补上让这类假绿过不了的门**：
  - 持续集成 python 作业新增一步：按 `constraints.txt` 对 pyproject 声明的**全部**可选依赖做安装预演（不落盘）。
  - `tests/test_ci_tooling.py` 两条对赌用例：预演覆盖的可选依赖必须与 pyproject 声明的一致（新加一组不会被漏掉）；
    约束里的钉版本必须满足本环境已安装包对它的版本要求（装了全部可选依赖的开发环境里，它当场报出
    「empyrical-reloaded 要求 peewee<3.17.4，约束钉的是 4.5.3」）。
- **旧结果的处理**：五个请求的「类型门」一道红，是它们的分支基点早于类型门的修复（`4a650eb`）——各推一个空提交
  触发新一轮检查后全部转绿，没有为了让它变绿去改任何断言。

### Added — 2026-12-16：研究声明（参数化前视与试验台账）、持续集成三道门与发布流水线、英文上手文档

按《全面评审与路线图》把不依赖所有者裁决的项全部做掉（路线图第 0 层里任何人能做的、第 1 层全部、第 2 层里不需要凭据的部分）。

- **研究声明**（评审点名的最致命专业缺口，此前完全没有）：`attestations.json` 新增五个键——`attempt`（本次是第几次尝试）、
  `cumulative_backtests`（本问题累计回测次数）、`model`（写出研报的模型）、`knowledge_cutoff`（模型的知识截止日）、
  `backtest_start`（回测 / 样本区间起点）。门禁逐条核对（`quantman gate check --diagnostics`，警告级、不参与裁决）：
  **回测起点早于模型知识截止日 → 标红**（参数化前视：模型的训练语料里可能已经含有回测期之后的事，代码里的前视扫描查不出，
  统计校正拦不住）；多次尝试而研报不提多重检验、累计回测次数少于本工作区的回测记录、声明的模型与会话记录里实际使用的不一致、
  研报没有「研究声明」一节 → 提醒。任务运行的裁决带着这些诊断落盘（`work/verdict.json` 的 `severity`），回灌续跑时逐条交给
  研究员补；任务书模板、研究手册、回测有效性技能写明五项与原因；会话记录自动记下引擎实际使用的模型。dashboard「证据」页：
  提醒 `!`（琥珀）、风险 `‼`（红）、研究声明清单（真浏览器用例覆盖）。按尝试次数缩水业绩要等台账攒够数据，现在只记不裁。
- **持续集成三道门**（`.github/workflows/ci.yml`）：pytest 在覆盖率下跑、分支覆盖率低于 80% 判红（实测 85%，配置在 pyproject 的
  `[tool.coverage]`）；mypy 基线棘轮（`scripts/typecheck_gate.py` 对照 `.mypy-baseline.txt` 的 144 条：不许比基线多，修掉了就收紧）；
  `pip-audit` 依赖漏洞审计（实测 158 个依赖无已知漏洞；已接受的条目在 `scripts/audit-ignore.txt` 逐条带原因）。另有独立的
  `e2e` 作业：构建 dashboard + playwright/chromium，真浏览器冒烟在持续集成里真跑（此前被跳过）。
- **依赖可复现**：`constraints.txt`（158 条，全新环境 dry-run 解析通过）钉住持续集成与开发环境的依赖；`[ci]` 可选依赖；
  loadn 加兼容上界 `>=0.7.96,<0.8`（Dockerfile、compose、兼容矩阵同口径）；`nightly.yml` 每天不带约束装区间内的最新版本、
  并试上界之外的 loadn——「上界该不该抬」每天有答案。`dependabot.yml` 每周提依赖更新（pip / 动作 / 前端 / 镜像）。
- **动作钉到提交哈希**（15 个，原先是可被移动的大版本标签）；`codeql.yml` 代码扫描（Python 与 TypeScript，每周全量）；
  每条工作流显式最小权限、没有 `pull_request_target`。`tests/test_ci_tooling.py` 守住这些承诺。
- **发布流水线**（`release.yml`）：标签版本必须等于 pyproject 的 version；wheel（**自带 dashboard 构建产物与工具包**）+ sdist +
  `SHA256SUMS` + 干净环境安装检查（`scripts/check_install.py`：界面与工具包都在、init 不落占位页、任务库 33 个）+ CycloneDX
  物料清单 + cosign 无密钥签名；三个镜像附构建证明与物料清单；发布页挂全部产物。发布到 PyPI 仍是所有权人的动作。
  **镜像工作流不再在标签上触发**——此前两条流水线在同一个标签上都写 `:<版本>`，第一个正式发布的镜像可能被另一条覆盖。
- **打包形态的断言**（`tests/test_packaging.py`）：真构建 wheel，核对 packs/**、界面产物、依赖声明进元数据、入口点与项目链接。
  写这条用例时实测抓到一个会让包**丢失全部依赖**的错误：`[project.urls]` 表头插在了 `dependencies` 之前，后面的键被挤进了那张表。
- **开源门面**：中英 README 加免责声明；英文快速开始与中文对齐（extras、前端构建、demo seed）；`CONTRIBUTING.md` 补提交签署
  （`Signed-off-by`）、设计提案流程、评审时限、行为与安全；`GOVERNANCE.md` 补维护者加入与退出、支持窗口、发布节奏、弃用、安全时限；
  `MAINTAINERS.md`、`CODEOWNERS`、设计提案与安全联系的议题入口、合并请求模板；`CITATION.cff`；`pyproject` 补项目链接与按国际检索
  习惯写的关键词。**英文上手文档三篇**（`docs/en/`：安装与排错、模型端点、给它任务）接入官网的英文文档区。
- **文档数字不再靠记忆**（`tests/test_docs_consistency.py`）：任务库的数量一变，没跟着改的文档直接判红——全仓旧口径
  （中文 README「18 个」、英文「30 built-ins」、部署与镜像文件里的「30 个里 27 个」）统一为 33 / 30 / 24；中文任务总表与任务库
  逐个 id 对账；英文文档里拆开写的数字、站点英文侧栏、跨行的行内代码段（会让站点构建失败）都在内。

### Fixed — 2026-12-16：路线图第 1 层的六处缺陷（全部由独立评审实测过）

- **R1 研究列表一次请求扫三遍**（`runs.py`）：`load_runs` 被调 3 次、其中 2 次不带 limit 的全量扫描，只为了算 `total` 与在跑研究的
  集合差。改成一次请求只扫一遍，切片与计数从同一份结果上取。实测合成 1,000 个工作区：552 毫秒 → 85 毫秒，返回内容逐字段不变。
- **R2 日志尾部把整个文件读进内存**（`launcher.tail`）：105 MB 的日志取末尾 4000 字符要 171 毫秒、峰值内存 420 MB，控制面的
  「任务运行」页一次读 12 份要 2.1 秒。改成从文件尾部按字节定位：0.148 毫秒、峰值内存 36 KB，12 份 0.38 毫秒；与整份读取
  逐字符一致（多字节字符截断、换行归一、非法字节、文件比 n 短、空文件、不存在都有参数化用例）。
- **R4 「存为任务」手拼 YAML 写坏任务库**（`api.py` → `tasks.render_task_file`）：标题「收益: 年化 20%」写出的文件不是合法 YAML、
  以井号开头会丢标题、一万字的标题被原样接受、换行可以覆盖前面的 `id` 键。改成结构化序列化 + 写前按任务库的读法回读一遍
  （回读不回来的不出厂）+ 标题单行化截断到 80 字；非法的预算与 gate 直接 422。
- **R5 一个坏任务书拖垮整个任务库**（`tasks.scan_tasks`）：此前 `load_tasks` 遇到任一坏文件整体抛错——任务列表、下发接口、
  研究列表全部 500，直到有人手工删文件。现在坏的那份跳过并点名（`task list` 退出码 1 并列出原因，`/tasks` 带 `problems`，
  dashboard 任务库页提示），其余照常。
- **两个真环境用例在没有 finhack 的机器上显示失败而不是跳过**（`test_finhack.py`、`e2e/test_acceptance.py`）：跳过条件按
  「全局能不能解析」判，执行却在临时数据根里——finhack 只登记在真实数据根配置里的机器上必红。改成跳过条件与执行用同一个解析结果。
- **读文件的缓存超过上限整体清空**（`sessions.py`、`runs.py`）：合成 1,000 个工作区时连续三次加载研究记录，事件流被真实打开
  1000 / 1000 / 1000 次，命中率 0%。换成按最近使用淘汰的有上限缓存（`quantman/_cache.py`），上限放到一万个工作区：1000 / 0 / 0。

### Security — 2026-12-16：自定义工具守卫的两处绕过，与研究子进程的环境

- **占位符放在可执行文件位置可绕过「不经 shell、只读」**（`customtools.py`，评审实证）：说明写 `argv: ["{bin}", "-c", "<任意代码>"]`
  能通过校验且被标成只读——研究员传 `bin=sh` 就是一条无需审批的命令执行通道。现在占位符只能出现在参数位置；finhack 的
  collector / kline cache 按解析到的真实文件名判（绝对路径与改了名字的符号链接此前可绕过）；调用时再核对解析到的可执行文件
  与说明里登记的一致；HTTP 工具不跟随重定向；地址落在 finhack 自带服务上时强制走只读白名单（固定地址的 `/api/backtests/run/1`
  此前能打）。`SECURITY.md` 第 47 行那三条被证伪的承诺按修复结果改写。
- **研究子进程继承控制面的全部环境变量**（`agent.research_env`）：从带第三方令牌的终端启动时，`--yolo` 下的研究员读得到每一个密钥。
  改成白名单（`LOADN_*` / `QUANTMAN_*` 前缀、PATH / HOME / 语言时区、代理与证书、外部工具的解释器指针），确需透传的在
  `config.yaml` 的 `engines.loadn.pass_env` 里点名（写错直接报错，不静默忽略）。用哨兵变量端到端实测：引擎进程的环境里看不到它。
- **安全联系渠道**：GitHub 接口实测「私有漏洞报告」开关是**关闭**的（治理评审说已开着，不成立）——`SECURITY.md` 与
  `CODE_OF_CONDUCT.md` 改成不依赖该开关的两步渠道（优先私密报告入口；入口不可用时开一个不含细节的 issue 要私密渠道）。

### Changed — 2026-12-15：仓库公开后的开源门面（PyPI 依赖、CI 转绿、官网站点、清理示例机器路径）

用户把仓库可见性改成 public，并要求以高标准开源项目来完善。逐项：

- **loadn 钉点：源码提交 → PyPI。** 上游已发 v0.7.96（含白标缝、完工自检两类误判修复、可配的 Task 子代理超时，
  以及「完工自检不再被写法不同的同名文件咬住」）。依赖改成 `loadn[webui]>=0.7.96`（pyproject、Dockerfile 缺省、
  compose、`.env.example`、CI、README 中英、install / deploy / compatibility 文档、CONTRIBUTING 一并改）；
  安装少一步、不再要求构建机能访问 GitHub 上的 loadn 仓。到不了 PyPI 时仍可用本地源码包。
- **公开仓库的 CI 转绿。** 仓库公开后每次 push 的 python 作业都是红的（日志匿名拿不到）。在与 `ci.yml` 同形的
  容器（`python:3.12-slim` + PyPI 上的 loadn + 仓内 extras）里复现：只有 `tests/test_bootstrap.py` 两个用例——
  它们假设「第一条告警」是 finhack 建项目失败，而 CI 上 dashboard 没构建、`init` 会先给一条「未构建」告警。
  改成不假设顺序；同形环境里复验通过（loadn 0.7.96 作为依赖装上）。
- **一键安装不再卡在一句 pull 失败上。** `install.sh` 拉的 `ghcr.io/woldy/quantman:latest` 此前并不存在（镜像
  从没推过 registry）。新增 `.github/workflows/image.yml`：main 每次推送与打 `v*` 标签时构建并推送缺省镜像
  （latest / 短 sha / 版本号）；`install.sh` 拉不到预构建镜像时回退到源码构建并说清原因。
  首次推送后包默认私有，仓库所有者要到 package 设置里改一次 public。
- **官网站点 `site/`（quantman.cn）。** VitePress：中英首页（定位、八项能力、四步流程、快速开始、三层结构、
  现状与边界、参与和许可）+ 文档区（从 `docs/` 同步，单一真源不动；指向仓库其他文件的相对链接改写为
  GitHub 固定链接）、本地搜索、明暗主题、sitemap。部署材料在 `deploy/site/`（nginx 站点配置、rsync 发布脚本、
  备案与证书的一次性准备）。README 的 13 张截图用当前产品重拍（旧图还写着 14 个工具 / 30 个任务书）。
- **官网上线：https://quantman.cn**（含 www，HTTP/2）。上线前用隔离环境里的 nginx 对站点配置逐项断言，外网与真浏览器
  （1440 / 390 / 320 三种宽度）复核，量出并修掉六个问题：①服务器上原有的站点配置是单页应用的回落写法，
  `/docs/install` 这类地址返回的是首页、不存在的地址返回 200——改成按 `.html` 与目录索引回落、都不存在返回 404；
  ②脚本与样式没有压缩（全局压缩类型没打开）——站点内自带压缩配置；③缓存头重复且截图被缓存 30 天——带哈希的
  产物一年、截图十分钟；④首页顶部引用外部的徽章图片，对中国大陆访客经常很慢并拖住页面加载——改成随站点发布的
  静态徽章，首页不再有任何外部请求；⑤手机宽度下首页横向溢出（截图墙写死了最小列宽）；⑥文档页右上角的语言切换
  指向不存在的英文文档地址——文档只有中文版，切换一律到对方语言的首页。另补：404 页与搜索框的中文文案、
  页脚的备案号、安全头。发布脚本改为「逐文件校验后切换、上一版保留可回滚」；新增两套断言
  （`deploy/site/test_site.py`：产物——页面齐、没有死链与外链图片、没有某一台机器的路径；站点配置——起一个
  独立的 nginx 对路由 / 404 / 缓存 / 压缩逐项核对），CI 加 `site` 作业。
- **清理示例机器的路径与说法。** `quantman doctor` 的 finhack 自动探测候选不再写某一台机器的 anaconda 路径
  （改为通用的 conda 位置；自己的 finhack 在别处就写进 `config.yaml` 的 `finhack_bin`——本机部署已迁过去并复验）；
  研究员档案去掉只在示例机器上成立的代理软件名；`AGENTS.md` / `CLAUDE.md`、compose 注释与部署文档里的示例路径
  改成 `/path/to/…` 占位。公开仓库卫生扫描（开发机路径 / 内网域名 / 私有数据 / 疑似凭据）：无凭据泄露。
  **尚未清理**：`quantman/paths.py` 的行情与面板缺省路径、`trade.py` / `packs/tools.yaml` 的 unitrader 服务脚本
  缺省路径——改动会波及 `init` 挂载逻辑与依赖真实数据的用例，单独一批做。

### Fixed — 2026-12-15：新部署（没有数据中枢）拉开源数据后，行情工具读不到

把本机的私有数据目录遮掉做了一次真正的新部署净室（空 HOME、最小环境、PATH 里没有 finhack）：`quantman init` 干净、
`quantman data fetch-open` 真实拉通（沪深 300 与上证指数 2005 年至今各 5331 行、招商银行 2010 年至今 4095 行，秒级），
但行情工具 `QuantMarketData` 的 `kline` 直接报「找不到行情目录」——找行情目录这一步在没有数据中枢时提前报错，
走不到读开源数据的分支，「有开源行情就能跑」的 24 个任务第一步就断。在自己的机器上从没暴露：行情目录解析的最后
候选是一个写死的示例位置，在开发机上恰好存在，于是运行时悄悄用上了真实数据中枢。

- **行情目录**：找不到就当「这台机器没有数据中枢」，`kline` 的 `auto` / `open` 直接读开源数据；只有明确要数据中枢
  （`source=hub`）时才报错，并说明没有拿开源数据冒充。行情目录解析不再回落到写死的示例位置——运行时悄悄用上真实
  数据中枢，会让「没有数据中枢的机器」这种情形在自己的机器上永远测不到（`quantman init` 在安装时的显式挂接不变）。
- **配置**：行情源在这台机器上不存在时，`config.yaml` 的 `finhack_market_readonly` 留空，不再写进一个别人机器上的路径。
- **数据体检**：`quantman data audit --file` 给行情长表（开源日线分片就是这样）时能直接体检——之前借用了收益表的
  读取器，报「缺列 time」。没有面板时的提示补一句：面板是私有数据，开源数据用 `--file`。
- 新增 3 个回归用例（修前都是红的）。依赖真实数据中枢的用例（真实小样本回测、验收）带本机 finhack 复跑 12 个全过。

### Fixed — 2026-12-15：研究员的子代理不再被写死的 300 秒掐掉（超时可配）；面板 401 变成一扇登录门

**子代理超时可配**（用户多轮反馈「Task 子代理的 300 秒超时要做成可配」）。起因是实跑：两个研究任务的独立复核
（审稿人 / 风控官）连派 6 次都撞 loadn 写死的 300 秒——到点被掐、成果不回传，研究员只能改成自检。loadn 侧已做成可配
（上游提交 `53dc108` / `d949466`：Task 入参 `timeout_s` 只能调小 > `--task-timeout` > 环境变量 > 缺省 3600）。
QuantMan 这一侧把三个配置面接通，取值由高到低：`quantman task run --task-timeout` > 任务书 `budget.task_timeout_s`
（30–86400 秒，`quantman task list` 的摘要里显示）> 数据根 `config.yaml` 的 `engines.loadn.task_timeout_s`
（命令行研究经 `LOADN_TASK_TIMEOUT_S` 进引擎环境；dashboard 那条路由 loadn 控制面读同一个键）> 引擎缺省 3600。
这一轮用了多少记在 `work/session.json` 的 `task_timeout_s`。没给就不传旗标——钉着旧引擎的部署缺省路径零影响。
- **loadn 钉点 `f447907` → `d949466`**（镜像缺省、文档、CI 一并改）。旧钉早于「Task 专属超时 3600」那笔上游修复，
  所以线上研究一直是 300 秒。`quantman doctor` 新增可选项 `loadn_task_timeout`：装的是旧 loadn 时如实告警并指路
  （认 `--help` 里的旗标，不认版本号——发布版与源码提交的对应关系会漂）。
- 引擎守则新增「派子代理」一节：一个子代理一件事、预计会超就拆小或落成后台脚本、短任务把 `timeout_s` 写小、
  被掐了不要原样重派、独立复核没做成要如实写。
- 对赌：`tests/test_task_timeout_config.py`（argv 契约 / 入口取值域 / 桩引擎端到端 / 真引擎认旗标 / 任务书解析 /
  命令行 > 任务书 > 不给 / 配置到环境 / doctor 三态）+ 现有 doctor 探针清单两处。

**面板 401 登录门**（用户：「现在登录上去 401 是怎么回事」）。查清：QuantMan 面板的访问令牌自 12-13 起没变过，
公网入口带对令牌是 200；换网络 / 换浏览器打开时本地没有令牌，接口全 401，而页面上只有侧栏脚一行
`请求失败：{"error":"unauthorized"}` 加一堆 0 的概览，没有任何登录提示。现在：任何接口回 401，主区换成居中的
「需要访问令牌」卡片（说清原因、给出取令牌的命令、输入框 +「保存并刷新」），401 后停轮询（此前一个没人管的页面
几分钟打出 90 个 401）；填错仍是门，填对刷新即恢复。对赌：真浏览器用例 `tests/e2e/test_ui_smoke.py::test_dashboard_token_gate`
（预置令牌并把文件时间前移关掉宽限期 → 门 / 停轮询 / 填错 / 填对恢复 / 轮询回到 200）。

### Added — 2026-12-15：第二批开源金融工具（因子诊断 / 绩效对拍 / 尾部风险组合 / 技术指标 / yfinance）

用户：「为我调研并引入更多的开源金融工具。」选型规则先定：许可证是 MIT / BSD / Apache-2.0（**逐个打开仓库 LICENSE 原文**）、
近期有发版、能与数值栈的 pandas 3.1 同装、不带实盘交易。产品工具仍是 QuantMan 自己的配方，外部库只当**独立裁判**。
调研与兼容性实测的完整记录在任务产物 `opensource-finance-tools-survey.md`；口径差逐条写在 `docs/libraries.md`。

- **`QuantFactor` 因子诊断**（`quantman lab factor`）：IC（逐日截面 Spearman，持有 1 / 5 / 10 / 20 日）、五分组与多空、
  因子秩自相关与头尾组换手、IC 衰减（信息半衰期）。**缺省 lag=1**（t 日收盘算因子、t+1 日收盘建仓）；`summary` 对照 lag=0，
  差一个量级就提示前视——配了一条「偷看下一天的因子在 lag=0 下 IC=1、lag=1 下只剩噪声」的反向用例。只给 `ret` 列时必须写
  `ret_convention`。与 alphalens-reloaded 0.5.1 对拍：IC / 有效日期数 / 分组均值 / 秩自相关 / 换手逐项差 < 1e-10（lag=0、1 各一遍）。
  **真实数据上才发现的口径差**：alphalens 先对价格 ffill 再取首尾价格比（缺口日收益记 0），QuantMan 缺一天即记缺失——
  20 只 ETF 的 2018–2026 样本上 156 个交易日的逐日 IC 不同、单日最大差 0.19、均值只差 2e-4。`cross_check` 现在给出
  `gap_cells_by_period`、逐日 IC 最大差与 `likely_cause`；对拍参数改走临时文件（几千个点的逐日 IC 走 argv 会超长）。
- **`QuantPerformance` 绩效与对拍**（`quantman lab performance`）：指标 + 与 empyrical-reloaded、quantstats 两个裁判逐项对拍
  （< 1e-8），自包含的 HTML tearsheet（无外部脚本）。**两种索提诺并存**：标准的 `sortino_ddr`（下行偏差分母是全部期数）与旧的
  `sortino`（负收益子集标准差，偏大；四期手算 2.683 对 4.243）。年化因子按日期频率推断；没有日期列又不给年化因子就报错。
- **组合扩展**（`QuantPortfolio`）：最小 CVaR / CDaR（线性规划；cvxpy 或 scipy HiGHS，都是精确解）、低回撤启发式、
  鲁棒均值方差（椭球不确定性集）、持仓只数约束（子集 ≤ 3000 时穷举）、`nested_cv` 嵌套走样本外（外层测试窗不参与选参数，
  报 `optimism_gap`）。CVaR 有手算真值（x=7/18）；与 skfolio 的 CVaR / CDaR 目标值差 < 1e-7。
  **CDaR 的定义被对拍纠正了两次**：先是「相对起点的累计损失」，后是符号写反——现在是文献口径（回撤从历史峰值算）。
- **`QuantSignals` 技术指标**（`quantman lab signals`）：SMA / EMA / WMA / RSI / ROC / MACD / 布林带 / ATR / KDJ / OBV，
  金叉死叉事件，**warm-up 敏感性**（递推型指标要远多于 warmup 的历史才稳定）。与 TA-Lib 0.8.4 逐位对上；四处口径差写明
  （布林带用总体标准差、TA-Lib 的 MACD 开头约 150 根不同、ROC 的单位、OBV 的首日常数）。
- **开源数据第三条路 yfinance**（港美股，`[open-data-yf]`，非官方接口）；排在 akshare 之后，三条都失败按代码报错、不落盘。
- 工具面 14 → 17；注册表多了五个独立裁判；`quantman doctor` 的许可证表按原文更新（RQAlpha 的 PyPI 元数据写 Apache-2.0，
  原文是商业用途须授权）；Riskfolio-Lib 因硬依赖带 Commons Clause 的 vectorbt 被排除。新增技能 `technical-signals` 与三个
  开源数据可跑的任务书（任务库 30 → 33，开源数据可跑 21 → 24）。
- **真实实跑（`portfolio-cvar-vs-variance`）查出 `mdd` 启发式的择优符号错误**：回撤是负数，按有符号数取 `min` 选中的是回撤最深的候选
  （−3.72%），候选表里明明有 −2.15% 的。改成取值最大（回撤最小），补对赌用例；同一次实跑里 β=0.99 的 CVaR 在内层训练窗不足 100 期时
  算不出来——`nested_cv` 现在把算不出来的候选按折记进 `grid_errors`、不让整次验证报错，任务书的 `inner` 从 60 改成 120。
- **顺手修掉一个真缺陷**：装 empyrical-reloaded 会带进 bottleneck，pandas 见到就用它算标准差——常数序列的样本标准差从 0 变成
  1e-17 量级，一条不交易的净值能算出夏普 4e15。配方入口统一关掉 bottleneck，`portfolio.metrics` 对近零波动判零（有对赌用例）。
- 缺省 Docker 镜像带上全部新 extras 并在构建时 import 自检；`docs/libraries.md` 新增。

### Fixed — 2026-12-15：净室测试——按文档从空环境走到 dashboard，修掉六个会伤到新用户的问题

用户：「使用干净环境完整体验该框架从下载安装配置到使用的全流程，看看是否顺畅、是否存在卡点。」
空目录 + 空 HOME 按 README 与 `docs/install.md` 的原文逐步走（记录见 `artifacts/quantman-cleanroom-20261215.md`）。每项修复都配了先红后绿的对赌用例。

- **构建完前端重跑 `quantman init`，配置里的前端目录不切换**：旧版只把新目录打印出来，文件里仍指着占位页，
  打开还是「Dashboard 尚未构建」，连「未构建」的提示也一并消失。现在对已存在的配置只定点改 `server.frontend_dist`
  （占位页 → 构建产物），别的键一个不动；配置指向的目录不存在时如实告警。
- **带不同的 `--private-dir` 重跑 `quantman init` 会把模型密钥清空**：旧版把整份配置重渲染一遍，`model set` 写的端点与密钥被静默清掉，
  文件权限也从 0600 放宽到 0644。现在只定点改 `quantman.private_dirs` 一行，写回时保留原权限（`bootstrap.set_config_key`）。
- **密钥填错时下发的任务，详情页只写「这次研究没有产出研报」**：原因（HTTP 401）埋在工作区的 stderr.log 里。
  运行记录现在识别「模型端点拒绝」并翻译成人话（密钥无效 / 无权限 / 欠费 / 地址不对 / 被限流 / 连不上端点 / 服务端错误），
  详情页给出处置提示，列表与任务卡的徽标直接写原因；只在一步没走的研究上判，中途被拒、后来跑成功的不算。
- **证据封存的数据指纹与问题页「用到的数据」靠目录名 `/data/` 判定**：那是开发机数据中枢的目录名，别人的行情放在别处
  （Windows 上还是反斜杠路径）就永远认不出来——`gate verify` 的「数据变过」静默失效。改成只看形状与数据文件后缀。
- **基准后台进程绕过平台封装**（直接写 `start_new_session=True`）：统一走 `_proc.spawn_kwargs()`。
- **「没装 finhack 时 30 个任务里 27 个照常能跑」是过度承诺**：按数据依赖重数，内置 30 个里真正只要有开源行情就能跑的是 21 个，
  其余 6 个还要面板 / 期权库 / 账户网关。新增 `quantman task list --data open`，不带筛选时清单末尾给全景（几个能跑、其余卡在什么上），
  任务卡标「开源数据可跑」，需自备的依赖用提醒色。
- 文档：README 与 install.md 补「先备好 Python 3.11–3.12」（Ubuntu 22.04 自带的是 3.10）与 Windows 写法、安装 extras 补全
  （`lab` / `lab-quantlib` / `open-data`）、补前端构建一步与端口被占的写法；排错新增五条（含 loadn 的 `git+https` 装不上时
  **不要**改用 GitHub 的下载包——那个包带着指向开发机路径的符号链接，pip 会拒绝）。
- 没有擅自做的（见报告 §5）：仓库仍是私有的，文档里的每条下载路径对外都不通；loadn 上游的符号链接与开源代码里的开发机路径需要所有者裁决。
- 真浏览器冒烟新增 3 项断言（端点拒绝的详情提示与列表徽标、任务卡的「开源数据可跑」）。

### Changed — 2026-12-15：宽屏布局——内容铺到视口边，列数随宽度走

用户：「现在样式对宽屏不是很友好，给我改造。」先量后改：内容区被钉在 1440px，1920 的屏右边空 276px，
2560 的屏空 916px（超过三分之一的屏是空白），所有网格的列数固定不变。改后在 1920 / 2560 下右侧空白分别是 29px / 38px。

- **内容区铺开**：`main` 的上限从 1440px 提到 2400px（带状屏才居中限宽），左右留白随视口伸缩。
  限宽的只剩「读的东西」——研报正文（渲染器自带 1180px 居中）与过程时间线（1280px）。
- **卡片墙列数由卡片理想宽度决定**（`auto-fill`，不用 `auto-fit`——卡片少时它会把卡拉成横幅）：
  案例 3 → 6 列（2560）、任务书 4 → 6 列、工具卡 4 → 6 列、直接对话与进行中的卡片同理。
- **分块的内容在宽屏并排**：任务库的领域块（期权只有两个任务，过去占左边一小条、右边空着大半）、
  工具矩阵的类别块（宽屏下类别为列、块内纵向）、数据地图的两张卡、首页 hero（右侧补上覆盖的研究领域）。
- **研究详情分两栏（≥1760px）**：提醒与干预面板（插话 / 取消 / 续跑 / 记教训）挪到右栏 sticky 常驻——
  读研报、翻过程时插话不用滚回页顶；右栏没有可放的东西时整列收起（不是任务库里的研究就没有干预面板）。
  证据 / 文件页签在宽屏下并排，不再五块竖着摞成一根长条。窄于断点时布局与顺序和原来一致。
- **对话页**：聊天区限宽 1080px，聊天 + 产物栏整组居中（上限 1600px），产物栏随视口加宽（320 → 460px）。
- **表单限宽**（定时任务的新建表单、设置页的端点表单），**超宽屏（≥2000px）** 大标题与统计数字放大一档。
- 真浏览器冒烟新增 4 项断言：2200 宽下研究详情两栏且右栏 sticky、收回 1380 回到单列、任务库领域块并排、
  1380 下仍是单列。巡检脚本在 1920 / 2560 / 1440 / 1280 / 1024 五种宽度下逐页量过内容宽度、右侧空白与网格列数。

### Changed — 2026-12-15：信息架构——详情页统一，导航按对象分组

用户：「研究任务、对话、问题、案例这些详情页面都不统一，分类还是有点乱；finhack 原始数据也不知道是干啥用的，它只是内置的一个工具。」

- **导航 14 → 10 个入口**，按你关心的对象分组：研究（任务库 / 直接对话 / 研究记录 / 教训）· 能力（它能做什么 / 基准）·
  系统（定时任务 / 成本 / 设置）。「案例」与「问题」不再是独立页面——它们和研究记录摆的是同一批研究的三个切面，
  现在是「研究记录」页顶部切换条的三种看法（`#/studies` / `#/cases` / `#/topics` 三个地址都还在）。
- **详情页统一**（研究 / 对话 / 问题 / 对比 / 任务书）：同一个详情头——返回按钮（文案是来源页的名字，回来源页）、类型徽标、
  领域与状态、标题、元信息行、右上角的操作。此前五种详情各画各的：对话详情写死「← 研究会话」（那个页面早已改名）、
  问题详情只是列表页里的一个内联状态（刷新即丢、没法收藏）、标题两种字号。问题详情现在是独立路由 `#/topics/<key>`。
- **内置引擎的原始记录不再占导航**：侧栏的「finhack 原始数据」组（回测 / 因子 / 数据源）是引擎自己的内部状态，用户看不懂；
  现在折叠在「它能做什么」页尾、标注「排错用」，展开才取数；旧的 `#/backtests` `#/factors` `#/data` 地址落到那里并先展开对应的一块。
  界面按角色称呼它（任务卡的「需要」从 finhack 改为「内置回测引擎」）；工具矩阵里的工具名与说明不变。
- **任务库页移除页底的「运行记录」表**：它是研究记录 / 案例 / 按问题之外的第四份研究列表，和页头自己写的「跑过的结果在
  研究记录里」自相矛盾；在跑的启动日志改挂在进度卡上。README 状态表里「控制面其余面板前端未接」一行已过时（改名 / 删除 /
  定时任务 / 文件上传 / 成本面板都已实现），一并更正。
- 真浏览器冒烟新增 12 项断言：侧栏没有原始数据入口、也没有独立的案例 / 问题入口；四种详情与任务书的类型徽标和返回文案；
  问题详情刷新还在；旧地址落到原始记录区；任务库没有运行记录表、进度卡上有日志按钮。

### Added — 2026-12-14 晚：对标 ARTEX 的九项——结论对不对的尺子、研究之间的连通、人机协作与稳健性

用户看过对标 ARTEX 的差距分析后：「全部给我做了」。每项都有命令行 / 接口 / 页面与反向用例；真浏览器冒烟从 28 项加到 37 项。

- **研究基准**（`quantman bench list|run|report`，「基准」页）：七个带已知真值的合成数据用例——动量溢价（按写死的口径算出
  +11.8%）、前视信号（与文档口径无关、与未来收益相关 0.95）、漏掉 25 只退市股的股票池、标成名义收益率的实际利率曲线、480 行重复入库、
  月频收益误当日频会算出 1458%、没有数据的题必须说没有。每题在隔离的数据根里走一遍真实研究流程（同一引擎、同一套工具），
  `answers.json` 逐键判分；真值由参考算法从落盘数据算出。参考答卷（测试里独立另写一遍）全过，判分器的反向用例全拦。
  实跑逼出两处：任务书不逐个点名答案键，研究员算对了数却自拟键名；不写明「这是评测、不用门禁」，研究员为找 attestations 样例在全盘 find。
- **运行中干预**：`task run` 接上 loadn 现成的 steer 插话通道（详情页输入条，引擎下一轮调用模型前读到；没赶上的续跑时带回）；
  研究员拿不准只有你能定的事会写 `work/ASK.md` 停下来（退出码 3，研究记录标「等你回答」，详情页回答框——回答就是下一轮的指令）；
  守则与研究员档案写明「拿不准就问，不要猜」。
- **多端点模型池与预算**：`engines.endpoints` 按优先级排队，被 `[1308]` / `[1302]` / HTTP 429 打断就记冷却、换下一个接着同一个会话续跑
  （`quantman model endpoints|endpoint-add|endpoint-test|endpoint-remove`，设置页「端点池」）；任务书 `budget.max_tokens / max_resumes`，
  到 80% 强制收尾、超限不再自动续跑（退出码 5）。
- **问题页**（`/api/qm/topics`、「问题」页）：按研究问题聚合多次尝试——试过几次、几次过门禁、最新结论、逐轮血缘（每轮的指令摘要与用量）、
  用到的数据（事件流里工具调用的参数）；首算在后台线程，之后走缓存。
- **证据封存与复现**：门禁通过那一刻把证据文件的 sha256、数据文件的指纹写进 `verdict.json`；`quantman gate verify` 离线复核
  （改了 / 缺了 / 数据变过逐个点名）；详情页「校验证据」「复现一次」（同一任务书独立再做一遍，基准用例重跑该题）。
  它证明裁决之后证据没被动过，不证明裁决不可伪造——页面上写明。
- **跨任务教训库（影子模式）**：`quantman lesson list|add|adopt|reject`、「教训」页、详情页「记为教训」；新教训只展示，人点过采纳
  才附进同领域的任务书（证据必须在来源工作区里）。
- **上下文构成遥测**：`quantman ctx`、详情页「上下文」页签——按轮统计工具结果 / 助手输出 / 思考的字节数与 token 用量（只有长度，没有内容）。
- **MCP 服务**：`quantman mcp`——只读五件 + 下发任务；取消 / 删除 / 审批不暴露；用官方客户端 SDK 做真握手的端到端用例。
- **声明式自定义工具**：数据根 `tools.d/*.yaml` 接 command / script / http 三类工具（不经 shell；占位符只能来自声明的参数；
  坏文件不阻塞引擎；`quantman tools custom` 逐个点名）。
- 另：归档的**导出与受控释放**（`archive export` 出 tar.gz + 逐文件 sha256 清单；`archive purge --apply --yes` 只删有导出且核对一致的归档）；
  `quantman demo seed`（示例行情 + 三份标明「示例」的研究 + 两条待采纳的教训）；`install.sh`、按标签发布到 GHCR 的工作流、
  `docs/install.md`（按报错组织的排错）、`docs/custom-tools.md`、`docs/mcp.md`、`docs/bench.md`；README 的一句话定位与 13 张真实截图。

### Fixed

- 删除研究时的「在跑」判定读的是下发记录上并不存在的字段，恒为假——在跑的研究其实拦不住删除（现按令牌时间戳 + 任务 slug 对）。
- 合成行情的成交额与价格无关，研究员查出「成交额 / 成交量落在当日最高最低价之外」——改成 成交额 = 收盘价 × 成交量。
- `lesson adopt` 曾把动词当状态传下去。

### Added — 2026-12-14：镜像自带 finhack（独立 finhack 镜像）

「独立 finhack 镜像」一直挂在待办上：finhack 是 GPL-3.0 / 商业双授权，分发方式要项目所有者定——已定为直接打包。
此前容器里要用 finhack，只能把宿主的 conda 环境与源码树**同路径只读挂进去**（shebang 与 egg-link 都是绝对路径），
没有 finhack 的机器上 3 个回测类任务跑不了。

- **Dockerfile 拆成三个目标**：`app`（缺省，QuantMan + finhack）、`app-slim`（只有 QuantMan，约小一半）、
  `finhack`（独立的 finhack 镜像：finhack 0.0.3.dev2 + Python 3.12，可 `docker build --target finhack` 单独构建）。
  finhack 装在独立环境 `/opt/fh`，与 QuantMan 的依赖互不相干——调用层不变，仍是「子进程 + 共享文件系统」，不 import。
- **源码从哪来**：`deploy/finhack/fetch-source.py`——构建机上有本地源码包（`deploy/make-finhack-tarball.sh <commit>`
  从你自己的 finhack 检出导出，带 `.sha256` 就核对）就优先用，否则从 GitHub 上游钉住的公开提交下载；下载失败时把三条出路
  写清楚。本仓库不分发 finhack 源码。
- **入口脚本**：完整镜像首次启动 `quantman init --finhack-bin /opt/fh/bin/finhack --finhack-market $QUANTMAN_FINHACK_MARKET`
  （没挂行情就只告警，告警点名用户给的路径，不退回开发机路径）；独立镜像首次启动在数据卷里自动建项目，缺省起
  `finhack server run`。`quantman doctor` 把 `/opt/fh/bin/finhack` 列为最后一个候选（配置与环境变量都优先）。
- **compose**：`QUANTMAN_BUILD_TARGET`（`app` / `app-slim`）、`QUANTMAN_FINHACK_MARKET`、`QUANTMAN_PORT`（宿主端口被占时改）；
  `deploy/finhack/compose.yaml` 给「只跑 finhack」的场景。
- **构建期自检** `deploy/finhack/check-imports.py`：装完把环境里每个发行版的顶层模块都 import 一遍，缺系统库就地失败。
  起因是实测：数据体检与回测都不碰 lightgbm，一路绿，到 `finhack server run` 才报 `OSError: libgomp.so.1`——
  精简基础镜像里没有这个库。镜像现在装 `libgomp1`，再缺别的库也会在构建时暴露。自检跑两遍：finhack 阶段一遍，
  最终的 `app` 镜像里以运行用户再跑一遍（第二遍也是实测逼出来的：`COPY --from` 只搬 `/opt/fh`，finhack 阶段装进
  系统目录的 `libgomp1` 不跟过来，前一阶段自检全绿、拷进来的镜像照样崩）。
- **实测** `deploy/finhack-image-smoke.sh`（零 token，三段）：完整镜像容器内 init → doctor → 数据体检 → 真实回测
  （命令行透传与研究工具 `fh.run_cli` 两条路径）→ 结果 pkl 读指标 → finhack 服务 + 只读反代；独立镜像自动建项目、
  `/api/vendors` 200、挂行情后数据体检；compose 一条命令起服务后三条接口 200。镜像里的 finhack 与宿主的 conda
  finhack 跑同一笔回测数字逐位一致。按 Dockerfile 缺省从 GitHub 取公开提交的构建路径也实测通过（但那个公开提交
  的锁文件没钉 duckdb / QuantStats / yfinance，与实测用的提交不是同一套依赖）。实测记录见 `docs/deploy.md`。
- 测试：取源脚本 7 例（本地包优先 / 校验和不符即停 / 两种源码包目录布局 / 多顶层目录 / 越界路径拒绝 / 下载失败的三条出路）、
  doctor 候选路径与镜像结构 2 例（候选必须可执行；镜像里 finhack 的位置在 Dockerfile、入口脚本、doctor 三处必须一致，
  最终阶段必须装 `libgomp1` 并以运行用户重跑自检、`/opt/fh/bin` 不得进 `PATH`、镜像不得以 root 收尾）。

### Added — 2026-12-14：实验对比视图（审计报告 §4「仍未补」第 1 项）

同一个研究问题换参数 / 换窗口跑几次是量化研究的常态，此前只能一次点开一个工作区、靠脑子记数字。

- **`GET /api/qm/runs/compare?slugs=a,b,c`**（2–6 次）：基本信息 / 结论 / 门禁逐关 / **各工作区同名的 CSV**
  （`artifacts/` `notes/` `work/` 三处都扫，只有两边都有的同名文件才拿来叠图）。
- **`#/compare?slugs=…` 页面**：指标表（领域 / 门禁 / 起止 / 轮次 / 耗时 / token / 研报）、结论并排
  （取各自研报的「结论先行」，不做二次加工）、门禁逐关对照、曲线叠加（`OverlayChart`，零第三方依赖）。
- **入口**：「研究记录」每行加勾选框，选中 2 次以上出现「对比选中」。
- x 轴不是同一组数值时按行序号对齐并**明确标注**「只用于看形状，别拿来比绝对水平」——不假装是同一条时间轴。

### Changed — 2026-12-14：研究记录——把「任务」与「对话」合成一份列表

用户：「研究任务和研究对话的区别是什么？任务多了如何管理？现在这个产品太反人性了。」

此前侧栏是「研究任务」和「研究会话」两个并列入口，用户得先搞懂内部架构的区别才能点；30 个任务模板、
43 次运行、45 个会话、44 个研究工作区摊在三个页面，四套命名，且**一条都删不掉**。

- **新页「研究记录」**：把研究任务产生的运行与会话合成一份列表——搜索（标题/结论/任务 id）、
  按类型（任务/对话）、领域、状态筛，按时间/状态/标题排；会话可改名、可删除，研究运行可删除（**移进
  `research/.trash/` 回收站，不真删**，在跑的拒）。
- **命名与心智**：「研究任务」→「任务库」（明示这是**模板**，跑过的结果在「研究记录」里，不在这一页堆着）；
  「研究会话」→「直接对话」（自由研究分组）；侧栏顺序改为 概览 / 研究记录 / 任务库 / 案例 / 能力。
- **接口**：`DELETE /api/qm/runs/{slug}`；`load_runs` 跳过隐藏目录（回收站不再出现在列表里）。
  会话的改名/删除用控制面既有的 `PATCH` / `DELETE /api/sessions/{sid}`——接口早就有，只是前端没接。
- **为什么这样分**：用户的心智只有一个——「我提过一个研究问题，它现在怎么样了、结论是什么」。
  至于后台是任务书 + 无人值守 + 门禁，还是一问一答的对话，那是**执行方式**，不该让用户先做选择题。

### Added — 2026-12-14：模型端点配置（开源产品的第一道门槛）

用户指出：「现在它连 llm 的配置功能都没有」。此前模型端点只能靠手改 `config.yaml` 里一段**根本不存在**的
`engines.loadn`，或设四个没写进文档的环境变量；而且命令行 `quantman research` 压根不读配置文件——只有 dashboard
那条路读。换机器、换用户就失效（它回落到 `~/.claude/settings.json`，那是别的工具的设置）。

- **`quantman model` 四个子命令**：`presets`（内置 11 家网关：智谱 / DeepSeek / 通义 / Moonshot / 硅基流动 / 火山方舟 /
  OpenAI / OpenRouter / Anthropic / Ollama / vLLM）、`set`（写 `engines.loadn`，原子写 + 0600，**定点改写不碰文件里其余内容与注释**）、
  `show`（每个字段标来源：环境变量 / config.yaml / claude settings 回落）、`test`（真打一次端点：`GET /models` + 一条
  `max_tokens=4` 的对话，把 401 / 404 / 连接拒绝 / 超时 / TLS 翻译成人话）。
- **密钥三条入径**：`--api-key-stdin`（不进 shell 历史，推荐）/ `--api-key-env NAME`（CI 与容器）/ `--api-key`；
  交互终端没给就现场问一次（不回显）。接口与页面只回指纹（`sk-a…mnop`），永不回明文。
- **`quantman init` 的模板补上 `engines.loadn` 段**（四个字段 + 注释说明），并在收尾报告里直接写「模型端点：未配置——先跑 …」。
- **修：命令行研究不读配置文件**。新增 `bootstrap.llm_overrides`：`engines.loadn` → `LOADN_*` 注入引擎环境，
  与控制面同源；进程里已有的同名变量优先（容器 / CI 用环境变量时不被覆盖）。
- **`quantman doctor` 加 `llm` 必需项**（未配置 = 退出码 1，因为它比 finhack 缺失更靠前）；`--online` 顺带真打一次 `GET /models`。
- **dashboard「设置 · 模型端点」页**：预设一点填三项、密钥留空表示不改、「测试连接」与命令行打同一个请求；
  未配置时首页挂红条提示。新增 `GET/POST /api/qm/llm` 与 `POST /api/qm/llm/test`。
- **pip 安装形态终于能用**：`packs/` 从仓库根移进 `quantman/packs/` 随 wheel 分发（58 个文件 / 30 个任务 / 9 个技能）。
  此前 `pip install` 之后 `quantman init` 只会报「未找到 packs/」，研究任务没有任何工作流——靠 `QUANTMAN_PACKS` 指路是
  给「从仓库检出」的人的补救，普通用户根本不知道有这个变量。
- 文档：`docs/llm.md`（预设表、两种协议、解析顺序、常见报错对照）；README 中英的快速开始改成四步并把配模型放进第 3 步。

### Changed — 2026-12-13 深夜：第二轮——详情可进入可干预、会话页重画、开源数据、接口提速

- **研究详情是页面不是抽屉**（`#/runs/<slug>`）：结果 / 过程 / 证据 / 文件四个标签 + **干预面板**——在跑的可取消；结束的可带着
  补充要求续跑一轮（同一工作区，`task run --resume --note`）或新开一轮。研究在跑的时候插不了话（命令行引擎在独立进程里），
  页面上写明了。`POST /api/qm/tasks/{id}/run` 加 `resume` / `note`。
- **`/api/qm/runs` 提速**：事件流里的 result 事件按 (文件, 大小, 修改时间) 缓存、只扫行首字节；头条结论 / 步数 / 最新一步按文件戳缓存；
  80 条从 3 秒降到 0.03 秒（首次 0.6 秒）。
- **研究会话页重画**：用户消息气泡、研究员回复带头像、工具调用一行摘要可展开结果（报错默认展开）、底部输入条（Enter 发送、
  Shift+Enter 换行、自动长高）、返回与实时流状态徽标。
- **开源数据**（用户：「我本地的数据并不开源，需要使用开源数据」）：`quantman data fetch-open` / `open-status` 与 lab 配方
  `open-data`（akshare：新浪优先、东财备用；A 股 / 指数 / ETF / 期货主力 / 港美股日线），落盘到数据根 `data/open/`，与数据中枢同格式；
  `kline` 加 `source=auto|hub|open`；能力页把开源数据与本机数据中枢分开，不再把私有数据的绝对路径带到页面；可选依赖 `[open-data]`。
  本机实测：指数 / 个股 / ETF / 期货主力拉通（000300.SH 2005 起 5,329 行），港股被东财限流、美股两条路都不通——如实报。
- 修：门禁判断对缺字段兜底（页面曾因 `undefined.startsWith` 崩掉）；访问令牌与搜索框补 `autocomplete`。

### Changed — 2026-12-13 晚：dashboard 重做（用户反馈「不知道这是个啥产品，任务过程和结果几乎不可见，能力黑盒」）

- **信息架构**：概览 / 研究任务 / 案例 / 它能做什么 四页 + 每次研究一个抽屉；finhack 原始数据页收进侧栏末组。
- **后端（只读）**：`GET /api/qm/runs`（研究运行拼上任务标题、领域、头条结论、门禁、是否在跑与最新一步）、
  `GET /api/qm/runs/{slug}`（过程时间线、门禁逐关、声明与证据、产物清单）、`GET /api/qm/capabilities`（工具矩阵、工作流、
  门禁、技能、数字员工、数据地图与运行环境——慢的两块后台算并缓存）。30 个任务书加 `domain`；在跑但没落会话记录的研究
  按下发时间戳补进运行列表；头条结论取研报「结论先行」的前两条（作废的带标记）。
- **前端**：新设计系统（明暗两套变量、领域色、卡片 / 徽标 / 时间线 / 抽屉），自绘线性图标；研究抽屉四个标签
  （结果里研报用沙箱 iframe 渲染并可全屏）；真浏览器冒烟扩到 28 项检查（含四页与抽屉）。
- 实跑逼出的三处修正：进行中的研究没有标题与进度（会话记录要等一轮结束才落盘）；任务卡底部在窄卡片里竖排；
  能力页工具卡的 `.tool` 类名与会话页工具行撞车（把行挤成 34px 的窄条）。

### Added — 2026-12-13：不止股票——数值栈与多品种工具

- 数值栈 `quantman/lab/`（可选依赖 `[lab]`：numpy / pandas / scipy / pyarrow / statsmodels / arch / cvxpy；
  `[lab-quantlib]`：QuantLib）：统一在「数值解释器」里以子进程执行配方（JSON 进 JSON 出），解释器定位与执行环境白名单
  跟 qlib 适配器、loadn 起引擎同一个思路。
- 六个研究员工具与命令行入口 `quantman lab <recipe> --json`：
  - `QuantMarketData`：多资产数据——期货 / 可转债 / 场内基金 / 指数 / A 股 / 港美股 / 外汇 / 加密的 K 线（按年份分片、
    去重、时区归一）与数据中枢 sqlite 基础表（合约乘数、转债条款、基金净值、财务、宏观），`catalog` 给数据地图；
  - `QuantPricing`：期权与固收定价——Black-Scholes-Merton、CRR 二项树（欧式 / 美式）、Heston、几何布朗运动蒙特卡洛、
    隐含波动率（无套利区间与贴边界状态）、曲面、SABR 标定、债券（价格 / 到期收益率 / 久期 / 凸性）、
    Nelson-Siegel / Svensson / bootstrap 曲线、到期损益表；纯 Python 引擎与 QuantLib 引擎对欧式期权一致到 1e-9；
  - `QuantAssetPricing`：Fama-French 2×3 因子构建（SMB / HML / MOM / RMW / CMA，面板现取或长表）、时序回归
    （Newey-West）、Fama-MacBeth、滚动 beta、事件研究、约束最小二乘收益复制、Engle-Granger 协整配对（对冲比率、半衰期、
    z 分数阈值进出的回测）；
  - `QuantPortfolio`：等权 / 最小方差 / 均值方差 / 最大夏普 / 风险平价 / 最大分散 / HRP / Black-Litterman，绩效指标
    与按调仓频率走样本外的回测（换手成本、权重历史）；
  - `QuantVol`：五种已实现波动率、EWMA、HAR-RV、GARCH(1,1)（arch 优先，否则自带正态极大似然）、预测评价
    （MSE / QLIKE / Mincer-Zarnowitz / Diebold-Mariano）、波动率目标策略；
  - `QuantOptions`：tushare 期权日线增量采集（按交易所分页、按实际行数推进 offset、令牌不落盘不打印）、CSV 导入、
    期权链（标的价、剩余期限、隐含波动率）、希腊字母、十种策略的逐日盯市回测（备兑 / 领口 / 跨式 / 价差……）。
- `quantman data fetch-options | import-options | options-status`：期权行情落到 QuantMan 数据根 `data/options/`，
  不进共享行情目录；令牌来源 `TUSHARE_TOKEN` 或 `QUANTMAN_TUSHARE_CONF`（ini 路径，可写在数据根 `config.yaml` 的
  `tushare_conf`）。
- 工具注册表新增 `quantlab` / `quantlib` / `tushare` 三项与体检；四个技能（衍生品定价、资产定价模型、组合构建、多品种研究）；
  任务库 18 → 29（期权隐含波动率曲面、备兑与领口、期货 CTA、期货期限结构、三因子、风险平价、GARCH 目标波动、
  可转债双低、基金风格分析、跨资产相关性、收益率曲线、黑色系期货协整配对）。
- **复权（2026-12-13 实跑逼出）**：三因子案例的研究员量化出「面板与行情目录的 `close` 未复权——SMB 年化被虚增约 5 个百分点」。
  `QuantMarketData kline` 加 `adjusted: true`（`adj_close` / `ret`，因子表坏点按可信锚点抹平，因子缓存落 QuantMan 数据根）；
  面板现取的收益与动量缺省改用复权价（输出 `returns_adjusted`）；七个股票类任务书、技能与任务书模板写明口径。
- **loadn 钉到 `f447907`**（= v0.7.94 + 完工自检两类误判修复）：收尾文字里的 `/x/.venv/…` 被截成 `/x/.v`、
  「A / b.md」被拼成 `/b.md`，研报齐全的任务也被连续打回 8 次（多花约 30 轮）；修复后第 4 次（证据清单）之后放行。
  Dockerfile / compose / CI / 文档同步。
- **美债数据的口径说明（2026-12-13 实跑逼出）**：`econo_us_trycr` 是 TIPS 实际利率曲线（只有 5–30 年），不是名义曲线；
  名义曲线是 `econo_us_tycr`（1 个月–30 年）。收益率曲线任务书原先指错了表，首跑研报把名义短端与实际长端拼在一起
  （「1–5 年 −2.25pp 的悬崖」是拼错的产物）——研报作废、任务书改为 `tycr` 并要求开工先核对关键期限的历史水平；
  数据地图、定价技能、注册表说明同步。
- 测试：数值栈各配方的用例用「真值已知」的合成数据核对（因子载荷、GARCH 持续性、策略记账恒等式、分页与增量），
  外加真实数据上的行情读取（含重复入库与两种时区写法）；缺数值栈的环境自动跳过。

### Added — 2026-12-12

- 仓库骨架与许可：GPL-3.0-or-later；NOTICE 写明 loadn（Apache-2.0）与 finhack（GPL-3.0 / 商业双授权）的归属；
  商标声明占位。
- `quantman doctor`：只读环境体检——loadn 引擎、loadn 白标缝、finhack 解释器、finhack 自带 HTTP 服务。
- `quantman init`：独立数据根（控制面与引擎的数据都落在其内）、`config.yaml`、工具包安装（按内容哈希幂等）、
  自建 finhack 项目、行情目录符号链接只读挂接（已有真实目录或别的链接一律不动）。
- `quantman serve`：复用 loadn-web 控制面；`/api/qm/health`、`/api/qm/config`、`/api/qm/finhack/*` 只读反代
  经 entry point 组 `loadn.webui.routers` 自动挂载；前端经 `server.frontend_dist` 指向 QuantMan 自己的产物，
  绝不回落上游界面。
- `quantman research "<想法>"`：起 loadn 引擎子进程跑一次研究（stream-json，事件流落盘备审计）；默认不跳过
  引擎权限。
- `quantman finhack -- …`：带守卫的 finhack 透传——`collector` 与 `kline cache` 一律拒绝（行情目录只读挂接），
  回测默认 `FINHACK_RULE_MODE=versioned`，在研究工作区里执行会留运行记录。
- 量化工具包（`loadn.ext`）：FinhackCLI / FinhackAPI / QuantPanel / QuantBacktest / QuantReport / QuantTrade。
- 研究门禁 `quantman gate check`：声明齐全、回测规则模式、股票池含退市、前视静态扫描、研报数字溯源
  （纯标准库，fail-closed，退出码即裁决）。
- 交易边界：一期只读——非 GET 与写语义路径一律拒绝；unitrader 的 MCP 配置若开启交易工具即判违规；下单未实现。
- 外部工具注册表 `quantman tools list | doctor`；qlib 适配器（未安装时如实告警）。
- 内容包：quant-researcher 角色档案、5 个技能（研究手册 / finhack 操作 / 回测有效性 / 因子挖掘 / 风控复核）、
  5 个数字员工（数据员 / 因子研究员 / 回测工程师 / 风控官 / 审稿人）。
- dashboard（`web/`，React 19 + Vite + TS）：概览、研究会话（新建 + 实时流 + 发消息）、回测、因子、数据源。
- **dashboard「研究任务」控制台**：任务库（任务书可展开）、从页面下发（只能下发库内任务；同一任务同时只许一份；
  独立进程组，日志落盘可看）、取消（整组 SIGTERM→SIGKILL）、研究运行表（结果、轮次、token、门禁结论）。
  接口：`GET /api/qm/tasks`、`POST /api/qm/tasks/{id}/run`、`GET /api/qm/task-runs`、
  `POST /api/qm/task-runs/{token}/cancel`、`GET /api/qm/research`。真浏览器冒烟覆盖「从页面下发 → 看到结束」。
- 部署：Dockerfile 与 `compose.yaml`；CI（ruff、pytest、web lint/build、docker build）。
- **内置任务库** `quantman task list | show | run`：五个具体的量化投研任务（A 股数据体检、买入持有回测与研报、
  低波动异象检验、独立复核、账户快照）；标了「门禁：required」的任务以 `quantman gate check` 收口，退出码即裁决。
- 命令行研究带**任务书**（任务 + 环境指针 + 完成判据 + 量化研究员角色），引擎把它当项目宪法；
  引擎守则随 `quantman init` 装进 `$LOADN_HOME/AGENT.md`（任何角色都生效：只写工作区与自建 finhack 项目、
  行情只读、不直接敲 finhack、数字可溯源、交易只读）。
- 研究环境统一注入（命令行与 dashboard 同一份）：`quantman` 命令行进 PATH、数据根、config.yaml 里的 finhack
  服务地址、带 pandas / pyarrow 的分析解释器 `$QUANTMAN_PYTHON`；调 finhack 的进程一律不写字节码缓存。
- 研究门禁支持**证据登记**（`attestations.json` 的 `evidence`：脚本 → 结果文件 → 研报数字，结果早于脚本即不通过）
  与「未回测」声明（纯因子筛洗不做回测时必须明写）。
- `quantman doctor` 新增 `analysis_python` 探测；`quantman finhack --` 与工具层调 finhack 时带 `PYTHONDONTWRITEBYTECODE=1`。
- **回灌续跑**：研究缺省开引擎完工自检（`--grind`）；门禁 required 的任务未通过、或引擎撞上轮次上限被截停、
  超时、异常中断（如网关限流）时，把逐门结果作为新指令回灌给同一个会话续跑（`--attempts`，缺省 2）；
  `task run --resume` 人工接着上一次跑。required 任务的裁决归门禁：引擎异常退出但产物齐全且过门禁 = 完成。
  续跑时事件流追加、上一段会话元数据留作 `work/session.prev.json`（审计链不断）。
- **别人的研究目录**：`quantman init --private-dir` 登记后，引擎数据根的全局 `settings.json` 带拒绝规则
  （Read / Grep / Glob / Edit / Write 按路径拒，Bash 里出现该路径也拒；`--yolo` 不豁免）；
  面板经 `quantman init --panel` 只读挂进数据根 `data/panel.parquet`（`$QUANTMAN_PANEL`），agent 不必碰原目录。
  另拦以「私有目录的上一级」为根的递归扫描；进程内命令守卫（`packs/extensions/qm_guard.py`）逐段判命令，
  补上引擎规则在管道 / 多段命令 / heredoc / 脚本正文上的盲区。
- **`quantman sessions` / `cost` / `status`**：跑过哪些研究（结果、轮次、token、工作区）、花了多少 token、
  一屏概览（环境 + 最近几次研究 + 门禁结论）。数据来自每轮落盘的会话元数据与追加式审计链
  （`work/session.history.jsonl`、`work/stream.jsonl`），同一工作区的事件流只追加不截断；`task run` 的门禁裁决落盘
  到 `work/verdict.json`，运行表以它为准（required 任务在 `--resume` 预检里过门禁时引擎并没有 success）并按任务 id 命名。
  全部只读，不调模型。
- **墙钟上限** `quantman research --timeout <秒>` / `task run --timeout`（网页下发缺省 4 小时）：引擎在自己的进程组里跑，
  超时、Ctrl-C 或异常退出时整组终止（连同它拉起的回测与分析子进程），返回 124，可 `--resume` 续跑。
  实测需要它：模型网关连续 5 次首响超时后引擎进程会挂着不退。
- 测试硬保护：`tests/conftest.py` 强制 fake provider——任何用例拉起的引擎都不可能连真实端点（实证：一个漏写
  `--provider fake` 的用例挂了五分钟在烧 token）。
- **dashboard 会话页补齐**：历史回看（详情尾窗 + 「加载更早」分页 + 归档回源；实时流只补活跃轮的尾窗，轮次一落库
  它的实时行就让位给历史，断线重连后对齐）、任务清单、计划卡（步骤与问题可在卡上改，批准即投执行轮 / 放弃）、
  审批卡（动作摘要与参数全量呈现，批准要点两次；一次性确认码已自动发回会话，没发回去的提示转告）、
  产物预览（会话工作区 artifacts/：内容带令牌取成 blob 后进不给脚本权限的沙箱 iframe，令牌不进 URL）、
  新建会话可选规划档（留空跟随平台设置）。真浏览器冒烟覆盖以上每一项。
- **研究工作区产物预览**：`GET /api/qm/research/{slug}/files` 与 `/file`（`render=html` 把 Markdown 经 loadn 导出器
  消毒成自包含 HTML）——「研究任务」页每一行运行都能看研报、图表与复核意见。只读 `artifacts/`、`notes/` 与顶层
  `attestations.json`：路径穿越、符号链接逃逸、隐藏文件一律 404；图片内联只认白名单子树内的小图片
  （导出器自带的内联不设边界——agent 写的 Markdown 不能借「图片」把工作区外的文件带进预览）。
- **容器内 finhack 实测通过**：`deploy/finhack-smoke.sh` 把宿主的 finhack 环境、源码树与行情目录只读挂进容器（三个挂载
  必须同路径），在容器里建自建项目 → `doctor` → `finhack check --target=data` → 真实回测 → 自带 HTTP 服务 → QuantMan
  只读反代取数，零 token。容器入口脚本：给了 `QUANTMAN_INIT_FLAGS` 就照它初始化（建 finhack 项目），数据根里有
  自建 finhack 项目时自动在后台起它的只读 HTTP 服务并等它就绪（`QUANTMAN_FINHACK_AUTOSTART=0` 关闭）。
- `quantman doctor --home`（finhack 路径与服务地址读该数据根的 `config.yaml`）；所有子命令解析 finhack 时多一层
  「数据根配置」——容器里 finhack 不在 PATH 上，`quantman init --finhack-bin` 写进配置的路径后续命令直接认得。
- **qlib 端到端实测通过（pyqlib 0.9.7）**：`examples/qlib/` 给出最小可复现样例——`make_mini_dataset.py` 把 finhack 的 A 股日线
  （只读）转成 qlib 数据目录（484 个交易日 × 60 只股票，格式按 pyqlib 源码核对），`workflow_lightgbm_mini.yaml` 跑
  Alpha158 + LightGBM + TopkDropout 回测（约 16 秒），产物落 `mlruns/`（预测、IC、风险与换手指标）。研究员侧新增
  **`QuantQlib` 工具**（用 qlib 自己的解释器跑 `qrun`，未装则如实报）；适配器体检看真正的执行解释器（`QLIB_PYTHON`）。
  可选用例 `tests/e2e/test_qlib_e2e.py` 经适配器走完整条链路（缺 qlib 自动跳过）。这是冒烟样例，不是研究口径
  （不复权价、合成基准、小样本）。
- 引擎守则补两条：qlib 是可选工具（装了才有 `QuantQlib`）；收尾文字里提到文件写完整的相对路径——loadn 的完工自检
  按字面路径在工作区根下核对，只写文件名会被判「产物不存在」而返工（实测研究员会造根目录符号链接来凑）。

### Changed

- 交易只读白名单按 unitrader 的 OpenAPI 核对：放行 `/api/health`、`/api/v1/accounts/{id}`（资金）、`instruments`、
  `price/{adapter}/{symbol}`；触发类（`adapters/refresh*`）与一切 POST 一律拒绝。查询超时与 HTTP 4xx/5xx
  不再误报成「服务不可达」（实测：未连接的适配器表现为约 30 秒后回 400）。
- 部署：loadn 发版前镜像缺省钉源码提交 `2b585c8`（原缺省 `loadn[webui]>=0.7.94` 在 PyPI 上不存在，构建必败）。

### Fixed

- dashboard 实时流此前订阅的是 stream-json 的工具事件名 `tool`，而控制面发布的是 `tool_use`——在线轮次的工具调用
  一直不显示；现在按控制面的事件名订阅（tool_use / tool_result / todos / files / steer / approval / plan / resync）。
- 实时流断线后永远连不上：订阅票是一次性的，EventSource 内建重连会复用已消费的票；现在断线即关闭旧连接、
  换新票重建，并带 `last_event_id` 续传、丢弃重复帧。
- `quantman init --finhack-bin` 写进配置的路径此前只有引擎环境认得，命令行的 `doctor` / `finhack` 透传不读配置，
  容器里每条命令都得再带一次 `--finhack-bin`；`doctor` 也不认 `--home`。两处已修。
- 容器入口脚本此前把 `--skip-finhack` 写死，给了 `QUANTMAN_INIT_FLAGS` 也建不了 finhack 项目。
- qlib 适配器三处只有端到端实测才暴露的问题：`qrun` 的入口模块写成了 `qlib.workflow.cli`（那是 0.8.x 的路径，pyqlib 0.9.7
  是 `qlib.cli.run`）；pyqlib 0.9.7 的实验记录走 mlflow 文件后端，mlflow 3 起缺省拒绝它（适配器只给该子进程设
  `MLFLOW_ALLOW_FILE_STORE=true`）；体检只看 QuantMan 自己的解释器，`QLIB_PYTHON` 指着装好的环境也报「未安装」。
- `doctor` 与 finhack 只读脚本给外部解释器传 `-P`（不把当前目录放进 sys.path）：Python 3.10 不认这个参数（Unknown option，
  退出码 2）。改为按解释器探测（`doctor.safe_path_flags`），老解释器退回不加。
- **dashboard 会话里的研究员找不到数据根**：loadn 控制面起引擎子进程时环境走白名单（只放行 `LOADN_` 等前缀），
  `QUANTMAN_HOME` / `QUANTMAN_PANEL` / `QUANTMAN_PYTHON` / `QUANTMAN_FINHACK_SERVER` 一个都到不了引擎（用真引擎
  `printenv` 实测）。宿主上因为数据根恰好是 `~/.quantman`、面板与服务地址恰好等于缺省值才没暴露，容器里
  `QUANTMAN_HOME=/data` 就错位。现在 `quantman serve` 把 `LOADN_ENGINE_BIN` 指向引擎包装 `quantman-engine`：
  exec 真 loadn 之前按数据根补齐与命令行研究同一份环境（数据根从 `$LOADN_HOME` 反推）。端到端用例用真 serve +
  fake 引擎核对每个变量；工具层的数据根解析也加了同一层回落。

### Known limitations

- loadn 以 pip 安装时不随包带 `prompts/` 与 `profiles/` 行为类资产，建会话会失败；QuantMan 在数据根自带这些文件
  （改了品牌词、保留归属头）作为绕行。上游修复后可移除。
- `status` / `sessions` / `cost` 子命令已实现（原「未实现」）。
- 交易一期只读；finhack 自带 HTTP 服务需另行启动才有回测与因子页面的数据。
- 私有目录的强制力有三层（规则 / 引擎拒绝规则 / 进程内命令守卫），仍拦不住把路径拆开拼接或经变量间接引用的写法。
- dashboard 只接了控制面的会话 / 审批 / 计划 / 产物 / 任务库这几面：会话改名与删除、定时唤醒、文件浏览与上传、
  成本面板等尚未接；「研究任务」页只能下发任务库里的任务（不接受任意提示词）。
- loadn 引擎的完工自检（`--grind`）把收尾文字里的裸文件名当成工作区根下的产物路径核对：研究员在正文里写
  `te_ir_recompute.json`（规范位置是 `work/`）就被判「产物不存在」而返工，实测它会转而在根目录造符号链接来凑。
  QuantMan 侧的缓解是引擎守则里写明「提到文件写完整相对路径、不要造根目录链接」；根治在 loadn（只核对原始指令里
  的路径，或按相对路径找文件）。
