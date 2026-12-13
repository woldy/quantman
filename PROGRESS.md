
- 2026-12-14 19:50 【用户追评后的重排优先级】用户：「现在它连 llm 的配置功能都没有，你搁这儿弄啥呢？」——**这是对的**。此前模型端点只能手改 config.yaml 里一段根本不存在的 `engines.loadn`，或设四个没写进文档的环境变量；更糟的是命令行 `quantman research` 压根不读配置文件（只有控制面读），换机器就回落到 `~/.claude/settings.json`。本轮把「开源产品必须能被别人顺利下载、安装、配置、使用」提到第一优先级。
  ①**LLM 配置闭环**（`8cdf50a`）：`quantman model presets|set|show|test`（11 家网关预设：智谱 / DeepSeek / 通义 / Moonshot / 硅基流动 / 火山方舟 / OpenAI / OpenRouter / Anthropic / Ollama / vLLM）；写入是**定点 YAML 改写**（保留文件里其余内容与注释）+ 原子写 + 0600；验证真打 `GET /models` 与一条 `max_tokens=4` 的对话，401/404/连接拒绝/超时/TLS 全部翻译成人话；密钥三条入径（stdin / env / 参数），接口与页面只回指纹。`init` 模板补 `engines.loadn` 段并在收尾报告里直接写「模型端点未配置——先跑 …」；`doctor` 把它列为必需项（未配置退出码 1），`--online` 顺带真打一次；dashboard 加「设置 · 模型端点」页与 `GET/POST /api/qm/llm`、`POST /api/qm/llm/test`。
  ②**修：命令行研究不读配置**——新增 `bootstrap.llm_overrides`，把 `engines.loadn` 注入 `LOADN_*`，与控制面同源；进程里已有的同名变量优先（容器/CI 不被覆盖）。净室实测：`research --provider fake` 的会话元数据里模型是 config.yaml 里的 `deepseek-chat`。
  ③**pip 安装形态终于可用**：`packs/` 从仓库根移进 `quantman/packs/` 随 wheel 分发（58 文件 / 30 任务 / 9 技能）。此前 `pip install` 之后 `init` 只会报「未找到 packs/」——靠 `QUANTMAN_PACKS` 指路是给源码检出者的补救，普通用户根本不知道有这个变量。新增 `scripts/build_wheel.sh`（构建 dashboard → 塞进 `quantman/static` → 出 wheel）。
  ④**跨平台进程层** `quantman/_proc.py`：Windows 上 `os.kill(pid, 0)` 会 `TerminateProcess`（探测存活等于杀进程），改走 `OpenProcess + GetExitCodeProcess`；无进程组时退回 terminate→kill；符号链接挂不上时如实告警不炸。兼容矩阵补「操作系统适配」一节，Windows/macOS 如实标「仅静态审计」。
  ⑤**数值正确性**（`189a737`）：`lab.portfolio.metrics()` 缺省按 252 年化——月度收益会算出 **1127%** 的年化收益且不报错，改为按索引频率推断（实测 24 期月度从 11.27 修正为 0.1268）；CVaR 在全为正收益时报负值（读起来像亏损），改记 0 并注明。
  ⑥**dashboard 零图表**：新增 `GET /api/qm/research/{slug}/series`（只读 work/ artifacts/ notes/ 下的 CSV，行列有上限、路径穿越与符号链接同一套判定）+ `charts.tsx` 轻量 SVG 折线图（不引第三方库），结果页把工作区 CSV 直接画成曲线。
  ⑦**需求调研**（三渠道交叉）：量化研究员的核心痛点高度一致——工作流碎片化与数据口径不一致、前视偏差/过拟合、归因与盈亏拆解、可复现的实验档案、专业软件与简陋免费平台之间的断层。差距分析见 `artifacts/quantman-cleanroom-audit.md` §5。
  ⑧**净室测试报告**：`artifacts/quantman-cleanroom-audit.md`（七项结论、逐步记录、隐藏坑核查、跨平台、缺口清单）。
