# quantman 仓库宪法（开发者读本）

QuantMan：开源量化研究智能体——你给它具体的投研任务（`quantman task run <id>`），它调工具去做，
留下可核查的产物，再由确定性门禁裁决。三层结构——

- **agent 层**：HelmOPC（曾用名 loadn，2026-12 更名；引擎 + helmopc-web 控制面 + 安全栈），**唯一的 agent 框架**，不引入第二套；
- **量化投研层**：finhack（独立检出，本仓库之外；位置由 `finhack_bin` / 环境变量给出）；
- **产品层**：本仓库（`quantman` 命令行、`web/` dashboard、`quantman/packs/` 工具包）。

## 目录

```
quantman/     Python 包：cli.py（入口）· doctor.py（只读体检）· paths.py（数据根）· agent.py（研究：任务书 + 引擎环境）
              · bootstrap.py（init / 配置）· server.py / api.py（控制面与只读路由）· finhack.py（finhack 调用层）
              · gates.py（研究门禁）· tasks.py（任务库）· trade.py（交易只读边界）· tools.py（工具注册表）
              · sessions.py / launcher.py（研究运行与下发）· research_files.py（研究工作区产物只读读取）
              · pool.py / steer.py（端点池 / 运行中干预）· lessons.py / archive.py（教训库 / 归档）· guard.py（进程内命令守卫）
              · evidence.py / ctxstats.py / topics.py / bench/（证据封存 / 上下文遥测 / 按问题看研究 / 研究基准）
              · mcp_server.py / customtools.py（MCP 服务 / 声明式自定义工具）· lab/（数值栈）· adapters/（qlib 等）
  packs/      随包分发——profiles/（角色档案）· skills/ · agents/（数字员工）· extensions/（helmopc.ext 工具）· tasks/（任务库）
              · engine/AGENT.md（引擎守则）· prompts/（宪法与任务书模板）· tools.yaml（工具注册表）
web/          前端（React 19 + Vite + TS，原创代码，调 HelmOPC 控制面接口与 /api/qm/*；QuantMan 品牌）
              App.tsx（外壳与列表页）· session.tsx（会话：历史回看 / 实时流 / 计划卡 / 审批卡）
              tasks.tsx（研究任务控制台）· preview.tsx（产物预览）· api.ts（HTTP 与 SSE）
tests/        pytest（fake provider，LLM 侧零 token；finhack / playwright 缺环境时自动跳过）
docs/         安装与排错 · 模型端点 · 任务书 · 部署 · 命令行参考 · 版本兼容矩阵 · 开源工具与许可证 · 多品种 · 自定义工具 · MCP · 研究基准 · 工具接入 · finhack 环境
```

## 常用命令

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev,lab]"   # HelmOPC（agent 框架，>=0.9.4）作为依赖从 PyPI 一起装
.venv/bin/quantman --version
.venv/bin/quantman doctor                                        # 环境体检（只读）
.venv/bin/python -m pytest tests/ -q                             # 全量测试，零 token
.venv/bin/ruff check .                                           # lint
.venv/bin/python scripts/typecheck_gate.py                       # 类型基线不退化（要装 [ci]）
```

## 硬规则

1. **HelmOPC 是唯一底层框架**：不自研 agent 循环，不引入其他 agent 框架；需要的能力走 HelmOPC 的缝
   （profile / skills / agents / `helmopc.ext` / MCP / entry point `helmopc.webui.routers` / `server.frontend_dist`）。引擎名字（包 / 命令 / 环境变量 / 配置节）
   两代的解析只在 `quantman/engine.py` 一处：读一律「新名 > 旧名」，写只写新名——别在别处写死任何一侧。
2. **finhack 源码树只读**：禁止向 finhack 的检出目录写入任何文件（含 `pip install -e`，会写 egg-info）；
   禁止修改它自带的示例项目里的代码；QuantMan 的回测与策略写在自建 finhack 项目里。
3. **finhack 默认经子进程 CLI 与 HTTP 接口调用**（依赖隔离：finhack 在 conda 环境，Python 3.13）。
   许可（GPL-3.0）允许进程内 import，但是否引入由依赖成本决定，不在不知不觉中发生。
4. **不造数据**：涉及行情与回测的测试用真实数据的子集；LLM 侧测试一律 fake provider，零 token。
5. **交易一期只读**：不实现下单工具；行情与持仓读取之外的交易能力不在范围内。
6. **公开内容守围栏**：文档、示例、技能里不得出现 finhack-dev 专利围栏内的未公开研究内容（围栏主题清单
   由项目所有者维护，CI 有关键词扫描）；只引用 finhack 已公开的用法。
7. **品牌**：界面不出现上游品牌字样（HelmOPC / 曾用名 loadn / finhack），仅保留 `powered by HelmOPC` 标注。
   新增会话类页面先看 `web/e2e/ui_smoke.py` 覆盖的事件名：控制面实时流是 turn_* / text / thinking / tool_use /
   tool_result / todos / files / approval / plan（以控制面 engine.py 的发布为准，**不是** stream-json 的 tool）；
   订阅票是一次性的，断线必须换票重建连接。会话页挂着实时流，真浏览器用例里刷新页面别等 networkidle。
8. **改代码必带测试**：新判定门（if 守卫、白名单、fail-closed）至少配一个「不该通过」的用例；
   宣称完成前 `pytest` 与 `ruff` 必须绿。
9. **诚实**：验收过不了就说过不了；环境不可用就如实记录并给替代方案。
10. **文件读取面有白名单**：dashboard 能读到的工作区文件只有会话工作区的 artifacts/（控制面产物面）与研究工作区的
    artifacts/、notes/ 与 attestations.json（`quantman/research_files.py`）；预览内容进不给脚本权限的沙箱 iframe。
    要新开放一个目录，必须同时配「不该读到」的用例（路径穿越、符号链接逃逸、隐藏文件）。

## 提交惯例

`<type>(<scope>): 一句话`（中文），type 取 feat / fix / test / docs / chore。
