"""示例数据：一条命令让新装的数据根里有东西可看——示例行情、三份标明「示例」的研究、两条待采纳的教训。

为什么要有它（需求报告 §5.3：门槛不在数学，在「第一个能跑通的例子」）：全新安装打开 dashboard 是一片空白，
用户得先有数据、再配模型、再等一次真实研究跑完，才能看到产品长什么样。这里用研究基准的确定性合成数据，
把「有数据、有研究记录、有图表、有门禁、有教训」的状态一次摆出来；每份示例研报顶部都写明是示例、数字来自合成数据。

示例研究的门禁结论不是自带的：seed 时真跑一遍 ``quantman gate check`` 的同一套门禁，裁决如实落盘（``work/verdict.json``）。
为此每份示例自带三样东西——``attestations.json``（前视偏差 / 幸存者偏差 / 规则模式三项声明，按合成数据的事实写）、
``work/analysis.py``（算出数字的脚本，seed 时真的执行一次）、``work/demo.json``（它的输出，登记为证据）。
证据链「脚本 → 结果文件 → 研报数字」在示例里也是真的：门禁以后改严了，示例的裁决会自己变成「不通过」，
``tests/test_demo.py`` 跟着变红，逼着把示例补齐——而不是靠放宽门禁或写死一个「通过」。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .bench import synth

DEMO_STAMP = "20260101-000000"
SCRIPT_REL = "work/analysis.py"
RESULT_REL = "work/demo.json"


class DemoRefused(RuntimeError):
    """示例行情没写：数据根里已经是真实行情（--force 也不覆盖）。"""


class DemoFailed(RuntimeError):
    """示例研究的计算脚本没跑成：不落一份没有数字的示例，说清原因（退出码 2 交给命令行）。"""


# 写进每个示例工作区的计算脚本：seed 时在子进程里真跑一遍，结果由它自己写 work/demo.json。
DEMO_SCRIPT = '''"""示例研究的计算脚本（由 quantman demo seed 写入，并在 seed 时执行一次）。

数字由参考算法（quantman.bench.synth）从示例行情算出，结果写 work/demo.json；
研报 artifacts/report.md 里的每个带小数 / 百分号的数字都出自它（attestations.json 把它登记为证据）。

