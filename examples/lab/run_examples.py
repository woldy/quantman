"""数值栈的真实数据小例子（约 1 分钟）：每个领域跑一条最短的链路，把关键数字打到 stdout。

用法（在任意工作目录下；需要数值栈 `pip install -e ".[lab]"` 与可访问的数据中枢）：
    python examples/lab/run_examples.py --home ~/.quantman --out /tmp/quantman-lab-examples
每一步都经 quantman.lab.runtime（数值解释器子进程、JSON 进 JSON 出）——与研究员侧的 Quant* 工具同一条路。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from quantman.lab import runtime  # noqa: E402


def run(recipe: str, params: dict, cwd: Path, home: Path) -> dict:
    t0 = time.monotonic()
    res = runtime.run(recipe, params, cwd=cwd, home=home)
    if not res.ok:
        raise SystemExit(f"{recipe} {params.get('action')} 失败：{res.data.get('error')}\n{res.data.get('trace', '')[-600:]}")
    print(f"  [{time.monotonic() - t0:5.1f}s] {recipe}/{params.get('action')}")
    return res.data


def closes(market: str, codes: list[str], start: str, end: str, out: str, cwd: Path, home: Path) -> pd.DataFrame:
    run("market-data", {"action": "kline", "market": market, "codes": codes, "start": start, "end": end,
                        "columns": ["time", "code", "close"], "out": out}, cwd, home)
    df = pd.read_parquet(cwd / out)
    px = df.pivot_table(index="date", columns="code", values="close").sort_index()
    px.index = pd.to_datetime(px.index)
    px.index.name = "date"
    return px


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default="~/.quantman", help="QuantMan 数据根")
    ap.add_argument("--out", default="/tmp/quantman-lab-examples", help="工作目录（中间文件落这里）")
    a = ap.parse_args()
    cwd, home = Path(a.out).expanduser(), Path(a.home).expanduser()
    (cwd / "ex").mkdir(parents=True, exist_ok=True)
    w = cwd / "ex"

    print("== 1. 多资产数据：数据地图与期货合约")
    cat = run("market-data", {"action": "catalog"}, cwd, home)
    rows = {m["name"]: m["freqs"].get("1d", {}).get("rows") for m in cat["markets"]}
    print("  日线行数：", {k: v for k, v in rows.items() if v})
    con = run("market-data", {"action": "contracts", "kind": "futures", "code": "AU"}, cwd, home)
    print(f"  沪金合约 {con['rows']} 个，乘数（per_unit）{con['summary']['multipliers'] or con['recent'][0]['per_unit']}")

    print("== 2. 定价：欧式与 QuantLib 互验、美式、债券、曲线")
    p = run("pricing", {"action": "price", "kind": "call", "S": 100, "K": 100, "T": 1, "r": 0.05, "q": 0, "sigma": 0.2,
                        "engine": "python"}, cwd, home)
    print(f"  欧式认购 {p['price']:.6f}（教科书值 10.450584），delta {p['greeks']['delta']:.6f}")
    am = run("pricing", {"action": "price", "kind": "put", "style": "american", "S": 100, "K": 100, "T": 1, "r": 0.05,
                         "sigma": 0.2, "engine": "python", "steps": 800}, cwd, home)
    print(f"  美式认沽（CRR 800 步）{am['price']:.4f}")
    b = run("pricing", {"action": "bond", "settlement": "2025-01-01", "maturity": "2030-01-01", "coupon": 0.05,
                        "frequency": 2, "price": 98.5}, cwd, home)
    print(f"  5 年期 5% 票息半年付息、净价 98.5 → 到期收益率 {b['ytm']:.4%}，修正久期 {b['modified_duration']:.2f}")
    c = run("pricing", {"action": "curve", "model": "nelson_siegel", "tenors": [2, 10],
                        "points": [[0.5, 0.02], [1, 0.022], [2, 0.025], [3, 0.028], [5, 0.032], [10, 0.035], [30, 0.036]]}, cwd, home)
    print(f"  Nelson-Siegel：参数 {[round(x, 5) for x in c['params']]}，rmse {c['rmse']:.2e}")

    print("== 3. 组合：股 / 债 / 金 三只 ETF 的风险平价走样本外（2014 起）")
    px = closes("cn_fund", ["510300.SH", "511010.SH", "518880.SH"], "2013-01-01", "2026-12-11", "ex/etf.parquet", cwd, home)
    ret = px.pct_change().dropna()
    ret.to_csv(w / "etf_ret.csv")
    for m in ("equal", "risk_parity"):
        o = run("portfolio", {"action": "backtest", "method": m, "file": "ex/etf_ret.csv", "rebalance": "Q",
                              "lookback": 252, "cost_bps": 10}, cwd, home)
        s = o["strategy"]
        print(f"  {m:13s} 年化 {s['annual_return']:.2%} 波动 {s['annual_volatility']:.2%} "
              f"夏普 {s['sharpe']:.2f} 最大回撤 {s['max_drawdown']:.1%}")
    o = run("portfolio", {"action": "optimize", "method": "risk_parity", "file": "ex/etf_ret.csv", "lookback": 756}, cwd, home)
    print("  最近 3 年的权重：", {k: round(v, 3) for k, v in o["weights"].items()},
          "（债券 ETF 波动最低，等风险贡献下权重最大——这是风险平价的性质，不是观点）")

    print("== 4. 波动率：沪深 300ETF 的 GARCH(1,1) 与 10% 目标波动")
    px = closes("cn_fund", ["510300.SH"], "2013-01-01", "2026-12-11", "ex/hs300.parquet", cwd, home)
    pd.DataFrame({"date": px.index, "ret": px["510300.SH"].pct_change()}).dropna().to_csv(w / "hs300_ret.csv", index=False)
    g = run("volatility", {"action": "garch", "file": "ex/hs300_ret.csv"}, cwd, home)
    print(f"  alpha {g['params']['alpha[1]']:.3f} beta {g['params']['beta[1]']:.3f} 持续性 {g['params']['persistence']:.3f} "
          f"无条件年化波动 {g['unconditional_vol_annual']:.1%}，半衰期 {g['half_life_periods']:.0f} 个交易日")
    tv = run("volatility", {"action": "target_vol", "file": "ex/hs300_ret.csv", "target": 0.10, "cap": 1.5}, cwd, home)
    print(f"  目标 10%：实际波动 {tv['realized_vol_strategy']:.1%}（未管理 {tv['realized_vol_unmanaged']:.1%}），"
          f"夏普 {tv['strategy']['sharpe']:.2f} 对 {tv['unmanaged']['sharpe']:.2f}")

    print("== 5. 协整配对：螺纹 / 热卷 / 铁矿（主力连续；头两年形成，之后两年交易）")
    px = closes("cn_future", ["RB.SHF", "HC.SHF", "I.DCE"], "2014-01-01", "2017-12-31", "ex/black.parquet", cwd, home).dropna()
    px.to_csv(w / "black_px.csv")
    pr = run("asset-pricing", {"action": "pairs", "file": "ex/black_px.csv", "basket": ["RB.SHF", "HC.SHF", "I.DCE"],
                               "formation": 504, "cost_bps": 2}, cwd, home)
    print(f"  形成窗上 p 值最小的一对：{pr['pair']['y']} / {pr['pair']['x']}，p = {pr['cointegration']['p_value']:.3f}"
          f"（> 0.05：这一窗里没有一对在 5% 水平上协整——工具如实报，不替你找显著）")

    print("== 6. 期权：数据现状与期权链（需要先 quantman data fetch-options）")
    st = run("options", {"action": "status"}, cwd, home)
    for f in st["files"]:
        print(f"  {f['file']:28s} {f['rows']:>8} 行  {f.get('range')}")
    if any(f.get("range") and f["range"][0] <= "20150209" for f in st["files"] if f["file"].endswith("SSE.parquet")):
        ch = run("options", {"action": "chain", "exchange": "SSE", "underlying": "510050", "start": "2024-01-02",
                             "end": "2024-12-31", "out": "ex/chain.parquet"}, cwd, home)
        print(f"  50ETF 期权链 2024：{ch['rows']} 行、{ch['contracts']} 份合约、{ch['iv_solved']:.1%} 的合约反解出隐含波动率；"
              f"平价隐含分红率中位数 {ch['forward']['parity']['implied_dividend_yield']['median']:.2%}")
        s = run("options", {"action": "strategy", "file": "ex/chain.parquet", "strategy": "covered_call", "target_dte": 30,
                            "min_dte": 7, "capital": 23000, "out": "ex/eq.csv"}, cwd, home)
        print(f"  2024 年备兑开券：总收益 {s['metrics']['total_return']:.2%}，最大回撤 {s['metrics']['max_drawdown']:.1%}"
              f"（持有 50ETF：{s['buy_hold_underlying']['total_return']:.2%} / {s['buy_hold_underlying']['max_drawdown']:.1%}）")
    print("全部例子跑完。中间文件在", cwd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
