---
layout: home

title: QuantMan · 量化研究智能体
titleTemplate: ':title'
description: 开源的量化研究智能体：给它一个投研任务，它交回一份可核查的研报。研究员自己查数据、写脚本、做回测，独立复核之后由确定性门禁裁决。

hero:
  name: QuantMan
  text: 给它一个投研任务，它交回一份可核查的研报。
  tagline: 开源的量化研究智能体。研究员自己查数据、写脚本、做回测、出图，独立复核之后由确定性门禁裁决——研报里每个数字都能回溯到脚本与结果文件。
  actions:
    - theme: brand
      text: 快速开始
      link: /docs/install
    - theme: alt
      text: 它能做什么
      link: /#features
    - theme: alt
      text: GitHub
      link: https://github.com/woldy/quantman

features:
  - icon: 🛡️
    title: 可核查的研报
    details: 研究跑完由确定性门禁裁决，不听模型自评：声明齐全、回测走版本化规则、股票池含退市股、没有前视写法，研报里每个带小数或百分号的数字都能回溯到结果文件或登记的证据。
  - icon: 📚
    title: 33 个内置任务书
    details: 期权、期货、因子、组合、波动率、可转债与基金、宏观、跨资产——每份任务书写明需要什么数据、写入哪里、怎么验收。其中 13 个只要有开源行情就能跑。
  - icon: 🔬
    title: 独立复核，不是自说自话
    details: 审稿人与风控官两个数字员工各自复核一遍：结论是否有证据支持、方法是否成立、费用与敏感性够不够。子代理的超时、轮数与预算都可配。
  - icon: 🧮
    title: 不止股票
    details: 数值栈覆盖期权与固收定价、资产定价、组合优化、波动率与期权策略回测；接了 qlib、finhack 与 alphalens、empyrical、skfolio、TA-Lib 等开源工具，并在测试里逐项对拍。
  - icon: 🌏
    title: 开源数据缺省可用
    details: 不假设你有私有数据：一条命令把 A 股、指数、ETF、期货主力、港美股日线拉进自己的数据根，下载也能存成任务定时增量跑；数据集总目录一次看清有哪些数据、到哪一天、哪个代码掉队；全盘文件统一检索，删除进回收站可恢复。本机有数据中枢时自动只读挂接，界面标明哪些是私有数据。
  - icon: 📈
    title: 研究看得见、管得住
    details: 每一次研究的结论、过程、证据与文件都在同一页；同一问题的多次尝试并排对比；七个带已知真值的基准用例盯着结论对不对。跑偏了可以插话，拿不准它会停下来问你。
  - icon: 🔌
    title: 接进你已有的流程
    details: 声明式自定义工具（十几行 YAML）、作为 MCP 服务被 Claude Code / Cursor 调用、定时任务与成本面板。交易一期只读：只查行情、账户、持仓、委托、成交。
  - icon: 🧩
    title: 三层都是开源的
    details: agent 层 HelmOPC（曾用名 loadn；Apache-2.0）、量化投研层 finhack、产品层本仓库（GPL-3.0-or-later）。不依赖任何闭源服务——模型端点你自己配。
---

<p class="qm-hero-shot">
  <img src="/assets/screenshots/overview.jpg" alt="QuantMan dashboard 概览：研报数量、覆盖领域、研究流程与最近过门禁的研究">
</p>

<p class="qm-hero-shot">
  <video controls preload="metadata" src="/assets/recordings/first-research.mp4" poster="/assets/recordings/first-research.jpg" style="width: 100%; max-width: 960px"></video>
</p>

四十秒看一次研究：新建对话 → 发一句话 → 实时流里的工具调用 → 侧栏产物 → 研究详情（结果 / 过程 / 证据）。演示用假模型与示例数据，不含任何密钥与真实研究内容；
从安装到打开面板、数据与文件管理、任务库与对比的录屏在[安装](/docs/install)、[数据](/docs/data)、[给它任务](/docs/tasks)三篇文档里。

