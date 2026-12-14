"""quantman gate：确定性研究门禁（纯标准库；判断归模型，事实归代码）。

四道门，输入是一个研究工作区（``quantman research`` 或会话任务的目录）：

| 门 | 看什么 | 通过条件 |
|---|---|---|
| ``attestations`` | ``attestations.json`` | lookahead / survivorship / rule_mode 三项声明齐全且非空 |
| ``rule_mode`` | ``work/finhack_runs/*.json`` | 至少有一条回测运行记录，且每条回测记录的 ``FINHACK_RULE_MODE`` 都是 versioned；
  没有回测记录时，必须在 ``rule_mode`` 声明里明写「未回测」（纯因子筛洗类研究），否则不通过 |
| ``universe`` | 声明 + 代码 | 幸存者偏差声明写明用了含退市股的股票池（panel.parquet / 退市 / delisted） |
| ``lookahead`` | 声明 + ``*.py`` 静态扫描 | 有前视偏差声明；特征/因子/信号的赋值行里没有 ``shift(-n``；用到财务字段时代码里出现 ``ann_date`` |
| ``numbers`` | ``artifacts/*.md`` 与结果 | 研报里每个带小数或百分号的数字，都能在回测结果、运行参数或**登记的证据文件**里按打印精度找到 |

证据登记（attestations.json 的 ``evidence``）：自己用 pandas 算出的 IC / 分层收益等，结果落 ``work/*.json``，
并登记 ``{"result": "work/ic_summary.json", "script": "work/ic_analysis.py"}``。门禁核对：结果文件读得出、
脚本存在、结果不早于脚本（脚本改过没重跑 = 过期数字）、都在工作区内；任一条不满足即不通过。
证据链是「脚本 → 结果文件 → 研报数字」：审稿人据此回查脚本本身对不对。

fail-closed：缺文件、缺记录、读不出结果，都算不通过。所有判定都是确定性的，不调模型。
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

RUNS_GLOB = "work/finhack_runs/*.json"
ATTESTATION_FILES = ("attestations.json", "notes/attestations.json")
REQUIRED_ATTESTATIONS = ("lookahead", "survivorship", "rule_mode")
INCLUSIVE_UNIVERSE_MARKERS = ("退市", "delisted", "panel.parquet")
RULE_MODE_VERSIONED = "versioned"
# rule_mode 声明里出现这些词 = 作者明写「本研究未做回测」（没有回测记录时必须明写，缺省不通过）
NO_BACKTEST_MARKERS = ("未回测", "未做回测", "不含回测", "no backtest")
FIN_FIELDS_RE = re.compile(r"peTtm|pb_|roe|net_profit|income|n_income|or_yoyni|ann_date", re.IGNORECASE)
FEATURE_ASSIGN_RE = re.compile(r"^\s*(?:self\.)?[\w\[\], ']*\b(feat\w*|factor\w*|signal\w*|x_\w*|X_\w*)\b[\w\[\], ']*\s*(=|\+=)", re.IGNORECASE)
NEG_SHIFT_RE = re.compile(r"\.shift\(\s*-")
FENCE_RE = re.compile(r"```.*?```", re.S)
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
DATE_RE = re.compile(r"\b\d{4}[-/.]\d{1,2}(?:[-/.]\d{1,2})?\b|\b\d{1,2}月\d{1,2}日|\b\d{4}年(?:\d{1,2}月)?")
CODE_RE = re.compile(r"\b\d{6}\.(?:SH|SZ|BJ)\b")
NUM_RE = re.compile(r"(?<![\w.])(?P<int>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?\s*(?P<pct>%|％)?")


@dataclass
class GateResult:
    gate: str
    passed: bool
    detail: str


def _text(v: object) -> str:
    if isinstance(v, dict):
        return " ".join(str(x) for x in v.values())
    return "" if v is None else str(v)


def load_runs(research_dir: Path) -> list[dict]:
    runs = []
    for f in sorted(research_dir.glob(RUNS_GLOB)):
        try:
            runs.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return runs


def load_attestations(research_dir: Path) -> dict | None:
    for rel in ATTESTATION_FILES:
        p = research_dir / rel
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                return None
    return None


def find_reports(research_dir: Path) -> list[Path]:
    out = []
    for p in sorted((research_dir / "artifacts").glob("*.md")):
        if p.name.lower() != "readme.md":
            out.append(p)
    return out


def _is_backtest(run: dict) -> bool:
    cmd = run.get("cmd") or []
    return len(cmd) > 1 and cmd[1] == "trader" and ("run" in cmd)


# ------------------------------------------------------------------ 各道门
def gate_attestations(att: dict | None) -> GateResult:
    if not isinstance(att, dict):
        return GateResult("attestations", False,
                          f"缺少 attestations.json（或 notes/attestations.json）——需声明 {'/'.join(REQUIRED_ATTESTATIONS)}")
    missing = [k for k in REQUIRED_ATTESTATIONS if not _text(att.get(k)).strip()]
    if missing:
        return GateResult("attestations", False, f"声明缺失或为空：{', '.join(missing)}")
    return GateResult("attestations", True, "三项声明齐全：前视偏差 / 幸存者偏差 / 规则模式")


def gate_rule_mode(runs: list[dict], att: dict | None = None) -> GateResult:
    bts = [r for r in runs if _is_backtest(r)]
    if not bts:
        declared = _text((att or {}).get("rule_mode")) if isinstance(att, dict) else ""
        if any(m.lower() in declared.lower() for m in NO_BACKTEST_MARKERS):
            return GateResult("rule_mode", True,
                              "声明本研究未做回测，无回测记录可核对（组合收益若来自自写代码，须登记证据并经复核）")
        return GateResult("rule_mode", False,
                          "未发现回测运行记录（work/finhack_runs/）——回测必须经 QuantMan 的 FinhackCLI 工具执行才会留记录；"
                          "纯因子筛洗类研究不做回测的，须在 rule_mode 声明里明写「未回测」")
    bad = []
    for r in bts:
        mode = (r.get("env") or {}).get("FINHACK_RULE_MODE", "")
        if mode != RULE_MODE_VERSIONED:
            bad.append(f"{Path(r.get('record', '')).name or r.get('cmd')}（FINHACK_RULE_MODE={mode or '未设'}）")
    if bad:
        return GateResult("rule_mode", False, f"{len(bad)} 条回测未按当日有效规则版本撮合：{'; '.join(bad[:5])}")
    return GateResult("rule_mode", True, f"{len(bts)} 条回测记录均为 FINHACK_RULE_MODE={RULE_MODE_VERSIONED}")


def gate_universe(att: dict | None) -> GateResult:
    if not isinstance(att, dict):
        return GateResult("universe", False, "没有幸存者偏差声明（attestations.json 的 survivorship）")
    text = _text(att.get("survivorship"))
    if not text.strip():
        return GateResult("universe", False, "survivorship 声明为空")
    if not any(m.lower() in text.lower() for m in INCLUSIVE_UNIVERSE_MARKERS):
        return GateResult("universe", False,
                          "股票池声明未写明含退市股（需出现 退市 / delisted / panel.parquet 之一），现行成分股名单回溯会带来幸存者偏差")
    return GateResult("universe", True, "股票池声明含退市股")


def _py_files(research_dir: Path) -> list[Path]:
    skip = {"work", "artifacts", "notes", ".git", "__pycache__"}
    return [p for p in research_dir.rglob("*.py")
            if not (set(p.relative_to(research_dir).parts) & skip)]


def scan_lookahead_code(code: str) -> list[str]:
    """静态扫描一段 Python：返回前视风险说明（空列表 = 未发现问题）。"""
    problems = []
    lines = code.splitlines()
    for i, line in enumerate(lines, 1):
        s = line.split("#", 1)[0]
        if FEATURE_ASSIGN_RE.search(s) and NEG_SHIFT_RE.search(s):
            problems.append(f"第 {i} 行：特征/因子/信号的赋值里出现负向 shift（取未来值）：{line.strip()[:90]}")
    if FIN_FIELDS_RE.search(code) and "ann_date" not in code:
        problems.append("用到财务字段（估值/利润类）但代码里没有 ann_date：财务因子须按公告日对齐")
    return problems


def gate_lookahead(att: dict | None, research_dir: Path) -> GateResult:
    if not isinstance(att, dict) or not _text(att.get("lookahead")).strip():
        return GateResult("lookahead", False, "没有前视偏差声明（attestations.json 的 lookahead）")
    problems: list[str] = []
    files = _py_files(research_dir)
    for p in files:
        try:
            found = scan_lookahead_code(p.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        problems += [f"{p.relative_to(research_dir)}:{x}" for x in found]
    if problems:
        return GateResult("lookahead", False, "; ".join(problems[:6]))
    return GateResult("lookahead", True, f"有声明；扫描 {len(files)} 个 Python 文件未发现前视风险写法")


# ------------------------------------------------------------------ 数字溯源
def _leaves(obj: object, out: list[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _leaves(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _leaves(v, out)
    elif isinstance(obj, str):
        try:
            out.append(float(obj.replace(",", "")))
        except ValueError:
            pass


# ------------------------------------------------------------------ 证据登记
def load_evidence(att: dict | None) -> list[dict]:
    """attestations.json 的 ``evidence`` 登记：``[{"result": "work/x.json", "script": "work/x.py"}, …]``。
    也接受纯字符串（只登记结果文件，不校验脚本）。格式不对的条目丢弃。"""
    if not isinstance(att, dict) or not isinstance(att.get("evidence"), list):
        return []
    out: list[dict] = []
    for item in att["evidence"]:
        if isinstance(item, str) and item.strip():
            out.append({"result": item.strip()})
        elif isinstance(item, dict) and str(item.get("result") or "").strip():
            out.append(item)
    return out


def _inside(path: Path, research_dir: Path) -> bool:
    try:
        return path.resolve().is_relative_to(research_dir.resolve())
    except OSError:
        return False


def evidence_numbers(research_dir: Path, att: dict | None) -> tuple[list[float], list[str], int]:
    """登记的证据文件里的数值叶子。返回 (数值, 问题说明, 登记条数)；问题非空 = 不通过（fail-closed）。"""
    research_dir = Path(research_dir)
    entries = load_evidence(att)
    nums: list[float] = []
    problems: list[str] = []
    for e in entries:
        rel = str(e["result"]).strip()
        p = research_dir / rel
        if Path(rel).is_absolute() or not _inside(p, research_dir):
            problems.append(f"证据文件必须在工作区内：{rel}")
            continue
        if not p.is_file():
            problems.append(f"证据文件不存在：{rel}")
            continue
        script = str(e.get("script") or "").strip()
        if script:
            sp = research_dir / script
            if Path(script).is_absolute() or not _inside(sp, research_dir) or not sp.is_file():
                problems.append(f"证据 {rel} 的产出脚本不存在或不在工作区内：{script}")
                continue
            if p.stat().st_mtime + 1.0 < sp.stat().st_mtime:
                problems.append(f"证据 {rel} 早于其脚本 {script}：脚本改过后没有重跑，数字可能已过期")
                continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as ex:
            problems.append(f"证据 {rel} 读不出 JSON：{ex}")
            continue
        _leaves(data, nums)
    return nums, problems, len(entries)


def candidate_numbers(runs: list[dict], results: dict[str, dict],
                      extra: list[float] | None = None) -> list[float]:
    """结果文件里的数值叶子 + 运行命令 key=value 里的数值参数 + 登记的证据文件里的数值叶子。"""
    out: list[float] = list(extra or [])
    for r in runs:
        for tok in r.get("cmd") or []:
            if "=" in tok:
                v = tok.split("=", 1)[1].strip("'\"")
                try:
                    out.append(float(v.replace(",", "")))
                except ValueError:
                    continue
        saved = r.get("saved_result") or ""
        if saved and saved in results:
            _leaves(results[saved], out)
    for res in results.values():
        _leaves(res, out)
    return out


def _match(v: float, decimals: int, percent: bool, cands: list[float]) -> bool:
    """打印值 v 能否在某候选里找到：候选换到打印刻度（百分号 ×100），误差不超过打印精度的半个末位。"""
    tol = 0.5 * 10 ** (-decimals) + 1e-12
    for c in cands:
        x = c * 100.0 if percent else c
        if abs(abs(x) - abs(v)) <= tol:
            return True
    return False


def untraced_numbers(report: str, cands: list[float]) -> list[str]:
    """研报正文里追不到来源的数字（带小数或百分号；整数计数与日期不计）。"""
    body = FENCE_RE.sub(" ", report)
    body = INLINE_CODE_RE.sub(" ", body)
    body = DATE_RE.sub(" ", body)
    body = CODE_RE.sub(" ", body)
    missing = []
    for m in NUM_RE.finditer(body):
        dec = m.group("dec")
        pct = m.group("pct") is not None
        if dec is None and not pct:
            continue                       # 纯整数：计数、年份、参数，不计
        v = float(m.group("int").replace(",", "") + ("." + dec if dec else ""))
        if not _match(v, len(dec) if dec else 0, pct, cands):
            missing.append(m.group(0).strip())
    return missing


def gate_numbers(research_dir: Path, runs: list[dict], results: dict[str, dict],
                 *, enabled: bool = True) -> GateResult:
    if not enabled:
        return GateResult("numbers", True, "已跳过（--no-numbers）")
    reports = find_reports(research_dir)
    if not reports:
        return GateResult("numbers", False, "artifacts/ 下没有研报（*.md）")
    needed = {r.get("saved_result") for r in runs if _is_backtest(r) and r.get("saved_result")}
    unread = [p for p in needed if p not in results]
    if unread:
        return GateResult("numbers", False, f"{len(unread)} 个回测结果文件未能读取，无法核对数字：{unread[0]}")
    extra, problems, n_evidence = evidence_numbers(research_dir, load_attestations(research_dir))
    if problems:
        return GateResult("numbers", False, "证据登记有问题：" + "; ".join(problems[:4]))
    cands = candidate_numbers(runs, results, extra)
    missing: dict[str, list[str]] = {}
    for p in reports:
        try:
            miss = untraced_numbers(p.read_text(encoding="utf-8"), cands)
        except (OSError, UnicodeDecodeError):
            continue
        if miss:
            missing[p.name] = miss
    if missing:
        total = sum(len(v) for v in missing.values())
        sample = "; ".join(f"{k}: {', '.join(v[:6])}" for k, v in list(missing.items())[:3])
        return GateResult("numbers", False, f"{total} 个数字在回测结果、运行参数与登记证据里找不到来源——{sample}")
    note = f"（含 {n_evidence} 个登记的证据文件）" if n_evidence else ""
    return GateResult("numbers", True, f"核对 {len(reports)} 份研报，带小数/百分号的数字全部可溯源{note}")


# ------------------------------------------------------------------ 汇总
# ------------------------------------------------------------------ 诊断（警告级，不参与裁决）
# 为什么是警告不是拦截：这两项都依赖「结果文件长什么样」的假设，误报会让门禁变成噪音；
# 但它们查的是真问题（非因果指标、warm-up 敏感），不查等于放任。
_NON_CAUSAL_RE = re.compile(
    r"\.shift\(\s*-|filtfilt\s*\(|savgol_filter\s*\(|rolling\s*\([^)]*center\s*=\s*True|"
    r"\.iloc\s*\[\s*[^\]]*:\s*[^\]]*\]\s*\.mean\s*\(\s*\)")


def diagnose(research_dir: Path) -> list[dict]:
    """回测诊断（**警告级**）：非因果写法、warm-up 敏感性。

    与 :func:`check` 的关系：check 是裁决，diagnose 是体检报告。体检出问题不代表结论错，
    但值得在研报里写一句「已检查」。
    """
    research_dir = Path(research_dir)
    out: list[dict] = []
    # ① 非因果写法：比 gate_lookahead 更宽——它只认「特征赋值里的负向 shift」，
    #    这里把 filtfilt / savgol / center=True / 全样本均值都算进来
    hits: list[str] = []
    for p in _py_files(research_dir):
        try:
            txt = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for i, line in enumerate(txt.splitlines(), 1):
            body = line.split("#", 1)[0]
            if _NON_CAUSAL_RE.search(body):
                hits.append(f"{p.relative_to(research_dir)}:{i}: {line.strip()[:80]}")
    if hits:
        out.append({"kind": "non_causal", "severity": "warn", "hits": hits[:8], "count": len(hits),
                    "detail": "代码里有非因果写法（filtfilt / savgol / center=True / 全样本均值 / 负向 shift）",
                    "hint": "这些写法会把未来信息带进特征；逐个确认是不是只用在「事后分析」而不是信号里"})

    # ② warm-up 敏感性：净值曲线的前 5%/10%/20% 去掉后重算年化，差异大说明结论依赖起点
    nav = _first_nav_series(research_dir)
    if nav is not None and len(nav) >= 40:
        full = float((nav[-1] / nav[0]) ** (252 / max(1, len(nav) - 1)) - 1) if nav[0] > 0 else 0.0
        deltas = {}
        for frac in (0.05, 0.10, 0.20):
            k = int(len(nav) * frac)
            sub = nav[k:]
            if len(sub) < 20 or sub[0] <= 0:
                continue
            ann = float((sub[-1] / sub[0]) ** (252 / max(1, len(sub) - 1)) - 1)
            deltas[f"{int(frac * 100)}%"] = round(ann - full, 4)
        worst = max((abs(v) for v in deltas.values()), default=0.0)
        if worst > 0.02:
            out.append({"kind": "warmup_sensitivity", "severity": "warn", "deltas": deltas,
                        "detail": f"去掉序列前 5%/10%/20% 后，年化最多变化 {worst:.1%}",
                        "hint": "结论依赖起点：加长 warm-up、或报告多个起点的区间"})
    return out


def _first_nav_series(research_dir: Path) -> list[float] | None:
    """工作区里第一份带 nav 列的 CSV（研究员工常把净值落成 csv）。"""
    import csv as _csv

    for p in sorted(research_dir.rglob("*.csv")):
        if p.stat().st_size > 8 * 1024 * 1024:
            continue
        try:
            with p.open(encoding="utf-8", errors="replace") as f:
                rows = list(_csv.DictReader(f))
        except OSError:
            continue
        if not rows:
            continue
        col = next((c for c in rows[0] if str(c).lower() in ("nav", "净值", "equity", "portfolio_value")), None)
        if not col:
            continue
        vals: list[float] = []
        for r in rows:
            try:
                vals.append(float(str(r[col]).replace(",", "")))
            except (TypeError, ValueError):
                return None
        return vals if len(vals) >= 2 else None
    return None


def check(research_dir: Path, results: dict[str, dict] | None = None, *, numbers: bool = True,
          diagnostics: bool = False) -> list[GateResult]:
    """跑全部门。``results``：回测结果文件路径 → 指标字典（调用方用 finhack.read_backtest_result 读取）。

    ``diagnostics=True`` 时把警告级诊断也放进返回（``passed`` 恒为 True，不参与裁决）——
    页面与 `gate check --diagnostics` 用它把「已检查过什么」显出来。
    """
    research_dir = Path(research_dir)
    if not research_dir.is_dir():
        raise FileNotFoundError(f"研究目录不存在：{research_dir}")
    runs = load_runs(research_dir)
    att = load_attestations(research_dir)
    results = results or {}
    gates = [
        gate_attestations(att),
        gate_rule_mode(runs, att),
        gate_universe(att),
        gate_lookahead(att, research_dir),
        gate_numbers(research_dir, runs, results, enabled=numbers),
    ]
    if diagnostics:
        for d in diagnose(research_dir):
            gates.append(GateResult(f"diag:{d['kind']}", True, d["detail"] + "（警告，不参与裁决）"))
    return gates


def passed(results: list[GateResult]) -> bool:
    return all(r.passed for r in results)


def render(results: list[GateResult]) -> str:
    lines = [f"[{'✓' if r.passed else '✗'}] {r.gate:13s} {r.detail}" for r in results]
    lines.append("门禁结论：" + ("通过" if passed(results) else "不通过"))
    return "\n".join(lines)


def to_json(results: list[GateResult]) -> str:
    return json.dumps({"passed": passed(results), "gates": [asdict(r) for r in results]},
                      ensure_ascii=False, indent=2)
