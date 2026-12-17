# 路线图

按「开源产品能不能被别人顺利用起来」排序，不按技术难度排序。

## 已完成（2026-12）

- [x] 模型端点配置：`quantman model set/test/presets` + dashboard 设置页 + doctor 必需项
- [x] pip 安装形态自带 packs 与工具包（此前装完 `init` 报「未找到 packs/」）
- [x] 研究记录：任务与对话合并成一份列表，能搜能筛能删
- [x] 实验对比：2–6 次研究并排看结论、门禁、曲线
- [x] 归因：Brinson 三效应 / 因子贡献 / 逐标的已实现与未实现盈亏
- [x] dashboard 能把工作区 CSV 画成曲线；CSV 表格↔图表、JSON 树形预览
- [x] 数值正确性：年化按数据频率推断（月度收益曾被年化成 1127%）、CVaR 不再报负损失
- [x] 跨平台进程层：Windows 的 `os.kill(pid,0)` 会杀进程，改走 Win32 API
- [x] 镜像自带 finhack（独立环境 `/opt/fh`）+ 可单独构建的 finhack 镜像（`--target finhack`）；容器内实测到真实回测
- [x] 工作区归档：`quantman archive list | prune`（保留最近 N 个、只动超过 D 天的，旧工作区搬进冷目录；缺省预演，绝不真删）
- [x] 从对话沉淀成任务模板：研究记录页「存为任务」
- [x] dashboard 控制面：定时任务、会话文件上传、成本面板
- [x] 数据层机器检查 / 回测诊断器 / 实验预算 / 许可证审计 / 新手路径 / 数据源优先级（需求差距清单 G1–G9，除公开分享链接）
- [x] 用户需求调研（差距清单的来源；产出在项目产物里，不含未核实信源的结论）

## 已完成（2026-12-14 晚：对标 ARTEX 的九项）

- [x] 研究基准：七个带已知真值的合成用例 + 自动判分（`quantman bench`、「基准」页）
- [x] 运行中干预：插话 + 停下来问人（`work/ASK.md`）+ 回答后续跑
- [x] 多端点模型池与预算：限流冷却换端点续跑；token / 续跑预算与强制收尾
- [x] 研究资产图的第一步：「问题」页——同一问题的全部尝试、逐轮血缘、用到的数据
- [x] 门面：一句话定位、13 张真实截图、`docs/install.md` 按报错排错、`install.sh`、按标签发布到 GHCR 的工作流、`quantman demo seed`
- [x] MCP 服务（只读 + 下发任务）与声明式自定义工具（command / script / http）
- [x] 证据校验与一键复现
- [x] 跨任务经验库（影子模式）
- [x] 上下文构成遥测
- [x] 归档后的磁盘释放：`archive export` → `archive purge --apply --yes`（只删有导出且逐文件核对一致的归档）

## 已完成（2026-12-15：开源金融工具第二批）

- [x] 因子诊断 `QuantFactor`（IC / 分层 / 换手 / 衰减，lag 显式；alphalens 对拍）
- [x] 绩效与对拍 `QuantPerformance`（empyrical / quantstats 两个裁判；自包含 tearsheet）
- [x] 组合扩展：最小 CVaR / CDaR、低回撤启发式、鲁棒均值方差、持仓只数、嵌套走样本外验证（skfolio 对拍）
- [x] 技术指标 `QuantSignals`（warm-up 敏感性；TA-Lib 对拍）
- [x] 开源数据第三条路 yfinance（港美股）
- [x] 许可证逐个按仓库 LICENSE 原文核对，`docs/libraries.md`

下一批候选（调研结论在任务产物里，未做）：机器学习因子（LightGBM / shap）、市场状态与变点（hmmlearn / ruptures / sktime）、
第二回测引擎（zipline-reloaded，要另造数据 bundle）、OpenBB 作为外接 MCP。

## 下一批（候选）

- [ ] 研究资产图的后半：跨问题的血缘（一次研究引用另一次的产物）与图视图；现在只有问题内的逐轮血缘
- [ ] 「作为 MCP 服务」的反向：QuantMan 调别人的 MCP 工具已由 loadn 支持，但工具表里没有「哪些 MCP 工具对研究员可见」的体检
- [ ] 公开分享链接（需 share server，属部署决定）
- [ ] 把线上部署切到带 finhack 的完整镜像（当前线上是原生部署）

对标后仍不做：多 worker 并发意图队列（现在的瓶颈是额度与限流，不是并行度）、Kubernetes / Helm、多用户 IAM、Slack 类通知。

## 需要用户裁决（不自行推进）

- [ ] Windows / macOS 真机验证（当前只有静态审计）
- [x] 仓库公开；打第一个正式标签（v0.1.0）让 GHCR 上有预构建镜像
- [ ] 走 PyPI / GitHub 真实下载路径的发布后验证（第一个正式版本发出之后做，结果记在自检报告）
- [ ] finhack 的待推提交：镜像实测用的 finhack 源码提交 `f06219a` 还没推到上游 GitHub（领先 `origin/new` 19 个提交）——
      别人按 Dockerfile 复现的是公开提交 `71e16e1`（能构建、能跑，但锁文件没钉 duckdb / QuantStats / yfinance）；
      要复现实测过的那个，得先推上去再改 `FINHACK_REF`，或分发 `docker save` 的镜像包

## 不会做

- 下单与实盘交易（一期只读是产品决定）
- 在源码仓库里内置 finhack 源码（它是外部程序，GPL-3.0 / 商业双授权；镜像构建时从上游钉住的提交取）
- 让 QuantMan 容器去指挥另一个 finhack 容器（跨容器要再造一层远程执行协议，收益不如隔离装进同一个镜像）
- 用「QuantMan」商标授权他人发布修改版
