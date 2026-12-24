# 开源金融工具：引入了什么、怎么核的、口径差在哪

2026-12-15 起 QuantMan 接入了第二批开源金融工具。原则不变：**产品工具是 QuantMan 自己的配方，口径显式写回；
外部库只在测试、`cross_check` 与 `quantman tools doctor` 里当独立裁判**——没装就如实报不可用，不静默换一种算法。
选型的硬规则：许可证是 MIT / BSD / Apache-2.0（逐个打开仓库的 LICENSE 原文核过）、近期有发版、能与数值栈的
pandas 3.1 同装、不带实盘交易能力。选型时逐个做过兼容性实测，结论与口径差都写在本页。

## 一览

「版本」是本页实测时的版本（仓库 `constraints.txt` 钉的就是它；不带约束 `pip install` 会装到更新的小版本，
以你机器上 `quantman tools doctor` 打出来的为准——2026-12-24 终验复验 G-68），括号里是该版本在 PyPI 上的首次上传日期：

| 库 | 版本（实测） | 许可证（原文） | 在 QuantMan 里干什么 | 怎么装 |
|---|---|---|---|---|
| **alphalens-reloaded** | 0.5.1（2026-10-26） | Apache-2.0 | 因子诊断的裁判：IC / 分层 / 秩自相关 / 换手 | `pip install -e ".[lab-factor]"` |
| **empyrical-reloaded** | 0.7.3（2026-11-16） | Apache-2.0 | 绩效指标的裁判：夏普 / 年化 / 波动 / 回撤 / 卡玛 / 标准索提诺 | `.[lab-perf]` |
| **quantstats** | 0.0.86（2026-09-27） | Apache-2.0 | 绩效报表（它自己的解释器里出 HTML）与数值裁判 | `.[lab-perf]` |
| **skfolio** | 1.17.11（2026-12-18） | BSD-3 | CVaR / CDaR 组合的裁判 | `.[lab-portfolio]` |
| **TA-Lib**（ta-lib-python） | 0.8.4（2026-12-05） | BSD-2（C 库 BSD-3） | 技术指标的裁判 | `.[lab-talib]` |
| **yfinance** | 1.9.0（2026-12-17） | Apache-2.0 | 港美股开源数据的第三条路（非官方接口；现状见该节） | `.[open-data-yf]` |

六个都是可选依赖。`constraints.txt` 钉的是**开发与 CI 的整套依赖**（`pip install -c constraints.txt …`），不是用户的安装
约束：普通 `pip install quantman[…]` 只受版本区间限制，会解析到区间内更新的版本——数值栈与数据源库本机实装的是 cvxpy 1.9.4 /
pyarrow 26.0.1 / akshare 1.20.81（与 `constraints.txt` 相同），而 2026-12-23 PyPI 上最新的是 1.10.0 / 27.0.0 / 1.20.88；「区间内
的最新版本还过不过」由 nightly 不带约束装一遍来回答（见该文件头的说明）。缺省 Docker 镜像把六个全部带上（构建时 `import` 自检）。

`quantman tools doctor` 逐条体检——**只体检工具注册表里的五个**（empyrical / quantstats / alphalens / skfolio / ta-lib）：

```
[✓] empyrical       adapter r  可选  适配器可用：quantman.adapters.empyrical → …/python3 → empyrical-reloaded 0.7.3
[✓] quantstats      adapter rw 可选  适配器可用：quantman.adapters.quantstats → …/python3
[✓] alphalens       adapter r  可选  适配器可用：quantman.adapters.alphalens → …/python3
[✓] skfolio         adapter r  可选  适配器可用：quantman.adapters.skfolio → …/python3 → skfolio 1.17.11
[✓] ta-lib          adapter r  可选  适配器可用：quantman.adapters.talib → …/python3 → TA-Lib 0.8.4
```

alphalens / quantstats 两行**不带版本号**（它们的适配器只回解释器路径）——这两个的版本用 `pip show alphalens-reloaded quantstats` 核。
**yfinance 不在工具注册表里**（`quantman tools list` 里没有它），doctor 体检不到它：装没装看
`quantman lab open-data --json '{"action":"sources"}'` 的 `yfinance_installed`（本机实测 `true`），或者抓一次港美股看报错。
体检的退出码 1 只说明必需项 finhack 没通过，与这五行无关。

## 为什么是这几个

- **补的是能力缺口**，不是把流行的库都装一遍：此前研究员要看 IC / 分层只能自己在 pandas 里手写（技能里就是这么教的），
  没有绩效对拍、没有技术指标配方、组合只有方差系的目标、开源数据到港美股就断了。
