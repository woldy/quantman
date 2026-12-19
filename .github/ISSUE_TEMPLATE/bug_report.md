---
name: 缺陷报告
about: 报告一个能复现的问题
title: "[bug] "
labels: ["bug"]
---

## 现象

（发生了什么；期望是什么）

## 复现步骤

1.
2.

## 环境

- `quantman --version`：
- 引擎版本（HelmOPC / 曾用名 loadn，`quantman doctor` 里有）：
- 操作系统与 Python：
- 部署形态：pip / 源码检出 / Docker

## 证据

```
quantman doctor
（把输出贴这里；密钥是指纹，可以安全贴）
```

```
quantman model show
```

如果是某次研究跑坏了，把工作区的 `work/stderr.log` 尾部贴上。
**注意别贴私有数据**（行情、持仓、账户）。
