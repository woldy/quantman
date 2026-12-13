# 治理

QuantMan 是一个开源项目，采用「维护者 + 贡献者」的两层模型，尽量少开会、多写代码。

## 角色

| 角色 | 谁 | 权责 |
|---|---|---|
| 维护者（maintainer） | `pyproject.toml` 里的 authors + GitHub 上的协作者 | 合并 PR、发版、裁决设计争议、处理安全报告 |
| 贡献者（contributor） | 任何提 PR 的人 | 提 PR、参与评审、写文档 |
| 所有权人 | 商标权人与许可证权利人 | 许可与商标事务（见 `TRADEMARK.md`、`LICENSE`） |

## 决策

- **小改**（bug 修复、文档、不改变行为的重构）：一个维护者批准即可合并。
- **大改**（新依赖、新的一层、改数据流、改许可）：先开 RFC issue，至少一名维护者 + 48 小时无反对。
- **争议**：维护者之间按「谁更接近证据」裁决——能拿数字说话的赢，不投票。僵持时所有权人拍板。

## 版本与发版

- 语义化版本；`CHANGELOG.md` 按 Keep a Changelog 维护。
- 发版前必须：`ruff check .` 干净、`pytest tests/ -q` 全绿、真浏览器冒烟通过、
  `scripts/build_wheel.sh` 产出的 wheel 里 `quantman/packs/**` 与 `quantman/static/index.html` 都在。
- 发版不自动发布到 PyPI：发布是所有权人的动作，维护者只准备好产物。

## 商标

「QuantMan」是商标权人的商标。代码以 GPL-3.0-or-later 授权，**许可证不授予商标使用权**。
你可以 fork、修改、再分发，但不能用「QuantMan」名义发布修改版。详见 `TRADEMARK.md`。
