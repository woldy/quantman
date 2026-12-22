"""研究基准的下发、判分与汇总。

一轮基准 = 逐题：建一个隔离的数据根（合成数据 + 任务包 + 引擎数据根，不挂任何本机行情 / 面板）→ 以真实的研究流程
跑一次（同一个引擎、同一套工具与守则）→ 读 ``artifacts/answers.json`` 逐键判分 → 汇总落 ``bench/last.json``。
研究工作区落在真实数据根的 ``research/`` 下（名字 ``<时间戳>-bench-<用例>``），在研究记录里能点开看它到底怎么做的。

隔离靠三样：数据根换成沙盒数据根（``QUANTMAN_HOME``）、``QUANTMAN_MARKET / QUANTMAN_DB / QUANTMAN_PANEL`` 指到
不存在的位置（否则工具层会回落到本机的示例路径）、不建 finhack 项目。模型端点仍用你在真实数据根里配的那个。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .._proc import spawn_kwargs
from ..paths import data_root
from . import cases as C
from .cases import Case

RESULTS_DIR = "bench/results"
LAST = "bench/last.json"
STATE = "var/bench_state.json"
LOG = "var/bench.log"
DEFAULT_MAX_TURNS = 40
DEFAULT_TIMEOUT_S = 1800.0


class BenchError(RuntimeError):
    """基准跑不起来（已有一轮在跑、用例不存在）。"""


def case_root(root: Path, case_id: str) -> Path:
    return Path(root) / "bench" / case_id / "data_root"


def setup(root: Path, case: Case, *, force: bool = False) -> tuple[Path, list[str]]:
    """这一题的沙盒数据根：没建过就 init + 生成数据（确定性：重复生成结果相同，所以建过就复用）。"""
    cr = case_root(root, case.id)
    if force and cr.exists():
        import shutil

        shutil.rmtree(cr)
    if (cr / "config.yaml").is_file():
        return cr, []
    from ..bootstrap import init

    cr.mkdir(parents=True, exist_ok=True)
    rep = init(cr, skip_finhack=True, panel="")     # 不建 finhack 项目、不挂本机面板
    files = C.prepare(case, cr)
    return cr, [str(w) for w in rep.warnings] or files


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(p: Path, data: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def sandbox_env(cr: Path) -> dict[str, str]:
    """把工具层的数据指针全锁进沙盒：行情 / sqlite / 面板都指向不存在的位置，免得回落到本机示例路径。"""
    return {"QUANTMAN_MARKET": str(cr / "no-hub"), "QUANTMAN_DB": str(cr / "no-hub" / "db" / "none.sqlite"),
            "QUANTMAN_PANEL": str(cr / "no-hub" / "panel.parquet")}


def run_case(root: Path, case: Case, *, provider: str | None = None, max_turns: int = DEFAULT_MAX_TURNS,
             timeout_s: float = DEFAULT_TIMEOUT_S, force: bool = False, research_fn=None) -> dict:
    """跑一题并判分。``research_fn`` 可注入（测试用零 token 替身）；缺省是真实的研究流程。"""
    from .. import agent
    from ..pool import classify, pick, read_from

    root = Path(root)
    cr, notes = setup(root, case, force=force)
    ws = agent.new_workspace(root, f"bench-{case.id}")
    prompt = case.prompt.format(root=cr)
    ep = None if (provider or "").lower() == "fake" else pick(root)
    stderr_p = ws / "work" / "stderr.log"
    t0 = time.time()
    fn = research_fn or agent.research
    rc, result = fn(prompt, root=cr, workspace=ws, provider=provider, yolo=True, max_turns=max_turns,
                    timeout_s=timeout_s, tag=f"bench:{case.id}",
                    endpoint=ep.env() if ep else None, endpoint_name=ep.name if ep else "",
                    env_extra=sandbox_env(cr))
    answer = _read_json(ws / "artifacts" / "answers.json")
    keys = C.grade(case, answer, C.truth(case, cr))
    required = list(case.schema)
    passed = sum(1 for k in keys if k["ok"] and k["key"] in required)
    usage = result.get("usage") or {}
    limited = classify(read_from(stderr_p)) if rc not in (0, 6) else None
    deg = (_read_json(ws / "work" / "session.json") or {}).get("degenerate") or {}
    return {"case": case.id, "title": case.title, "tests": case.tests, "trap": case.trap, "domain": case.domain,
            "keys": keys, "passed": passed, "required": len(required), "all_pass": passed == len(required),
            "rc": rc, "seconds": round(time.time() - t0, 1), "turns": result.get("num_turns"),
            "usage": usage, "has_report": (ws / "artifacts" / "report.md").is_file(),
            "has_answers": answer is not None, "rate_limited": limited[0] if limited else "",
            "degenerate": deg,          # 模型输出退化（乱码 / 空转）：是模型的抽风，不是研究方法的错——单独记
            "workspace": str(ws), "slug": ws.name, "endpoint": ep.name if ep else (provider or ""),
            "setup_notes": notes}


def _state_path(root: Path) -> Path:
    return Path(root) / STATE


def _set_state(root: Path, **kw: Any) -> dict:
    p = _state_path(root)
    st = _read_json(p) or {}
    st.update(kw)
    _write_json(p, st)
    return st


def status(root: Path | None = None) -> dict:
    """这一轮基准的状态：在不在跑、跑到第几题、上一轮什么时候结束。进程已不在就如实标成结束。"""
    root = Path(root) if root is not None else data_root()
    st = _read_json(_state_path(root)) or {}
    if st.get("running"):
        from .._proc import alive

        pid = int(st.get("pid") or 0)
        if not pid or not alive(pid):
            st["running"] = False
            st["finished_at"] = st.get("finished_at") or time.strftime("%Y-%m-%dT%H:%M:%S%z")
            _write_json(_state_path(root), st)
    return st


def run(cases: list[str] | None = None, *, root: Path | None = None, provider: str | None = None,
        max_turns: int = DEFAULT_MAX_TURNS, timeout_s: float = DEFAULT_TIMEOUT_S, force: bool = False,
        research_fn=None, out=print) -> dict:
    """同步跑一轮（全部用例或点名的几个），返回汇总并落盘。"""
    root = Path(root) if root is not None else data_root()
    cs = [C.get(i) for i in (cases or [])] or list(C.CASES)
    for i in cases or []:
        C.get(i)                                           # 不存在的用例：KeyError 直接抛，不静默跳过
    stamp = time.strftime("%Y%m%d-%H%M%S")
    results: list[dict] = []
    _set_state(root, running=True, pid=os.getpid(), started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
               done=[], current="", total=len(cs), finished_at="")
    try:
        for c in cs:
            _set_state(root, current=c.id)
            out(f"【{c.id}】{c.title}——{c.tests}")
            r = run_case(root, c, provider=provider, max_turns=max_turns, timeout_s=timeout_s, force=force,
                         research_fn=research_fn)
            results.append(r)
            head = "✓ 全部通过" if r["all_pass"] else f"✗ {r['passed']}/{r['required']} 键通过"
            if r.get("degenerate"):
                head += f"  ⚠ 模型输出退化：{str(r['degenerate'].get('why') or '')[:60]}"
            out(f"  {head}（{r['turns'] or '—'} 轮 / {r['seconds']}s / {r['workspace']}）")
            for k in r["keys"]:
                out(f"    {'✓' if k['ok'] else '✗'} {k['key']}：期望 {k['expected']}，得到 {k['got']}（{k['note']}）")
            _set_state(root, done=[x["case"] for x in results])
    finally:
        _set_state(root, running=False, current="", finished_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    summary = summarize(results, stamp=stamp)
    _write_json(root / RESULTS_DIR / f"{stamp}.json", summary)
    _write_json(root / LAST, summary)
    out(f"基准得分：{summary['passed_cases']}/{summary['total_cases']} 题全对，"
        f"逐键 {summary['passed_keys']}/{summary['total_keys']}（{summary['score_text']}）——{root / LAST}")
    return summary


def summarize(results: list[dict], *, stamp: str = "") -> dict:
    pk = sum(r["passed"] for r in results)
    tk = sum(r["required"] for r in results)
    return {"at": stamp or time.strftime("%Y%m%d-%H%M%S"), "cases": results, "passed_cases": sum(r["all_pass"] for r in results),
            "total_cases": len(results), "passed_keys": pk, "total_keys": tk,
            "score_text": f"{(100 * pk / tk) if tk else 0:.0f}%"}


def last(root: Path | None = None) -> dict | None:
    return _read_json((Path(root) if root is not None else data_root()) / LAST)


def history(root: Path | None = None, limit: int = 20) -> list[dict]:
    d = (Path(root) if root is not None else data_root()) / RESULTS_DIR
    out = []
    if d.is_dir():
        for p in sorted(d.glob("*.json"), reverse=True)[:limit]:
            s = _read_json(p) or {}
            out.append({"at": s.get("at") or p.stem, "score_text": s.get("score_text"), "passed_cases": s.get("passed_cases"),
                        "total_cases": s.get("total_cases"), "passed_keys": s.get("passed_keys"), "total_keys": s.get("total_keys")})
    return out


def overview(root: Path | None = None) -> dict:
    return {"cases": [{"id": c.id, "title": c.title, "tests": c.tests, "domain": c.domain, "keys": list(c.schema)} for c in C.CASES],
            "last": last(root), "history": history(root), "state": status(root)}


def start(cases: list[str] | None = None, *, root: Path | None = None, max_turns: int = DEFAULT_MAX_TURNS,
          timeout_s: float = DEFAULT_TIMEOUT_S, provider: str | None = None) -> dict:
    """后台起一轮：独立进程、日志落 ``var/bench.log``；状态在 ``var/bench_state.json``。

    ``provider`` 原样传给子进程（``fake`` = 零 token 冒烟）：此前被丢掉，写了 ``--provider fake`` 的后台轮照样去连真端点。
    """
    root = Path(root) if root is not None else data_root()
    for i in cases or []:
        C.get(i)
    if status(root).get("running"):
        raise BenchError("已有一轮基准在跑，等它结束或看 var/bench.log")
    log = root / LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "quantman.cli", "bench", "run", "--home", str(root),
           "--max-turns", str(max_turns), "--timeout", str(timeout_s)]
    for i in cases or []:
        cmd += ["--case", i]
    if provider:
        cmd += ["--provider", provider]
    with open(log, "ab") as fh:
        p = subprocess.Popen(cmd, cwd=str(root), stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
                             env={**os.environ, "PYTHONUNBUFFERED": "1"}, **spawn_kwargs())   # 进程组参数按平台给：Windows 上 start_new_session 不生效
    return _set_state(root, running=True, pid=p.pid, started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                      done=[], current="", total=len(cases or C.CASES), finished_at="", log=str(log))
