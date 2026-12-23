# 多品种量化：数值栈与数据地图

QuantMan 不只做股票投研。数值栈（`quantman/lab/`）把期权与固收定价、资产定价、组合优化、波动率建模、期权策略回测
做成一组可核查的配方；数据侧直接读数据中枢里的期货、可转债、基金、指数、外汇、加密与港美股行情及基础表。

**接了数据中枢的机器**上，一条命令跑一遍六个领域的真实数据小例子：
`python examples/lab/run_examples.py --home ~/.quantman --out /tmp/qm-examples`，输出与解读见 [examples/lab/README.md](../examples/lab/README.md)。
**前提是能访问数据中枢**（行情目录与 `QUANTMAN_DB` 指向的 sqlite）：脚本第 1 步就查期货合约表，没有中枢时当场退出
（退出码 1，本机实测约 2 秒就报出来）——

```
market-data contracts 失败：找不到数据中枢的 sqlite（行情目录下 ../db/tushare.sqlite）；设 QUANTMAN_DB 指向它——没有数据中枢的机器用开源数据（quantman data fetch-open）
```

耗时随数据量变，别拿它当基准：脚本文件头写「约 1 分钟」，README 记的一次（2026-12-13，接了中枢的机器）是「约 15 秒」；
本机没有中枢，这两个数未能复测。**没有数据中枢的机器**（新部署就是这样）不走这个脚本：先按 §1.5 拉开源行情，
再用 `quantman lab market-data` 读（命令见 §3）。

## 1. 装什么

```bash
pip install -e ".[lab]"            # numpy / pandas / scipy / pyarrow / statsmodels / arch / cvxpy
pip install -e ".[lab-quantlib]"   # 可选：Heston、美式近似、日历日程债券等高级定价
# 可选的独立裁判（产品工具不依赖它们；装了测试里就会逐项对拍）：见 docs/libraries.md
pip install -e ".[lab-factor,lab-perf,lab-portfolio,lab-talib]"   # alphalens / empyrical+quantstats / skfolio / TA-Lib
```

数值栈是**可选依赖**：定位不到带 numpy / pandas 的解释器时配方当场报错（退出码 1），不会悄悄换一种算法；研究员侧的
工具在失败原因后面附「数值栈是可选依赖」和该敲的安装命令。解释器的定位序：显式参数（`--lab-python`）> `QUANTMAN_LAB_PYTHON` >
QuantMan 自己的解释器 > finhack 的解释器（与回测同一套 pandas）。**显式指定的那个不换人**：它自己导不进 numpy / pandas
就照实报错（本机实测，指向一个没装 numpy 的 venv）——

```
quantman lab：显式指定的数值解释器 /path/to/bare/bin/python 没有 numpy / pandas，数值栈跑不起来。显式指定的解释器不替你换——给它装上数值栈（pip install -e ".[lab]"），或去掉 QUANTMAN_LAB_PYTHON / --lab-python 让 QuantMan 用自己的解释器
```

体检 `quantman tools doctor` 写出它实际用哪个解释器、装了哪些可选库。它的**退出码 1 只说明必需项 `finhack` 没通过**
（没装 finhack 的新机器就是这样，本机实测即如此，不是数值栈有问题）；可选项没装 / 没配置记 `[!]`，不影响退出码——
数值栈那几行（quantlab / quantlib / empyrical …）的 ✓ / ✗ 才是这里要看的。
镜像（Dockerfile）缺省装全部八个可选组：`[lab,lab-quantlib,lab-factor,lab-perf,lab-portfolio,lab-talib,open-data,open-data-yf]`。

## 1.5 没有数据中枢：开源数据

QuantMan 是开源项目，缺省的数据来源是公开数据，不依赖任何私有数据中枢：

```bash
pip install -e ".[lab,open-data]"                                   # akshare 是可选依赖
quantman data fetch-open --market cn_index --codes 000300.SH,000001.SH --start 2005-01-01
quantman data fetch-open --market cn_fund   --codes 510300.SH --start 2012-05-01
quantman data fetch-open --market cn_stock  --codes 600036.SH --start 2010-01-01      # 缺省前复权（--adjust hfq / none）
quantman data fetch-open --market cn_future --codes RB.SHF,I.SHF --start 2010-01-01  # 主力连续（RB0）：换月规则由数据源决定
quantman data open-status
```

- 境内四个市场两条路：**新浪优先**（一次给整段历史）、**东方财富备用**（按区间取；短时间请求多了会被限流，报错里写
  「首次限流一般约 5 分钟后恢复，反复触发后可能需要 40 分钟以上」）。本机 2026-12-23 实测四个市场都走的新浪：螺纹钢 / 铁矿 /
  黄金主力、沪深 300 与上证指数、两只 ETF、招商银行的十几年日线，每条命令 2–3 秒。两条都失败时按代码如实报错，不编数据。
- **港股 / 美股目前拿不到数据**（各有东财 → 新浪 → yfinance 三条路，本机 2026-12-23 一条都没通，退出码 1、`rows: 0`、不落盘）：
  美股 `105.MSFT`（换 `106.AAPL` 重试一次一样）——东财路 `akshare 1.20.81 没有这些接口：('stock_us_hist',)`、新浪路
  `IndexError: list index out of range`、yfinance 被 Yahoo 限流；港股 `00700.HK`——东财路被限流（`Push2RateLimitError`）、
  新浪路 `akshare 1.20.81 没有这些接口：('stock_hk_daily',)`、yfinance 同样限流（换 `00005.HK` 重试一次报
  `ValueError: too many values to unpack (expected 2)`）。前两条路卡在 akshare 的接口上（换更新的 akshare 是否恢复没有验证），
  第三条卡在 Yahoo 的限流上——研报里别当它是可用数据源。
- 落盘在 `<数据根>/data/open/<市场>/1d/<年>.parquet`，列与数据中枢一致；`QuantMarketData` 的 `kline` 缺省 `source=auto`：
  本机有数据中枢的市场优先用中枢、开源数据补缺（重复的 (日期, 代码) 以开源数据为准），没有中枢的市场、
  以及完全没有数据中枢的机器（新部署就是这样）自动读开源数据；`source=open` / `hub` 可强制（要中枢而没有会明确报错
  「本机没有数据中枢的行情目录（没有挂接点，也没设 QUANTMAN_MARKET）」，不拿开源数据冒充）。返回里的 `source` 写明用的是哪边。
