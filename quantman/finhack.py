"""finhack 调用层：把 finhack 当外部程序（命令行 + 自带 HTTP 接口），不 import finhack。

- 数据根里的 ``finhack_project/`` 是 QuantMan 自建的 finhack 项目：策略与回测写这里；
- 行情目录以符号链接只读挂接（``quantman init``），所以本层**一律拒绝**会往共享行情目录写的命令
  （``collector`` 任意动作、``kline cache``）；
- 回测类命令默认注入 ``FINHACK_RULE_MODE=versioned``（按模拟当日有效的规则版本撮合；研究门禁要求这一
  口径）；需要显式研究其他口径时由调用方传 ``env_extra`` 覆盖，
  运行记录会如实写下当时的环境，门禁据此裁决；
- 读结果 pkl / 读 panel.parquet 需要 pandas 与 finhack 的类定义：统一用 finhack 自己的解释器
  （``<finhack>/bin/python``）起子进程，输出 JSON。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from .doctor import NO_BYTECODE_ENV, resolve_finhack_bin, safe_path_flags
from .paths import data_root

DEFAULT_RULE_MODE = "versioned"
DEFAULT_TIMEOUT_S = 1800.0
HTTP_TIMEOUT_S = 10.0
RUNS_DIR = "work/finhack_runs"
SAVED_RE = "回测结果已保存:"
TAIL_CHARS = 2000

# 会往（只读挂接的）行情目录写的命令：QuantMan 永不执行
REFUSED_COMMANDS = {
    "collector": "采集行情会写入共享的只读挂接目录；新数据由数据中枢（finhack-dc）生产，不在 QuantMan 里采集",
    ("kline", "cache"): "构建 K 线缓存会写入共享的只读挂接目录；QuantMan 不执行 kline cache",
}


class FinhackError(RuntimeError):
    """finhack 不可用、命令被拒绝或执行失败。"""


@dataclass
class CliResult:
    returncode: int
    cmd: list[str]
    cwd: str
    env: dict[str, str]
    duration_s: float
    saved_result: str = ""
    stdout_tail: str = ""
    stderr_tail: str = ""
    record: str = ""       # 运行记录 json 路径（给了 runs_dir 时）


def finhack_bin(explicit: str | None = None, root: Path | None = None) -> str:
    path = resolve_finhack_bin(explicit, root)
    if not path:
        raise FinhackError("未找到 finhack 可执行文件（见 docs/finhack-environment.md）")
    return path


def project_path(root: Path | None = None) -> Path:
    return (Path(root) if root is not None else data_root()) / "finhack_project"


def ensure_project(root: Path | None = None) -> Path:
    proj = project_path(root)
    if not (proj / ".proj").exists():
        try:
            finhack_bin(None, root)
        except FinhackError as e:
            # init 找不到 finhack 时只是 skip（退出码 0）：照旧提示「先执行 init」会让人原地打转（文档逐项验证 D6-08）。
            # 真实原因与做法在这里说清；finhack 找得到而项目没建，才让人去 init
            raise FinhackError(f"{e}——所以 `quantman init` 没有建 finhack 项目（{proj}）。装好 finhack 后执行 "
                               f"`quantman init --finhack-bin <可执行文件路径>`") from e
        raise FinhackError(f"{proj} 不是 finhack 项目：先执行 `quantman init`")
    return proj


def refuse_reason(args: list[str]) -> str:
    """命令是否会写共享行情目录；是则返回拒绝理由，否则空串。"""
    if not args:
        return ""
    head = args[0]
    if head in REFUSED_COMMANDS:
        return REFUSED_COMMANDS[head]
    if len(args) > 1 and (head, args[1]) in REFUSED_COMMANDS:
        return REFUSED_COMMANDS[(head, args[1])]
    return ""


def _tail(text: str, n: int = TAIL_CHARS) -> str:
    return text[-n:] if len(text) > n else text


def run_cli(args: list[str], *, root: Path | None = None, finhack: str | None = None,
            env_extra: dict[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT_S,
            rule_mode: str | None = DEFAULT_RULE_MODE, runs_dir: Path | None = None) -> CliResult:
    """在自建 finhack 项目里跑一条 finhack 命令。被拒绝的命令抛 FinhackError，不执行。"""
    reason = refuse_reason(args)
    if reason:
        raise FinhackError(f"已拒绝执行 finhack {' '.join(args)}：{reason}")
    if not args:
        raise FinhackError("finhack 命令不能为空")
    proj = ensure_project(root)
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ") if k in os.environ}
    env.update(NO_BYTECODE_ENV)      # finhack 源码树只读：不落字节码缓存
    env.update(env_extra or {})
    env.setdefault("FINHACK_RULE_MODE", rule_mode or "")
    if not env["FINHACK_RULE_MODE"]:
        env.pop("FINHACK_RULE_MODE")
    cmd = [finhack_bin(finhack, root), *args]
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, cwd=str(proj), env=env, capture_output=True, text=True,
                           timeout=timeout, check=False)
        rc, out, err = p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired as e:
        rc, out, err = 124, e.stdout or "", e.stderr or ""   # type: ignore[assignment]
        err = (err if isinstance(err, str) else err.decode("utf-8", "replace")) + f"\n超时（>{timeout:.0f}s）"
    except OSError as e:
        raise FinhackError(f"无法执行 {cmd[0]}：{e}") from e
    dur = round(time.monotonic() - t0, 2)
    saved = ""
    for line in (err + "\n" + out).splitlines():
        if SAVED_RE in line:
            saved = line.split(SAVED_RE, 1)[1].strip()
    res = CliResult(returncode=rc, cmd=cmd, cwd=str(proj), env=env, duration_s=dur,
                    saved_result=saved, stdout_tail=_tail(out), stderr_tail=_tail(err))
    if runs_dir is not None:
        runs_dir.mkdir(parents=True, exist_ok=True)
        rec = runs_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{args[0]}.json"
        res.record = str(rec)
        rec.write_text(json.dumps(asdict(res), ensure_ascii=False, indent=2), encoding="utf-8")
    return res


# ------------------------------------------------------------------ finhack 解释器内的只读脚本
_READ_RESULT = r'''
import json, pickle, sys
d = pickle.load(open(sys.argv[1], "rb"))
keep = {k: d.get(k) for k in ("instance_id", "market", "strategy", "freq", "start_date",
                              "end_date", "cash", "create_time")}
p = d.get("performance") or {}
keep["indicators"] = p.get("indicators") or {}
for k in ("turnover", "win_ratio", "trade_num", "benchmark"):
    if k in p:
        keep[k] = p[k]
keep["trade_count"] = len(d.get("trades") or [])
dh = d.get("daily_history")
keep["daily_history_len"] = len(dh) if dh is not None else 0
print(json.dumps(keep, ensure_ascii=False, default=str))
'''

_PANEL = r'''
import json, sys
import pandas as pd
import pyarrow.parquet as pq
path, action = sys.argv[1], sys.argv[2]
if action == "info":
    pf = pq.ParquetFile(path)
    names = pf.schema_arrow.names
    out = {"path": path, "rows": pf.metadata.num_rows, "columns": len(names),
           "index": [n for n in names if n in ("time", "code")],
           "names_head": names[:int(sys.argv[3]) if len(sys.argv) > 3 else 40]}
    print(json.dumps(out, ensure_ascii=False))
else:
    start, end = sys.argv[3], sys.argv[4]
    cols = [c for c in sys.argv[5].split(",") if c] if len(sys.argv) > 5 and sys.argv[5] else None
    df = pd.read_parquet(path, columns=cols)
    sub = df.loc[start:end] if (start and end) else df
    rec = {"rows": int(len(sub)), "columns": list(map(str, sub.columns))[:60],
           "start": str(sub.index.get_level_values(0).min()) if len(sub) else "",
           "end": str(sub.index.get_level_values(0).max()) if len(sub) else ""}
    if len(sys.argv) > 6 and sys.argv[6]:
        dest = sys.argv[6]
        sub.reset_index().to_parquet(dest) if dest.endswith(".parquet") else sub.reset_index().to_csv(dest, index=False)
        rec["written"] = dest
    else:
        rec["head"] = sub.reset_index().head(8).astype(str).to_dict("records")
    print(json.dumps(rec, ensure_ascii=False, default=str))
'''


def run_in_finhack(code: str, argv: list[str], *, finhack: str | None = None,
                   timeout: float = 120.0) -> dict:
    """用 finhack 自己的解释器跑一段只读脚本，解析其 JSON 输出。"""
    exe = finhack_bin(finhack)
    py = Path(exe).parent / "python"
    if not os.access(py, os.X_OK):
        raise FinhackError(f"finhack 解释器不可执行：{py}")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update(NO_BYTECODE_ENV)
    try:
        p = subprocess.run([py, *safe_path_flags(py), "-c", code, *argv], capture_output=True, text=True,
                           timeout=timeout, check=False, env=env)
    except subprocess.TimeoutExpired as e:
        raise FinhackError(f"finhack 解释器超时（>{timeout:.0f}s）") from e
    if p.returncode != 0:
        raise FinhackError(f"finhack 解释器脚本失败（退出码 {p.returncode}）：{_tail(p.stderr or '', 600)}")
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as e:
        raise FinhackError(f"finhack 解释器输出不是 JSON：{_tail(p.stdout, 400)}") from e


def read_backtest_result(pkl_path: str | Path, *, finhack: str | None = None) -> dict:
    """回测结果 pkl → 指标字典（total_return / annual_return / sharpe_ratio / max_drawdown …）。"""
    pkl_path = Path(pkl_path)
    if not pkl_path.is_file():
        raise FinhackError(f"回测结果文件不存在：{pkl_path}")
    return run_in_finhack(_READ_RESULT, [str(pkl_path)], finhack=finhack)


def panel_info(path: str | Path, *, finhack: str | None = None) -> dict:
    """panel.parquet 概况（行数、列数、索引）——只读元数据，不加载整表。"""
    path = Path(path)
    if not path.is_file():
        raise FinhackError(f"panel 文件不存在：{path}")
    return run_in_finhack(_PANEL, [str(path), "info", "60"], finhack=finhack)


def panel_slice(path: str | Path, start: str, end: str, *, columns: list[str] | None = None,
                out: str | Path | None = None, finhack: str | None = None) -> dict:
    """按时间区间（可选列）切 panel：不传 out 返回前 8 行样例，传 out 则落 parquet/csv 并返回概况。"""
    path = Path(path)
    if not path.is_file():
        raise FinhackError(f"panel 文件不存在：{path}")
    if out is not None:
        out_p = Path(out)
        if out_p.suffix not in (".parquet", ".csv"):
            raise FinhackError("out 只支持 .parquet 或 .csv")
        out_p.parent.mkdir(parents=True, exist_ok=True)
    return run_in_finhack(_PANEL, [str(path), "slice", start, end, ",".join(columns or []),
                                   str(out) if out else ""], finhack=finhack, timeout=600.0)


# ------------------------------------------------------------------ finhack 自带 HTTP 接口
API_READ_PREFIXES = ("/api/markets", "/api/factors", "/api/factor_data", "/api/factor_detail",
                     "/api/factor_corr", "/api/factor_coverage", "/api/backtests", "/api/backtest/",
                     "/api/models", "/api/strategies", "/api/strategy_file", "/api/data_coverage",
                     "/api/data_detail", "/api/check_report", "/api/vendors", "/api/task/")


def check_read_path(path: str) -> str:
    """只读通道的路径规矩（只放行 GET 且只读前缀；写接口一律拒绝）：通过就回补了前导斜杠的路径。

    反代接口在「这台机器配没配引擎」之前先查它——没配引擎时非只读路径仍应被拒，而不是被当成「不可用」放过去。
    """
    if not path.startswith("/"):
        path = "/" + path
    if not path.startswith(API_READ_PREFIXES):
        raise FinhackError(f"只放行只读端点（{'、'.join(API_READ_PREFIXES[:4])} …），拒绝：{path}")
    # 纵深防御：白名单之外再拦一道触发/删除类路径（run/*、*delete*）
    bare = path.split("?", 1)[0].lower()
    if "/run/" in bare or "delete" in bare:
        raise FinhackError(f"只读通道不接受触发或删除类端点：{path}")
    return path


def api_get(path: str, *, base_url: str = "http://127.0.0.1:5000", timeout: float = HTTP_TIMEOUT_S) -> dict:
    """调 finhack 自带 HTTP 接口的只读端点（路径规矩见 :func:`check_read_path`）。"""
    path = check_read_path(path)
    base = base_url.rstrip("/")
    try:
        # 本机服务不走系统代理
        with build_opener(ProxyHandler({})).open(base + path, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            status = resp.status
    except OSError as e:
        raise FinhackError(f"finhack 服务不可达（{base}）：{e}；在 finhack 项目目录执行 `finhack server run` 后重试") from e
    try:
        return {"status": status, "data": json.loads(body)}
    except ValueError as e:
        raise FinhackError(f"finhack 接口返回的不是 JSON（HTTP {status}）：{body[:200]}") from e
