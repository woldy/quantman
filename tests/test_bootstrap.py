"""quantman init 的对赌用例：幂等、隔离、绝不覆盖别人的数据。finhack 用假 runner；真 finhack 另有一例。"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from quantman import bootstrap
from quantman.bootstrap import (
    CONFIG_NAME,
    MANIFEST_NAME,
    init,
    install_packs,
    mount_market,
)
from quantman.doctor import resolve_finhack_bin
from quantman.engine import pair


def _read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def _finhack_runner(cmd, timeout=None, cwd=None):
    """像 finhack 的可执行文件：``--version`` 回版本号，``project create -p <目录>`` 真建出 ``.proj``
    （init 先核对前者——与 doctor 同一口径——才写配置、建项目）。"""
    if cmd[1:] == ["--version"]:
        return 0, "finhack 0.0.3.dev2"
    proj = Path(cmd[4])
    (proj / "data").mkdir(parents=True, exist_ok=True)
    (proj / ".proj").write_text("", encoding="utf-8")
    return 0, "ok"


def test_init_writes_isolated_config_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)   # 强制走占位页，落点可预期
    root = tmp_path / "home"
    r1 = init(root, port=9999, skip_finhack=True)
    assert r1.config_written is True
    assert r1.frontend_dist == str(root / "web_placeholder")
    cfg = _read(root, CONFIG_NAME)
    assert "port: 9999" in cfg
    assert 'frontend_dist: "%s"' % (root / "web_placeholder") in cfg   # 白标：绝对路径
    from quantman.engine import ENGINE

    # 期望值写死：这一代引擎的配置节名（不用 config_key() 算期望）
    want_engine = "helmopc" if ENGINE == "helmopc" else "loadn"
    assert f"default: {want_engine}" in cfg and "sandbox: off" in cfg
    assert "pass_env: [SSH_AUTH_SOCK, MYAPP_]" in cfg, "生成的配置要提到 pass_env：它有消费点（研究子进程的环境透传）"
    assert bootstrap.pass_env_of(root) == (set(), ()), "注释掉的示例不生效；生成完的配置本身合法"
    for sub in ("var", "profiles", "skills", "engine_home", "research"):
        assert (root / sub).is_dir(), sub
    assert (root / MANIFEST_NAME).is_file()
    assert r1.finhack_project.startswith("skipped")

    r2 = init(root, port=9999, skip_finhack=True)
    assert r2.config_written is False, "已存在的 config.yaml 不得被静默重写"

    r3 = init(root, port=8888, skip_finhack=True, force=True)
    assert r3.config_written is True and "port: 8888" in _read(root, CONFIG_NAME)


def test_placeholder_page_is_quantman_branded_not_upstream(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)
    root = tmp_path / "home"
    init(root, skip_finhack=True)
    html = _read(root, "web_placeholder/index.html")
    assert "<title>QuantMan</title>" in html
    assert "powered by HelmOPC" in html
    assert "loadn webui" not in html and "loadn</title>" not in html


def test_init_prefers_built_dashboard_over_placeholder(tmp_path, monkeypatch):
    """有真实构建产物就用它；环境变量 QUANTMAN_WEB_DIST 优先。两条路都不指向上游界面目录。"""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>QuantMan</title>", encoding="utf-8")
    root = tmp_path / "home"
    monkeypatch.setattr(bootstrap, "web_dist", lambda: dist)
    assert init(root, skip_finhack=True).frontend_dist == str(dist)
    assert not (root / "web_placeholder").exists()
    override = tmp_path / "override"
    override.mkdir()
    (override / "index.html").write_text("<title>QuantMan</title>", encoding="utf-8")
    monkeypatch.setenv("QUANTMAN_WEB_DIST", str(override))
    from quantman import paths

    assert paths.web_dist() == override
    monkeypatch.setattr(bootstrap, "web_dist", paths.web_dist)   # 换回真实解析：环境变量优先
    rep = init(tmp_path / "h2", skip_finhack=True)
    assert rep.frontend_dist == str(override)
    assert f'frontend_dist: "{override}"' in _read(tmp_path / "h2", CONFIG_NAME)


def test_init_switches_config_from_placeholder_to_built_dashboard(tmp_path, monkeypatch):
    """净室实测的卡点：先没构建前端（占位页），按 README「构建完重跑 init」做完了——配置必须切到构建产物。
    过去 init 只把新目录打印出来，文件里还指着占位页，打开仍是占位页（而且连「未构建」的提示也没了）。
    只改前端目录这一行：端口、用户手改的内容原样保留。"""
    root = tmp_path / "home"
    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)
    assert Path(init(root, port=9999, skip_finhack=True).frontend_dist).name == "web_placeholder"
    text = _read(root, CONFIG_NAME).replace("host: 127.0.0.1", "host: 0.0.0.0")     # 用户手改过一项
    (root / CONFIG_NAME).write_text(text, encoding="utf-8")

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>QuantMan</title>", encoding="utf-8")
    monkeypatch.setattr(bootstrap, "web_dist", lambda: dist)
    r2 = init(root, port=9999, skip_finhack=True)
    text = _read(root, CONFIG_NAME)
    assert f'frontend_dist: "{dist}"' in text and "web_placeholder" not in text, "配置要切到构建产物"
    assert "host: 0.0.0.0" in text and "port: 9999" in text, "只改前端目录这一行"
    assert r2.config_written is True and "web_placeholder" in r2.config_note and "dist" in r2.config_note
    assert r2.frontend_dist == str(dist)
    assert not any("未构建" in w for w in r2.warnings)

    r3 = init(root, skip_finhack=True)
    assert r3.config_written is False and r3.config_note == "", "没有新东西可改就不动配置"

    # 构建产物没了：不替用户把配置改回占位页，但要如实告警
    shutil.rmtree(dist)
    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)
    r4 = init(root, skip_finhack=True)
    assert f'frontend_dist: "{dist}"' in _read(root, CONFIG_NAME)
    assert any("前端目录不存在" in w for w in r4.warnings)


def test_reinit_with_other_private_dirs_keeps_model_endpoint(tmp_path, monkeypatch):
    """带不同的 --private-dir 重跑 init 只换清单：模型端点与密钥（model set 写的）、端口、文件权限都原样保留。
    过去这里把整份配置重渲染一遍，密钥被静默清空、0600 变成 0644。"""
    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)
    root = tmp_path / "home"
    init(root, port=9999, skip_finhack=True)
    from quantman import llm

    llm.set_config(root, provider="openai_compat", base_url="https://api.deepseek.com/v1",
                   api_key="sk-test-keep-me", model="deepseek-chat")
    assert (root / CONFIG_NAME).stat().st_mode & 0o777 == 0o600
    first, other = tmp_path / "a_research", tmp_path / "b_research"
    first.mkdir()
    other.mkdir()
    init(root, skip_finhack=True, private_dirs=[str(first)])
    assert bootstrap.private_dirs_of(root) == [str(first)]
    init(root, skip_finhack=True, private_dirs=[str(other)])
    text = _read(root, CONFIG_NAME)
    assert bootstrap.private_dirs_of(root) == [str(other)]
    assert "sk-test-keep-me" in text and "port: 9999" in text, "只换 private_dirs，别的键原样保留"
    assert (root / CONFIG_NAME).stat().st_mode & 0o777 == 0o600, "密钥所在文件不能被放宽"
    cfg = llm.resolve(root, environ={})
    assert cfg.configured and cfg.api_key == "sk-test-keep-me" and not cfg.fallback


def test_set_config_key_only_touches_that_line():
    text = 'server:\n  host: 127.0.0.1   # 回环\n  port: 8793\nquantman:\n  panel: ""\n'
    out, ok = bootstrap.set_config_key(text, "server", "host", "0.0.0.0")
    assert ok and 'host: "0.0.0.0"   # 回环' in out and "port: 8793" in out and 'panel: ""' in out
    out2, ok2 = bootstrap.set_config_key(text, "quantman", "private_dirs", "['/a', '/b']", quote=False)
    assert ok2 and "  private_dirs: ['/a', '/b']" in out2 and 'panel: ""\n  private_dirs' in out2, "键不存在：插到节末"
    out3, ok3 = bootstrap.set_config_key(text, "nope", "x", "1")
    assert not ok3 and out3 == text, "节不存在就不改"


def test_init_never_overwrites_foreign_dir_as_finhack_project(tmp_path):
    root = tmp_path / "home"
    foreign = root / "finhack_project"
    foreign.mkdir(parents=True)
    (foreign / "precious.txt").write_text("keep me", encoding="utf-8")
    rep = init(root, skip_finhack=False)
    assert rep.finhack_project.startswith("skipped")
    assert (foreign / "precious.txt").read_text(encoding="utf-8") == "keep me"


def test_mount_market_never_deletes_real_data(tmp_path):
    proj = tmp_path / "proj"
    real = proj / "data" / "market"
    real.mkdir(parents=True)
    (real / "kline.parquet").write_bytes(b"data")
    src = tmp_path / "src"
    (src / "cn_stock").mkdir(parents=True)
    note, warn = mount_market(proj, src)
    assert warn is True and "未改动" in note
    assert (real / "kline.parquet").read_bytes() == b"data"
    assert not real.is_symlink()


def test_mount_market_leaves_foreign_symlink_alone(tmp_path):
    proj = tmp_path / "proj"
    (proj / "data").mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    (proj / "data" / "market").symlink_to(other, target_is_directory=True)
    note, warn = mount_market(proj, tmp_path / "src")
    assert warn is True and "未改动" in note
    assert (proj / "data" / "market").resolve() == other


def test_mount_market_missing_source_is_a_warning_not_an_error(tmp_path):
    proj = tmp_path / "proj"
    note, warn = mount_market(proj, tmp_path / "nowhere")
    assert warn is True and "不存在" in note
    assert not (proj / "data" / "market").exists()


def test_mount_market_links_when_target_is_free_and_is_repeatable(tmp_path):
    proj = tmp_path / "proj"
    src = tmp_path / "src"
    src.mkdir()
    note1, warn1 = mount_market(proj, src)
    link = proj / "data" / "market"
    assert warn1 is False and link.is_symlink() and link.resolve() == src
    note2, warn2 = mount_market(proj, src)
    assert warn2 is False and "->" in note2 and link.resolve() == src


def test_install_packs_counts_and_is_content_stable(tmp_path, monkeypatch):
    packs = tmp_path / "packs"
    files = {
        "profiles/quant-researcher.md": "# v1\n",
        "profiles/registry.yaml": "profiles: {}\n",
        "skills/demo/SKILL.md": "---\nname: demo\n---\nbody\n",
        "agents/data-analyst.md": "---\nname: data-analyst\n---\n",
        "extensions/quant_tools.py": "def load(ext): ...\n",
        "skills/.gitkeep": "",
    }
    for rel, text in files.items():
        p = packs / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    monkeypatch.setattr(bootstrap, "packs_dir", lambda: packs)
    root = tmp_path / "home"
    installed, unchanged, source = install_packs(root)
    # 5 个文件，技能在平台侧与引擎侧各一份 → 6 次安装；.gitkeep 不算
    assert (installed, unchanged) == (6, 0) and source == str(packs)
    assert (root / "profiles" / "quant-researcher.md").is_file()
    assert (root / "engine_home" / "extensions" / "quant_tools.py").is_file()
    assert (root / "skills" / "demo" / "SKILL.md").is_file()
    assert (root / "engine_home" / "skills" / "demo" / "SKILL.md").is_file()
    assert install_packs(root)[:2] == (0, 6), "内容未变时不得重写"
    (packs / "agents" / "data-analyst.md").write_text("# v2\n", encoding="utf-8")
    assert install_packs(root)[:2] == (1, 5), "只重写内容变了的文件"


def test_real_pack_profile_is_installed(tmp_path):
    root = tmp_path / "home"
    init(root, skip_finhack=True)
    assert "quant-researcher" in _read(root, "profiles/registry.yaml")
    assert (root / "profiles" / "quant-researcher.md").is_file()
    # 数据根 registry 引用的四个默认角色与工作区宪法模板必须一并就位：
    # pip 安装的引擎不随包带控制面的 {profiles,prompts}，缺了建会话会 500
    for name in ("researcher", "coder", "assistant", "chat"):
        assert (root / "profiles" / f"{name}.md").is_file(), name
    tmpl = _read(root, "prompts/workspace.md.tmpl")
    assert "{{TITLE}}" in tmpl and "{{SESSION_ID}}" in tmpl
    assert "workdaddy" not in tmpl.lower(), "模板里的上游品牌词须已替换"
    manifest = json.loads(_read(root, "packs.manifest.json"))
    assert "prompts/workspace.md.tmpl" in manifest
    # 命令行研究的任务书模板随包安装
    assert "{{IDEA}}" in _read(root, "prompts/research-brief.md")


def test_engine_agent_rules_installed_as_user_constitution(tmp_path):
    """引擎守则装进 $HELMOPC_HOME/AGENT.md（引擎当用户级宪法置顶，任何角色都生效）；清单只记它，不记引擎运行期文件。"""
    root = tmp_path / "home"
    init(root, skip_finhack=True)
    rules = _read(root, "engine_home/AGENT.md")
    assert "只写三处" in rules and "只读挂接" in rules and "交易一期只读" in rules
    assert "/data/ssd2" not in rules and "/root/anaconda3" not in rules, "守则不写死某台机器的路径"
    manifest = json.loads(_read(root, MANIFEST_NAME))
    assert manifest["engine_home/AGENT.md"] == bootstrap._sha(root / "engine_home" / "AGENT.md")
    (root / "engine_home" / "sessions").mkdir(parents=True)
    (root / "engine_home" / "sessions" / "x.jsonl").write_text("{}", encoding="utf-8")
    (root / "engine_home" / "session.db").write_bytes(b"sqlite")
    assert not any(k.startswith("engine_home/sessions") or k.endswith("session.db")
                   for k in bootstrap.write_manifest(root))


def test_config_overrides_map_yaml_section_to_env(tmp_path):
    """config.yaml 的 quantman: 节 → 环境变量；进程里已有的优先，空值不导出，坏文件不炸。"""
    assert bootstrap.config_overrides(tmp_path, base_env={}) == {}
    (tmp_path / CONFIG_NAME).write_text(
        'server:\n  port: 8793\nquantman:\n  finhack_bin: ""\n'
        '  finhack_server: "http://127.0.0.1:5555"\n  finhack_market_readonly: "/mnt/market"\n',
        encoding="utf-8")
    ov = bootstrap.config_overrides(tmp_path, base_env={})
    assert ov == {"QUANTMAN_FINHACK_SERVER": "http://127.0.0.1:5555",
                  "QUANTMAN_MARKET_READONLY": "/mnt/market"}
    wins = bootstrap.config_overrides(tmp_path, base_env={"QUANTMAN_FINHACK_SERVER": "http://h:1"})
    assert "QUANTMAN_FINHACK_SERVER" not in wins, "进程里已有同名变量：配置文件不覆盖、也不重复导出"
    assert bootstrap.config_overrides(tmp_path, base_env={})["QUANTMAN_FINHACK_SERVER"] == "http://127.0.0.1:5555"
    (tmp_path / CONFIG_NAME).write_text("quantman: [unclosed\n", encoding="utf-8")
    assert bootstrap.config_overrides(tmp_path, base_env={}) == {}
    (tmp_path / CONFIG_NAME).write_text("- just\n- a list\n", encoding="utf-8")
    assert bootstrap.config_overrides(tmp_path, base_env={}) == {}


def test_init_calls_finhack_project_create_only_when_missing(tmp_path):
    root = tmp_path / "home"
    calls: list[list[str]] = []

    def fake_runner(cmd, timeout=None, cwd=None):
        if cmd[1:] == ["--version"]:
            return 0, "finhack 0.0.3.dev2"      # init 先核对它是不是 finhack，这一条不算建项目
        calls.append(list(cmd))
        assert cmd[1:4] == ["project", "create", "-p"]
        proj = Path(cmd[4])
        (proj / "data").mkdir(parents=True, exist_ok=True)
        (proj / ".proj").write_text("", encoding="utf-8")
        return 0, "ok"

    src = tmp_path / "market_src"
    src.mkdir()
    rep = init(root, finhack_bin="/fake/finhack", market_src=src, runner=fake_runner)
    assert rep.finhack_project == "created"
    # dashboard 没构建时 init 另有一条「未构建」告警（CI 上就是这样）——与 finhack 无关，不算在这里
    assert not [w for w in rep.warnings if "dashboard" not in w]
    assert (root / "finhack_project" / "data" / "market").resolve() == src
    rep2 = init(root, finhack_bin="/fake/finhack", market_src=src, runner=fake_runner)
    assert rep2.finhack_project == "已存在"
    assert len(calls) == 1, "已有项目不得重复执行 project create"


def test_init_reports_finhack_create_failure_instead_of_crashing(tmp_path):
    def bad_runner(cmd, timeout=None, cwd=None):
        return 1, "boom: template missing"
    rep = init(tmp_path / "home", finhack_bin="/fake/finhack", runner=bad_runner)
    assert rep.finhack_project.startswith("failed") and "boom" in rep.finhack_project
    # 不假设它是第一条：dashboard 未构建等环境告警可能排在前面（CI 上即如此，曾让公开仓库的 CI 一直红）
    assert any("failed" in w for w in rep.warnings)


def test_init_without_finhack_binary_warns_with_doc_pointer(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "resolve_finhack_bin", lambda explicit=None: None)
    rep = init(tmp_path / "home")
    assert "未找到 finhack" in rep.finhack_project
    assert any("docs/finhack-environment.md" in w for w in rep.warnings)


def test_init_without_packs_dir_warns_instead_of_silent_empty(tmp_path, monkeypatch):
    """pip 安装形态可能找不到 packs/：必须告警并给出 QUANTMAN_PACKS 的指引，不能静默装了个空。"""
    monkeypatch.setattr(bootstrap, "packs_dir", lambda: None)
    monkeypatch.setattr(bootstrap, "resolve_finhack_bin", lambda explicit=None: None)
    rep = init(tmp_path / "home")
    assert rep.packs_installed == 0 and rep.packs_source == ""
    assert any("QUANTMAN_PACKS" in w for w in rep.warnings)


def test_packs_dir_env_override_points_at_a_checkout(tmp_path, monkeypatch):
    from quantman import paths

    fake = tmp_path / "repo" / "packs"
    (fake / "profiles").mkdir(parents=True)
    monkeypatch.setenv("QUANTMAN_PACKS", str(fake))
    assert paths.packs_dir() == fake
    monkeypatch.setenv("QUANTMAN_PACKS", str(tmp_path / "nowhere"))
    assert paths.packs_dir() != tmp_path / "nowhere", "指向不存在的目录时不得当成有效来源"
    monkeypatch.delenv("QUANTMAN_PACKS")
    assert paths.packs_dir() is not None, "仓库检出形态下应能找到 packs/"


@pytest.mark.skipif(resolve_finhack_bin() is None, reason="本机没有 finhack")
def test_init_creates_real_finhack_project(tmp_path):
    rep = init(tmp_path / "home", market_src=tmp_path / "no_such_market")
    assert rep.finhack_project == "created", rep.summary()
    assert (tmp_path / "home" / "finhack_project" / ".proj").exists()
    assert any("未挂接" in w for w in rep.warnings), "行情源不存在必须告警而不是静默"


def test_private_dirs_are_enforced_by_engine_rules(tmp_path, monkeypatch):
    """别人的研究目录：规则进 config、进引擎全局 settings.json，引擎在 bypass 模式下也拒读。"""
    private = tmp_path / "paper_exp"
    (private / "scripts").mkdir(parents=True)
    secret = private / "scripts" / "exp.py"
    secret.write_text("PROPRIETARY = 1\n", encoding="utf-8")
    root = tmp_path / "home"
    init(root, skip_finhack=True, private_dirs=[str(private)])
    assert bootstrap.private_dirs_of(root) == [str(private)]
    assert "private_dirs: ['" + str(private) + "']" in _read(root, CONFIG_NAME)
    rules = bootstrap.deny_rules([str(private)])
    assert f"Bash:*{private}*" in rules and f"Read:{private}/*" in rules and f"Edit:{private}/*" in rules
    settings = json.loads(_read(root, "engine_home/settings.json"))
    assert set(rules) <= set(settings["permissions"]["deny"]), "dashboard 会话靠这份文件生效"
    # 用户手写的其它规则不被覆盖；再 init 只替换 QuantMan 自己管理的条目
    settings["permissions"]["deny"].append("WebSearch")
    settings["permissions"]["allow"] = ["Bash:ls *"]
    (root / "engine_home" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    other = tmp_path / "other_research"
    other.mkdir()
    init(root, skip_finhack=True, private_dirs=[str(other)])
    settings = json.loads(_read(root, "engine_home/settings.json"))
    deny = settings["permissions"]["deny"]
    assert "WebSearch" in deny and settings["permissions"]["allow"] == ["Bash:ls *"]
    assert not any(str(private) in r for r in deny), "不再登记的目录：规则要撤掉"
    assert any(str(other) in r for r in deny)
    # 用引擎自己的权限引擎验证：bypass（--yolo）也不豁免
    from importlib import import_module

    from quantman.engine import ENGINE

    PermissionEngine = import_module(f"{ENGINE}.core.permissions").PermissionEngine
    for k, v in pair("HOME", str(root / "engine_home")).items():      # 哪一代的权限引擎读哪一套，两套都给
        monkeypatch.setenv(k, v)
    engine = PermissionEngine.load(tmp_path, mode="bypassPermissions")
    assert not engine.check("Read", {"file_path": str(other / "x.py")}).allowed
    assert not engine.check("Grep", {"pattern": "x", "path": str(other)}).allowed
    assert not engine.check("Write", {"file_path": str(other / "new.py")}).allowed
    assert not engine.check("Bash", {"command": f"cat {other}/x.py"}).allowed
    assert engine.check("Read", {"file_path": str(tmp_path / "mine.md")}).allowed
    assert engine.check("Bash", {"command": "ls -la"}).allowed
    # 不给私有目录：不产生任何规则
    plain = tmp_path / "plain"
    init(plain, skip_finhack=True)
    assert bootstrap.deny_rules(bootstrap.private_dirs_of(plain)) == []


def test_private_dirs_aliases_and_fnmatch_escaping(tmp_path):
    real = tmp_path / "real[1]"
    real.mkdir()
    link = tmp_path / "alias"
    link.symlink_to(real, target_is_directory=True)
    rules = bootstrap.deny_rules([str(link)])
    escaped = bootstrap._fn_escape(str(real))
    assert any(escaped in r for r in rules), "符号链接的解析后路径也要拦"
    assert any("[[]" in r for r in rules), "路径里的方括号要转义，否则被当字符类"
    assert bootstrap.private_dirs_from_env({"QUANTMAN_PRIVATE_DIRS": f"{link}{os.pathsep} "}) == [str(link)]


def test_panel_is_mounted_read_only_into_the_data_root(tmp_path):
    src = tmp_path / "research_data" / "panel.parquet"
    src.parent.mkdir()
    src.write_bytes(b"PAR1")
    root = tmp_path / "home"
    rep = init(root, skip_finhack=True, panel=src)
    link = root / "data" / "panel.parquet"
    assert link.is_symlink() and link.resolve() == src.resolve() and link.read_bytes() == b"PAR1"
    assert rep.panel_mount == str(link) and "面板挂接" in rep.summary()
    assert bootstrap.read_config(root)["panel"] == str(link), "agent 只用数据根里的挂接点"
    assert bootstrap.config_overrides(root, base_env={})["QUANTMAN_PANEL"] == str(link)
    assert init(root, skip_finhack=True, panel=src).panel_mount == str(link), "幂等"
    # 挂接点被真实文件占用：不动它，如实告警
    busy = tmp_path / "busy"
    (busy / "data").mkdir(parents=True)
    (busy / "data" / "panel.parquet").write_bytes(b"mine")
    rep = init(busy, skip_finhack=True, panel=src)
    assert rep.panel_mount == "" and any("面板未挂接" in w for w in rep.warnings)
    assert (busy / "data" / "panel.parquet").read_bytes() == b"mine"


def test_recursive_scans_over_private_dirs_are_denied(tmp_path, monkeypatch):
    """2026-12-12 实跑：agent 用 `grep -rln … /data/ssd2/finhack-dev` 与 `find /data/ssd2/finhack-dev …`
    把私有目录一起扫了。以私有目录上一级为根的递归扫描要拒；finhack 源码目录里的正常读取不受影响。"""
    private = tmp_path / "research_data" / "paper_exp"
    (private / "scripts").mkdir(parents=True)
    root = tmp_path / "home"
    init(root, skip_finhack=True, private_dirs=[str(private)])
    from importlib import import_module

    from quantman.engine import ENGINE

    PermissionEngine = import_module(f"{ENGINE}.core.permissions").PermissionEngine

    for k, v in pair("HOME", str(root / "engine_home")).items():
        monkeypatch.setenv(k, v)
    eng = PermissionEngine.load(tmp_path, mode="bypassPermissions")
    base = tmp_path / "research_data"
    for cmd in (f"grep -rln panel.parquet {base}",
                f"grep -rln panel.parquet {base}/",
                f"find {base} -maxdepth 4 -iname '*adj*'",
                f"rg -n 'label_20' {base} papers",
                f'tree "{base}"',
                f"du -sh {base}",
                f"ls -la {base}/paper_exp/data/panel_years",
                f"sed -n 1,120p {base}/paper_exp/scripts/exp.py",
                f'grep -rln "x" "{base}"'):
        assert not eng.check("Bash", {"command": cmd}).allowed, cmd
    for cmd in (f"sed -n 1,60p {base}/finhack/finhack/check/default_check.py",
                f"grep -rn 'not_found' {base}/finhack/finhack/check/default/default_check.py",
                f"find {base}/finhack/finhack/trader -name '*.py'",
                "ls -la work", "python work/x.py", "cat notes/data_check.md"):
        assert eng.check("Bash", {"command": cmd}).allowed, cmd
    # 引擎规则的已知局限：管道 / 多段命令里只要有一段不在规则内就不拦——那道缝由进程内钩子补
    # （packs/extensions/qm_guard.py，用例见 tests/test_guard.py）
    assert eng.check("Bash", {"command": f"find {base} -maxdepth 2 -name x | head"}).allowed


def test_init_leaves_no_foreign_market_path_when_source_is_missing(tmp_path, monkeypatch):
    """新部署：缺省的行情源在这台机器上不存在——配置里不留一个别人机器上的路径（留空）。"""
    root = tmp_path / "home"
    rep = init(root, skip_finhack=True, market_src=str(tmp_path / "nowhere" / "market"))
    text = (root / CONFIG_NAME).read_text(encoding="utf-8")
    assert 'finhack_market_readonly: ""' in text, text[-700:]
    assert "nowhere" not in text
    assert rep.finhack_project.startswith("skipped")
    # 行情源真的存在、也找得到 finhack（哪怕 --skip-finhack 不建项目）：照旧写进去（本机有数据中枢的人不受影响）。
    # 没装 finhack 时不写——见 test_init_without_finhack_does_not_write_the_market_dir_into_config
    src = tmp_path / "market_src"
    src.mkdir()
    monkeypatch.setattr(bootstrap, "resolve_finhack_bin", lambda explicit=None: "/fake/finhack")
    root2 = tmp_path / "home2"
    init(root2, skip_finhack=True, market_src=src, runner=_finhack_runner)
    assert str(src) in (root2 / CONFIG_NAME).read_text(encoding="utf-8")


def test_init_mounts_nothing_unless_told_to(tmp_path, monkeypatch):
    """行情与面板都不再从任何机器上的示例路径猜：不传就不挂，输出与配置里也不出现别人的路径。"""
    for key in ("QUANTMAN_MARKET", "QUANTMAN_PANEL", "QUANTMAN_HOME"):
        monkeypatch.delenv(key, raising=False)
    root = tmp_path / "home"
    rep = init(root, skip_finhack=True)
    cfg = bootstrap.read_config(root, whole=True)["quantman"]
    assert cfg["panel"] == "", cfg
    assert not cfg.get("finhack_market_readonly"), cfg
    assert not (root / "data" / "panel.parquet").exists()
    assert not (root / "finhack_project" / "data" / "market").exists()
    text = rep.summary() + "\n" + "\n".join(rep.warnings)
    # 前端目录与 packs 来源来自环境变量 / 检出自己的构建产物与包内目录，不是猜来的机器路径——摘掉再看；
    # 否则在 /data 下且构建过界面的检出里，这一例会把检出自己的路径当成「别人的路径」。
    # （独立评审 F-1：只摘前端目录不够，packs 的来源行同样带着检出路径。）
    for own in (rep.frontend_dist, rep.packs_source):
        if own:
            text = text.replace(str(own), "<本安装>")
    assert "/data/" not in text and "anaconda" not in text, text


def test_market_source_is_mounted_only_when_given(tmp_path):
    root = tmp_path / "home"
    (root / "finhack_project").mkdir(parents=True)
    note, warn = bootstrap.mount_market(root / "finhack_project", None)
    assert not warn and "未指定行情源" in note
    assert not (root / "finhack_project" / "data" / "market").exists()


# 照 docs/configuration.md 示例手写的最小配置（去掉了密钥占位）
DOC_EXAMPLE = """\
server:
  host: 127.0.0.1
  port: 8793
