# QuantMan

> **Give it a research task; it returns a report you can audit.**
>
> An open-source **quant research agent**: [loadn](https://github.com/loadn-ai/loadn) is its sole agent framework,
> [finhack](https://github.com/FinHackCN/finhack) is its quant research backend, and tools such as qlib plug in
> through a small set of governed paths. License: GPL-3.0-or-later.
> **Pre-Alpha.** `doctor` / `init` / `serve` / `research` / `task` work; see the status table below.

## What it looks like

![Overview](docs/assets/screenshots/overview.jpg)

| Research records (three views: all / cases / by question) | One study: result / process / evidence / context |
|---|---|
| ![Records](docs/assets/screenshots/studies.jpg) | ![Study](docs/assets/screenshots/run-result.jpg) |

| Research records, by question: every attempt at one question | Benchmark: is the conclusion right |
|---|---|
| ![By question](docs/assets/screenshots/topics.jpg) | ![Benchmark](docs/assets/screenshots/bench.jpg) |

More: [task library](docs/assets/screenshots/tasks.jpg) · [cases](docs/assets/screenshots/cases.jpg) · [one question's attempts](docs/assets/screenshots/topic-detail.jpg) · [what it can do](docs/assets/screenshots/capabilities.jpg) · [context breakdown](docs/assets/screenshots/run-context.jpg) · [lessons](docs/assets/screenshots/lessons.jpg) · [settings with the endpoint pool](docs/assets/screenshots/settings.jpg).

Screenshots come from a demo data root made by `quantman demo seed` (synthetic data, no real research content).

## How it is put together

| Layer | What | License |
|---|---|---|
| Agent | loadn: agent engine + web control plane + security stack | Apache-2.0 |
| Quant research | finhack: data, factors, mining, training, backtesting (external program, called over CLI / HTTP) | GPL-3.0 / commercial dual license |
| Product | this repo: `quantman` CLI, `web/` dashboard, `quantman/packs/` tool packs | GPL-3.0-or-later |

QuantMan never imports finhack. It calls finhack as a separate program (CLI / HTTP), inside a finhack project it
owns; market data is mounted **read-only** by symlink. This repository does not vendor finhack: the Docker image
installs it at build time from a pinned upstream commit into an isolated environment (see [deployment](docs/deploy.md)).
ARTEX was studied for design ideas only (general agent kernel + domain product); no ARTEX code is included.

## Quick start (four steps, ~5 minutes)

```bash
# 1) install into a venv
python3.12 -m venv .venv
# loadn's two white-label seams ship in v0.7.94 on PyPI, but that release's completion gate mis-fires (finished work gets
# bounced up to 8 times) — pin source commit d949466 (= v0.7.94 + the fix + configurable subagent timeout):
.venv/bin/pip install "loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@d949466"
.venv/bin/pip install -e ".[dev]"

# 2) data root (~/.quantman): config, tool packs, own finhack project (idempotent)
.venv/bin/quantman init

# 3) configure the model endpoint — QuantMan is an agent, nothing runs without it
.venv/bin/quantman model presets                     # 11 built-in: GLM / DeepSeek / Qwen / OpenAI / Ollama / vLLM …
.venv/bin/quantman model set --preset deepseek --api-key-stdin
#   ↑ paste the key (no echo, nothing in shell history); or --api-key <key> / --api-key-env DEEPSEEK_API_KEY
.venv/bin/quantman model test                        # real call: list models + one tiny chat; plain-language errors

# 4) health check and serve
.venv/bin/quantman doctor                            # required: model endpoint / loadn engine / seams / finhack
.venv/bin/quantman serve                             # http://127.0.0.1:8793 (the Settings page edits the endpoint too)
```

Without a key you can still look around: `quantman research "…" --provider fake` is a zero-token smoke test and
`quantman task list` shows the built-in tasks. Containers configure the endpoint through
`LOADN_PROVIDER / LOADN_BASE_URL / LOADN_API_KEY / LOADN_MODEL` (see `.env.example`).

Dashboard (React 19 + Vite + TypeScript):

```bash
cd web && npm ci && npm run lint && npm run build   # output: web/dist; `quantman init` picks it up
```

Deployment: `cp .env.example .env && docker compose up -d --build` (the default image ships finhack — nothing to
install on the host) — see [docs/deploy.md](docs/deploy.md).

## What you get

- **Research sessions.** loadn drives the research; the agent has seventeen domain tools — the finhack set
  (`FinhackCLI`, `FinhackAPI`, `QuantPanel`, `QuantBacktest`, `QuantReport`, `QuantTrade`, optional `QuantQlib`) and
  the numerical set (`QuantMarketData`, `QuantPricing`, `QuantAssetPricing`, `QuantPortfolio`, `QuantVol`,
  `QuantOptions`, `QuantAttribution`, plus `QuantFactor` factor diagnostics, `QuantPerformance` performance stats with
  cross-checks and `QuantSignals` technical indicators) — ten skills and five digital employees.
- **More open-source tools, cross-checked against each other.** Factor diagnostics (IC / quantiles / turnover / decay),
  tail-risk portfolio objectives (min CVaR / CDaR, robust mean-variance, cardinality) with nested walk-forward validation,
  technical indicators with warm-up sensitivity, and yfinance as a third open-data lane for HK/US shares. The product
  tools are QuantMan's own recipes; alphalens, empyrical, quantstats, skfolio and TA-Lib act only as independent
  referees in the tests (Sharpe / drawdown agree to 1e-8, CVaR / CDaR objectives to 1e-7, indicators to the last digit).
  Every licence was checked against the repository's LICENSE text and every convention difference is written down —
  see [Open-source finance libraries](docs/libraries.md) (Chinese).
- **Beyond equities.** The numerical stack (`[lab]` extras: numpy / pandas / scipy / statsmodels / arch / cvxpy,
  optional QuantLib) covers derivatives and fixed income (Black-Scholes / binomial / Heston / Monte Carlo, implied-vol
  surfaces, SABR, duration, Nelson-Siegel curves), asset pricing (FF3/FF5 construction, Newey-West, Fama-MacBeth,
  event studies, return replication), portfolio construction (mean-variance / risk parity / HRP / Black-Litterman with
  walk-forward backtests), volatility (GARCH / HAR / EWMA / vol targeting) and option strategy backtests. It reads the
  data hub's futures, convertible bonds, funds, indices, FX, crypto and HK/US equities plus contract terms, NAV,
  financials and macro tables directly. CLI: `quantman lab`. See [Multi-asset quant](docs/multi-asset.md) and the
  runnable real-data tour under `examples/lab/`.
- **A dashboard you can read at a glance.** Ten sidebar entries grouped by what you care about — Research (task library / direct chat /
  research records / lessons), Capability (what it can do / benchmark), System (schedules / cost / settings). Research records is one list with
  three views of the same studies: all records, cases (each report's headline conclusions on the card) and by question (every attempt at one
  question). Studies, chats, questions and comparisons share one detail header — back, kind, title and meta are always in the same place.
  A study's detail is Result (full report) / Process (timeline of every tool call) / Evidence (per-gate verdicts, declarations, registered
  evidence files) / Files / Context. What it can do shows the workflow, gates, tool matrix, skills, digital employees, data map and environment;
  the built-in backtest engine's own raw records are folded away at the bottom of that page for debugging and take no sidebar entry.
  Light and dark themes.
- **Open data by default.** QuantMan is open source and does not assume a private data hub: `quantman data fetch-open`
  (akshare: Sina first, Eastmoney as fallback) pulls A-share / index / ETF / futures main / HK & US daily bars into QuantMan's
  own data root in the same shard format as the hub, so the same tools and task briefs run; a local hub, when present, is used
  first (read-only mount, labelled as private data).
- **Guarded execution.** Commands that would write the shared market directory (`collector`, `kline cache`) are
  refused; backtests default to `FINHACK_RULE_MODE=versioned`; every run leaves a record.
- **Deterministic research gates.** `quantman gate check <workspace>` verifies attestations, rule mode, a
  delisting-inclusive universe, look-ahead patterns, and that every decimal/percentage in the report traces back
  to a backtest result, a run parameter or a **registered evidence file** (script → result file → report).
  Exit code is the verdict. Factor-screening studies that run no backtest must say so explicitly.
- **Trading is read-only.** Market data, account, positions, orders and trades only. Order placement is not
  implemented and there is no switch to enable it.
- **Tool registry.** `quantman tools doctor` probes every registered external tool.
- **Declarative custom tools.** A dozen lines of YAML under `<data root>/tools.d/` gives the researcher a new tool
  (command / Python script / HTTP endpoint; no shell; placeholders must be declared parameters).
- **Research benchmark.** Seven synthetic cases with known truth (look-ahead, survivorship, a mislabelled table, duplicate rows,
  annualisation frequency, no data at all). Run `quantman bench run` after changing the model, a skill or a task book —
  if the score drops, the change broke something. The gate checks provenance; the benchmark checks correctness.
- **By-question view of research records.** Every attempt at one research question in one place, with per-round lineage and the data each attempt used.
- **Steering mid-run.** Steer a running study; when the researcher hits a call only you can make it stops and asks (`ASK.md`),
  you answer in the dashboard and it continues; per-task token / resume budgets with a forced wrap-up.
- **Endpoint pool.** Several model endpoints by priority; a rate-limited one cools down and the run continues on the next.
- **Evidence sealing & reproduction.** Hashes of evidence are sealed with the verdict (`quantman gate verify`); re-run any study with one click.
- **Lessons (shadow mode).** Lessons from finished studies only enter future task books after you adopt them.
- **Context telemetry.** Bytes of tool output / assistant text / thinking per round — size only, never content.
- **MCP server.** `quantman mcp` exposes QuantMan to Claude Code / Cursor / your own agents (read-only + launch; no cancel / delete / approvals).
- **Nothing is silently deleted.** Delete goes to a trash dir, archiving only moves; freeing disk needs `archive export` then `archive purge --apply --yes`.

## Give it a task

QuantMan is an agent: you hand it a concrete research task, it uses its tools, leaves checkable artefacts behind,
and a deterministic gate delivers the verdict. A task library ships with the repo (`quantman/packs/tasks/`; edit or extend
it under `<data root>/tasks/`):

```bash
quantman task list                     # 30 built-ins: data health · backtests · factors · index & timing · DCA · calendar & breadth · survivorship · options · futures CTA & carry · FF3 · risk parity · GARCH · convertible bonds · fund style · cross-asset · yield curves · stat-arb pairs …
quantman task show low-vol-factor      # the task text handed to the researcher
quantman task run data-health --yolo   # run it; tasks that write files need --yolo (no platform policy layer underneath)
```

- Tasks marked "gate: required" end with `quantman gate check`; its exit code is the verdict — the engine saying
  "done" does not count as done.
- Every run gets a workspace (`~/.quantman/research/<timestamp-slug>/`): `artifacts/` deliverables, `notes/`
  process notes, `work/` scripts, result files and the engine event stream (`work/stream.jsonl`, auditable).
- Write your own task: one markdown file with `id / title / needs / gate / writes` front-matter; the body is the brief.
  Or skip the library: `quantman research "your research question"`.

## Status

| Capability | State |
|---|---|
| `doctor`, `init`, `serve`, `research`, `task`, `finhack --`, `loadn --`, `gate check`, `tools`, `sessions` / `cost` / `status` | implemented |
| dashboard: ten sidebar entries (Research: task library / direct chat / research records / lessons; Capability: what it can do / benchmark; System: schedules / cost / settings); three views of research records (all / cases / by question); one detail page for studies, chats, questions and comparisons (result / process / evidence / files / context); direct chat (create + live stream + messages + **history** + todo list + **plan card** + **approval card** + artefact preview + file upload); rename / delete sessions; schedules; cost panel; settings with the endpoint pool; the built-in engine's raw records (folded away at the bottom of "what it can do") | implemented |
| built-in tasks run with a real model — 13 equity studies and 11 multi-asset studies (option IV surface, covered call & collar, futures CTA, term structure, cointegration pairs, FF3, risk parity, fund style, GARCH targeting, convertible double-low, cross-asset, yield curves), all through the gate | run for real — see [Give it a task](docs/tasks.md) |
| **finhack inside the image** (the default image; no host finhack needed): first start creates the own project, data check, real backtests over both the CLI pass-through and the research-tool path, finhack service + dashboard data, one-command compose | verified — `deploy/finhack-image-smoke.sh`; a standalone finhack image is available too (`docker build --target finhack`) |
| benchmark, steering, endpoint pool, evidence sealing, lessons, by-question view, context telemetry: CLI + API + dashboard | implemented, unit tests and real-browser smoke |
| MCP stdio server (read-only + launch): real handshake with the official client SDK | implemented and verified |
| declarative custom tools (command / script / http) | implemented, 22 cases |
| host finhack environment mounted read-only into the container: own project, data check, real backtest, built-in HTTP service, dashboard data | verified — `deploy/finhack-smoke.sh` |
| qlib (optional tool) end to end: finhack daily bars → small qlib dataset → `qrun` LightGBM workflow → predictions / IC / portfolio metrics | verified (pyqlib 0.9.7), sample under `examples/qlib/`; not verified inside a container |

## Documentation

**Getting started**: [Model endpoint](docs/llm.md) · [Give it a task](docs/tasks.md) ·
[Multi-asset quant](docs/multi-asset.md) · [Deployment](docs/deploy.md) ·
[Compatibility matrix](docs/compatibility.md)

**Going deeper**: [Architecture](ARCHITECTURE.md) (three layers and two hard boundaries / the data flow of one
research run / why the two execution paths must share one config) · [Tool integration](docs/tool-integration.md) ·
[finhack environment](docs/finhack-environment.md)

**Contributing**: [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Governance](GOVERNANCE.md) ·
[Code of conduct](CODE_OF_CONDUCT.md) · [Roadmap](ROADMAP.md)

## License and trademark

GPL-3.0-or-later (see LICENSE). "QuantMan" is a trademark of its owner; the license does not grant trademark rights
(see TRADEMARK.md). Upstream attributions are in NOTICE.
