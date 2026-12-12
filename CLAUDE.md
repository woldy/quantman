# quantman 仓库宪法（开发者读本）

QuantMan：开源量化研究智能体——你给它具体的投研任务（`quantman task run <id>`），它调工具去做，
留下可核查的产物，再由确定性门禁裁决。三层结构——

- **agent 层**：loadn（引擎 + loadn-web 控制面 + 安全栈），**唯一的 agent 框架**，不引入第二套；
- **量化投研层**：finhack（`/data/ssd2/finhack-dev`，即 `/mnt/ssd2/finhack-dev`）；
- **产品层**：本仓库（`quantman` 命令行、`web/` dashboard、`packs/` 工具包）。

## 目录

```
quantman/     Python 包：cli.py（入口）· doctor.py（只读体检）· paths.py（数据根）· agent.py（研究：任务书 + 引擎环境）
              · bootstrap.py（init / 配置）· server.py / api.py（控制面与只读路由）· finhack.py（finhack 调用层）
              · gates.py（研究门禁）· tasks.py（任务库）· trade.py（交易只读边界）· tools.py（工具注册表）
packs/        profiles/（角色档案）· skills/ · agents/（数字员工）· extensions/（loadn.ext 工具）· tasks/（任务库）
              · engine/AGENT.md（引擎守则）· prompts/（宪法与任务书模板）· tools.yaml（工具注册表）
web/          前端（React 19 + Vite + TS，原创代码，调 loadn 控制面接口与 /api/qm/*；QuantMan 品牌）
tests/        pytest（fake provider，LLM 侧零 token；finhack / playwright 缺环境时自动跳过）
docs/         部署、工具接入、finhack 环境准备、版本兼容矩阵
```

## 常用命令

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # loadn 白标缝未发版时先装本地 loadn
.venv/bin/quantman --version
.venv/bin/quantman doctor                                        # 环境体检（只读）
.venv/bin/python -m pytest tests/ -q                             # 全量测试，零 token
.venv/bin/ruff check .                                           # lint
```

## 硬规则

1. **loadn 是唯一底层框架**：不自研 agent 循环，不引入其他 agent 框架；需要的能力走 loadn 的缝
   （profile / skills / agents / `loadn.ext` / MCP / entry point `loadn.webui.routers` / `server.frontend_dist`）。
2. **finhack-dev 只读**：禁止向 `/data/ssd2/finhack-dev` 写入任何文件（含 `pip install -e`，会写 egg-info）；
   禁止修改 `demo_project` 内代码；QuantMan 的回测与策略写在自建 finhack 项目里。
3. **finhack 默认经子进程 CLI 与 HTTP 接口调用**（依赖隔离：finhack 在 conda 环境，Python 3.13）。
   许可（GPL-3.0）允许进程内 import，但是否引入由依赖成本决定，不在不知不觉中发生。
4. **不造数据**：涉及行情与回测的测试用真实数据的子集；LLM 侧测试一律 fake provider，零 token。
5. **交易一期只读**：不实现下单工具；行情与持仓读取之外的交易能力不在范围内。
6. **公开内容守围栏**：文档、示例、技能里不得出现 finhack-dev 专利围栏内的未公开研究内容（围栏主题清单
   由项目所有者维护，CI 有关键词扫描）；只引用 finhack 已公开的用法。
7. **品牌**：界面不出现 loadn、finhack 品牌，仅保留 `powered by loadn` 标注。
   新增会话类页面先看 `web/e2e/ui_smoke.py` 覆盖的事件名（控制面实时流用 turn_* / text / tool 事件）。
8. **改代码必带测试**：新判定门（if 守卫、白名单、fail-closed）至少配一个「不该通过」的用例；
   宣称完成前 `pytest` 与 `ruff` 必须绿。
9. **诚实**：验收过不了就说过不了；环境不可用就如实记录并给替代方案。

## 提交惯例

`<type>(<scope>): 一句话`（中文），type 取 feat / fix / test / docs / chore。
