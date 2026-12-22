# 多品种量化：数值栈与数据地图

QuantMan 不只做股票投研。数值栈（`quantman/lab/`）把期权与固收定价、资产定价、组合优化、波动率建模、期权策略回测
做成一组可核查的配方；数据侧直接读数据中枢里的期货、可转债、基金、指数、外汇、加密与港美股行情及基础表。

一条命令跑一遍六个领域的真实数据小例子（约 15 秒）：`python examples/lab/run_examples.py --home ~/.quantman --out /tmp/qm-examples`，
输出与解读见 [examples/lab/README.md](../examples/lab/README.md)。

## 1. 装什么

```bash
pip install -e ".[lab]"            # numpy / pandas / scipy / pyarrow / statsmodels / arch / cvxpy
pip install -e ".[lab-quantlib]"   # 可选：Heston、美式近似、日历日程债券等高级定价
# 可选的独立裁判（产品工具不依赖它们；装了测试里就会逐项对拍）：见 docs/libraries.md
pip install -e ".[lab-factor,lab-perf,lab-portfolio,lab-talib]"   # alphalens / empyrical+quantstats / skfolio / TA-Lib
```

数值栈是**可选依赖**：没装时工具如实报「数值栈是可选依赖」，不会悄悄换一种算法。解释器的定位序：
`QUANTMAN_LAB_PYTHON` > QuantMan 自己的解释器 > finhack 的解释器（与回测同一套 pandas）。体检 `quantman tools doctor`
会写出它实际用哪个解释器、装了哪些可选库。镜像（Dockerfile）缺省装 `[lab,lab-quantlib]`。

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

- 两条路：**新浪优先**（不限流、一次给整段历史）、**东方财富备用**（按区间取；短时间请求多了会被限流，约 5 分钟恢复）；
  港股 / 美股只有东财一条稳路（新浪的美股路径在本机实测不通）。两条都失败时按代码如实报错，不编数据。
- 落盘在 `<数据根>/data/open/<市场>/1d/<年>.parquet`，列与数据中枢一致；`QuantMarketData` 的 `kline` 缺省 `source=auto`：
  本机有数据中枢的市场优先用中枢、开源数据补缺（重复的 (日期, 代码) 以开源数据为准），没有中枢的市场、
  以及完全没有数据中枢的机器（新部署就是这样）自动读开源数据；`source=open` / `hub` 可强制（要中枢而没有会明确报错，
  不拿开源数据冒充）。返回里的 `source` 写明用的是哪边。
- 拉完先体检：`quantman data audit --file <数据根>/data/open/<市场>/1d/<年>.parquet`——重复的 (日期, 代码)、长缺口、
  价格与因子对不上、幸存者偏差（最后一条要看全市场的行情）。面板是私有数据，没有面板的机器用 `--file`。
- 口径：A 股个股缺省前复权（新浪 `adjust=qfq`）；指数、ETF（新浪）、期货主力不复权——`per_code[].source` 写明每个代码实际走的路与复权。
  复权与换月口径由数据源决定，研报里要写明。加密 / 外汇 / 宏观 / 财务暂无开源接入（`quantman lab open-data --json '{"action":"sources"}'`）。
- **港美股的第三条路 yfinance**（可选 `[open-data-yf]`，Apache-2.0，Yahoo 的**非官方**接口）：排在 akshare 两条路之后；
  美股代码去掉东财的市场前缀（`105.MSFT` → `MSFT`）、港股补足 4 位（`00700.HK` → `0700.HK`）；`qfq` 对应 `auto_adjust=True`，
  不支持 `hfq`；三条都失败按代码报错、不落盘。本机实测不通（返回空表），如实报。
- 界面上「它能做什么 → 数据」把开源数据与本机数据中枢分开展示；本机数据中枢是私有数据、只读挂接，不属于开源发布，页面不显示它的绝对路径。

## 2. 两条入口，同一套配方