<!-- 徽章是随站点一起发布的静态 SVG（site/scripts/make_badges.py 生成）。不直接引用 shields.io 与 github.com 的图片：
     那两处对中国大陆的访客经常很慢或超时，徽章位置长时间空白，还会拖住首页的 load 事件。
     CI 的实时状态会变，所以徽章上不写「通过」，只链到 Actions 页面。 -->
<div class="qm-badges">
  <a href="https://github.com/woldy/quantman/releases/latest"><img src="/badges/release.svg" width="96" height="20" alt="最新正式版本（点开是发布页）"></a>
  <a href="https://github.com/woldy/quantman/actions/workflows/ci.yml"><img src="/badges/ci.svg" width="114" height="20" alt="持续集成：到 GitHub Actions 查看每次提交的结果"></a>
  <img src="/badges/license.svg" width="148" height="20" alt="许可证 GPL-3.0-or-later">
  <img src="/badges/python.svg" width="121" height="20" alt="Python 3.11 / 3.12">
  <img src="/badges/status.svg" width="107" height="20" alt="项目状态：pre-alpha">
</div>

## 它能做什么 {#features}

QuantMan 是一个会自己做量化研究的智能体。你给它一个任务——「检验低波动因子在 A 股 2023 年的表现」「这条均线的金叉死叉在沪深 300 上还有没有用」「最小 CVaR 组合相对最小方差的优势在样本外还在不在」——它交回一份研报、回测结果、图表与全部脚本，并接受确定性门禁的裁决。

<div class="qm-shots">
  <figure>
    <img src="/assets/screenshots/studies.jpg" alt="研究记录：全部记录、案例、按问题三种看法">
    <figcaption>研究记录：同一批研究的三种看法——全部记录、案例（结论先行）、按问题（同一问题的所有尝试）</figcaption>
  </figure>
  <figure>
    <img src="/assets/screenshots/run-result.jpg" alt="一次研究的详情：结论、过程、证据、文件">
    <figcaption>一次研究：结论 / 过程 / 证据 / 文件 / 上下文，都在同一个详情页</figcaption>
  </figure>
  <figure>
    <img src="/assets/screenshots/tasks.jpg" alt="任务库：按领域分组的任务书">
    <figcaption>任务库：33 个任务书按领域分组，写明数据依赖、验收门禁与预算</figcaption>
  </figure>
  <figure>
    <img src="/assets/screenshots/bench.jpg" alt="研究基准：带已知真值的合成用例">
    <figcaption>研究基准：七个带已知真值的用例，盯着「结论对不对」</figcaption>
  </figure>
</div>

截图来自 `quantman demo seed` 生成的示例数据根（合成数据，不含任何真实研究内容）。

## 怎么工作 {#how-it-works}

<div class="qm-steps">
  <div class="qm-step">
    <span class="num">1</span>
    <h3>任务书</h3>
    <p>内置任务或你自己写的一份任务书：研究问题、数据从哪来、要产出什么、怎么验收、预算多少。</p>
  </div>
  <div class="qm-step">
    <span class="num">2</span>
    <h3>研究员自主研究</h3>
    <p>研究员调十七个领域工具：查数据、先做数据体检、写脚本、算指标、跑回测、出图。每一步都有留痕。</p>
  </div>
  <div class="qm-step">
    <span class="num">3</span>
    <h3>独立复核</h3>
    <p>审稿人与风控官各复核一遍：结论有没有证据支持、方法是否成立、费用与敏感性够不够。问题多就打回修。</p>
  </div>
  <div class="qm-step">
    <span class="num">4</span>
    <h3>确定性门禁</h3>
    <p>五道门逐关裁决，退出码即结论。门禁只管数字可溯源；结论对不对由研究基准来管。</p>
  </div>
</div>

模型说「做完了」不算做完：收尾前引擎还有完工自检，声称的产物要真的存在。拿不准的事——两张表口径二选一、要不要为补数据花钱——研究员会停下来写清楚问题与选项，等你回答再继续。

## 快速开始 {#quickstart}