- **裁判与产品实现分开**：`alphalens` 的分组、`empyrical` 的索提诺、`TA-Lib` 的 MACD 开头，各有各的口径；
  产品用一套显式的口径，裁判只负责回答「同一个口径下你的数对不对」。口径不同的地方逐条写在下面，不抹平。
- **Riskfolio-Lib 被排除**：自身是 BSD-3，但 7.4.1 硬依赖 `vectorbt>=0.28.0`，而 vectorbt 是 Apache-2.0 + Commons Clause
  （LICENSE 原文：*License: Apache 2.0 with Commons Clause*）——装它就把「不能卖」的许可带进环境。`doctor` 的许可证体检会点名。
- **不引入第二套回测引擎**（backtrader 停更、backtesting.py 是 AGPL、vectorbt / PyBroker 带 Commons Clause、zipline-reloaded 仅维护
  且依赖重、freqtrade / nautilus_trader 含实盘）：逐个核过许可证与维护状态（见文末的表），本轮不做。

## 逐个说明

### alphalens-reloaded（因子诊断的裁判）

- 维护状态：官方文档写明「只做缺陷 / 安全 / 兼容性维护，新开发在 ML4T Diagnostic」。
- 对拍（`tests/test_lab_factor.py::test_cross_check_with_alphalens`，设 `ALPHALENS_PYTHON` 才跑）：同一份数据、同一口径下
  IC 均值、有效日期数、五分组均值、秩自相关、头尾组换手逐项差 < 1e-10（lag=0 与 lag=1 各一遍）。
- **对拍脚本随包分发**：`quantman/adapters/xcheck/xcheck_alphalens_factor.py`（按路径在 alphalens 的解释器里跑，不 import quantman）。
  此前它放在源码树的 `tests/` 下，pip / wheel 安装形态里 `cross_check` 永远报「对拍脚本不在源码树里」，而 `tools doctor` 的 alphalens
  那一行照样 ✓。现在只看 alphalens 装没装：那一行 ✓ 就是 `cross_check` 可用。用例：`test_cross_check_script_ships_inside_the_package`，
  以及把包目录拷到一个没有 `tests/` 的「site-packages」里起子进程做 `cross_check` 的冒烟
  `test_cross_check_works_from_an_installed_package_that_has_no_tests_dir`（当前解释器装了 alphalens 才跑）；打包用例断言脚本在 wheel 里。
- **口径对应**：QuantMan 的 `lag=L`（建仓日后移 L 个交易日）⇔ alphalens 传入 `prices.shift(-L)`；alphalens 的缺省是 lag=0
  （按信号日收盘建仓）。分组缺省按值 `pd.qcut`（并列值落同一组），与 alphalens 一致；`binning=rank` 是 QuantMan 的扩展。
- 0.5.x 起不再钉 `pandas<3`（0.4.5 钉到 `<3.0`），所以能与数值栈同装；`mean_return_by_quantile` 在 0.5.x 返回 `(均值, 标准误)` 元组，
  按旧版当 DataFrame 用会报错。
- **有缺口的数据上两边不是逐位一致**（首次真实实跑才暴露）：alphalens 0.5.1 的 `compute_forward_returns` 先对价格 `ffill`
  再取首尾价格比（源码注释：Keep legacy pct_change behavior）——缺口日按上一价、当日收益记 0，多期收益跨过缺口照算；
  QuantMan 逐期复利、缺一天即记缺失。20 只行业 ETF、2018–2026：持有 1 期就有 330 个格子受影响，156 个交易日的逐日 IC 不同
  （单日最大差 0.19），IC 均值只差 2e-4。`cross_check` 的输出用 `gap_cells_by_period`、`ic_daily_max_abs_diff` 与 `likely_cause`
  把这件事说清楚；无缺口的数据上逐日逐位一致（对拍用例 < 1e-10）。
- **`cross_check` 的前置条件：价格表要比因子表的最后一个交易日多出至少 `lag + max(periods)` 个交易日。** alphalens 清洗时整体
  `dropna`，算不出前瞻收益的末尾因子日被整行删掉；不够时两边的汇总数是在不同的日期集合上平均的。本页实测（2026-12-23，合成数据）
  8 只 × 70 天、价格只比因子多 3 天、`lag=1`、`periods=[1,5]`：`status` 是 `differences`，但 `gap_cells_by_period` 全是 0、共同日期上
  逐日 IC 最大差是 0，`likely_cause` 写的是「日期集合不同、共同日期上逐日一致……价格表要比因子表的最后一个交易日多出至少 6 个
  交易日」（汇总数上 IC 均值差 0.011、有效日期数差 2）；价格多备 10 天（30 只 × 150 天）再跑就是 `match`，各项汇总数差 ≤ 5.6e-17。
  末尾覆盖够了仍对不上，再往缺口上查。

