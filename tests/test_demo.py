"""示例数据的对赌用例：幂等、研究记录 / 教训库读得到、示例研报必须标明是示例、数字与参考真值一致。"""
from __future__ import annotations

import json

from quantman import demo
from quantman import lessons as L
from quantman import runs as R
from quantman.bench import synth
from quantman.cli import main


def test_demo_seed_is_idempotent_and_honest(tmp_path, capsys):
    res = demo.seed(tmp_path)
    assert res["studies"] == ["demo-momentum", "demo-data-health", "demo-annualization"] and res["lessons"] == 2
    again = demo.seed(tmp_path)
    assert again["studies"] == [] and again["lessons"] == 0 and again["data"] == "已存在，未动", "已有示例不动别人的"
    runs = {r["slug"]: r for r in R.runs(limit=50, root=tmp_path)["runs"]}
    assert set(runs) == {f"20260101-000000-{s}" for s in res["studies"]}
    for slug, r in runs.items():
        txt = (tmp_path / "research" / slug / "artifacts" / "report.md").read_text(encoding="utf-8")
        assert "示例研究" in txt[:200] and "合成数据" in txt[:260], "示例研报开头必须标明是示例、数字来自合成数据"
        assert r["has_report"] and r["headline"], "dashboard 的头条结论要能解析出来"
        v = (tmp_path / "research" / slug / "work" / "verdict.json").read_text(encoding="utf-8")
        assert "示例占位" in v, "示例不冒充真实门禁裁决"
    truth = synth.truth_momentum(tmp_path)
    m = runs["20260101-000000-demo-momentum"]
    assert f"{truth['annual_spread'] * 100:.1f}%" in m["headline"], "研报里的数字 = 参考算法算出来的数"
    assert {x.status for x in L.list_lessons(tmp_path)} == {"proposed"}, "示例教训只是待采纳，不自动生效"
    capsys.readouterr()
    assert main(["demo", "seed", "--home", str(tmp_path), "--force", "--json"]) == 0
    assert set(json.loads(capsys.readouterr().out)["studies"]) == set(res["studies"]), "--force 重建示例"
    assert main(["demo", "--home", str(tmp_path)]) == 2
