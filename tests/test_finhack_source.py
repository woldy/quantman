"""镜像构建取 finhack 源码的对赌用例（deploy/finhack/fetch-source.py）：本地包优先、校验和不符即停、
包结构不对即停、下载不了要说清三条路。全部用临时目录里现造的假源码包，零网络。"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "finhack" / "fetch-source.py"
NAME = "finhack-src.tar.gz"

if not SCRIPT.is_file():
    pytest.skip("非源码检出形态（没有 deploy/finhack/fetch-source.py）", allow_module_level=True)


def _load():
    spec = importlib.util.spec_from_file_location("qm_fetch_source", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _add(tf: tarfile.TarFile, name: str, body: str) -> None:
    data = body.encode()
    info = tarfile.TarInfo(name)
    info.size, info.mtime, info.mode = len(data), 0, 0o644
    tf.addfile(info, io.BytesIO(data))


def _make_tarball(path: Path, *, top: str = "finhack-abc1234", version: str = "9.9.9",
                  extra_top: str = "", escape: bool = False) -> None:
    """造一个假源码包：顶层目录里有 setup.py 与 finhack/__init__.py。"""
    with tarfile.open(path, "w:gz") as tf:
        _add(tf, f"{top}/setup.py", "# setup\n")
        _add(tf, f"{top}/finhack/__init__.py", f"__version__ = '{version}'\n")
        _add(tf, f"{top}/requirements.txt", "# reqs\n")
        if extra_top:
            _add(tf, f"{extra_top}/setup.py", "# other\n")
        if escape:
            _add(tf, "../../escape.txt", "pwn\n")


def _write_sha(path: Path, digest: str) -> None:
    path.with_name(path.name + ".sha256").write_text(f"{digest}  {path.name}\n")


def _run(mod, argv: list[str]) -> tuple[int, str]:
    code, buf, err = 0, io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        sys.argv = ["fetch-source.py", *argv]
        try:
            mod.main()
        except SystemExit as e:
            code = int(e.code or 0)
    return code, buf.getvalue() + err.getvalue()


def test_local_tarball_is_extracted_to_out_finhack(tmp_path):
    dist, out = tmp_path / "dist", tmp_path / "out"
    dist.mkdir()
    _make_tarball(dist / NAME, version="0.0.3.dev2")
    _write_sha(dist / NAME, hashlib.sha256((dist / NAME).read_bytes()).hexdigest())
    code, text = _run(_load(), ["--dist", str(dist), "--out", str(out)])   # 不给 --url：本地包在就不该去下载
    assert code == 0, text
    assert (out / "finhack" / "setup.py").is_file() and (out / "finhack" / "finhack" / "__init__.py").is_file()
    assert "0.0.3.dev2" in text and "校验和通过" in text and "本地源码包" in text
    assert not (out / "_dl").exists(), "临时解包目录要清掉（它会被打进镜像层）"


def test_checksum_mismatch_aborts(tmp_path):
    dist, out = tmp_path / "dist", tmp_path / "out"
    dist.mkdir()
    _make_tarball(dist / NAME)
    _write_sha(dist / NAME, "0" * 64)
    code, text = _run(_load(), ["--dist", str(dist), "--out", str(out)])
    assert code == 1 and "校验和不符" in text
    assert not (out / "finhack").exists(), "对不上校验和的包一个文件都不能落地"


def test_git_archive_layout_and_codeload_layout_both_land_in_finhack(tmp_path):
    """git archive 的顶层目录是 finhack-src/，codeload 是 finhack-<sha>/：两种都得挪到 <out>/finhack。"""
    mod = _load()
    for top in ("finhack-src", "finhack-71e16e1cd56717284c8b32ff9e9debed68f3ac48"):
        dist, out = tmp_path / top / "dist", tmp_path / top / "out"
        dist.mkdir(parents=True)
        _make_tarball(dist / NAME, top=top)
        code, text = _run(mod, ["--dist", str(dist), "--out", str(out)])
        assert code == 0, text
        assert (out / "finhack" / "setup.py").is_file()


def test_two_top_level_dirs_aborts(tmp_path):
    dist, out = tmp_path / "dist", tmp_path / "out"
    dist.mkdir()
    _make_tarball(dist / NAME, extra_top="finhack-other")
    code, text = _run(_load(), ["--dist", str(dist), "--out", str(out)])
    assert code == 1 and "顶层目录" in text


def test_nothing_local_and_no_url_aborts(tmp_path):
    dist, out = tmp_path / "dist", tmp_path / "out"
    dist.mkdir()
    code, text = _run(_load(), ["--dist", str(dist), "--out", str(out)])
    assert code == 1 and "没给 --url" in text


def test_download_failure_names_the_three_ways_out(tmp_path):
    dist, out = tmp_path / "dist", tmp_path / "out"
    dist.mkdir()
    # 本机回环的丢弃端口：连接被拒，不依赖外网
    code, text = _run(_load(), ["--dist", str(dist), "--out", str(out),
                                "--url", "http://127.0.0.1:9/finhack.tar.gz"])
    assert code == 1 and "下载 finhack 源码包失败" in text
    for needle in ("make-finhack-tarball.sh", "QUANTMAN_BUILD_TARGET=app-slim"):
        assert needle in text, f"下载失败要告诉用户这条路：{needle}"
    assert not (out / "finhack").exists()


def test_tar_with_escaping_path_is_rejected(tmp_path):
    """解包用 data 过滤器：越界路径的成员直接拒绝，不往解包目录外面写。"""
    dist, out = tmp_path / "dist", tmp_path / "out"
    dist.mkdir()
    _make_tarball(dist / NAME, escape=True)
    code, text = _run(_load(), ["--dist", str(dist), "--out", str(out)])
    assert code == 1 and "解不开" in text
    assert not (tmp_path / "escape.txt").exists() and not (out / "finhack").exists()
