"""quantman.lab：多品种量化的数值栈（期权与固收定价、资产定价、组合优化、波动率、期权策略）。

这里的模块都要 numpy / pandas（可选 QuantLib、cvxpy、arch、scipy、statsmodels），**不在 QuantMan 自己的
基础环境里 import**——统一经 :mod:`quantman.lab.runtime` 在「数值解释器」里以子进程执行
（``python -m quantman.lab <recipe> --params p.json --out o.json``，JSON 进 JSON 出）：

- 研究员侧的入口是 ``loadn.ext`` 工具（``QuantPricing`` / ``QuantAssetPricing`` / ``QuantPortfolio`` /
  ``QuantVol`` / ``QuantOptions`` / ``QuantMarketData``，见 ``packs/extensions/quant_tools.py``）；
- 数字员工与命令行用 ``quantman lab <recipe> --json '{…}'``。

口径约定：所有配方的参数都要显式（无风险利率、乘数、年化天数、费用……），输出里回写用到的口径；
不替研究员做任何「默认合理化」——缺参数就报错。
"""
from __future__ import annotations

# 调用方（cli / 工具）统一从包这里拿异常类型；runtime 只依赖标准库，导入无副作用
from .runtime import LabResult as LabResult
from .runtime import LabUnavailable as LabUnavailable


class LabError(ValueError):
    """配方参数或输入数据有问题（回给模型看原因，不是崩溃）。"""

# 调用方（cli / 工具）统一从包这里拿异常类型；runtime 只依赖标准库，导入无副作用