### empyrical-reloaded 与 quantstats（绩效的裁判）

- 对拍（`tests/test_lab_performance.py`）：三条收益序列、无风险利率 2%，夏普 / 年化波动 / 年化收益 / 最大回撤 / 卡玛 /
  标准索提诺与 empyrical 的最大差 < 1e-8；quantstats 的夏普 / 最大回撤 / CAGR / 索提诺在**无风险利率为 0 时**同样 < 1e-8
  （利率不为 0 时 quantstats 按 (1+rf)^(1/年化因子)−1 折逐期，与这里「年化 ÷ 年化因子」不同，所以对拍用例用 rf=0；
  2026-12-24 终验复验 F3-libs-N2）。口径先对齐再比：
  无风险利率按逐期（年化 ÷ 年化因子）、样本标准差（ddof=1）、年化因子 252、CAGR 按期数折年。
- **Sortino 有两种定义，都写进输出，只差分母**：`sortino_ddr` 是标准的「年化超额 / 下行偏差」，下行偏差的分母是**全部期数**
  （empyrical 与 quantstats 都是这个口径）；旧的 `sortino` 字段用「负收益子集的样本标准差」（分母是负收益的个数）。
  **谁大谁小随数据变，别记方向**：四期收益 `[0.10, −0.04, 0.08, −0.02]` 手算（年化因子按 4）标准 2.683、旧口径 4.243；
  本页两条 600 期合成序列上，负收益占 30% 的那条旧值 8.93 大于 5.67，占 47% 的那条旧值 −4.76 小于 −2.29。
  新研报用 `sortino_ddr`，旧字段只为复现历史研报。
- quantstats 的 HTML 报表是内联 SVG、无外链脚本（本页 900 期合成收益上实测 57 万字节）；它在自己的解释器里跑
  （`QUANTSTATS_PYTHON` > 数值解释器）。
- **装 empyrical 会带进 bottleneck**，pandas 见到就用它算 `nanstd`：常数序列的样本标准差从严格的 0 变成 1e-17 量级——
  一条不交易的净值能算出夏普 4e15。配方入口统一关掉 bottleneck，`portfolio.metrics` 另对近零波动判零。

### skfolio（组合的裁判）

- 对拍（`tests/test_lab_portfolio_plus.py`）：CVaR（β=0.8 / 0.95）与 CDaR（β=0.8）同一份数据、同样的只做多与满仓约束，
  两边目标值差 < 1e-7，权重差 < 2e-3。
- **CDaR 的定义是被它纠正的**：回撤从历史峰值算（Chekhlov–Uryasev–Zabarankin 的加法口径），不是「相对起点的累计损失」。
  第一版实现套了「累计收益的 CVaR」，正漂移序列上给出负的风险；第二版符号又错，把上涨当成了回撤。两次都是手算小样本 + 对拍查出来的。
- skfolio 自己还有不确定性集与嵌套交叉验证；本轮只把它当裁判，没接它的估计器。

### TA-Lib（技术指标的裁判）

- wheel 自带 C 库（官方安装文档）：linux x86_64 / macOS arm64 / Windows x86_64 的 cp312 都有预编译包；其它平台要自己编 C 库。
- 对拍（`tests/test_lab_signals.py`）：SMA / WMA / EMA / RSI / ATR / ROC / 布林带逐位对上（< 1e-8），缺失位置（warm-up）一致。
- **四处口径差，逐条写明**（本页的数出自同一段 420 根随机游走 K 线、收盘均值 90.8）：
  1. 布林带用**总体**标准差（ddof=0）——TA-Lib 与主流行情软件同口径（上轨 / 下轨最大差 4.5e-12）。换成样本标准差（ddof=1），
     n=20 时带宽恒宽 2.6%（√(20/19) − 1 = 2.5978%，与数据无关）；绝对差随价格量级变——这段序列上平均宽 0.167、最大 0.376。
  2. MACD：TA-Lib 从零初始化的缓冲区起递推，开头与教科书定义（两条 SMA 种子的 EMA 之差）不同，差按指数衰减——第 100 个值还差
     4.7e-6、第 150 个 1.1e-9，从第 192 个起才全部 < 1e-12（衰减多快取决于数据，别按根数记）；
     三列在 TA-Lib 里都从第 slow+signal−1 个值才输出（这里是第 34 个），QuantMan 的线从第 slow 个值起就可用（第 26 个）。
  3. ROC：TA-Lib 是百分数，QuantMan 是小数。
  4. OBV：TA-Lib 把首日成交量算成流入（昨收取 0），QuantMan 首日记 0——逐日流量完全相同，只差一个常数。