- 拉完先体检：`quantman data audit --file <数据根>/data/open/<市场>/1d/<年>.parquet`——重复的 (日期, 代码)、长缺口、
  价格与因子对不上、幸存者偏差（最后一条要看全市场的行情）。面板是私有数据，没有面板的机器用 `--file`。
- 口径：A 股个股缺省前复权（新浪 `adjust=qfq`，`per_code[].source` 写作 `sina·qfq`）；指数、ETF（新浪）、期货主力不复权——
  `per_code[].source` 写明每个代码实际走的路与复权。复权与换月口径由数据源决定，研报里要写明。加密 / 外汇 / 宏观 / 财务暂无开源接入
  （`quantman lab open-data --json '{"action":"sources"}'`）。
- **港美股的第三条路 yfinance**（可选 `[open-data-yf]`，Apache-2.0，Yahoo 的**非官方**接口）：排在 akshare 两条路之后；
  美股代码去掉东财的市场前缀（`105.MSFT` → `MSFT`）、港股补足 4 位（`00700.HK` → `0700.HK`）；`qfq` 对应 `auto_adjust=True`，
  不支持 `hfq`；三条都失败按代码列出每条路的报错、不落盘。本机实测它是 `YFRateLimitError: Too Many Requests. Rate limited. Try after a while.`
  （现状见上一条）。
- 界面上「它能做什么 → 数据」把开源数据与本机数据中枢分开展示；本机数据中枢是私有数据、只读挂接，不属于开源发布，页面不显示它的绝对路径。

命令行之外，配方里也有同一组入口（`quantman data …` 与它们是同一条路）：

```bash
quantman lab open-data --json '{"action":"sources"}'                                           # 每个市场走哪些接口、akshare / yfinance 装没装
quantman lab open-data --json '{"action":"catalog"}'                                           # 已落盘的开源数据
quantman lab open-data --json '{"action":"fetch","market":"cn_index","codes":["000300.SH"],"start":"2026-12-01"}'
quantman lab datasets --json '{"action":"catalog"}'                                            # 数据集总目录（id 形如 open:cn_future）
quantman lab datasets --json '{"action":"detail","id":"open:cn_future"}'
quantman lab datasets --json '{"action":"audit","id":"open:cn_future"}'
```

## 2. 两条入口，同一套配方

| 谁 | 入口 |
|---|---|
| 研究员（HelmOPC 引擎） | `QuantMarketData` / `QuantPricing` / `QuantAssetPricing` / `QuantPortfolio` / `QuantVol` / `QuantOptions` / `QuantAttribution` / `QuantFactor` / `QuantPerformance` / `QuantSignals` 十个工具，与下面十个数值配方一一对应 |
| 数字员工、脚本、终端 | `quantman lab <recipe> --json '{…}'`（`--params-file` 传大参数；结果 JSON 到 stdout，失败退出码 1；参数名写错当场报「不认识的参数」并列出这个 action 认的全部参数名） |

配方共 12 个（`quantman lab nope --json '{}'` 的报错里列的就是这张单；各 action 的命令见 §3、§4）：

| 配方 | 做什么 |
|---|---|
| `market-data` | 多资产行情与基础表：`catalog` / `kline` / `table` / `contracts` / `audit` |
| `pricing` | 定价：`price` / `implied_vol` / `surface` / `sabr` / `bond` / `curve` / `payoff` |
| `asset-pricing` | 资产定价：`regress` / `factors_build` / `rolling_beta` / `fama_macbeth` / `event_study` / `replicate` / `pairs` |
| `portfolio` | 组合：`metrics` / `optimize` / `backtest` / `nested_cv` |
| `volatility` | 波动率：`realized` / `ewma` / `har` / `garch` / `evaluate` / `target_vol` |
| `options` | 期权：`fetch` / `import` / `status` / `chain` / `greeks` / `strategy` |
| `attribution` | 归因：`brinson` / `factor` / `pnl` |
| `factor` | 因子诊断：`summary` / `ic` / `quantile` / `turnover` / `decay` / `cross_check` |
| `performance` | 绩效与对拍：`stats` / `tearsheet` |
| `signals` | 技术指标：`indicators` / `events` / `warmup` |
| `open-data` | 开源数据：`sources` / `catalog` / `fetch` |
| `datasets` | 数据集总目录：`catalog` / `detail` / `audit` |

每个配方按 `action` 分支：

```bash
quantman lab pricing --json '{"action":"price","kind":"put","style":"american","S":2.6,"K":2.65,"T":0.08,"r":0.02,"q":0,"sigma":0.2,"engine":"python"}'
# 行情示例用 AU.SHF：得先把它拉下来（§1.5 的命令只拉了 RB.SHF / I.SHF）。只拉过别的品种时 kline 退出码 0、rows 是 0，note 是
# 「该区间没有数据（或没有这些代码）」；一条开源期货行情都没拉过时直接报错「行情目录里没有这个市场 / 频率：…；本机既没有数据中枢的 cn_future，也没拉过开源数据」
quantman data fetch-open --market cn_future --codes AU.SHF --start 2010-01-01
quantman lab market-data --json '{"action":"kline","market":"cn_future","codes":["AU.SHF"],"start":"2025-01-01","out":"work/au.parquet"}'
quantman lab options --json '{"action":"status"}'
quantman data fetch-options --exchanges SSE --start 2015-02-09      # 期权行情：增量采集，慢，放后台；要 tushare 令牌（见下）
```

期权行情（`options` 的 `fetch` 与 `quantman data fetch-options`）**要 tushare 令牌**：在 tushare.pro 注册、在个人主页取得接口
token，用环境变量 `TUSHARE_TOKEN` 给；或把含 `[ts] token=…` 的 ini 的路径写进 `QUANTMAN_TUSHARE_CONF`、`--tushare-conf`，或数据根
`config.yaml` 的 `tushare_conf`（令牌不落盘、不打印）。没有令牌时照实报错、不采集（本机实测）：

```
没有 tushare 令牌：设 TUSHARE_TOKEN，或设 QUANTMAN_TUSHARE_CONF 指向含 [ts] token=… 的 ini；没有 tushare 权限可用 action=import 导入同口径 CSV
```