engines:
  default: helmopc
  helmopc:
    provider: openai_compat
    base_url: https://api.deepseek.com/v1
    api_key: "sk-keep-me"
    model: deepseek-chat
quantman:
  finhack_server: http://127.0.0.1:6001
"""


def test_parse_config_points_at_the_broken_line(tmp_path):
    from quantman.bootstrap import ConfigError, parse_config

    text = "server:\n  host: 127.0.0.1\n  port: 8793\n  host: 127.0.0.1: extra\n"
    with pytest.raises(ConfigError) as e:
        parse_config(text, tmp_path / "config.yaml")
    msg = str(e.value)
    assert "第 4 行" in msg and "config.yaml" in msg and "上游缺省" in msg, msg
    assert parse_config("", tmp_path / "config.yaml") == {}
    with pytest.raises(ConfigError, match="顶层"):
        parse_config("- a\n- b\n", tmp_path / "config.yaml")


def test_init_fills_the_keys_a_hand_written_config_lacks(tmp_path, monkeypatch):
    """照文档手写的最小配置没有 server.frontend_dist（此前起服是上游界面）、这例里连 port 也删了：
    init 按当前安装形态补上并说明改了什么，端口用 QuantMan 的 8793；模型端点等别的键一个字不动。"""
    from quantman.paths import DEFAULT_PORT

    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)
    root = tmp_path / "home"
    root.mkdir()
    (root / CONFIG_NAME).write_text(DOC_EXAMPLE.replace("  port: 8793\n", ""), encoding="utf-8")
    rep = init(root, skip_finhack=True)
    assert rep.config_written is True and not rep.config_broken
    assert "server.frontend_dist" in rep.config_note and "server.port" in rep.config_note, rep.config_note
    cfg = bootstrap.load_config_strict(root)
    assert cfg["server"]["port"] == DEFAULT_PORT == 8793, "缺的端口补的是 QuantMan 的 8793，不是上游的 8792"
    assert (Path(cfg["server"]["frontend_dist"]) / "index.html").is_file(), "补上的目录里真有界面"
    assert cfg["engines"]["helmopc"]["api_key"] == "sk-keep-me" and cfg["quantman"]["finhack_server"].endswith("6001")
    assert bootstrap.ensure_required_keys(root) == [], "第二次没有东西可补"
    assert init(root, skip_finhack=True).config_note == "", "幂等：补过一次就不再动"


def test_init_writes_explicit_flags_into_an_existing_config(tmp_path, monkeypatch):
    """先 init、补装 finhack 后再 `init --finhack-bin …`：此前报「已存在，未改动」、doctor 照旧找不到 finhack。
    现在显式给了的参数写进已有配置并说明改了什么；没给的键（模型端点、private_dirs）不动。"""
    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)
    root = tmp_path / "home"
    root.mkdir()
    (root / CONFIG_NAME).write_text(DOC_EXAMPLE + "  finhack_bin: \"\"\n  panel: \"\"\n  private_dirs: ['/keep']\n", encoding="utf-8")
    fake = tmp_path / "finhack"
    fake.write_text("#!/bin/sh\necho 'finhack 9.9.9'\n", encoding="utf-8")
    fake.chmod(0o755)
    market = tmp_path / "market"
    market.mkdir()
    panel = tmp_path / "panel.parquet"
    panel.write_bytes(b"PAR1")
    rep = init(root, finhack_bin=str(fake), finhack_server="http://127.0.0.1:5555", market_src=market, panel=panel,
               skip_finhack=True)
    assert rep.config_written is True and "quantman.finhack_bin" in rep.config_note, rep.config_note
    qm = bootstrap.load_config_strict(root)["quantman"]
    assert qm["finhack_bin"] == str(fake) and qm["finhack_server"] == "http://127.0.0.1:5555"
    assert qm["finhack_market_readonly"] == str(market)
    assert Path(qm["panel"]).is_file(), "面板写的是数据根里的挂接点"
    assert qm["private_dirs"] == ["/keep"], "没给的键不动"
    assert bootstrap.load_config_strict(root)["engines"]["helmopc"]["api_key"] == "sk-keep-me"
    assert resolve_finhack_bin(root=root) == str(fake), "之后不带参数也认得"
    # 再跑一次、什么都不给：不改动
    assert init(root, skip_finhack=True).config_written is False


def test_init_leaves_a_broken_config_alone_and_says_which_line(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)
    root = tmp_path / "home"
    root.mkdir()
    text = DOC_EXAMPLE + "  endpoints:\n    - {name: x}\n    task_timeout_s: 123\n"
    (root / CONFIG_NAME).write_text(text, encoding="utf-8")
    rep = init(root, skip_finhack=True)
    assert rep.config_broken is True and rep.config_written is False
    assert any("第 " in w and " 行" in w for w in rep.warnings), rep.warnings
    assert (root / CONFIG_NAME).read_text(encoding="utf-8") == text, "坏文件原样留着，不往上叠"


def test_init_writes_the_detected_finhack_path_not_an_empty_string(tmp_path, monkeypatch):
    """文档说 finhack_bin「init 时探测」：此前写进文件的是空串。探测到（环境变量 / 候选 / PATH）就写路径；没有才留空。"""
    from quantman import doctor

    monkeypatch.setattr(bootstrap, "web_dist", lambda: None)
    monkeypatch.delenv(doctor.FINHACK_BIN_ENV, raising=False)
    monkeypatch.setattr(doctor, "FINHACK_BIN_CANDIDATES", ())
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    root = tmp_path / "home"
    init(root, skip_finhack=True)
    assert bootstrap.load_config_strict(root)["quantman"]["finhack_bin"] == "", "探测不到：留空 = 用时再探测"
    fake = tmp_path / "finhack"
    fake.write_text("#!/bin/sh\necho 'finhack 9.9.9'\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv(doctor.FINHACK_BIN_ENV, str(fake))
    root2 = tmp_path / "home2"
    init(root2, skip_finhack=True)
    assert bootstrap.load_config_strict(root2)["quantman"]["finhack_bin"] == str(fake)


# ---------------------------------------------------------------- 2026-12-22 文档逐项验证（D13 组）：init / serve 的三处残留
# （serve 的 401 用例写在本文件：派单只开放了这几个用例文件的改动；逻辑在 quantman/server.py）

def test_generated_config_header_says_which_keys_need_a_restart(tmp_path, monkeypatch):
    """init 写出的 config.yaml 第 1 行不再笼统写「编辑后重启生效」：模型端点与端点池手改立即生效，其余键改后重启
    （与 docs/configuration.md「配置从哪儿来」同一口径；2026-12-22 文档验证 D13-N2）。"""
    for key in ("QUANTMAN_MARKET", "QUANTMAN_PANEL", "QUANTMAN_HOME"):
        monkeypatch.delenv(key, raising=False)
    root = tmp_path / "home"
    init(root, skip_finhack=True)
    lines = (root / CONFIG_NAME).read_text(encoding="utf-8").splitlines()
    first = lines[0]
    assert "编辑后重启生效" not in first, first
    for needle in ("engines.helmopc", "engines.endpoints", "立即生效", "重启"):
        assert needle in first, (needle, first)
    # 第 2 行把人指去「HelmOPC 文档 docs/CONFIG.md」却不给地址：要给出仓库地址，并指到本仓库 configuration.md 的那一节
    # （2026-12-23 终验复验 F6c-N4）
    second = lines[1]
    for needle in ("https://github.com/helmopc/helmopc", "docs/configuration.md", "配置从哪儿来"):
        assert needle in second, (needle, second)


def test_init_does_not_report_a_project_the_binary_never_created(tmp_path):
    """``--finhack-bin`` 指向不是 finhack 的可执行文件：它的 ``--version`` 像版本号、对 ``project create`` 也回退出码 0，
    但没建出 .proj——init 此前照样回「finhack 项目 created」并把这个路径写进配置，随后透传却报「不是 finhack 项目：先执行
    quantman init」（2026-12-22 文档验证 D13-N5）。现在：如实报 failed、路径不落进配置、退出码 1。"""
    root = tmp_path / "home"

    def echo_bin(cmd, timeout=None, cwd=None):
        return 0, "finhack 0.0.3.dev2"

    rep = init(root, finhack_bin="/tmp/fake-finhack", runner=echo_bin)
    assert rep.finhack_project.startswith("failed") and ".proj" in rep.finhack_project, rep.finhack_project
    assert "不是 finhack" in rep.finhack_project and "docs/finhack-environment.md" in rep.finhack_project
    assert "没写进配置" in rep.finhack_project
    assert "created" not in rep.finhack_project
    assert any(w.startswith("failed") for w in rep.warnings), rep.warnings
    assert rep.finhack_refused is True, "init 以退出码 1 说明（见 test_init_exits_non_zero_when_the_finhack_bin_is_refused）"
    assert bootstrap.load_config_strict(root)["quantman"]["finhack_bin"] == "", "建不出项目的路径不写进配置"
    assert not (root / "finhack_project").exists(), "没有建出项目就别留下半成品目录"


def _true_like(tmp_path: Path) -> Path:
    """`/bin/true` 一类的可执行文件：退出码 0，打印的不是 finhack 的版本号。"""
    fake = tmp_path / "true-like"
    fake.write_text("#!/bin/sh\necho 'true (GNU coreutils) 9.7'\n", encoding="utf-8")
    fake.chmod(0o755)
    return fake


def test_init_refuses_a_finhack_bin_that_is_not_finhack(tmp_path, monkeypatch):
    """``--finhack-bin`` / 环境变量指向的不是 finhack：与 doctor 同一口径点明「--version 的输出不像 finhack 的版本号」，
    路径不写进配置、不建项目；配置里留着同一条路径（修之前写进去的）不替用户删、但说清楚；这时给的行情目录也不写
    （挂不进任何项目，2026-12-22 文档验证 D13-N5、D1-8 残留）。"""
    from quantman import doctor

    fake = _true_like(tmp_path)
    seen: list[list[str]] = []

    def runner(cmd, timeout=None, cwd=None):
        seen.append(list(cmd))
        return 0, "true (GNU coreutils) 9.7"

    monkeypatch.setattr(bootstrap, "resolve_finhack_bin", lambda explicit=None: None)
    root = tmp_path / "home"
    init(root, skip_finhack=True)           # 先有一份配置（finhack_bin 留空）：显式参数对「已有的配置」走的是定点改写那一条路
    assert bootstrap.load_config_strict(root)["quantman"]["finhack_bin"] == ""
    rep = init(root, finhack_bin=str(fake), runner=runner)
    assert rep.finhack_refused and rep.finhack_project.startswith("failed"), rep.finhack_project
    assert f"{fake} --version 的输出不像 finhack 的版本号：true (GNU coreutils) 9.7" in rep.finhack_project
    assert "docs/finhack-environment.md" in rep.finhack_project and "created" not in rep.finhack_project
    assert bootstrap.load_config_strict(root)["quantman"]["finhack_bin"] == "", "被拒的显式参数不写进已有的配置"
    assert seen == [[str(fake), "--version"]], "没有拿它去建项目"
    assert not (root / "finhack_project").exists()
    # 配置里已留着同一条路径：不替用户删，原样留着并在说明里点出来
    cfg_file = root / CONFIG_NAME
    cfg_file.write_text(cfg_file.read_text(encoding="utf-8").replace('finhack_bin: ""', f'finhack_bin: "{fake}"'),
                        encoding="utf-8")
    rep2 = init(root, finhack_bin=str(fake), runner=runner)
    assert rep2.finhack_refused and "没替你删" in rep2.finhack_project, rep2.finhack_project
    assert bootstrap.load_config_strict(root)["quantman"]["finhack_bin"] == str(fake)
    # 环境变量指向它（没有显式参数）、同时给了行情目录：行情目录同样不写进配置
    for key in ("QUANTMAN_MARKET", "QUANTMAN_PANEL", "QUANTMAN_HOME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(doctor.FINHACK_BIN_ENV, str(fake))
    monkeypatch.setattr(bootstrap, "resolve_finhack_bin", doctor.resolve_finhack_bin)   # 真解析：环境变量最先被读到
    src = tmp_path / "market_src"
    (src / "cn_index" / "1d").mkdir(parents=True)
    root2 = tmp_path / "home2"
    rep3 = init(root2, market_src=src, runner=runner)
    qm = bootstrap.load_config_strict(root2)["quantman"]
    assert rep3.finhack_refused and qm["finhack_bin"] == "" and qm["finhack_market_readonly"] == "", qm
    assert any("指向的不是 finhack" in w and "finhack_market_readonly" in w for w in rep3.warnings), rep3.warnings


def test_init_exits_non_zero_when_the_finhack_bin_is_refused(tmp_path, capsys):
    """命令行：被拒绝的 ``--finhack-bin`` 让 init 以退出码 1 结束（doctor 对同一情形判 ✗、退出码也是 1），
    不再 rc=0 像没事一样；指向真 finhack 的照旧 rc=0、路径写进配置。"""
    from quantman import cli

    fake = _true_like(tmp_path)
    home = tmp_path / "home"
    assert cli.main(["init", "--home", str(home), "--finhack-bin", str(fake)]) == 1
    out = capsys.readouterr().out
    assert "不是可用的 finhack" in out and "--version 的输出不像 finhack 的版本号" in out, out
    good = tmp_path / "finhack"
    good.write_text('#!/bin/sh\ncase "$1" in --version) echo \'finhack 9.9.9\';; *) mkdir -p "$4"; touch "$4/.proj";; esac\n',
                    encoding="utf-8")
    good.chmod(0o755)
    assert cli.main(["init", "--home", str(home), "--finhack-bin", str(good)]) == 0, capsys.readouterr().out
    assert bootstrap.load_config_strict(home)["quantman"]["finhack_bin"] == str(good)
    assert (home / "finhack_project" / ".proj").is_file()


def test_init_without_finhack_does_not_write_the_market_dir_into_config(tmp_path, monkeypatch):
    """没装 finhack：行情目录挂不进任何项目，配置里也不写 finhack_market_readonly，并说明原因——此前照样写进去、
    同时说「finhack 项目 skipped」（2026-12-22 文档验证 D1-8 残留）。装好 finhack 后同一条命令照旧写。"""
    for key in ("QUANTMAN_MARKET", "QUANTMAN_PANEL", "QUANTMAN_HOME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(bootstrap, "resolve_finhack_bin", lambda explicit=None: None)
    src = tmp_path / "market_src"
    (src / "cn_index" / "1d").mkdir(parents=True)
    root = tmp_path / "home"
    rep = init(root, market_src=src)
    text = (root / CONFIG_NAME).read_text(encoding="utf-8")
    assert 'finhack_market_readonly: ""' in text and str(src) not in text, text[-600:]
    assert rep.finhack_project.startswith("skipped")
    assert any("finhack_market_readonly" in w and str(src) in w and "quantman init --finhack-market" in w
               for w in rep.warnings), rep.warnings
    assert not (root / "finhack_project").exists()
    # 找得到 finhack（哪怕 --skip-finhack 不建项目）：照旧写进配置（--version 过得了关才会写——见 _finhack_runner）
    root2 = tmp_path / "home2"
    monkeypatch.setattr(bootstrap, "resolve_finhack_bin", lambda explicit=None: "/fake/finhack")
    init(root2, skip_finhack=True, market_src=src, runner=_finhack_runner)
    assert str(src) in (root2 / CONFIG_NAME).read_text(encoding="utf-8")
    # 已 init 过的数据根、配置里留着上次的行情目录：这次没装 finhack，只说明没写，不替用户删已有的值
    monkeypatch.setattr(bootstrap, "resolve_finhack_bin", lambda explicit=None: None)
    rep2 = init(root2, market_src=src)
    assert str(src) in (root2 / CONFIG_NAME).read_text(encoding="utf-8")
    assert any("finhack_market_readonly" in w for w in rep2.warnings), rep2.warnings


def _http_scope(path="/api/qm/health", ip="10.0.0.8"):
    return {"type": "http", "path": path, "headers": [], "client": (ip, 40000), "query_string": b"", "method": "GET"}


class _FakeAuth:
    def __init__(self, grace, authed=False):
        self.grace, self.authed = grace, authed

    def grace_active(self):
        return self.grace

    def authenticated(self, scope):
        return self.authed


async def _noop_receive():
    return {"type": "http.request", "body": b"", "more_body": False}


def _call(wrapper, scope):
    import asyncio
    import json as _json

    sent = []

    async def send(message):
        sent.append(message)

    asyncio.run(wrapper(scope, _noop_receive, send))
    status = next((m["status"] for m in sent if m["type"] == "http.response.start"), 0)
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, (_json.loads(body) if body else {})


def test_own_server_token_gives_a_hint_on_remote_401_even_without_grace():
    """config.yaml 里自己配了 server.token：上游没有宽限期、对谁都要令牌，它的 401 正文只有 {"error": "unauthorized"}——
    文档却说 401 提示写明用的是这一枚（2026-12-22 文档验证 D13-N3）。serve 给外层的策略：自己配了令牌时，非回环来源的
    匿名请求由 QuantMan 这层直接回 401 并带提示（状态码不变，只多一句下一步）。"""
    from quantman import server as srv

    hint, enforce = srv.remote_token_policy({"server": {"token": "my-own-token"}}, Path("/nope/var/server_token"))
    assert enforce and "server.token" in hint and "/nope" not in hint, hint
    hint2, enforce2 = srv.remote_token_policy({"server": {}}, Path("/data/root/var/server_token"))
    assert not enforce2 and "/data/root/var/server_token" in hint2 and "server.token" not in hint2, hint2
    inner_calls = []

    class _Inner:
        async def __call__(self, scope, receive, send):
            inner_calls.append(scope["path"])

    wrapper = srv.TokenForRemote(_Inner(), _FakeAuth(grace=False), hint=hint, enforce=enforce)
    status, body = _call(wrapper, _http_scope())
    assert status == 401 and body.get("error") == "unauthorized" and "server.token" in body.get("hint", ""), body
    assert inner_calls == []
    # 回环来源、带了有效令牌：不归这层管，照旧交给上游
    assert _call(wrapper, _http_scope(ip="127.0.0.1"))[0] == 0
    authed = srv.TokenForRemote(_Inner(), _FakeAuth(grace=False, authed=True), hint=hint, enforce=True)
    assert _call(authed, _http_scope())[0] == 0
    assert inner_calls == ["/api/qm/health", "/api/qm/health"]
    # 没配 server.token、宽限也结束了：保持原样（上游自己要令牌），不因为新参数多拦
    assert _call(srv.TokenForRemote(_Inner(), _FakeAuth(grace=False)), _http_scope())[0] == 0
    assert len(inner_calls) == 3
