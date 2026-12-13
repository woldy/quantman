# 多品种量化：数值栈与数据地图

QuantMan 不只做股票投研。数值栈（`quantman/lab/`）把期权与固收定价、资产定价、组合优化、波动率建模、期权策略回测
做成一组可核查的配方；数据侧直接读数据中枢里的期货、可转债、基金、指数、外汇、加密与港美股行情及基础表。

一条命令跑一遍六个领域的真实数据小例子（约 15 秒）：`python examples/lab/run_examples.py --home ~/.quantman --out /tmp/qm-examples`，
输出与解读见 [examples/lab/README.md](../examples/lab/README.md)。

## 1. 装什么

```bash
pip install -e ".[lab]"            # numpy / pandas / scipy / pyarrow / statsmodels / arch / cvxpy
pip install -e ".[lab-quantlib]"   # 可选：Heston、美式近似、日历日程债券等高级定价
```

数值栈是**可选依赖**：没装时工具如实报「数值栈是可选依赖」，不会悄悄换一种算法。解释器的定位序：
`QUANTMAN_LAB_PYTHON` > QuantMan 自己的解释器 > finhack 的解释器（与回测同一套 pandas）。体检 `quantman tools doctor`
会写出它实际用哪个解释器、装了哪些可选库。镜像（Dockerfile）缺省装 `[lab,lab-quantlib]`。

## 2. 两条入口，同一套配方

| 谁 | 入口 |
|---|---|
| 研究员（loadn 引擎） | `QuantMarketData` / `QuantPricing` / `QuantAssetPricing` / `QuantPortfolio` / `QuantVol` / `QuantOptions` 六个工具 |
| 数字员工、脚本、终端 | `quantman lab <recipe> --json '{…}'`（`--params-file` 传大参数；结果 JSON 到 stdout，失败退出码 1） |

配方名：`market-data`、`pricing`、`asset-pricing`、`portfolio`、`volatility`、`options`。每个配方按 `action` 分支：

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
  两套引擎的欧式结果一致到 1e-9（同一期限下，QuantLib 按日历取整期限，输出里有 `T_used`）。
- `implied_vol` / `surface`：二分法反解；价格越出无套利区间返回 `nan` 并说明原因；深度实值 / 虚值合约（时间价值小于半个
  最小价位）记为「贴无套利边界（取端点值）」，画微笑时别用。
- `sabr`：Hagan (2002) 隐含波动率公式与最小二乘标定（`beta` 可固定）。
- `bond`：`ytm` 与 `price` 二选一 → 价格、到期收益率、修正久期、凸性、应计息；python 引擎（ACT/365、到期日付息复利）与
  QuantLib 引擎（中国日历日程）口径一致。
- `curve`：`bootstrap`（输入当平价）、`nelson_siegel` / `svensson`（输入当零息）、`linear` → 零息、6 个月远期、贴现因子。
- `payoff`：任意腿的到期损益表与盈亏平衡点。

### 4.2 资产定价（`asset-pricing`）

`factors_build`（2×3 分组、市值或等权、月末或 6 月末调仓、组内买入持有）、`regress`（Newey-West）、`fama_macbeth`、
`rolling_beta`、`event_study`（市场模型）、`replicate`（约束最小二乘，载荷可大于 1）、`pairs`（Engle-Granger 协整配对：
对冲比率、半衰期、z 分数阈值进出的回测，可在 `basket` 里按形成窗的 p 值选对——样本内挑出来的最优对会高估）。财务特征必须按公告日对齐——
本模块不替你做前视检查，`attestations.json` 里要写清。

### 4.3 组合（`portfolio`）

`optimize`（equal / min_variance / mean_variance / max_sharpe / risk_parity / max_diversification / hrp / black_litterman）、
`backtest`（走样本外、按换手计成本）、`metrics`。凸问题有 cvxpy 时精确解，否则 SLSQP；最大夏普与最大分散本来就不是凸问题。

### 4.4 波动率（`volatility`）

`realized`（收盘对收盘 / Parkinson / Garman-Klass / Rogers-Satchell / Yang-Zhang）、`ewma`、`har`、`garch`（arch 优先，
自带正态极大似然兜底，参数口径一致）、`evaluate`（MSE / QLIKE / Mincer-Zarnowitz / 两两 DM）、`target_vol`。

### 4.5 期权（`options`）

`status` / `fetch` / `import` 管数据；`chain` 把期权行情、合约表与标的收盘价拼成链（T、隐含波动率、状态）——
缺省用**结算价**（与标的收盘同步；收盘价是当日最后一笔成交，可能发生在标的另一个价位上）并以**认沽认购平价反推远期**
（最平值的 4 对 C / P 的隐含远期中位数，98.6% 的日期–到期月组有解；隐含分红率只做诊断），再按 Black-76 反解隐含波动率。
50ETF 2015–2026 实测：这套口径下 96.6% 的合约有真解，1.8% 低于无套利下界（多为异常报价），1.6% 贴边界；
若用即期 + 假设的分红率去卡下界，深度实值合约会有 9% 被误判。`method: "spot"` 回到即期口径，`price_col: "close"` 用收盘价。
`greeks` 逐合约希腊字母；`strategy` 做十种策略的逐日盯市回测（备兑、保护性认沽、领口、单腿、跨式、价差、风险逆转，
也可自定义腿），按「剩余天数最接近 `target_dte` 的到期月 + 行权价最贴近目标虚实度」选合约，到期前 `min_dte` 天换月。
不建模保证金、行权交割与股票佣金——研报的局限里必须写。记账恒等式：权益 = 资金基数 + 账户权益 − 首日账户权益，
交易日志可逐笔重算现金（测试里就是这样核的）。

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
任务（`quantman task list`）：期权隐含波动率曲面、备兑与领口、期货 CTA、期货期限结构、协整配对、三因子、风险平价、
GARCH 目标波动、可转债双低、基金风格分析、跨资产相关性、收益率曲线。