| 谁 | 入口 |
|---|---|
| 研究员（HelmOPC 引擎） | `QuantMarketData` / `QuantPricing` / `QuantAssetPricing` / `QuantPortfolio` / `QuantVol` / `QuantOptions` 六个工具 |
| 数字员工、脚本、终端 | `quantman lab <recipe> --json '{…}'`（`--params-file` 传大参数；结果 JSON 到 stdout，失败退出码 1） |

配方名：`market-data`、`pricing`、`asset-pricing`、`portfolio`、`volatility`、`options`、`attribution`，以及 2026-12-15 新增的
`factor`（因子诊断）、`performance`（绩效与对拍）、`signals`（技术指标）。每个配方按 `action` 分支：

```bash
quantman lab pricing --json '{"action":"price","kind":"put","style":"american","S":2.6,"K":2.65,"T":0.08,"r":0.02,"q":0,"sigma":0.2,"engine":"python"}'
quantman lab market-data --json '{"action":"kline","market":"cn_future","codes":["AU.SHF"],"start":"2025-01-01","out":"work/au.parquet"}'
quantman lab options --json '{"action":"status"}'
quantman data fetch-options --exchanges SSE --start 2015-02-09      # 期权行情：增量采集，慢，放后台
```

约定：利率与波动率都是小数；收益是逐期简单收益；年化天数 `periods_per_year`（日线 252）；配方的输出里把用到的口径
（ACT/365、权重、成本、引擎）原样写回，研报照抄即可。配方的 `out` 只能落在当前工作区内（越界拒绝）。

## 3. 数据地图

`quantman lab market-data --json '{"action":"catalog"}'` 实时给出各市场的年份范围与行数、sqlite 表与行数、期权数据概况。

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
  `"adjusted": true` 会多给 `adj_close`（close × 复权因子）与 `ret`；因子来自数据中枢的 `astock_price_adj_factor`（1,900 万行、
  只在日期上有索引，按代码查要全表扫），首次使用时全量导出到 QuantMan 数据根 `data/adj_factor-<库路径哈希>.parquet`（约 20 秒），
  之后按日期下推读取；数据中枢有新交易日就重建。因子表有坏点（抽样 728 只 × 12 年、155 万行里 4 行：因子跳变而价格没动，
  如 000001.SZ 2018-08-16 起 9 个交易日掉到 0.63 倍）——`adjusted.factor_glitches_neutralized` 是抹平的行数；真除权日
  （价格同向跳变）原样保留。

- `kline` 按年份分片读取，`(time, code)` 去重（数据中枢有过重复入库），时间戳归一成交易所本地时间；日线带 `date` 列。
  港股分片有两种时区写法（`+08:00` 与 `Asia/Hong_Kong`），逐文件转换后再拼接。
- **表名很省，口径先核对**：`econo_us_trycr` 看着像「收益率曲线」，实际是 TIPS 实际利率（10 年期 2022-02 为 −0.79%，名义是 1.97%）；
  名义曲线是 `econo_us_tycr`。2026-12-13 有一份研报把两者拼在一起过了门禁（门禁只管数字可溯源），已作废重跑。
- `table` 的条件只接受「列 运算符 字面量」（拒绝一切带分号、注释、OR 拼接的条件），默认 500 行、上限 5 万，超出提示 `limit_hit`。
- 期权：tushare 的 `opt_daily` 单次最多 15000 行、`opt_basic` 单页 12000 行——按交易所取、按实际返回行数推进 offset
  （郑商所在 tushare 里叫 `CZCE`）。SSE / SZSE 的日线只覆盖每个品种约 4 个到期月、二十来档行权价，深度实值 / 虚值合约少。

## 4. 各模块能做什么

### 4.1 定价（`pricing`）

- `price`：`model=bs`（欧式闭式解 + 希腊字母）、`binomial`（CRR，欧式 / 美式）、`heston`（需 QuantLib，检查 Feller 条件）、
  `mc`（几何布朗运动、对偶变量、带标准误）。`engine=auto` 对 Heston 与美式优先用 QuantLib，其余用纯 Python；
  两套引擎的欧式**闭式解**（`model=bs`）同期限一致到 1e-9——QuantLib 把期限取整到整天数（`T=0.08` 实际按 29/365 算，输出里有
  `T_used`），`T` 不是整天数时先把 `T` 换成 `T_used` 再比（照原样比，差的是期限：T=0.5、S=3000 时 0.26 元）。`model=binomial` 的价格是
  树上的数值解（欧式也走树、O(1/步数) 收敛，只有希腊字母取闭式解），两套树各带一份离散误差：同期限下 500 步相差 1e-6～1e-3、
  10000 步 5e-7～4e-4（随 S 放大）——要逐位一致用 `model=bs`，或把 `steps` 加大。