手上有 tushare 口径的导出文件时走导入：`quantman data import-options --file <文件>`，或
`quantman lab options --json '{"action":"import","kind":"daily","exchange":"SSE","file":"opt_daily.csv"}'`（`daily` 至少要有
`ts_code`、`trade_date`，`basic` 要有 `ts_code`、`call_put`、`exercise_price`、`maturity_date`）。本机没有令牌，§4.5 里 50ETF 的
那组比例（98.6% / 96.6% / 1.8% / 1.6% / 9%）是此前接了令牌的一次全量采集的结果，本轮未能复测。

约定：利率与波动率都是小数；收益是逐期简单收益；年化天数 `periods_per_year`（日线 252）；配方的输出里把用到的口径
（ACT/365、权重、成本、引擎）原样写回，研报照抄即可。配方的 `out` 只能落在当前工作区内（越界拒绝）。

## 3. 数据地图

`quantman lab market-data --json '{"action":"catalog"}'` 实时给出各市场的年份范围与行数、sqlite 表与行数、期权数据概况。
五个 action 里只有 `catalog` / `kline` / `audit` 不依赖数据中枢：

```bash
quantman lab market-data --json '{"action":"catalog"}'                                   # 没有数据中枢也能跑：开源数据与期权库的概况
quantman lab market-data --json '{"action":"kline","market":"cn_future","codes":["AU.SHF"],"start":"2025-01-01","out":"work/au.parquet"}'
quantman lab market-data --json '{"action":"audit","file":"work/au.parquet"}'            # 重复的 (日期, 代码)、缺口、价格跳变
quantman lab market-data --json '{"action":"contracts","kind":"futures","code":"AU"}'    # 合约乘数与交割日：要数据中枢
quantman lab market-data --json '{"action":"table","table":"futures_basic","limit":5}'   # 基础表：要数据中枢
```

`kline` 的返回里 `source` 写明读的哪边（没有中枢的机器是 `open`）、`time_range` 是实际区间；本机 2026-12-23 拉的 AU.SHF 自
2025-01-02 起有 478 个交易日。

| 市场 | 内容 | 常用基础表 |
|---|---|---|
| `cn_future` | 国内期货逐合约 + 数据源给的主力连续（`AU.SHF`），日线 2000 起，含 1 分钟 | `futures_basic`（乘数、上市 / 退市 / 交割日）、`futures_daily`（结算价、持仓量）、`futures_holding`（会员持仓排名） |
| `cn_cb` | 可转债日线 | `cb_basic`（转股价、转换期、赎回与利率条款）、`cb_call` |
| `cn_fund` | 场内基金 / ETF 日线 | `fund_nav`（场外净值）、`fund_basic`、`fund_portfolio` |
| `cn_index` | 1.1 万个境内指数 | `astock_index_member`（历史成分）、`astock_index_weight` |
| `cn_stock` / `hk_stock` / `us_stock` | 个股日线与分钟线 | `astock_price_daily_basic`、财务三表与指标、分红、融资融券、十大股东 |
| `global_fx` / `global_cryptospot` / `global_cryptoswap` | FXCM 差价报价；币安现货 / U 本位永续（2022 起） | `fx_daily` |
| 宏观 | CPI / PPI / M2 / GDP / Shibor / LPR / 美债（名义曲线 `tycr`、实际利率曲线 `trycr`、国库券 `tbr`——三者别混） | `econo_*` |
| 期权 | **不在共享行情目录里**，由 `quantman data fetch-options` 采到数据根 `data/options/` | — |

读法的几条规则：

- **A 股个股收益必须复权**：行情目录与面板里的 `close` 都是未复权价，直接相减会把送转 / 除权当成亏损。`kline` 传
  `"adjusted": true` 会多给 `adj_close`（close × 复权因子）与 `ret`。**这条要数据中枢**：复权因子只在中枢的
  `astock_price_adj_factor` 里，没有中枢的机器传 `adjusted: true` 报「找不到复权因子（数据中枢 sqlite）；设 QUANTMAN_DB 指向它」
  （本机实测，拉了开源行情也一样）。只有开源数据时 A 股个股拉下来已经是前复权价（§1.5），`close` 直接用。因子来自数据中枢的
  `astock_price_adj_factor`（1,900 万行、只在日期上有索引，按代码查要全表扫），首次使用时全量导出到 QuantMan 数据根
  `data/adj_factor-<库路径哈希>.parquet`（约 20 秒），之后按日期下推读取；数据中枢有新交易日就重建。因子表有坏点（抽样 728 只 × 12 年、
  155 万行里 4 行：因子跳变而价格没动，如 000001.SZ 2018-08-16 起 9 个交易日掉到 0.63 倍）——`adjusted.factor_glitches_neutralized`
  是抹平的行数；真除权日（价格同向跳变）原样保留。
- `kline` 按年份分片读取，`(time, code)` 去重（数据中枢有过重复入库），时间戳归一成交易所本地时间；日线带 `date` 列。
  港股分片有两种时区写法（`+08:00` 与 `Asia/Hong_Kong`），逐文件转换后再拼接。
- **表名很省，口径先核对**：`econo_us_trycr` 看着像「收益率曲线」，实际是 TIPS 实际利率（10 年期 2022-02 为 −0.79%，名义是 1.97%）；
  名义曲线是 `econo_us_tycr`。2026-12-13 有一份研报把两者拼在一起过了门禁（门禁只管数字可溯源），已作废重跑。
- `table` 的条件只接受「列 运算符 字面量」（拒绝一切带分号、注释、OR 拼接的条件），默认 500 行、上限 5 万，超出提示 `limit_hit`。
- 期权：tushare 的 `opt_daily` 单次最多 15000 行、`opt_basic` 单页 12000 行——按交易所取、按实际返回行数推进 offset
  （郑商所在 tushare 里叫 `CZCE`）。SSE / SZSE 的日线只覆盖每个品种约 4 个到期月、二十来档行权价，深度实值 / 虚值合约少。

## 4. 各模块能做什么

下面每个 action 配一条能照抄的最小命令（2026-12-23 逐条跑通，退出码 0）。输入文件都放在同一个工作目录里：`ret.csv` 是
**收益宽表**（`date` + 每个资产一列逐期简单收益，`MKT` 是市场因子列），`ret6.csv` 是只留 6 只资产的同类宽表，`rets.csv` 是
单列收益（`date, ret`），`ohlc.csv` 是单标的 OHLCV（`date, open, high, low, close, volume`）；用到别的文件时在命令旁写明列。
拿不准参数名就先只给 `action`，照报错里列出的参数名补。

### 4.1 定价（`pricing`）

