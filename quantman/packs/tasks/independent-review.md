---
id: independent-review
title: 独立复核一份研报
domain: ops
needs: []
gate: none
writes: workspace
beginner: true
---
你是独立审稿人，没有参与研究。复核本工作区 `artifacts/` 下的研报，产出 `notes/review.md`。

步骤：

1. 只看标题与摘要，先写下你的预判（结论大概站不站得住），再读全文。
2. 逐条核对：结论是否被结果表支持；方法缺陷（前视偏差、幸存者偏差、过拟合、多重检验、交易成本）；
   数字之间是否自相矛盾；「局限」一节是否诚实。
3. 数字溯源：研报里带小数与百分号的数字回查结果文件；自算的数字看 `attestations.json` 的 `evidence` 登记，
   读脚本确认算法没错、结果文件确实由它产出。
4. 跑 `quantman gate check .`，回报逐门结果。
5. 五分类结论：接受 / 小修 / 大修 / 拒稿 / 证据不足以判断，并列出必须处理的问题（按严重度排序）。

只读不改：不修改研报与代码，不替作者粉饰。本工作区没有研报（`artifacts/` 下没有 markdown）就停下来说明。