- `implied_vol` / `surface`：二分法反解；价格越出无套利区间返回 `nan` 并说明原因；贴着无套利边界的（深度实值 / 虚值，时间价值
  小到分不出波动率）记为「贴无套利边界（取端点值）」、隐波取数值下限 / 上限，画微笑时别用。判「贴」的容差：`implied_vol` 是
  1e-8×max(S, K)（S=K=100 时时间价值 ≤ 1e-6 就算贴，`note` 里写明离边界多远），`surface` / `chain` 是一个期权价位（0.0001）+
  2e-5×标的价格（50ETF 约 1.6 个价位、S=3000 时 0.06）。
- `sabr`：Hagan (2002) 隐含波动率公式与最小二乘标定（`beta` 可固定）。
- `bond`：`ytm` 与 `price` 二选一 → 价格、到期收益率、修正久期、凸性、应计息；python 引擎（ACT/365、到期日付息复利）与
  QuantLib 引擎（中国日历日程）口径一致。
- `curve`：`bootstrap`（输入当**平价**收益率：短端 ≤1 年按单利存款、长端按**年付息**的平价工具解出零息率，节点之间分段线性插值——
  输出 `note` 写的就是这条；同一列输入换成半年付息的平价工具去 bootstrap，1 年零息是 0.02188 而不是 0.02176，口径先对齐再比）、
  `nelson_siegel` / `svensson`（输入当零息；`params` 依次是 level / slope / curvature / decay，Svensson 多一对曲率与衰减）→ 零息、
  6 个月远期、贴现因子；缺省连续复利（`compounding` 可改），线性 / bootstrap 至少 2 个点、参数模型至少 3 个。
- `payoff`：任意腿的到期损益表与盈亏平衡点。

### 4.2 资产定价（`asset-pricing`）

`factors_build`（2×3 分组、市值或等权、月末或 6 月末调仓、组内买入持有）要**长表**：每行一个 date × code，必填 `date` / `code` / `ret` / `mv`，
特征因子各占一列（HML→`bm`、MOM→`mom`、RMW→`op`、CMA→`inv`）；`factors` 选要建哪些（缺省 `SMB` / `HML` / `MOM`，`MKT` 总是建；
RMW 是盈利高组减低组、CMA 是投资低组减高组，各取大小两半的平均，按 FF 五因子的 2×3 定义），缺哪几列一次报全——只报 `factors` 里
要的，要建的因子一个调仓期都建不出来时报错写明原因；每个形成日至少 30 只股票（六组都要有人），
不够的形成日跳过，一个都不剩才报错。`regress`（Newey-West）、`fama_macbeth`、`rolling_beta`、`event_study`（市场模型）、
`replicate`（约束最小二乘，载荷可大于 1）。`fama_macbeth` 要**宽表**（日期索引，列 = 各资产收益 + 因子），`factors` 点名因子列、
`assets` 缺省是其余各列；每个调仓日是一条横截面回归——每只资产先在估计窗（`window`，缺省 252 期）内对因子做带截距 OLS 得到 beta，
再回归**同一只资产**下一期的收益；进横截面的资产至少 15 只（窗内 ≥80% 的收益、调仓日有下一期收益），一期都凑不出时报错写明
是资产不够还是样本放不下 `window`。`pairs`（Engle-Granger 协整配对：对冲比率、半衰期、z 分数阈值进出的回测，可在 `basket` 里按
形成窗的 p 值选对——样本内挑出来的最优对会高估；每个候选对各取两列都有值的行再截形成窗，篮子外的列有缺值不影响，没有一对可用时
报错里逐对写原因）：输出 `estimation` 写明三个量的估计式——对冲比率是形成窗上对数价格的带截距 OLS 斜率，
ADF 是形成窗残差的检验（带常数项、`maxlag=1`、AIC 选滞后），半衰期是全样本 Δs 对 s_(t−1) 的 OLS 斜率 b、取 −ln 2 / b；
`half_life_periods` 为 null 时 `half_life_status` 说明是哪一种（`not_mean_reverting`：b ≥ 1e-12；`undefined`：样本不足 3 期、价差是常数
——极差不超过 1e-12×max(1, |均值|)——或 |b| ≤ 1e-12）；`x` / `y` 的对数价格是常数、或两列相同时直接报错。
财务特征必须按公告日对齐——本模块不替你做前视检查，`attestations.json` 里要写清。