```bash
quantman lab pricing --json '{"action":"price","kind":"call","S":100,"K":100,"T":1,"r":0.05,"q":0,"sigma":0.2,"engine":"python"}'
quantman lab pricing --json '{"action":"price","model":"heston","kind":"call","S":100,"K":100,"T":1,"r":0.05,"q":0,"v0":0.04,"kappa":1.5,"theta":0.04,"nu":0.01,"rho":-0.7,"engine":"quantlib"}'
quantman lab pricing --json '{"action":"implied_vol","kind":"call","S":100,"K":100,"T":1,"r":0.05,"q":0,"price":10.4506}'
quantman lab pricing --json '{"action":"surface","file":"opt_chain.csv","S":2.5,"r":0.02,"out":"work/surface.csv"}'   # 列：date, cp, strike, close, expiry
quantman lab pricing --json '{"action":"sabr","F":100,"K":[90,95,100,105,110],"T":1,"iv":[0.028873,0.023894,0.020126,0.019467,0.021496],"beta":0.5}'
quantman lab pricing --json '{"action":"bond","settlement":"2025-05-20","maturity":"2030-01-01","coupon":0.05,"frequency":2,"price":98.5,"engine":"python"}'
quantman lab pricing --json '{"action":"curve","model":"bootstrap","points":[[0.5,0.02],[1,0.022],[2,0.025],[3,0.028],[5,0.032],[10,0.035],[30,0.036]]}'
quantman lab pricing --json '{"action":"payoff","legs":[{"kind":"stock","K":0,"qty":1},{"kind":"call","K":2.7,"qty":-1,"premium":0.03}],"spot_min":2.3,"spot_max":3.0}'
```

- `price`：`model` 缺省 `bs`（欧式闭式解 + 希腊字母），另有 `binomial`（CRR，欧式 / 美式）、`heston`（需 QuantLib）、
  `mc`（几何布朗运动、对偶变量、带标准误；`paths` / `seed` 可定）。`engine=auto` 对 Heston 与美式优先用 QuantLib，其余用纯 Python。
  **美式在 QuantLib 这边是 Barone–Adesi–Whaley 近似解**（输出的 `model` 是 `barone_adesi_whaley`），**不给希腊字母**（`greeks`
  全是 null，附一句「引擎未提供的希腊字母记为 null：delta not provided」）；本页这条美式 put：近似解 0.084962，对 Python CRR 的
  0.085303 差 0.4%。要希腊字母用 `engine=python`（它的 gamma 也是 null：树上的价格对标的价格分段线性，二阶差分算不出）。
- 两套引擎的欧式**闭式解**（`model=bs`）同期限一致到 1e-12 以内（本页 9 组期限 × 价位，最大差 5.7e-13）——QuantLib 把期限取整到
  整天数（`T=0.08` 实际按 29/365 算、`T=0.5` 按 182/365，输出里有 `T_used`），`T` 不是整天数时先把 `T` 换成 `T_used` 再比；
  照原样比，差的是期限（T=0.5、S=3000、K=2900 时 0.26 元）。`model=binomial` 的价格是树上的数值解（欧式也走树，只有希腊字母取
  闭式解），两套树各带一份离散误差：同期限下相对差 100 步约 3e-6、500 步约 6e-7、10000 步约 3e-8，绝对差随标的价格放大
  （看涨、K=2900：500 步差 1.3e-4 元，10000 步差 6.5e-6 元）——要逐位一致用 `model=bs`，或把 `steps` 加大。
- `implied_vol` / `surface`：二分法反解；价格越出无套利区间时：`implied_vol` 的隐含波动率是 `null`、`note` 里说明原因；`surface` / `chain` 不留 `null`——
  越界行的 `iv` 是搜索区间的端点值（1e-6 或 5.0），原因看 `iv_status` 列（低于无套利下界 / 高于无套利上界 / 无解），
  画微笑时按它剔除，别用 `iv is null` 去判（严格 JSON 里非有限数
  一律写成 `null`）；贴着无套利边界的（深度实值 / 虚值，时间价值小到分不出波动率）隐波取数值下限 / 上限、`note` 里写明离边界多远，
  画微笑时别用。判「贴」的容差：`implied_vol` 是 1e-8×max(S, K)（S=K=100 时时间价值 ≤ 1e-6 就算贴；本页实测时间价值 1e-6 记
  「取数值下限 1e-06」、5e-6 起正常反解），`surface` / `chain` 是一个期权价位（0.0001）+ 2e-5×标的价格。
  `surface` 的输入是期权链行情：列 `date` / `cp` / `strike` / `close` / `expiry`（列名可用 `date_col` / `cp_col` / `strike_col` /
  `price_col` / `expiry_col` 改），`r` 必填（`q` 缺省 0），标的价格给 `S`（单值）或文件里的 `underlying_close` 列；输出每行加
  `T`（ACT/365 自然日）、`iv`、`iv_status`。不给 `file` / `r` 是两句可读报错。
- `heston`：参数名是 `v0`（方差起点）/ `kappa` / `theta`（长期方差）/ `nu`（波动率的波动率）/ `rho`；不给的按缺省——`v0` 与
  `theta` 取 `sigma` 的平方、`kappa` 2.0、`rho` −0.5、`nu` 0.3，输出 `heston` 里回显实际用的值、`defaults` 列出哪些是缺省顶上的。
  别的拼法（`xi` 等）被拒（「不认识的参数：xi」）；不满足 Feller 条件（2κθ ≤ ν²）直接报错。
- `sabr`：**只有标定这一个入口**（给 `F`、`K`（列表）、`iv`（列表）、`T`），没有「给参数算隐含波动率」的 action（Hagan 公式是
  Python 函数 `quantman.lab.pricing.sabr_iv`）。`beta` 给了就固定（`fixed_beta` / `beta_given` 都是 true）；不给时固定在 1
  （对数正态）、`beta_given` 是 false，`note` 说明原因；`fix_beta=false` 才让它参与标定——单一期限的微笑对 β 几乎没有识别力，
  上面这条命令（真值 β=0.5）自由标定会落到 0.90。`iv` 里不是有限正数的点不参与标定：`dropped_points` 记丢了几点，`points`
  只数用上的。上面这条命令回收 α 0.2000 / ρ −0.3000 / ν 0.3000，`rmse` 在 1e-7 量级（本机两次实测 1.1e-7 与 2.1e-7，标定带数值噪声）。
