---
id: account-snapshot
title: 账户与持仓快照（只读）
domain: ops
needs: [unitrader]
gate: none
writes: read-only
---
用 `QuantTrade` 工具只读查询，写一份给投资经理看的账户快照，落 `artifacts/account-snapshot.md`：

1. 有哪些交易适配器，各自连接状态如何。
2. 每个已连接账户的资金（总资产 / 可用 / 冻结 / 市值 / 盈亏）与持仓明细。
3. 整理成表，并用三句话概括；哪个接口不可达或报错，就如实写明是哪个接口、什么错误，不要省略。

只读：不下单、不撤单、不划转。不要在产物里输出任何密钥或令牌。