### yfinance（港美股开源数据的第三条路）

- Yahoo Finance 的**非官方**接口：可能被限流或整站不通。QuantMan 的代码换算：美股去掉东财的市场前缀（`105.MSFT` → `MSFT`），
  港股补足 4 位（`00700.HK` → `0700.HK`）；`qfq` 对应 `auto_adjust=True`，不支持 `hfq`。排在 akshare 两条路之后，三条都失败
  才按代码列出每条路的报错（退出码 1、`rows: 0`），拿不到数据不落盘。
- **现状（2026-12-23，本机实测）：港美股三条路一条都没通。** 美股 `105.MSFT`（换 `106.AAPL` 重试一次一样）：东财路
  `akshare 1.20.81 没有这些接口：('stock_us_hist',)`、新浪路 `IndexError: list index out of range`、yfinance
  `YFRateLimitError: Too Many Requests. Rate limited. Try after a while.`；港股 `00700.HK`：东财路被限流（`Push2RateLimitError`）、
  新浪路 `akshare 1.20.81 没有这些接口：('stock_hk_daily',)`、yfinance 同样限流（换 `00005.HK` 重试一次报
  `ValueError: too many values to unpack (expected 2)`）。也就是说前两条路卡在 akshare 的接口上（换更新的 akshare 是否恢复
  没有验证），第三条卡在 Yahoo 的限流上——报错与不落盘的形态符合设计，但「能拿到港美股数据」目前不成立。
- akshare 与 yfinance 都是抓取时落盘、不是实时；复权与口径由数据源决定，研报里要写。

## 调研过但没有引入的（结论）

| 库 | 许可证（原文） | 不引入的原因 |
|---|---|---|
| Riskfolio-Lib | BSD-3 | 硬依赖带 Commons Clause 的 vectorbt |
| vectorbt / PyBroker | Apache-2.0 + Commons Clause | 不能卖，也不能提供价值主要来源于它的服务 |
| backtesting.py | AGPL-3.0 | 网络 copyleft |
| backtrader | GPL-3.0 | 2023-04-19 起没有再发版 |
| RQAlpha | 定制：非商业按 Apache-2.0，商业须米筐授权 | PyPI 元数据写 Apache-2.0，以 LICENSE 原文为准；含实盘 |
| freqtrade | GPL-3.0-only | 加密交易机器人，含实盘；它的前视 / warm-up 检测器此前已移植进 `gate check --diagnostics` |
| nautilus_trader | LGPL-3.0-or-later | 事件驱动 + 实盘，依赖重 |
| zipline-reloaded | Apache-2.0 | 仅维护；要做第二回测引擎得另造数据 bundle——留作下一批的调研结论 |
| FinancePy | GPL-3.0-or-later | 与 QuantLib 重叠 |
| OpenBB | Apache-2.0（5.0.0；旧版 AGPL-3.0） | 元包依赖几十个 provider，数据多要账号；可作为外接 MCP，不在本轮 |
| pyfolio-reloaded | Apache-2.0 | 与 quantstats 的报表重叠；指标裁判用 empyrical 即可 |
| pandas-ta | PyPI 元数据没写，仓库原文未取到 | 0.4.71b 是测试版、2025-09 后没有发版；许可证未核实 |
| hmmlearn / ruptures / sktime | BSD-3 / BSD-2 / BSD-3 | 干净，但属于「市场状态与预测」——下一批 |
| LightGBM / shap / ccxt | MIT | 干净；机器学习因子与加密数据是下一批；ccxt 含下单接口，一期只读不用 |

## 升级这些库时先看什么

1. 重跑对拍用例：`pytest tests/test_lab_factor.py tests/test_lab_performance.py tests/test_lab_portfolio_plus.py tests/test_lab_signals.py`
   （设了 `ALPHALENS_PYTHON` 才跑 alphalens 那两条；skfolio / TA-Lib / empyrical / quantstats 装在数值解释器里就会跑）。
2. 看 `quantman tools doctor` 的版本号与本页的「版本（实测）」是否一致（alphalens / quantstats 两行不带版本号，用
   `pip show alphalens-reloaded quantstats` 核；yfinance 不在体检范围里，同样用 `pip show yfinance`）；不一致就重做兼容性实测
   （隔离 venv，钉住 numpy / pandas）。
3. 新装的可选依赖如果带进 bottleneck 之类的加速库，检查常数序列的指标是否还是「没有定义」而不是一个很大的数。