- `bond`：`ytm` 与 `price` 二选一 → 价格、到期收益率、修正久期、凸性、应计息。python 引擎（ACT/365、到期日付息复利）与 QuantLib
  引擎（中国日历日程）的复利与天数基准相同，**差在付息日的日历处理**：python 引擎的付息日是不做日历调整的自然日，QuantLib 引擎遇休市
  顺延 1–3 天——在两个付息日中间结算时应计息 / 全价差几分钱（两个引擎各自输出的 `note` 写的就是这条）。上面这条命令：应计息
  1.91989 对 1.89041（差 0.0295 元），全价 100.41989 对 100.39041，到期收益率 5.3630% 对 5.3690%。
- `curve`：`bootstrap`（输入当**平价**收益率：短端 ≤1 年按单利存款、长端按**年付息**的平价工具解出零息率，节点之间分段线性插值——
  输出 `note` 写的就是这条；同一列输入换成半年付息的平价工具去 bootstrap，1 年零息是 0.02188 而不是 0.02176，口径先对齐再比）、
  `nelson_siegel` / `svensson`（输入当零息；`params` 与 `param_names` 一一对应：Nelson–Siegel 是 level / slope / curvature / decay，
  Svensson 是 level / slope / hump1 / hump2 / decay——多一个驼峰项）→ 零息、6 个月远期、贴现因子；缺省连续复利（`compounding`
  可改），线性 / bootstrap 至少 2 个点、参数模型至少 3 个。
- `payoff`：任意腿的到期损益表与盈亏平衡点。腿写成 `legs: [{kind, K, qty, premium}]`（`kind` 是 call / put / stock，`qty` 正买
  负卖），`spot_min` / `spot_max` 给标的价格区间。

### 4.2 资产定价（`asset-pricing`）

```bash
quantman lab asset-pricing --json '{"action":"regress","file":"ret.csv","asset":"A01","factors":["MKT"],"lags":5}'
quantman lab asset-pricing --json '{"action":"rolling_beta","file":"ret.csv","asset":"A01","factors":["MKT"],"window":252,"step":21}'
quantman lab asset-pricing --json '{"action":"fama_macbeth","file":"ret.csv","factors":["MKT"],"window":252,"step":21}'
quantman lab asset-pricing --json '{"action":"event_study","file":"ret.csv","market":"MKT","events":[{"code":"A01","date":"2023-01-05"}]}'
quantman lab asset-pricing --json '{"action":"replicate","file":"ret.csv","target":"A01","assets":["A02","A03","A04","A05","A06","MKT"]}'
quantman lab asset-pricing --json '{"action":"factors_build","file":"long.csv"}'                  # 长表：date, code, ret, mv, bm, mom, op, inv
quantman lab asset-pricing --json '{"action":"pairs","file":"pair.csv","y":"P","x":"Q","formation":252,"cost_bps":2}'   # 两列价格
```

`regress` / `rolling_beta` 用 `asset` + `factors`（宽表里的列名；`lags` 是 Newey–West 的滞后阶数）；`event_study`（市场模型）用
`market`（列名）+ `events: [{code, date}]`，只给日期字符串的列表会被拒；`replicate`（约束最小二乘，载荷可大于 1）用 `target` +
`assets`（候选资产；`long_only` / `sum_to_one` 缺省都是 true）。

`factors_build`（2×3 分组、市值或等权、月末或 6 月末调仓、组内买入持有）要**长表**：每行一个 date × code，必填 `date` / `code` / `ret` / `mv`，
特征因子各占一列（HML→`bm`、MOM→`mom`、RMW→`op`、CMA→`inv`）；`factors` 选要建哪些（缺省 `SMB` / `HML` / `MOM`，`MKT` 总是建；
RMW 是盈利高组减低组、CMA 是投资低组减高组，各取大小两半的平均，按 FF 五因子的 2×3 定义），缺哪几列一次报全——只报 `factors` 里
要的，要建的因子一个调仓期都建不出来时报错写明原因；每个形成日至少 30 只股票（六组都要有人），
不够的形成日跳过，一个都不剩才报错。`fama_macbeth` 要**宽表**（日期索引，列 = 各资产收益 + 因子），`factors` 点名因子列、
`assets` 缺省是其余各列；每个调仓日是一条横截面回归——每只资产先在估计窗（`window`，缺省 252 期）内对因子做带截距 OLS 得到 beta，
再回归**同一只资产**下一期的收益；进横截面的资产至少 15 只（窗内 ≥80% 的收益、调仓日有下一期收益），一期都凑不出时报错写明
是资产不够还是样本放不下 `window`（本页实测：`assets` 只给 6 只时报「看了 31 个调仓日，其中 31 个可用于回归的资产不足 15 只」）。
`pairs`（Engle-Granger 协整配对：对冲比率、半衰期、z 分数阈值进出的回测，可在 `basket` 里按
形成窗的 p 值选对——样本内挑出来的最优对会高估；每个候选对各取两列都有值的行再截形成窗，篮子外的列有缺值不影响，没有一对可用时
报错里逐对写原因）：输出 `estimation` 写明三个量的估计式——对冲比率是形成窗上对数价格的带截距 OLS 斜率，
ADF 是形成窗残差的检验（带常数项、`maxlag=1`、AIC 选滞后），半衰期是全样本 Δs 对 s_(t−1) 的 OLS 斜率 b、取 −ln 2 / ln|1+b|
（偏离每期乘以 1+b，衰减到一半要几期；常见的近似式 −ln 2 / b 只在 |b| 很小时准——b = −0.1 时 6.93 对 6.58，b = −0.5 时 1.39 对 1.00，
b ≤ −2 时过程根本不收敛它还给得出一个正数）；`half_life_periods` 为 null 时 `half_life_status` 说明是哪一种（`not_mean_reverting`：b ≥ 1e-12；
`non_stationary`：b ≤ −2，冲击不收敛；`undefined`：样本不足 3 期、价差是常数
——极差不超过 1e-12×max(1, |均值|)——或 |b| ≤ 1e-12）；`x` / `y` 的对数价格是常数、或两列相同时直接报错。本页实测对数价差恒为
−0.6931 的一对：`spread.sd` 2.1e-16、半衰期 null、状态 `undefined`，`half_life_note` 是「价差是常数（极差 3.33e-16 ≤ 容差 1e-12）：
Δs 对 s_(t−1) 的回归没有唯一解，半衰期估不出，记 null」；两列完全相同报「y 与 x 是同一列（X1）：拿一个价格配对自己没有意义」。
财务特征必须按公告日对齐——本模块不替你做前视检查，`attestations.json` 里要写清。

