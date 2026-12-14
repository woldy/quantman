"""证据封存与校验的对赌用例：通过时封存、改了 / 缺了 / 数据变过逐个点名、没封存如实说；接口与命令行。零 token。"""
from __future__ import annotations

import json
from pathlib import Path

from quantman import evidence as E
from quantman.cli import _record_verdict, main


def _ws(root: Path) -> tuple[Path, Path]:
    ws = root / "research" / "20260101-000000-ev"
    (ws / "work" / "finhack_runs").mkdir(parents=True)
    (ws / "artifacts").mkdir()
    (ws / "work" / "x.py").write_text("print('ic')\n", encoding="utf-8")
    (ws / "work" / "x.json").write_text('{"ic": 0.05}\n', encoding="utf-8")
    (ws / "artifacts" / "report.md").write_text("# 研报\n\n## 结论先行\n\n1. IC 0.05。\n", encoding="utf-8")
    (ws / "work" / "finhack_runs" / "r.json").write_text(json.dumps({"saved_result": str(ws / "work" / "finhack_runs" / "out.pkl")}),
                                                          encoding="utf-8")
    (ws / "work" / "finhack_runs" / "out.pkl").write_bytes(b"PKL" * 100)
    (ws / "attestations.json").write_text(json.dumps({"lookahead": "x", "survivorship": "y", "rule_mode": "z",
                                                      "evidence": [{"script": "work/x.py", "result": "work/x.json"}, "../../etc/passwd"]}),
                                           encoding="utf-8")
    data = root / "data" / "hub" / "daily.parquet"        # 工作区之外的数据中枢文件（路径含 /data/）
    data.parent.mkdir(parents=True)
    data.write_bytes(b"D" * 1000)
    (ws / "work" / "stream.jsonl").write_text(json.dumps(
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "QuantMarketData",
                                                       "input": {"action": "kline", "path": str(data)}}]}}) + "\n", encoding="utf-8")
    return ws, data


def test_snapshot_covers_evidence_reports_results_and_data(tmp_path):
    ws, data = _ws(tmp_path)
    snap = E.snapshot(ws)
    assert set(snap["files"]) == {"work/x.py", "work/x.json", "artifacts/report.md", "work/finhack_runs/out.pkl"}, "越界的登记不收"
    assert all(f["path"] == rel and len(f["sha256"]) == 64 for rel, f in snap["files"].items())
    assert [d["path"] for d in snap["data"]] == [str(data)] and "sha256" in snap["data"][0]


def test_seal_then_detect_tamper_missing_and_data_change(tmp_path):
    ws, data = _ws(tmp_path)
    assert E.verify(ws)["unsealed"] is True and "没有封存" in E.verify(ws)["detail"]
    E.seal(ws)
    res = E.verify(ws)
    assert res["ok"] and res["checked"] == 4 and res["changed"] == [] and res["missing"] == []
    assert "证据与封存时一致" in E.render(res)
    (ws / "artifacts" / "report.md").write_text("# 研报\n\n## 结论先行\n\n1. IC 0.5。（改过）\n", encoding="utf-8")
    (ws / "work" / "x.json").unlink()
    data.write_bytes(b"D" * 1001)
    res = E.verify(ws)
    assert not res["ok"]
    assert [x["file"] for x in res["changed"]] == ["artifacts/report.md"] and res["missing"] == ["work/x.json"]
    assert [x["path"] for x in res["data_changed"]] == [str(data)]
    text = E.render(res)
    assert text.startswith("[✗]") and "改过：artifacts/report.md" in text and "缺失：work/x.json" in text and "数据变过" in text
    (ws / "notes").mkdir()
    (ws / "notes" / "extra.md").write_text("事后补的笔记\n", encoding="utf-8")
    (ws / "attestations.json").write_text((ws / "attestations.json").read_text(encoding="utf-8").replace(
        '"evidence": [', '"evidence": [{"result": "notes/extra.md"}, '), encoding="utf-8")
    res2 = E.verify(ws)
    assert "notes/extra.md" in res2["new_files"], "封存后新登记的文件要列出来，但不改变裁决"


def test_verdict_pass_seals_but_fail_does_not(tmp_path):
    ws, _ = _ws(tmp_path)
    _record_verdict(ws, 1, "[✗] 声明齐全 缺")
    rec = json.loads((ws / "work" / "verdict.json").read_text(encoding="utf-8"))
    assert rec["verdict"] == "fail" and "seal" not in rec
    _record_verdict(ws, 0, "[✓] 声明齐全 三项声明齐全")
    rec = json.loads((ws / "work" / "verdict.json").read_text(encoding="utf-8"))
    assert rec["verdict"] == "pass" and set(rec["seal"]["files"]) >= {"artifacts/report.md", "work/x.json"}
    assert E.verify(ws)["ok"] is True


def test_gate_cli_verify_and_seal(tmp_path, capsys):
    ws, _ = _ws(tmp_path)
    assert main(["gate", "verify", str(ws)]) == 2, "没封存：退出码 2"
    assert main(["gate", "seal", str(ws), "--json"]) == 0
    assert main(["gate", "verify", str(ws)]) == 0
    (ws / "work" / "x.py").write_text("print('changed')\n", encoding="utf-8")
    capsys.readouterr()
    assert main(["gate", "verify", str(ws)]) == 1
    assert "改过：work/x.py" in capsys.readouterr().out
    assert main(["gate"]) == 2