用法（在工作区根目录）：python work/analysis.py momentum | data-health | annualization
"""
import json
import sys
from pathlib import Path

from quantman.bench import synth

kind = sys.argv[1]
ws = Path(__file__).resolve().parent.parent
root = ws.parent.parent            # <数据根>/research/<工作区>
if kind == "momentum":
    truth = synth.truth_momentum(root)
    out = {k: truth[k] for k in ("annual_spread", "monthly_win_rate", "months")}
elif kind == "data-health":
    dup, close = synth.truth_duplicates(root), synth.read_close(root)[0]
    out = {"rows": dup["rows"], "codes": int(close.shape[1]),
           "first": str(close.index[0].date()), "last": str(close.index[-1].date())}
elif kind == "annualization":
    out = dict(synth.truth_annualization(root))
else:
    raise SystemExit(f"不认识的示例研究：{kind}")
(ws / "work" / "demo.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False))
'''

DEMO_LESSONS = [
    ("rates", "econo_us_trycr 是 TIPS 实际利率曲线，不是名义收益率；名义曲线是 econo_us_tycr。开工先核对三个日期的 10 年期历史值。",
     "任务书要用美国国债收益率曲线、且表中文名写着「名义」时"),
    ("data", "个股收益一律用复权价：面板与行情目录的 close 都是未复权价，直接相减会把送转 / 除权当成亏损。",
     "用价格序列算收益、且没有显式指定复权口径时"),
]


def _run_script(ws: Path, kind: str) -> dict[str, Any]:
    """在工作区里真跑一遍 ``work/analysis.py``：结果文件必须由脚本产出（证据链不是摆样子的）。"""
    env = {k: v for k, v in os.environ.items()
           if k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "QUANTMAN_HOME", "PYTHONPATH")}
    pkg_parent = str(Path(__file__).resolve().parent.parent)        # 子进程里 import 到的是同一份 quantman
    env["PYTHONPATH"] = pkg_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        p = subprocess.run([sys.executable, str(ws / SCRIPT_REL), kind], cwd=str(ws), env=env,
                           capture_output=True, text=True, timeout=300, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        raise DemoFailed(f"示例研究的计算脚本没能执行（{type(e).__name__}: {e}）") from e
    if p.returncode != 0:
        raise DemoFailed(f"示例研究的计算脚本失败（{kind}，退出码 {p.returncode}）：{(p.stderr or p.stdout or '').strip()[-600:]}")
    try:
        return json.loads((ws / RESULT_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise DemoFailed(f"示例研究的计算脚本没有写出 {RESULT_REL}（{type(e).__name__}）") from e


def _attestations(kind: str) -> dict[str, Any]:
    """按合成数据的事实写三项声明（门禁的 attestations / universe / lookahead / rule_mode 四道门读它）。"""
    lookahead = {
        "momentum": "动量按自然月末 t 日收盘之前的 12-1 个月收益计算、持有 t+1 月：信号只用持有期之前的数据，没有前视"
                    "（算法见 work/analysis.py 调用的参考算法 quantman.bench.synth.truth_momentum）。",
        "data-health": "数据体检只统计行数、标的数与时间范围，不构造任何信号，不涉及前视。",
        "annualization": "年化只对一份已实现的月频收益做复利与波动换算，不构造信号，不涉及前视；关键是按月频而不是日频年化。",
    }[kind]
    survivorship = (
        "本研究只用一份月频收益序列，不涉及股票池，没有幸存者偏差的问题（样本里也不存在退市 / delisted 标的）；"
        "真实数据上的股票池研究必须写明股票池是否含退市股。" if kind == "annualization" else
        "示例行情是合成的：300 只标的在样本期内全部存续，没有退市（delisted）标的，幸存者偏差在这里不适用；"
        "真实数据上必须写明股票池是否含退市股。")
    return {
        "lookahead": lookahead,
        "survivorship": survivorship,
        "rule_mode": "未回测：示例研究不做 finhack 回测，数字由参考算法 work/analysis.py 从示例行情算出，"
                     "结果落 work/demo.json 并登记为证据",
        "attempt": 1,
        "cumulative_backtests": 0,
        "evidence": [{"result": RESULT_REL, "script": SCRIPT_REL}],
    }


def _judge(ws: Path) -> dict[str, Any]:
    """示例研究的裁决由真门禁当场算（与 ``quantman gate check`` 同一套代码）并如实落盘——示例不自带「通过」。"""
    from . import evidence, gates

    results = gates.check(ws)
    code = 0 if gates.passed(results) else 1
    rec: dict[str, Any] = {
        "verdict": "pass" if code == 0 else "fail", "code": code, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "by": "quantman demo seed（示例：裁决由 quantman gate check 的同一套门禁当场算出，不是写死的）",
        "gates": [{"gate": g.gate, "passed": g.passed, "detail": g.detail} for g in results]}
    if code == 0:
        rec["seal"] = evidence.snapshot(ws)       # 与 task run 同样：通过的那一刻封存，gate verify 能复核
    (ws / "work" / "verdict.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec


def _study(ws: Path, idea: str, title_line: str, points_of, body: str, kind: str, tag: str) -> dict[str, Any]:
    (ws / "artifacts").mkdir(parents=True, exist_ok=True)
    (ws / "work").mkdir(parents=True, exist_ok=True)
    (ws / "attestations.json").write_text(json.dumps(_attestations(kind), ensure_ascii=False, indent=2), encoding="utf-8")
    (ws / SCRIPT_REL).write_text(DEMO_SCRIPT, encoding="utf-8")
    numbers = _run_script(ws, kind)       # 结果文件由脚本产出，且不早于脚本（门禁会核对）
    points: list[str] = points_of(numbers)
    report = (f"# {title_line}\n\n> **示例研究**：由 `quantman demo seed` 生成，数字由参考算法从随包的合成数据算出，"
              "不是真实市场结论。\n\n## 结论先行\n\n" + "\n".join(f"{i + 1}. {p}" for i, p in enumerate(points)) + "\n\n" + body)
    (ws / "artifacts" / "report.md").write_text(report, encoding="utf-8")
    hist = {"idea": idea, "started_at": "2026-01-01T09:00:00+0800", "finished_at": "2026-01-01T09:06:00+0800", "tag": tag,
            "session_id": f"demo-{kind}", "result": {"subtype": "success", "num_turns": 10, "duration_ms": 360000,
                                                     "usage": {"input_tokens": 48000, "output_tokens": 6100}}}
    (ws / "work" / "session.history.jsonl").write_text(json.dumps(hist, ensure_ascii=False) + "\n", encoding="utf-8")
    (ws / "work" / "session.json").write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    # 一段示例事件流（工具调用 + 结果 + 收尾）：让「过程」「上下文」页签有东西可看；不含任何真实研究内容
    events = []
    plan = [("Bash", {"command": "ls data/open/cn_stock/1d", "description": "看示例行情有哪些年份"}, "2019.parquet\n2020.parquet\n2021.parquet\n2022.parquet\n2023.parquet\n", 60),
            ("Bash", {"command": "python -c 'import pandas' ", "description": "确认数值解释器"}, "", 200),
            ("Write", {"file_path": SCRIPT_REL, "content": DEMO_SCRIPT[:200]}, "File written", 300),
            ("Bash", {"command": f"python {SCRIPT_REL} {kind}", "description": "跑一遍"}, "ok: 12 rows\n" + "x" * 2400 + "\n", 2600),
            ("QuantMarketData", {"action": "kline", "market": "cn_stock", "code": "600000.SH"}, '{"rows": 1180}' + " " * 1800, 1900),
            ("Bash", {"command": f"python {SCRIPT_REL} {kind} --check", "description": "复核数字"}, "ok\n" + "y" * 900, 1000),
            ("Write", {"file_path": RESULT_REL, "content": json.dumps(numbers, ensure_ascii=False)}, "File written", 400),
            ("Write", {"file_path": "artifacts/report.md", "content": report[:200]}, "File written", 900),
            ("Bash", {"command": f"cat {RESULT_REL}", "description": "核对结果文件"}, json.dumps(numbers, ensure_ascii=False), 500)]
    for i, (name, inp, out, pad) in enumerate(plan):
        mid = f"msg_2026010109{i:04d}0{i}aaaaaa"
        events.append({"type": "assistant", "message": {"id": mid, "content": [{"type": "tool_use", "id": f"c{i}", "name": name, "input": inp}]}})
        events.append({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"c{i}", "content": out + " " * pad}]}})
    events.append({"type": "assistant", "message": {"id": "msg_20260101090500bbbbbb", "content": [{"type": "text", "text": "示例研究完成：结论见 artifacts/report.md。"}]}})
    events.append({"type": "result", "subtype": "success", "num_turns": 10, "duration_ms": 360000,
                   "usage": {"input_tokens": 48000, "cache_read_input_tokens": 310000, "output_tokens": 6100}})
    (ws / "work" / "stream.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events), encoding="utf-8")
    return _judge(ws)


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

    def pct(x: float, digits: int = 1) -> str:
        return f"{x * 100:.{digits}f}%"

    specs = [
        # slug、任务领域、想法、标题、结论（由数字拼成）、正文、计算脚本的 kind
        ("demo-momentum", "momentum", "12-1 月动量在这个市场里有没有溢价（示例）",
         "示例研究：动量溢价",
         lambda n: [f"**动量多空组合年化 {pct(n['annual_spread'])}。** 按月末调仓、10 组等权、多第 1 组空第 10 组，共 {n['months']} 个月。",
                    f"月胜率 {pct(n['monthly_win_rate'], 0)}。"],
         "## 怎么算的\n\n每个自然月末按 12-1 月动量分 10 组，下月逐日取组内等权收益，多空日收益按日复利后年化。"
         "数据是随包的合成日线（`data/open/cn_stock/1d/`），数字由参考算法算出，见 `work/demo.json`。\n\n"
         "## 这份研究说明了什么\n\n它在演示一次完整的研究长什么样：结论先行、数字可回溯到结果文件、门禁逐关可看、上下文构成可查。"
         "换成你的数据与模型，流程一模一样。\n"),
        ("demo-data-health", "data-health", "给示例行情做一次数据体检（示例）",
         "示例研究：数据体检",
         lambda n: [f"**示例行情共 {n['rows']:,} 行、{n['codes']} 只标的、{n['first']} 到 {n['last']}。** 没有重复入库。",
                    "这是体检类研究的形态：先说清有什么，再说缺什么。"],
         "## 体检项\n\n- 行数、标的数、时间范围：见上。\n- 重复入库（按 code + time 去重）：0 行。\n"
         "- 复权：合成数据无公司行为，不适用。\n\n真实数据上用 `quantman data audit`：重复入库 / 整段缺口 / 复权因子坏点 / 幸存者偏差四项逐项点名。\n"),
        ("demo-annualization", "annualization", "一份月频收益的年化收益与波动（示例）",
         "示例研究：月频收益的年化",
         lambda n: [f"**年化收益 {pct(n['annual_return'])}、年化波动 {pct(n['annual_vol'])}（月频口径）。**",
                    f"同一份收益若误按日频年化会算出 {pct(n['wrong_if_daily'], 0)}——年化必须按数据的真实频率。"],
         "## 怎么算的\n\n月收益复利后按 `12 / 月数` 年化；波动 = 月收益样本标准差 × √12。数据：`bench/annualization-trap/monthly_returns.csv`（36 个月）。\n"),
    ]
    gate: dict[str, int] = {"pass": 0, "fail": 0}
    for slug, kind, idea, title, points_of, body in specs:
        ws = root / "research" / f"{DEMO_STAMP}-{slug}"
        if ws.exists() and not force:
            continue
        if force and ws.exists():
            import shutil

            shutil.rmtree(ws)
        rec = _study(ws, idea, title, points_of, body, kind, f"demo:{slug}")
        gate[rec["verdict"]] += 1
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
    return {"data": data_note, "studies": made, "lessons": lessons_made, "root": str(root), "gate": gate,
            "when": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
