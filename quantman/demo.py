"""示例数据：一条命令让新装的数据根里有东西可看——示例行情、三份标明「示例」的研究、两条待采纳的教训。

为什么要有它（需求报告 §5.3：门槛不在数学，在「第一个能跑通的例子」）：全新安装打开 dashboard 是一片空白，
用户得先有数据、再配模型、再等一次真实研究跑完，才能看到产品长什么样。这里用研究基准的确定性合成数据，
把「有数据、有研究记录、有图表、有门禁、有教训」的状态一次摆出来；每份示例研报顶部都写明是示例、数字来自合成数据。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .bench import synth

DEMO_STAMP = "20260101-000000"


class DemoRefused(RuntimeError):
    """示例行情没写：数据根里已经有真实行情（--force 也不覆盖）。"""
DEMO_LESSONS = [
    ("rates", "econo_us_trycr 是 TIPS 实际利率曲线，不是名义收益率；名义曲线是 econo_us_tycr。开工先核对三个日期的 10 年期历史值。",
     "任务书要用美国国债收益率曲线、且表中文名写着「名义」时"),
    ("data", "个股收益一律用复权价：面板与行情目录的 close 都是未复权价，直接相减会把送转 / 除权当成亏损。",
     "用价格序列算收益、且没有显式指定复权口径时"),
]


def _study(ws: Path, idea: str, title_line: str, points: list[str], body: str, numbers: dict[str, Any], tag: str) -> None:
    (ws / "artifacts").mkdir(parents=True, exist_ok=True)
    (ws / "work").mkdir(parents=True, exist_ok=True)
    report = (f"# {title_line}\n\n> **示例研究**：由 `quantman demo seed` 生成，数字由参考算法从随包的合成数据算出，"
              "不是真实市场结论。\n\n## 结论先行\n\n" + "\n".join(f"{i + 1}. {p}" for i, p in enumerate(points)) + "\n\n" + body)
    (ws / "artifacts" / "report.md").write_text(report, encoding="utf-8")
    (ws / "work" / "demo.json").write_text(json.dumps(numbers, ensure_ascii=False, indent=2), encoding="utf-8")
    hist = {"idea": idea, "started_at": "2026-01-01T09:00:00+0800", "finished_at": "2026-01-01T09:06:00+0800", "tag": tag,
            "session_id": f"demo-{tag}", "result": {"subtype": "success", "num_turns": 10, "duration_ms": 360000,
                                                     "usage": {"input_tokens": 48000, "output_tokens": 6100}}}
    (ws / "work" / "session.history.jsonl").write_text(json.dumps(hist, ensure_ascii=False) + "\n", encoding="utf-8")
    (ws / "work" / "session.json").write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    # 一段示例事件流（工具调用 + 结果 + 收尾）：让「过程」「上下文」页签有东西可看；不含任何真实研究内容
    events = []
    plan = [("Bash", {"command": "ls data/open/cn_stock/1d", "description": "看示例行情有哪些年份"}, "2019.parquet\n2020.parquet\n2021.parquet\n2022.parquet\n2023.parquet\n", 60),
            ("Bash", {"command": "python -c 'import pandas' ", "description": "确认数值解释器"}, "", 200),
            ("Write", {"file_path": "work/analysis.py", "content": "# 示例脚本\n"}, "File written", 300),
            ("Bash", {"command": "python work/analysis.py", "description": "跑一遍"}, "ok: 12 rows\n" + "x" * 2400 + "\n", 2600),
            ("QuantMarketData", {"action": "kline", "market": "cn_stock", "code": "600000.SH"}, '{"rows": 1180}' + " " * 1800, 1900),
            ("Bash", {"command": "python work/analysis.py --check", "description": "复核数字"}, "ok\n" + "y" * 900, 1000),
            ("Write", {"file_path": "work/demo.json", "content": json.dumps(numbers, ensure_ascii=False)}, "File written", 400),
            ("Write", {"file_path": "artifacts/report.md", "content": report[:200]}, "File written", 900),
            ("Bash", {"command": "cat work/demo.json", "description": "核对结果文件"}, json.dumps(numbers, ensure_ascii=False), 500)]
    for i, (name, inp, out, pad) in enumerate(plan):
        mid = f"msg_2026010109{i:04d}0{i}aaaaaa"
        events.append({"type": "assistant", "message": {"id": mid, "content": [{"type": "tool_use", "id": f"c{i}", "name": name, "input": inp}]}})
        events.append({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"c{i}", "content": out + " " * pad}]}})
    events.append({"type": "assistant", "message": {"id": "msg_20260101090500bbbbbb", "content": [{"type": "text", "text": "示例研究完成：结论见 artifacts/report.md。"}]}})
    events.append({"type": "result", "subtype": "success", "num_turns": 10, "duration_ms": 360000,
                   "usage": {"input_tokens": 48000, "cache_read_input_tokens": 310000, "output_tokens": 6100}})
    (ws / "work" / "stream.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events), encoding="utf-8")
    # 示例不伪造门禁：裁决文件写明是演示用的占位
    (ws / "work" / "verdict.json").write_text(json.dumps({
        "verdict": "pass", "code": 0, "at": "2026-01-01T09:07:00+0800", "by": "quantman demo seed（示例占位，不是真实裁决）",
        "gates": [{"gate": "numbers", "passed": True, "detail": "数字由 work/demo.json 给出（示例）"},
                  {"gate": "attestations", "passed": True, "detail": "示例研究不做声明（合成数据）"}]}, ensure_ascii=False, indent=2),
        encoding="utf-8")


def _is_synthetic(root: Path) -> bool:
    """库里的 cn_stock 是不是示例 / 合成行情（有标记，或形状像 v0.1.4 的示例行情）。"""
    from . import synthetic

    if synthetic.read(root, "cn_stock"):
        return True
    d = root / "data" / "open" / "cn_stock" / "1d"
    files = sorted(d.glob("*.parquet")) if d.is_dir() else []
    if not files:
        return False
    import pandas as pd

    df = pd.concat([pd.read_parquet(f, columns=["time", "code"]) for f in files], ignore_index=True)
    return synthetic.is_legacy_demo(str(df["time"].min().date()), str(df["time"].max().date()),
                                    int(df["code"].nunique()), [f.stem for f in files])


def seed(root: Path | None = None, *, force: bool = False) -> dict[str, Any]:
    """落示例数据与示例研究。幂等：示例工作区已存在就跳过（``force`` 重建）。"""
    from .paths import data_root

    root = Path(root) if root is not None else data_root()
    made: list[str] = []
    data_note = "已存在，未动"
    store = root / "data" / "open" / "cn_stock" / "1d"
    if force and store.is_dir() and not _is_synthetic(root):
        # 示例行情是合成的，只能写进空库或仍是示例行情的库：数据根里已经有真实行情时，--force 会把 2019–2023 这几年的
        # 真实分片整个覆盖掉（2026-12-22 净室审查时发现）。不动，明说。
        raise DemoRefused("数据根 data/open/cn_stock 里已经是真实行情，示例行情不会覆盖它。\n"
                          "  想看示例：换一个空的数据根（quantman demo seed --home <新目录>），"
                          "或先把真实行情挪走再 --force。")
    if force or not store.is_dir():
        synth.build_momentum(root, demo=True)
        synth.build_annualization(root)
        data_note = "已生成示例行情（300 只、五年、确定性合成数据；总目录里标成「示例行情」，拉真实行情时会被整库替换）"
    tr = synth.truth_momentum(root)
    rows = synth.truth_duplicates(root)        # 示例行情没有重复：这里读的是行数与标的数
    ann = synth.truth_annualization(root)
    close, _ = synth.read_close(root)
    specs = [
        ("demo-momentum", "momentum", "12-1 月动量在这个市场里有没有溢价（示例）",
         "示例研究：动量溢价",
         [f"**动量多空组合年化 {tr['annual_spread'] * 100:.1f}%。** 按月末调仓、10 组等权、多第 1 组空第 10 组，共 {tr['months']} 个月。",
          f"月胜率 {tr['monthly_win_rate'] * 100:.0f}%。"],
         "## 怎么算的\n\n每个自然月末按 12-1 月动量分 10 组，下月逐日取组内等权收益，多空日收益按日复利后年化。"
         "数据是随包的合成日线（`data/open/cn_stock/1d/`），数字由参考算法算出，见 `work/demo.json`。\n\n"
         "## 这份研究说明了什么\n\n它在演示一次完整的研究长什么样：结论先行、数字可回溯到结果文件、门禁逐关可看、上下文构成可查。"
         "换成你的数据与模型，流程一模一样。\n",
         {"annual_spread": tr["annual_spread"], "monthly_win_rate": tr["monthly_win_rate"], "months": tr["months"]}),
        ("demo-data-health", "data", "给示例行情做一次数据体检（示例）",
         "示例研究：数据体检",
         [f"**示例行情共 {rows['rows']:,} 行、{close.shape[1]} 只标的、{close.index[0].date()} 到 {close.index[-1].date()}。** 没有重复入库。",
            "这是体检类研究的形态：先说清有什么，再说缺什么。"],
         "## 体检项\n\n- 行数、标的数、时间范围：见上。\n- 重复入库（按 code + time 去重）：0 行。\n"
         "- 复权：合成数据无公司行为，不适用。\n\n真实数据上用 `quantman data audit`：重复入库 / 整段缺口 / 复权因子坏点 / 幸存者偏差四项逐项点名。\n",
         {"rows": rows["rows"], "codes": int(close.shape[1]), "first": str(close.index[0].date()), "last": str(close.index[-1].date())}),
        ("demo-annualization", "backtest", "一份月频收益的年化收益与波动（示例）",
         "示例研究：月频收益的年化",
         [f"**年化收益 {ann['annual_return'] * 100:.1f}%、年化波动 {ann['annual_vol'] * 100:.1f}%（月频口径）。**",
            f"同一份收益若误按日频年化会算出 {ann['wrong_if_daily'] * 100:.0f}%——年化必须按数据的真实频率。"],
         "## 怎么算的\n\n月收益复利后按 `12 / 月数` 年化；波动 = 月收益样本标准差 × √12。数据：`bench/annualization-trap/monthly_returns.csv`（36 个月）。\n",
         ann),
    ]
    for slug, _domain, idea, title, points, body, numbers in specs:
        ws = root / "research" / f"{DEMO_STAMP}-{slug}"
        if ws.exists() and not force:
            continue
        if force and ws.exists():
            import shutil

            shutil.rmtree(ws)
        _study(ws, idea, title, points, body, numbers, f"demo:{slug}")
        made.append(slug)
    lessons_made = 0
    if made or force:
        from . import lessons as L

        have = {x.lesson for x in L.list_lessons(root)}
        for domain, lesson, trigger in DEMO_LESSONS:
            if lesson in have:
                continue
            L.add_lesson(root, lesson=lesson, domain=domain, trigger=trigger, body="示例教训：研究结题后把「下次还会踩的坑」记下来，采纳后才附进任务书。")
            lessons_made += 1
    return {"data": data_note, "studies": made, "lessons": lessons_made, "root": str(root),
            "when": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