### 4.3 组合（`portfolio`）

```bash
quantman lab portfolio --json '{"action":"optimize","file":"ret6.csv","method":"min_variance"}'
quantman lab portfolio --json '{"action":"optimize","file":"ret6.csv","method":"mean_variance","lookback":252,"risk_aversion":5,"max_assets":3}'
quantman lab portfolio --json '{"action":"optimize","file":"ret6.csv","method":"black_litterman","bl":{"P":[[1,-1,0,0,0,0]],"Q":[0.1],"q_annual":true}}'
quantman lab portfolio --json '{"action":"backtest","file":"ret6.csv","method":"min_variance","rebalance":"Q","lookback":252,"cost_bps":10}'
quantman lab portfolio --json '{"action":"metrics","file":"ret.csv","assets":["A01"]}'
quantman lab portfolio --json '{"action":"nested_cv","file":"ret6.csv","method":"mean_variance","grid":[{"risk_aversion":1},{"risk_aversion":50}]}'
```

`optimize` / `backtest` / `nested_cv` 吃整张宽表（没有挑资产列的参数，要子集就另存一份文件）；`mean_variance` / `max_sharpe` 要
`lookback`（用历史均值估期望收益）或 `mu`；`cvar` / `cdar` / `mdd` / `robust` 要每期收益历史（给了 `file` 就有）。

`optimize`（equal / min_variance / mean_variance / max_sharpe / risk_parity / max_diversification / hrp / black_litterman；
**尾部风险类** `cvar` / `cdar`（线性规划精确解，β 缺省 0.95）/ `mdd`（启发式：一组 β 的 CDaR 解里挑真实回撤最小的）/
`robust`（均值不确定下的鲁棒均值方差，`kappa` 是均值错几个标准差）；`max_assets=k` 最多持有 k 只——子集不超过 3000 个时穷举、
否则按权重裁剪重解，输出写明是哪一种；`expected_return_annual` / `expected_sharpe` / `port_vol_annual` / `risk_contributions` /
`diversification_ratio` 一律按**约束后的最终权重**算，`cardinality.metrics_basis` 写明——`max_assets=1` 时风险贡献只有那一只资产、
分散比恰为 1）；`black_litterman` 只给 `method` 不够，要另给观点 `bl: {P, Q}`——`P` 是 k×n 的观点矩阵（每行一个观点对各资产的暴露；
只有一个观点时 `P` 可以直接写成 n 个数的一维、`Q` 写一个数，当成 1×n，本页实测与写成 `[[…]]` 的权重逐位相同；一维但长度对不上资产数、
或 `Q` 不止一个数，仍报「观点形状不对」并点明这一点），
`Q` 是 k 个观点的预期收益（逐期小数；按年化给就加 `"q_annual": true`——**按 252 线性折到逐期**，即 Q ÷ 252，不是复利折算：本页
实测它与直接给逐期 `Q` 的权重逐位相同，按 (1+Q)^(1/252)−1 折算则权重最大差 2.3e-2），`tau` / `omega` / `w_mkt` / `delta` 可省
（缺省 0.05 / diag(P·τΣ·Pᵀ) / 等权 / 2.5），上面这条命令是「第一只比第二只年化多赚 10%」；
`backtest`（走样本外、按换手计成本）输出里的 `equal_weight` 是对照：**逐期等权**（每期取各资产收益的横截面均值）、**每日再平衡、
不计成本**，日期范围与策略的样本外区间相同——不是「各资产买入持有再等权」。本页实测（6 只资产、季度调仓、回看 252 期、成本
10bp）：`equal_weight.total_return` 0.066216，与逐期等权、不计成本的独立复算逐位相同；买入持有再等权是 0.065013；
`metrics`、`nested_cv`（嵌套走样本外：参数只在训练窗里靠内层样本外选，报 `optimism_gap` 与不嵌套的对照；`grid` 必给——每个候选
是一组参数，`train` / `test` / `inner` 缺省 500 / 60 / 60）。凸问题有 cvxpy 时精确解，否则 SLSQP；
CVaR / CDaR 是线性规划（cvxpy 或 scipy 的 HiGHS）。输出里的 `tail_risk` 三个数一起看：`cvar`（最差 5% 时期的平均单期损失）、
`cdar`（最差 5% 时期的平均回撤，**加法口径从峰值算**）、`max_drawdown`（复利净值的最大回撤，历史峰值含起点净值——开局亏损也算回撤，`backtest` / `metrics` / 卡玛同一口径）。

### 4.4 波动率（`volatility`）

```bash
quantman lab volatility --json '{"action":"realized","file":"ohlc.csv","window":20}'
quantman lab volatility --json '{"action":"ewma","file":"rets.csv","lam":0.94}'
quantman lab volatility --json '{"action":"har","file":"rets.csv"}'
quantman lab volatility --json '{"action":"har","file":"ohlc_r.csv","column":"r"}'      # 收益列叫 r：用 column 点名
quantman lab volatility --json '{"action":"garch","file":"rets.csv"}'
quantman lab volatility --json '{"action":"evaluate","file":"vol_eval.csv","realized":"rv","forecasts":["f1","f2"]}'
quantman lab volatility --json '{"action":"target_vol","file":"rets.csv","target":0.10}'
```

`realized`（收盘对收盘 / Parkinson / Garman-Klass / Rogers-Satchell / Yang-Zhang）只要 `close`，带 open / high / low 时多算四种区间
估计；`ewma` / `har` / `garch` / `target_vol` 读的是**逐期收益**，只认名为 `ret` 的列——列叫别的名字就传 `column`，只有价格的文件
报「缺少 ret 列：这个配方要的是逐期收益（小数），文件里没有名为 ret 的列，也不拿别的数值列顶替——收益列叫别的名字就传
column=<列名>」（`har` 的 `lags` 是 Newey–West 的滞后阶数，整数）。`garch`（arch 优先，自带正态极大似然兜底，参数口径一致；
至少 200 期）、`evaluate`（MSE / QLIKE / Mincer-Zarnowitz / 两两 DM；`realized` 是已实现方差的列名，`forecasts` 是预测列名的列表）、
`target_vol`（`target` 是年化波动率目标，小数）。

### 4.5 期权（`options`）

