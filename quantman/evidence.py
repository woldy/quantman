"""证据封存与离线校验：门禁通过那一刻，把证据文件与结果文件的哈希、用到的数据文件的指纹记下来；之后随时可复核。

为什么要有它：``work/verdict.json`` 只写了「过了」，不记证据长什么样——事后有人改了结果文件或研报，裁决看起来仍然有效。
（对标 ARTEX 的 evidence-verify：导出包可离线校验，防事后改一个附件重打包。）

- 封存（``seal``）：sha256 登记证据（attestations.json 的 script / result）、研报、finhack 运行记录里落在工作区内的结果文件；
  数据文件（行情 parquet / 面板等，在工作区之外、只读挂接的）只记指纹（路径、大小、修改时间）——几 GB 的文件不做全量哈希。
- 校验（``verify``）：重算并逐个点名——改了（changed）、没了（missing）、数据变过（data_changed）。
- 它证明的是「裁决之后证据没被动过」，不是「裁决本身不可伪造」：verdict.json 自己没有签名。这一点如实写在页面上。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from . import gates

SEAL_KEY = "seal"
MAX_HASH_BYTES = 512 * 1024 * 1024     # 超过 512 MB 的结果文件只记大小与修改时间（哈希一次要几十秒）


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fingerprint(p: Path) -> dict[str, Any]:
    try:
        st = p.stat()
    except OSError:
        return {"path": str(p), "missing": True}
    fp: dict[str, Any] = {"path": str(p), "size": st.st_size, "mtime": int(st.st_mtime)}
    if p.is_file() and st.st_size <= MAX_HASH_BYTES:
        fp["sha256"] = _sha256(p)
    return fp


def _inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


def evidence_files(ws: Path) -> list[str]:
    """要封存的工作区文件（相对路径，去重排序）：登记的证据脚本与结果、研报、落在工作区内的回测结果文件。"""
    ws = Path(ws)
    att = gates.load_attestations(ws)
    files: set[Path] = set()
    for item in gates.load_evidence(att):
        for k in ("script", "result"):
            v = item.get(k)
            if v and _inside(ws / str(v), ws) and (ws / str(v)).is_file():
                files.add(ws / str(v))
    for p in gates.find_reports(ws):
        if p.is_file():
            files.add(p)
    for rec in gates.load_runs(ws):
        v = rec.get("saved_result") or rec.get("saved") or ""
        if v and _inside(Path(v), ws) and Path(v).is_file():
            files.add(Path(v))
    return sorted(str(p.relative_to(ws)) for p in files)


DATA_SUFFIXES = (".parquet", ".csv", ".json", ".sqlite", ".db")


def looks_like_data_path(v: str) -> bool:
    """工具参数里的这个值像不像「一个数据文件」：单行、不太长、后缀是行情 / 面板 / 库文件（可带 ``::切片`` 后缀）。

    只看后缀与形状，**不看目录名**。过去这里写死了「路径含 /data/」——那是开发机数据中枢的目录名；
    别人的行情放在别处（Windows 上还是反斜杠路径）就永远认不出来，证据封存里的「数据变过」会静默失效。
    """
    if not v or "\n" in v or len(v) >= 400:
        return False
    name = re.split(r"::", v, maxsplit=1)[0].strip().replace("\\", "/")
    return name.lower().endswith(DATA_SUFFIXES)


def data_files(ws: Path) -> list[Path]:
    """研究过程中读过的、工作区之外的数据文件：从事件流的工具调用参数里取（值像一个数据文件、且真实存在）。
    这类文件是只读挂接的行情 / 面板，会被数据中枢更新——所以只记指纹，校验时变过就提示「结论所依据的数据变了」。"""
    ws = Path(ws)
    out: set[Path] = set()
    p = ws / "work" / "stream.jsonl"
    if not p.is_file():
        return []
    try:
        with p.open("rb") as fh:
            for raw in fh:
                if b'"tool_use"' not in raw:
                    continue
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                msg = e.get("message") if isinstance(e.get("message"), dict) else {}
                for b in msg.get("content") or []:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                    for k in ("path", "file_path", "panel"):
                        v = str(inp.get(k) or "")
                        if not looks_like_data_path(v):
                            continue
                        q = Path(v.split("::")[0].strip())
                        if q.is_file() and not _inside(q, ws):
                            out.add(q)
    except OSError:
        return []
    return sorted(out)


def snapshot(ws: Path) -> dict[str, Any]:
    ws = Path(ws)
    files = {rel: _fingerprint(ws / rel) for rel in evidence_files(ws)}
    for rel, fp in files.items():                 # 工作区内的文件路径用相对的：工作区会被归档、搬家
        fp["path"] = rel
    return {"files": files, "data": [_fingerprint(p) for p in data_files(ws)],
            "sealed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "version": 1}


def seal(ws: Path) -> dict[str, Any]:
    """把当前证据状态写进 verdict.json 的 ``seal``（没有 verdict.json 就建一份只带 seal 的）。返回快照。"""
    ws = Path(ws)
    snap = snapshot(ws)
    p = ws / "work" / "verdict.json"
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(rec, dict):
            rec = {}
    except (OSError, ValueError):
        rec = {}
    rec[SEAL_KEY] = snap
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name("verdict.json.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return snap


def sealed(ws: Path) -> dict[str, Any] | None:
    try:
        rec = json.loads((Path(ws) / "work" / "verdict.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    s = rec.get(SEAL_KEY) if isinstance(rec, dict) else None
    return s if isinstance(s, dict) and s.get("files") is not None else None


def verify(ws: Path) -> dict[str, Any]:
    """对照封存时的快照重算。退出语义由调用方按 ``ok`` 决定；没有封存过如实报 ``unsealed``。"""
    ws = Path(ws)
    s = sealed(ws)
    out: dict[str, Any] = {"ok": False, "sealed_at": "", "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                           "checked": 0, "changed": [], "missing": [], "data_changed": [], "new_files": [], "unsealed": False}
    if s is None:
        out["unsealed"] = True
        out["detail"] = "这份裁决没有封存证据（旧工作区，或裁决由不封存的路径写入）"
        return out
    out["sealed_at"] = str(s.get("sealed_at") or "")
    now = snapshot(ws)
    old = s.get("files") or {}
    for rel, fp in now["files"].items():
        out["checked"] += 1
        o = old.get(rel)
        if o is None:
            out["new_files"].append(rel)
        elif (o.get("sha256") and fp.get("sha256") and o["sha256"] != fp["sha256"]) or (
                not o.get("sha256") and (o.get("size"), o.get("mtime")) != (fp.get("size"), fp.get("mtime"))):
            out["changed"].append({"file": rel, "sealed_at_size": o.get("size"), "now_size": fp.get("size")})
    for rel in old:
        if rel not in now["files"]:
            out["missing"].append(rel)
    old_data = {d.get("path"): d for d in (s.get("data") or [])}
    for d in now["data"]:
        o = old_data.get(d["path"])
        if o is not None and (o.get("size"), o.get("mtime")) != (d.get("size"), d.get("mtime")):
            out["data_changed"].append({"path": d["path"], "sealed_at_mtime": o.get("mtime"), "now_mtime": d.get("mtime")})
    out["ok"] = not (out["changed"] or out["missing"])
    out["detail"] = ("证据与封存时一致" if out["ok"] else
                     f"改过 {len(out['changed'])} 个、缺失 {len(out['missing'])} 个") + (
        f"；数据文件变过 {len(out['data_changed'])} 个（结论所依据的数据更新过）" if out["data_changed"] else "")
    return out


def render(res: dict[str, Any]) -> str:
    if res.get("unsealed"):
        return f"[—] 证据校验：{res['detail']}"
    head = "[✓]" if res["ok"] else "[✗]"
    lines = [f"{head} 证据校验：{res['detail']}（封存于 {res['sealed_at']}，核对 {res['checked']} 个文件）"]
    for x in res["missing"]:
        lines.append(f"    缺失：{x}")
    for x in res["changed"]:
        lines.append(f"    改过：{x['file']}（封存时 {x['sealed_at_size']} 字节 → 现在 {x['now_size']} 字节）")
    for x in res["data_changed"]:
        lines.append(f"    数据变过：{x['path']}")
    for x in res["new_files"][:20]:
        lines.append(f"    封存后新增（未参与裁决）：{x}")
    return "\n".join(lines)
