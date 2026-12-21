<!-- 谢谢你的 PR。写清楚「为什么」比复述 diff 有用。 -->

## 解决什么问题

（关联 issue：#）

## 怎么验证的

- [ ] `ruff check .` 干净
- [ ] `pytest tests/ -q` 全绿
- [ ] 新增或改动的判定门（if 守卫、白名单、fail-closed）至少配了一个「不该通过」的反向用例
- [ ] 涉及数值：附了对赌用例（手算真值，不是「跑通了」）
- [ ] 涉及 UI：真浏览器确认过元素存在（build 通过 ≠ 按钮渲染了）
- [ ] 改了行为：`CHANGELOG.md` 的 `[Unreleased]` 有对应条目
- [ ] 用户可见的变化同步到了文档（README / `docs/`）；改了接口或命令就重新生成 `docs/api.md` / `docs/cli.md`
- [ ] 文档里的数量（任务数、工具数…）与实际一致（`tests/test_docs_consistency.py` 会判红）

## 提交声明

- [ ] 每个提交带 `Signed-off-by`（`git commit -s`）：我声明有权提交这段代码，并理解它以 GPL-3.0-or-later 授权。
- [ ] 我读过并同意 [行为准则](https://github.com/woldy/quantman/blob/main/CODE_OF_CONDUCT.md)。
- [ ] 没有把私有数据路径、密钥或别人未公开的研究内容带进来。

## 没做什么 / 已知限制

（诚实登记，别让下一个人踩同一个坑）