```bash
quantman lab options --json '{"action":"status"}'
quantman lab options --json '{"action":"import","kind":"daily","exchange":"SSE","file":"opt_daily.csv"}'   # tushare opt_daily 口径
quantman lab options --json '{"action":"import","kind":"basic","exchange":"SSE","file":"opt_basic.csv"}'   # tushare opt_basic 口径
quantman lab options --json '{"action":"chain","exchange":"SSE","underlying":"510050","start":"2024-01-02","end":"2024-01-31","underlying_prices":"und.csv","r":0.02,"out":"chain.parquet"}'
quantman lab options --json '{"action":"greeks","file":"chain.parquet","r":0.02,"out":"greeks.parquet"}'
quantman lab options --json '{"action":"strategy","file":"chain.parquet","strategy":"covered_call","target_dte":30,"min_dte":7,"capital":25000,"out":"eq.csv"}'
```

`status` / `fetch` / `import` 管数据（`fetch` 要 tushare 令牌，见 §2；`import` 读 tushare 口径的 CSV / parquet：`daily` 至少要有
`ts_code`、`trade_date`，`basic` 要有 `ts_code`、`call_put`、`exercise_price`、`maturity_date`；只有表头或 0 行的文件当错误报、不落空的
期权库）；`chain` 把期权行情、合约表与标的收盘价拼成链（T、隐含波动率、状态）——要 `start` / `end`，标的收盘价给
`underlying_prices`（`date, close` 的 CSV / parquet），不给就从 `underlying_market`（缺省 `cn_fund`）的行情里取 `<underlying>.SH`
的收盘价。缺省用**结算价**（与标的收盘同步；收盘价是当日最后一笔成交，可能发生在标的另一个价位上）并以**认沽认购平价反推远期**
（最平值的 4 对 C / P 的隐含远期中位数，98.6% 的日期–到期月组有解；隐含分红率只做诊断），再按 Black-76 反解隐含波动率。
50ETF 2015–2026 实测：这套口径下 96.6% 的合约有真解，1.8% 低于无套利下界（多为异常报价），1.6% 贴边界；
若用即期 + 假设的分红率去卡下界，深度实值合约会有 9% 被误判。`method: "spot"` 回到即期口径，`price_col: "close"` 用收盘价。
`greeks` 逐合约希腊字母（在链上加 delta / gamma / vega / theta / rho 列，theta 按年）；`strategy` 做十种策略的逐日盯市回测（备兑、
保护性认沽、领口、单腿、跨式、价差、风险逆转，也可用 `legs: [[kind, qty, moneyness], …]` 自定义腿），按「剩余天数最接近 `target_dte`
的到期月 + 行权价最贴近目标虚实度」选合约，到期前 `min_dte` 天换月。
不建模保证金、行权交割与股票佣金——研报的局限里必须写。记账恒等式：权益 = 资金基数 + 账户权益 − 首日账户权益，
交易日志可逐笔重算现金（测试里就是这样核的）。

### 4.6 因子诊断（`factor`）

```bash
# 价格宽表（date + 每个代码一列收盘价）+ 因子长表（date, code, factor）
quantman lab factor --json '{"action":"summary","prices":"px.csv","factor":"fac.csv","periods":[1,5]}'
quantman lab factor --json '{"action":"ic","prices":"px.csv","factor":"fac.csv"}'
quantman lab factor --json '{"action":"quantile","prices":"px.csv","factor":"fac.csv","quantiles":5}'
quantman lab factor --json '{"action":"turnover","prices":"px.csv","factor":"fac.csv","quantiles":5}'
quantman lab factor --json '{"action":"decay","prices":"px.csv","factor":"fac.csv","periods":[1],"max_shift":10}'
quantman lab factor --json '{"action":"cross_check","prices":"px.csv","factor":"fac.csv","lag":1,"periods":[1,5],"quantiles":5}'
```

`summary` / `ic` / `quantile` / `turnover` / `decay` / `cross_check`。上面这条 `cross_check` 原样跑（`px.csv` 与 `fac.csv` 都止于
2024-06-14）得到的是 `differences`、`likely_cause` 指向末尾覆盖不够——就是本节末尾那条前置条件。
口径：信号日 t 收盘才有因子，**缺省 lag=1**（t+1 日收盘建仓）；
`lag=0` 是 alphalens 的缺省（按 t 日收盘建仓），用 t 日收盘算的因子在 lag=0 下是前视——`summary` 的 `lag_sensitivity`
会把两者对照，差一个量级就提示核对因子的输入时点。只给 `ret` 列时必须写 `ret_convention=prev|next`，不写就报错。
IC 是逐日截面 Spearman；分组缺省按值 `qcut`（并列值同组，与 alphalens 一致）；换手看因子秩自相关与头尾组换手；
`decay` 把因子往前挪 k 期看信息半衰期。装了 alphalens 时 `cross_check` 让它对同一份数据再算一遍（对拍脚本随包分发，pip / wheel
安装形态同样可用）——**有缺口的数据上它对不上是口径差**
（alphalens 先对价格 ffill 再取价格比；QuantMan 缺一天即记缺失），输出里的 `gap_cells_by_period` / `ic_daily_max_abs_diff` /
`likely_cause` 会说明；多期收益逐期复利，无缺口时等于首尾价格比。逐日对拍前两张表的日期都归一到交易日（去时刻、去时区），日期带
收盘时刻（16:00）或 `+08:00` 也能对上。价格表要比因子表的最后一个交易日多出至少 `lag + max(periods)` 个交易日：alphalens 清洗时把算不出
前瞻收益的末尾因子日整行删掉，不够时汇总数是在不同的日期集合上平均的——记 `differences`，`likely_cause` 写明是日期集合不同
（本页实测 8 只 × 70 天、价格只多 3 天：`gap_cells_by_period` 全是 0、共同日期上逐日 IC 差是 0，`likely_cause` 是「日期集合不同、
共同日期上逐日一致……价格表要比因子表的最后一个交易日多出至少 6 个交易日」；价格多备 10 天再跑就是 `match`）。因子长表的列名
目前要叫 `factor`：传 `factor_col` 换名字时对拍脚本取不到列、报「alphalens 对拍脚本失败」（已知缺陷）。

### 4.7 绩效与对拍（`performance`）

```bash
quantman lab performance --json '{"action":"stats","file":"rets.csv"}'                 # date, ret
quantman lab performance --json '{"action":"stats","file":"ret.csv","column":"A01"}'   # 宽表里挑一列
quantman lab performance --json '{"action":"tearsheet","file":"rets.csv","out":"ts.html"}'
quantman lab performance --json '{"action":"tearsheet","file":"rets.csv","out":"ts_qs.html","engine":"quantstats"}'
```

