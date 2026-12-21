"""config.yaml 的并发写入：端点池的新增 / 删除、模型端点的改写、init 的定点改，都是「读—改—写」同一份文件；
此前端点池那条路没有锁、临时文件同名——20 路并发新增会把 config.yaml 写坏、端点全丢（全面测试 H2，2026-12-20 实测）。

对赌的是：并发新增一个都不丢、文件始终是合法 YAML、密钥原样、权限仍是 0600、不留临时文件；命令行与命令行之间
（跨进程）也一样；没给密钥时保留原密钥、显式给空串才是清空。
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantman import bootstrap, pool

N = 20


def _home(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("QUANTMAN_HOME", str(home))
    for name in list(os.environ):
        if name.startswith(("HELMOPC_", "LOADN_")):
            monkeypatch.delenv(name, raising=False)
    bootstrap.ensure_config(home)
    cfg = home / "config.yaml"
    os.chmod(cfg, stat.S_IRUSR | stat.S_IWUSR)          # 0600：里面有密钥
    return home


def _ep(i: int) -> dict:
    return {"name": f"e{i}", "provider": "openai_compat", "base_url": f"http://gw-{i}.invalid/v1",
            "api_key": f"key-{i}-secret", "model": f"m{i}", "priority": 100 + i}


def _assert_intact(home: Path, names: set[str]) -> None:
    cfg = home / "config.yaml"
    text = cfg.read_text(encoding="utf-8")
    data = yaml.safe_load(text)                          # 整份文件始终是合法 YAML
    saved = {x.name: x for x in pool.endpoints(home) if x.source == "pool"}
    assert set(saved) == names, sorted(saved)
    for i in range(N):
        if f"e{i}" in names:
            assert saved[f"e{i}"].api_key == f"key-{i}-secret" and saved[f"e{i}"].model == f"m{i}"
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600, "权限不能被放宽：里面有密钥"
    assert not [p.name for p in home.iterdir() if ".tmp" in p.name], "不留临时文件"
    assert isinstance(data, dict) and "quantman" in data, "别的节原样在"


def test_concurrent_endpoint_adds_over_http_keep_every_endpoint(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    from quantman import api

    app = FastAPI()
    app.include_router(api.router)
    codes: list[int] = []
    guard = threading.Lock()

    def add(i: int) -> None:
        with TestClient(app, base_url="http://127.0.0.1:8793") as c:      # 每个线程自己的客户端，应用是同一个
            r = c.post("/api/qm/llm/endpoints", json=_ep(i))
            with guard:
                codes.append(r.status_code)

    with ThreadPoolExecutor(max_workers=N) as ex:
        list(ex.map(add, range(N)))
    assert codes == [200] * N, sorted(codes)
    _assert_intact(home, {f"e{i}" for i in range(N)})


def test_concurrent_add_and_remove_and_model_set_do_not_lose_each_other(tmp_path, monkeypatch):
    from quantman.llm import set_config

    home = _home(tmp_path, monkeypatch)
    doomed = [_ep(1000 + i) for i in range(N // 2)]            # 这些是要被并发删掉的：删除得是真写回，不是「没有这个端点」
    pool.save_endpoints(home, [_ep(99), *doomed])
    start = threading.Barrier(N + N)                             # 40 路同时起跑

    def add(i: int) -> None:
        start.wait()
        pool.upsert_endpoint(home, _ep(i))

    def remove(i: int) -> None:
        start.wait()
        pool.remove_endpoint(home, f"e{1000 + i}")

    def set_model(i: int) -> None:
        start.wait()
        set_config(home, provider="openai_compat", base_url="http://gw.invalid/v1", api_key=f"k{i}", model=f"model-{i}")

    with ThreadPoolExecutor(max_workers=N + N) as ex:
        futs = [ex.submit(add, i) for i in range(N)] + [ex.submit(remove, i) for i in range(N // 2)] \
            + [ex.submit(set_model, i) for i in range(N // 2)]
        for f in futs:
            f.result()
    _assert_intact(home, {f"e{i}" for i in range(N)} | {"e99"})   # 该删的删了、该留的一个不少
    text = (home / "config.yaml").read_text(encoding="utf-8")
    assert "model-" in text and "k" in text, "模型端点那一路的写入也在（后写的赢，但不丢整段）"


def test_upsert_keeps_the_old_key_unless_told_otherwise(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    pool.upsert_endpoint(home, _ep(1))
    saved, existed = pool.upsert_endpoint(home, {**_ep(1), "api_key": ""})
    assert existed is True and next(x for x in saved if x.name == "e1").api_key == "key-1-secret", "没给密钥：保留原值"
    saved, existed = pool.upsert_endpoint(home, {**_ep(1), "api_key": ""}, keep_key=False)
    assert existed is True and next(x for x in saved if x.name == "e1").api_key == "", "显式清空才是清空"
    _rest, removed = pool.remove_endpoint(home, "nope")
    assert removed is False
    _rest, removed = pool.remove_endpoint(home, "e1")
    assert removed is True and [x.name for x in pool.pool_items(home)] == []


def test_separate_processes_add_endpoints_without_corrupting_the_file(tmp_path, monkeypatch):
    """命令行与命令行同时改（跨进程）：靠数据根 var/config.lock 上的文件锁。每个进程真跑一次 quantman model endpoint-add。"""
    home = _home(tmp_path, monkeypatch)
    n = 6
    procs = [subprocess.Popen(
        [sys.executable, "-m", "quantman.cli", "model", "endpoint-add", "--home", str(home), "--name", f"e{i}",
         "--provider", "openai_compat", "--base-url", f"http://gw-{i}.invalid/v1", "--model", f"m{i}",
         "--api-key", f"key-{i}-secret"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={"HOME": str(tmp_path / "fakehome"), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
             "QUANTMAN_HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}) for i in range(n)]
    outs = [p.communicate(timeout=180) for p in procs]
    assert [p.returncode for p in procs] == [0] * n, [(p.returncode, o[1][-200:]) for p, o in zip(procs, outs, strict=True)]
    _assert_intact(home, {f"e{i}" for i in range(n)})


def test_write_atomic_uses_a_private_temp_file_and_keeps_the_mode(tmp_path, monkeypatch):
    target = tmp_path / "x.yaml"
    bootstrap._write_atomic(target, "a: 1\n")
    os.chmod(target, 0o640)
    bootstrap._write_atomic(target, "a: 2\n")
    assert target.read_text(encoding="utf-8") == "a: 2\n" and stat.S_IMODE(target.stat().st_mode) == 0o640
    assert [p.name for p in tmp_path.iterdir()] == ["x.yaml"], "临时文件用完即删"
    # 临时文件一建出来就只有本人可读：config.yaml 里有模型密钥，不能有一瞬间是别人也能读的（哪怕 umask 很松）
    seen: list[int] = []
    real_replace = os.replace

    def spy(src, dst):
        seen.append(stat.S_IMODE(os.stat(src).st_mode))
        real_replace(src, dst)

    old_umask = os.umask(0o000)
    try:
        with monkeypatch.context() as m:
            m.setattr(os, "replace", spy)
            bootstrap._write_atomic(tmp_path / "fresh.yaml", "api_key: s3cret\n")
    finally:
        os.umask(old_umask)
    assert seen == [0o600] and stat.S_IMODE((tmp_path / "fresh.yaml").stat().st_mode) == 0o600
    monkeypatch.setattr(bootstrap, "_CONFIG_WRITE_LOCK", threading.Lock())
    with bootstrap.config_lock(tmp_path):
        assert (tmp_path / "var" / "config.lock").is_file()
    # 没有锁的旁观者读到的永远是完整的某一份：两次并发写同一个文件，每次 40 万字节（一次写不完，才会交织）
    def hammer(text: str) -> None:
        for _ in range(30):
            bootstrap._write_atomic(target, text * 200_000)

    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(hammer, ["a\n", "b\n"]))
    body = target.read_text(encoding="utf-8")
    assert body in ("a\n" * 200_000, "b\n" * 200_000) and [p.name for p in tmp_path.iterdir() if "x.yaml" in p.name] == ["x.yaml"]