### 4.3 组合（`portfolio`）

`optimize`（equal / min_variance / mean_variance / max_sharpe / risk_parity / max_diversification / hrp / black_litterman；
**尾部风险类** `cvar` / `cdar`（线性规划精确解，β 缺省 0.95）/ `mdd`（启发式：一组 β 的 CDaR 解里挑真实回撤最小的）/
`robust`（均值不确定下的鲁棒均值方差，`kappa` 是均值错几个标准差）；`max_assets=k` 最多持有 k 只——子集不超过 3000 个时穷举、
否则按权重裁剪重解，输出写明是哪一种；`expected_return_annual` / `expected_sharpe` / `port_vol_annual` / `risk_contributions` /
`diversification_ratio` 一律按**约束后的最终权重**算，`cardinality.metrics_basis` 写明——`max_assets=1` 时风险贡献只有那一只资产、
分散比恰为 1）；`black_litterman` 只给 `method` 不够，要另给观点 `bl: {P, Q}`——`P` 是 k×n 的观点矩阵（每行一个观点对各资产的暴露），
`Q` 是 k 个观点的预期收益（逐期小数；按年化给就加 `"q_annual": true`），`tau` / `omega` / `w_mkt` / `delta` 可省（缺省 0.05 /
diag(P·τΣ·Pᵀ) / 等权 / 2.5），例：`"bl": {"P": [[1, -1, 0]], "Q": [0.1], "q_annual": true}` 是「第一只比第二只年化多赚 10%」；
`backtest`（走样本外、按换手计成本）、`metrics`、
`nested_cv`（嵌套走样本外：参数只在训练窗里靠内层样本外选，报 `optimism_gap` 与不嵌套的对照）。凸问题有 cvxpy 时精确解，否则 SLSQP；
CVaR / CDaR 是线性规划（cvxpy 或 scipy 的 HiGHS）。输出里的 `tail_risk` 三个数一起看：`cvar`（最差 5% 时期的平均单期损失）、
`cdar`（最差 5% 时期的平均回撤，**加法口径从峰值算**）、`max_drawdown`（复利净值的最大回撤，历史峰值含起点净值——开局亏损也算回撤，`backtest` / `metrics` / 卡玛同一口径）。

### 4.4 波动率（`volatility`）

`realized`（收盘对收盘 / Parkinson / Garman-Klass / Rogers-Satchell / Yang-Zhang）、`ewma`、`har`、`garch`（arch 优先，
自带正态极大似然兜底，参数口径一致）、`evaluate`（MSE / QLIKE / Mincer-Zarnowitz / 两两 DM）、`target_vol`。

### 4.5 期权（`options`）