`stats`：自有指标 + `cross_check`（装了 empyrical 时夏普 / 年化 / 波动 / 最大回撤 / 卡玛 / 标准索提诺逐项对拍，差 > 1e-8 的列出来）。
两种索提诺并存，**只差分母**：`sortino_ddr` 是标准的（分母是全部期数的下行偏差），旧的 `sortino` 用「负收益子集的样本标准差」
当分母——谁大谁小随数据变，别记方向（本页实测：负收益占 30% 的序列旧值 8.93 大于 5.67，占 47% 的序列旧值 −4.76 小于 −2.29）。
新研报用前者。`tearsheet`：自包含的 HTML（指标表、净值、回撤、月度热力图，无外部脚本）；`engine=quantstats` 时改由 quantstats 在它
自己的解释器里出报表。年化因子按日期频率推断。

### 4.8 技术指标（`signals`）

```bash
quantman lab signals --json '{"action":"indicators","file":"ohlc.csv","indicators":["sma(5)","ema(12)","rsi(14)","macd(12,26,9)","boll(20,2)","atr(14)","kdj(9,3,3)","obv"]}'
quantman lab signals --json '{"action":"events","file":"ohlc.csv","indicators":["ema(5)","ema(20)"],"fast":"ema(5)","slow":"ema(20)"}'
quantman lab signals --json '{"action":"warmup","file":"ohlc.csv","indicators":["ema(12)","macd(12,26,9)"]}'
```

`indicators`（sma / ema / wma / rsi / roc / vol / macd / boll / atr / kdj / obv，规格写成 `"ema(12)"` 这样；EMA 缺省 SMA 种子、
布林带用总体标准差、ROC 是小数、KDJ 初值 50），`events`（金叉 / 死叉：今天严格在上（下）、昨天在不高于（不低于）；最早次日才能
照此交易——`fast` / `slow` 是指标列名，必须是同一次调用里 `indicators` 算出来的），`warmup`（把历史逐段截短重算，给出每个指标的
`stable_history`——递推型指标要远多于 warmup 的历史才稳定；本页 420 根 K 线上 `ema(12)` 的 warmup 是 11 行、稳定要 72 行，
`macd(12,26,9)` 是 25 行对 276 行）。

### 4.9 归因（`attribution`）

```bash
quantman lab attribution --json '{"action":"brinson","weights_p":{"银行":0.4,"地产":0.3,"科技":0.3},"weights_b":{"银行":0.5,"地产":0.2,"科技":0.3},"returns_p":{"银行":0.01,"地产":0.03,"科技":-0.01},"returns_b":{"银行":0.012,"地产":0.02,"科技":-0.005}}'
quantman lab attribution --json '{"action":"brinson","table":true,"file":"brinson.csv","category":"sector","weight_p":"wp","weight_b":"wb","return_p":"rp","return_b":"rb"}'   # 一行一个类别
quantman lab attribution --json '{"action":"factor","returns":[0.002,0.000782,0.005998,0.000962,0.002258,-0.004591,-0.001981,-0.00513,0.001484,0.000388,0.005948,0.001284],"factors":{"MKT":[0.002,0.003496,0.000153,0.000422,-0.003114,-0.00194,-0.003777,-0.000681,-0.00102,0.002648,0.001762,0.003947]}}'   # 至少 11 期
quantman lab attribution --json '{"action":"pnl","trades":[{"code":"A01","qty":100,"price":10.0,"date":"2024-01-02"}],"prices":[{"code":"A01","date":"2024-01-03","price":10.5}]}'
```

`brinson`（配置 / 选股 / 交互三效应，三项之和恒等于总超额收益：上面这条 `sum` 与 `excess` 都是 0.0015）的四个字典可以直接给，也可以给一张
「一行一个类别」的表（`table: true` + `file` + 各列的列名）；`factor`（`returns` 是组合的逐期收益，`factors` 是「因子名 → 逐期值」）给出各
因子贡献的年化收益与 alpha——期数要多于 10（且多于因子数 + 2），不够时报「样本太少：N 期，少于因子数 + 2」（这句没提 10 期的下限）；
`pnl`（`trades` 一行一笔、qty 正买负卖；`prices` 长表或宽表都行）按标的拆已实现 / 未实现盈亏。

## 5. 口径与坑（实测得来）

- 期权价格按最小变动价位报价（ETF 期权 0.0001）：无套利边界的容差取「一个期权价位 + 标的报价的舍入」，否则深度实值合约
  会被误判成套利。
- 账户权益在开仓前约为 0，直接取 `pct_change` 会爆炸——策略回测的收益率按「资金基数 + 累计盈亏」算。
- 收益复制里载荷可以大于 1（市场载荷 1.2 的资产，权重和为 1 的凸组合装不下）：不设载荷上限，`sum_to_one` 可关。
- 逐期收益的平方损失量级只有 1e-5：放大后 SLSQP 才收敛得稳。
- 风险平价的 Spinu 形式解出来是未归一的风险预算解，上界不能卡在 1。
- HAR 用收益平方代替日内 RV 时，日频系数可以很小甚至为负，月均值系数才是主要项。
- 面板分片的 `time` 是带时区的时间戳：pyarrow 过滤要用 datetime 而不是字符串。
- pandas 3 的字符串列是 `str` dtype，`np.issubdtype` 对它报错；用 `pd.api.types` 判断。
- 期权策略的权益曲线只覆盖有行情的日期：到期日当天没有行情，曲线止于到期前一日。

## 6. 技能与任务

技能：`derivatives-pricing`、`asset-pricing-models`、`portfolio-construction`、`multi-asset-research`。
技能另有 `technical-signals`。任务（`quantman task list`）：期权隐含波动率曲面、备兑与领口、期货 CTA、期货期限结构、协整配对、
三因子、风险平价、GARCH 目标波动、可转债双低、基金风格分析、跨资产相关性、收益率曲线；2026-12-15 新增（只要有开源行情就能跑）
`factor-ic-decay`（动量因子在行业 ETF 上的 IC / 换手 / 半衰期）、`portfolio-cvar-vs-variance`（最小方差 vs 最小 CVaR / CDaR）、
`ma-signal-warmup`（均线金叉死叉，先把 warm-up 量清楚）。
