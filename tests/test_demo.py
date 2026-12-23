"""示例数据的对赌用例：幂等、研究记录 / 教训库读得到、示例研报必须标明是示例、数字与参考真值一致、门禁结论自洽。"""
from __future__ import annotations

import json

from quantman import demo, gates
from quantman import lessons as L
from quantman import runs as R
from quantman.bench import synth
from quantman.cli import main

DEMO_SLUGS = ("demo-momentum", "demo-data-health", "demo-annualization")


def test_demo_seed_is_idempotent_and_honest(tmp_path, capsys):
    res = demo.seed(tmp_path)
    assert res["studies"] == list(DEMO_SLUGS) and res["lessons"] == 2
    assert res["gate"] == {"pass": 3, "fail": 0}, "裁决如实统计：三份示例都真的过了门禁"
    again = demo.seed(tmp_path)
    assert again["studies"] == [] and again["lessons"] == 0 and again["data"] == "已存在，未动", "已有示例不动别人的"
    runs = {r["slug"]: r for r in R.runs(limit=50, root=tmp_path)["runs"]}
    assert set(runs) == {f"20260101-000000-{s}" for s in res["studies"]}
    for slug, r in runs.items():
        txt = (tmp_path / "research" / slug / "artifacts" / "report.md").read_text(encoding="utf-8")
        assert "示例研究" in txt[:200] and "合成数据" in txt[:260], "示例研报开头必须标明是示例、数字来自合成数据"
        assert r["has_report"] and r["headline"], "dashboard 的头条结论要能解析出来"
        v = json.loads((tmp_path / "research" / slug / "work" / "verdict.json").read_text(encoding="utf-8"))
        assert v["verdict"] == "pass" and "示例" in v["by"], "裁决由真门禁当场算出、如实落盘，并标明这份研究是示例"
    truth = synth.truth_momentum(tmp_path)
    m = runs["20260101-000000-demo-momentum"]
    assert f"{truth['annual_spread'] * 100:.1f}%" in m["headline"], "研报里的数字 = 参考算法算出来的数"
    assert {x.status for x in L.list_lessons(tmp_path)} == {"proposed"}, "示例教训只是待采纳，不自动生效"
    capsys.readouterr()
    assert main(["demo", "seed", "--home", str(tmp_path), "--force", "--json"]) == 0
    assert set(json.loads(capsys.readouterr().out)["studies"]) == set(res["studies"]), "--force 重建示例"
    assert main(["demo"]) == 2, "不带子命令：打印用法"


def test_demo_studies_really_pass_the_gate_they_claim_to_pass(tmp_path, capsys):
    """2026-12-22 净室实测（D6-01）：sessions 里三份示例显示「通过」，现场 quantman gate check 三份都是「不通过」
    （缺 lookahead 声明、数字找不到来源）。示例的声明、证据与裁决必须自洽：裁决由同一套门禁当场算，不是写死的「通过」。
    门禁以后改严了这里先变红——要补的是示例的声明与证据，不是放宽门禁。"""
    demo.seed(tmp_path)
    for slug in DEMO_SLUGS:
        ws = tmp_path / "research" / f"20260101-000000-{slug}"
        assert main(["gate", "check", str(ws)]) == 0, slug
        out = capsys.readouterr().out
        assert "[✗]" not in out and "门禁结论：通过" in out
        assert main(["gate", "verify", str(ws)]) == 0, "通过的那一刻封存过：verify 一致"
        capsys.readouterr()
        rec = json.loads((ws / "work" / "verdict.json").read_text(encoding="utf-8"))
        assert {g["gate"] for g in rec["gates"]} == {"attestations", "rule_mode", "universe", "lookahead", "numbers"}
        att = json.loads((ws / "attestations.json").read_text(encoding="utf-8"))
        assert {e["result"] for e in att["evidence"]} == {"work/demo.json"}
        assert att["evidence"][0]["script"] == "work/analysis.py" and (ws / "work" / "analysis.py").is_file()
    # 对赌：拿掉声明，同一套门禁必须判不通过——示例的「通过」靠的是自带的声明与证据
    ws = tmp_path / "research" / "20260101-000000-demo-momentum"
    (ws / "attestations.json").unlink()
    assert main(["gate", "check", str(ws)]) == 1 and not gates.passed(gates.check(ws))
    # 对赌：研报里多写一个追不到来源的数字，数字门必须拦
    ws = tmp_path / "research" / "20260101-000000-demo-annualization"
    report = ws / "artifacts" / "report.md"
    report.write_text(report.read_text(encoding="utf-8") + "\n夏普比率 3.7。\n", encoding="utf-8")
    assert main(["gate", "check", str(ws)]) == 1 and "report.md: 3.7" in capsys.readouterr().out
