---
id: convertible-bond-double-low
title: 可转债双低策略 2018 年以来的表现与坑
domain: funds
needs: [market, global-market, analysis-python]
gate: required
writes: workspace
---
研究问题：可转债的「双低」策略（价格低 + 转股溢价率低，按两者排名之和选券）在 2018 年以后有没有超额收益，
相对中证转债指数如何；加上余额、评级、已公告强赎这些过滤后结果怎么变？这是检验，不是找证据支持。

数据：`QuantMarketData`——`kline`（market=cn_cb，日线）取收盘价；`table`（`cb_basic`：正股代码、转股价、转换期、赎回条款；
`astock_price_daily`：正股日线）。


**开源数据做不了这项研究**：开源数据没有接入可转债行情，也没有转股价、转股期的基础表——本任务需要数据中枢（`quantman task list --data open` 里没有它）。
做法：

1. 每月末计算每只转债的转股溢价率 = 转债收盘价 /（100 / 转股价 × 正股收盘价）− 1；双低值 = 收盘价 + 转股溢价率 × 100。
   过滤：余额（`cb_basic.remain_size`）小于 3 亿、转换期未开始或已停止转换、收盘价高于 130 的剔除（写出每条过滤的依据）。
2. 按双低值升序取前 20 只（不足 20 只就全要），等权，次月首个交易日以收盘价买入，持有一个月。交易成本单边 0.1%（研究假设）。
3. 对照：等权持有全部可转债、中证转债指数（`kline` market=cn_index 代码 000832.CSI，核对是否存在）。
4. 评价：年化收益、波动、夏普、最大回撤、逐年收益；分年换手；2021–2022 与 2023 至今分段；
   敏感性：前 10 / 30 只、加权方式、是否剔除价格 >130。
5. 已知数据缺口：`cb_basic` 只有**最新**转股价，历史转股价（下修之前）不在库里——用最新值算历史溢价率会有误差，
   量化一下有多少只券在此期间发生过下修（`cb_call` / 名称里带「下修」的公告），在研报里写明影响方向与量级。

留痕与门禁：

- 脚本与结果落 `work/`，`attestations.json` 的 `evidence` 登记。
- `attestations.json`：`lookahead`（月末算指标、次月首个交易日成交；过滤条件只用当时已知的信息——余额、公告）、
  `survivorship`（含已退市转债——核对行情里是否真的有；说明里保留「退市」二字）、`rule_mode`（「未回测：向量化计算」）。
- 研报 `artifacts/convertible-bond-double-low.md`：结论先行 → 数据与缺口 → 策略规则 → 结果表 → 敏感性 → 分年 → 局限 → 复现命令。
  最后 `quantman gate check .`。