当前版本 v0.1.7。需要一个大模型端点（智谱 / DeepSeek / 通义 / Moonshot / OpenAI / Ollama / vLLM 等，内置预设）；其余按你选的装法来。

**有 Docker**（最省事：预构建镜像自带 finhack，宿主上什么都不用装）：

```bash
curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --with-demo
# 装完打开 http://127.0.0.1:8793；脚本会问你要模型端点
```

**装进自己的 Python 环境**（3.11–3.12；不用源码，也不用 Node）——先从[发布页](https://github.com/woldy/quantman/releases/tag/v0.1.7)下载 wheel 与 `SHA256SUMS`，在下载目录里：

```bash
sha256sum -c SHA256SUMS --ignore-missing       # 核对下载的文件没被动过
python3.12 -m venv .venv
.venv/bin/pip install "./quantman-0.1.7-py3-none-any.whl[lab,lab-quantlib,open-data]"   # 界面与工具包都在 wheel 里

# 建数据根、配模型端点、体检、启动
.venv/bin/quantman init                       # 没装 finhack 时会跳过建项目（⚠ 提示，退出码 0）；不想看到提示加 --skip-finhack
.venv/bin/quantman demo seed                 # 可选：示例数据，先看看产品长什么样
.venv/bin/quantman model set --preset deepseek --api-key-stdin   # 等你粘贴密钥后回车（不回显）
.venv/bin/quantman doctor                    # pip 安装没带 finhack：这一项 ✗ 属预期；上一步没配上密钥时 llm 也是 ✗
.venv/bin/quantman serve                     # http://127.0.0.1:8793；启动时打印自动生成的访问令牌文件的位置（数据根 var/server_token；令牌本身不打印，看它：cat ~/.quantman/var/server_token）
```

`pip install "quantman[lab,lab-quantlib,open-data]"`（Python 3.11+；方括号里是数值栈与开源行情接口）就能装。要改代码、要改镜像里的东西，见[安装](/docs/install)里的源码两条路；
24 个命令的逐条说明见[命令行参考](/docs/cli)。完整步骤、排错、升级与云主机部署见 [安装](/docs/install) 与 [部署](/docs/deploy)。

## 三层结构

| 层 | 是什么 | 许可 |
|---|---|---|
| agent 层 | [HelmOPC](https://github.com/helmopc/helmopc)（曾用名 loadn）：agent 引擎 + Web 控制面 + 安全栈 | Apache-2.0 |
| 量化投研层 | [finhack](https://github.com/FinHackCN/finhack)：数据采集、因子、挖掘、训练、回测（外部程序，命令行 / HTTP 调用） | GPL-3.0 / 商业双授权 |
| 产品层 | 本仓库：`quantman` 命令行、`web/` dashboard、`quantman/packs/` 工具包 | GPL-3.0-or-later |

QuantMan 不 import finhack：把它当独立程序调用，回测写在自己建的 finhack 项目里，行情目录以只读方式挂接。

## 现状与边界

- **Pre-Alpha。** 命令行、研究门禁与 dashboard 已可用，接口与配置仍可能变。
- Linux（Ubuntu 22.04）实测最充分；macOS 与 Windows 做了适配，但没有真机验证过。
- 需要一个大模型端点。研究质量取决于模型：会查数据、会写脚本、会说「做不到」的模型才跑得出像样的研报。
- 交易一期只读：只查行情、账户、持仓、委托、成交；下单未实现，也没有打开它的开关。
- 它是研究工具，输出的研报不构成投资建议。

## 参与与许可

代码以 GPL-3.0-or-later 发布。发现问题请提 [issue](https://github.com/woldy/quantman/issues)，改动请先读 [贡献指南](https://github.com/woldy/quantman/blob/main/CONTRIBUTING.md)；安全问题走[安全策略](https://github.com/woldy/quantman/security/policy)的私密渠道。治理方式见 [GOVERNANCE.md](https://github.com/woldy/quantman/blob/main/GOVERNANCE.md)。