`status` / `fetch` / `import` 管数据（`import` 读 tushare 口径的 CSV / parquet：`daily` 至少要有 `ts_code`、`trade_date`，`basic` 要有
`ts_code`、`call_put`、`exercise_price`、`maturity_date`；只有表头或 0 行的文件当错误报、不落空的期权库）；`chain` 把期权行情、合约表与标的收盘价拼成链（T、隐含波动率、状态）——
缺省用**结算价**（与标的收盘同步；收盘价是当日最后一笔成交，可能发生在标的另一个价位上）并以**认沽认购平价反推远期**
（最平值的 4 对 C / P 的隐含远期中位数，98.6% 的日期–到期月组有解；隐含分红率只做诊断），再按 Black-76 反解隐含波动率。
50ETF 2015–2026 实测：这套口径下 96.6% 的合约有真解，1.8% 低于无套利下界（多为异常报价），1.6% 贴边界；
若用即期 + 假设的分红率去卡下界，深度实值合约会有 9% 被误判。`method: "spot"` 回到即期口径，`price_col: "close"` 用收盘价。
`greeks` 逐合约希腊字母；`strategy` 做十种策略的逐日盯市回测（备兑、保护性认沽、领口、单腿、跨式、价差、风险逆转，
也可自定义腿），按「剩余天数最接近 `target_dte` 的到期月 + 行权价最贴近目标虚实度」选合约，到期前 `min_dte` 天换月。
不建模保证金、行权交割与股票佣金——研报的局限里必须写。记账恒等式：权益 = 资金基数 + 账户权益 − 首日账户权益，
交易日志可逐笔重算现金（测试里就是这样核的）。

### 4.6 因子诊断（`factor`）

`summary` / `ic` / `quantile` / `turnover` / `decay` / `cross_check`。口径：信号日 t 收盘才有因子，**缺省 lag=1**（t+1 日收盘建仓）；
`lag=0` 是 alphalens 的缺省（按 t 日收盘建仓），用 t 日收盘算的因子在 lag=0 下是前视——`summary` 的 `lag_sensitivity`
会把两者对照，差一个量级就提示核对因子的输入时点。只给 `ret` 列时必须写 `ret_convention=prev|next`，不写就报错。
IC 是逐日截面 Spearman；分组缺省按值 `qcut`（并列值同组，与 alphalens 一致）；换手看因子秩自相关与头尾组换手；
`decay` 把因子往前挪 k 期看信息半衰期。装了 alphalens 时 `cross_check` 让它对同一份数据再算一遍（对拍脚本随包分发，pip / wheel
安装形态同样可用）——**有缺口的数据上它对不上是口径差**
（alphalens 先对价格 ffill 再取价格比；QuantMan 缺一天即记缺失），输出里的 `gap_cells_by_period` / `ic_daily_max_abs_diff` /
`likely_cause` 会说明；多期收益逐期复利，无缺口时等于首尾价格比。逐日对拍前两张表的日期都归一到交易日（去时刻、去时区），日期带
收盘时刻（16:00）或 `+08:00` 也能对上。价格表要比因子表的最后一个交易日多出至少 `lag + max(periods)` 个交易日：alphalens 清洗时把算不出
前瞻收益的末尾因子日整行删掉，不够时汇总数是在不同的日期集合上平均的——记 `differences`，`likely_cause` 写「日期集合不同，共同日期上逐日一致」。

### 4.7 绩效与对拍（`performance`）

`stats`：自有指标 + `cross_check`（装了 empyrical 时夏普 / 年化 / 波动 / 最大回撤 / 卡玛 / 标准索提诺逐项对拍，差 > 1e-8 的列出来）。
两种索提诺并存：`sortino_ddr` 是标准的（分母是全部期数），旧的 `sortino` 是负收益子集的标准差（偏大）——新研报用前者。
`tearsheet`：自包含的 HTML（指标表、净值、回撤、月度热力图，无外部脚本）；`engine=quantstats` 时改由 quantstats 在它自己的
解释器里出报表。年化因子按日期频率推断。

### 4.8 技术指标（`signals`）

`indicators`（sma / ema / wma / rsi / roc / vol / macd / boll / atr / kdj / obv；EMA 缺省 SMA 种子、布林带用总体标准差、ROC 是小数、
KDJ 初值 50），`events`（金叉 / 死叉：今天严格在上（下）、昨天在不高于（不低于）；最早次日才能照此交易），
`warmup`（把历史逐段截短重算，给出每个指标的 `stable_history`——递推型指标要远多于 warmup 的历史才稳定）。

## 5. 口径与坑（实测得来）

- 期权价格按最小变动价位报价（ETF 期权 0.0001）：无套利边界的容差取「半个价位 + 标的报价的舍入」，否则深度实值合约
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
