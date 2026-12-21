"""敏感信息的出口卫生：给人看的面只给指纹，归档导出默认不带密钥文件。

2026-12-21（全面测试·敏感信息班）金丝雀实测：``api_key`` 字段的掩码是好的，漏的是两类「没被当成密钥的密钥」——
端点地址里嵌的口令 / 查询参数（设置页接口、端点池、``model show`` / ``model test`` / ``doctor`` 整段显示），以及
``quantman archive export`` 默认把工作区的 ``secrets.yaml`` 打进包里、清单里还列着它的文件名。
"""
from __future__ import annotations

import json
import tarfile
from pathlib import Path

URL_PW = "URLPW-canary-5d4c3b2a1f0e9d8c"
CFG_HEAD = "engines:\n  helmopc:\n    provider: openai_compat\n"


def test_mask_url_fingerprints_password_embedded_in_address():
    from quantman.llm import mask_url

    shown = mask_url(f"https://gwuser:{URL_PW}@llm.example.internal:8443/v1?api-version=2024")
    assert URL_PW not in shown
    assert shown.startswith("https://gwuser:") and shown.endswith("@llm.example.internal:8443/v1?api-version=2024")


def test_mask_url_masks_only_secret_looking_query_parameters():
    from quantman.llm import mask_url

    key = "sk-querysecret-0123456789abcdef"
    shown = mask_url(f"https://h.example/v1?api_key={key}&model=m&x=1")
    assert key not in shown and "api_key=" in shown, shown
    assert "&model=m&x=1" in shown


def test_mask_url_leaves_ordinary_addresses_alone():
    from quantman.llm import mask_url

    for url in ("http://127.0.0.1:11434", "https://api.deepseek.com/v1", "", "https://user@host/v1", "http://[::1]:9/v1"):
        assert mask_url(url) == url


def test_llm_config_view_hides_credentials_in_address_but_keeps_the_real_one_for_requests():
    from quantman.llm import LLMConfig

    url = f"https://u:{URL_PW}@h.example/v1"
    cfg = LLMConfig(provider="openai_compat", base_url=url, api_key="sk-abcdefghijklmnopqrst", model="m",
                    fallback=False, sources={})
    shown = json.dumps(cfg.to_dict(), ensure_ascii=False)
    assert URL_PW not in shown and "sk-abcdefghijklmnopqrst" not in shown
    assert cfg.base_url == url


def test_pool_view_hides_credentials_in_address(tmp_path):
    from quantman import pool as P

    (tmp_path / "config.yaml").write_text(CFG_HEAD + "    base_url: https://d.example/v1\n"
                                           "    api_key: sk-default1234567890\n    model: m\n", encoding="utf-8")
    P.save_endpoints(tmp_path, [{"name": "gw", "provider": "openai_compat",
                                 "base_url": f"https://u:{URL_PW}@h.example/v1",
                                 "api_key": "sk-poolkey-0123456789abcdef", "model": "m2", "priority": 20}])
    ep = next(x for x in P.endpoints(tmp_path) if x.name == "gw")
    shown = json.dumps([ep.masked(), P.state(tmp_path)], ensure_ascii=False)
    assert URL_PW not in shown and "sk-poolkey" not in shown, shown


def test_model_show_and_test_output_hide_credentials_in_address(tmp_path, monkeypatch, capsys):
    """``model show`` / ``model test`` 的文本渲染走 llm.render，不经 to_dict——单独守。"""
    from quantman import llm
    from quantman.cli import main

    (tmp_path / "config.yaml").write_text(CFG_HEAD + f"    base_url: https://u:{URL_PW}@127.0.0.1:9/v1\n"
                                           "    api_key: sk-show1234567890abcdef\n    model: m\n", encoding="utf-8")
    monkeypatch.setenv("QUANTMAN_HOME", str(tmp_path))
    assert URL_PW not in llm.render(llm.resolve(tmp_path, environ={}))
    capsys.readouterr()
    assert main(["model", "show"]) == 0
    out = capsys.readouterr()
    assert URL_PW not in out.out + out.err, out.out
    main(["model", "test", "--no-chat"])
    out = capsys.readouterr()
    assert URL_PW not in out.out + out.err, out.out


def _archived_ws(research: Path, slug: str, files: dict[str, str]) -> Path:
    ws = research / ".archive" / "2026" / slug
    for rel, text in files.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return ws


def _members(tgz: str | Path) -> list[str]:
    with tarfile.open(tgz) as tf:
        return tf.getnames()


def _newest(out: Path) -> Path:
    return max(out.glob("*.tar.gz"), key=lambda p: p.stat().st_mtime_ns)


def test_export_omits_secrets_yaml_by_default_purge_still_verifies_and_opt_in_works(tmp_path, capsys):
    from quantman import archive as arch
    from quantman.cli import main

    research = tmp_path / "research"
    ws = _archived_ws(research, "20260101-000000-a", {"artifacts/report.md": "# A\n",
                                                       "secrets.yaml": "token: WS-SECRET-0123456789\n"})
    out = tmp_path / "cold"
    res = arch.export_all(research, out)
    assert len(res) == 1
    names = _members(res[0]["archive"])
    assert not any(n.endswith("/secrets.yaml") for n in names), names
    assert any(n.endswith("/artifacts/report.md") for n in names)
    manifest = json.loads(Path(res[0]["manifest"]).read_text(encoding="utf-8"))
    assert "secrets.yaml" not in manifest["files"] and manifest["excluded"] == ["secrets.yaml"]
    assert ws.joinpath("secrets.yaml").is_file(), "导出不改工作区"
    plan = {x["slug"]: x for x in arch.purge_plan(research, out)}
    assert plan[ws.name]["ok"], plan[ws.name]["why"]
    # 命令行：缺省同样不带，且说一声；显式 --include-secrets 才带（导出的是已归档的工作区，不带 --all）
    capsys.readouterr()
    assert main(["archive", "export", "--home", str(tmp_path), "--out", str(out)]) == 0
    assert "没打包" in capsys.readouterr().out
    assert not any(n.endswith("/secrets.yaml") for n in _members(_newest(out)))
    assert main(["archive", "export", "--home", str(tmp_path), "--out", str(out), "--include-secrets"]) == 0
    assert any(n.endswith("/secrets.yaml") for n in _members(_newest(out)))


def test_export_without_secrets_still_refuses_to_purge_when_other_files_changed(tmp_path):
    from quantman import archive as arch

    research = tmp_path / "research"
    ws = _archived_ws(research, "20260101-000000-b", {"artifacts/report.md": "# B\n",
                                                       "secrets.yaml": "token: x-secret-9876543210\n"})
    out = tmp_path / "cold"
    arch.export_all(research, out)
    ws.joinpath("artifacts", "report.md").write_text("# B 改过\n", encoding="utf-8")
    plan = {x["slug"]: x for x in arch.purge_plan(research, out)}
    assert not plan[ws.name]["ok"] and "变过" in plan[ws.name]["why"]
