# Give it a task: the QuantMan task library

QuantMan is an agent: you give it **one concrete** quantitative research task, it uses tools to do the work (fetch data,
run backtests, compute factors, write the report), leaves checkable artefacts in a workspace, and a **deterministic gate**
delivers the verdict — the engine saying "done" does not count as done.

(Commands are identical to the [Chinese original](../tasks.md). The per-task table and the run logs are kept there; the
authoritative list is always `quantman task list`.)

## The task library

```bash
quantman task list                   # what tasks exist
quantman task show low-vol-factor    # the task text handed to the researcher
quantman task run data-health --yolo # launch it
```

The built-in library (33 tasks; 30 of them do not need finhack, 13 run on open data alone) covers four kinds of work:

- **data checks** — market coverage, panel structure, delisted-stock estimate, point-in-time availability of fields;
- **factor studies** — low-volatility, 49 alpha191 factors, FF3 + momentum, IC decay on sector ETFs, momentum and reversal,
  liquidity premium, survivorship bias;
- **timing and seasonality** — index trend timing, calendar effects, drawdown recovery, DCA vs lump sum, the cost of
  look-ahead;
- **multi-asset and portfolio** — option IV surface and covered calls, commodity futures CTA and carry, risk parity,
  GARCH volatility targeting, convertible double-low, fund style, cross-asset correlation, the Treasury yield curve,
  minimum-CVaR portfolios, cointegrated pairs.

Each line of `quantman task list` states what a task **needs** (`market`, `analysis-python`, `panel`, `options-data`, `unitrader`, `finhack`,
plus `delisted`, `hub-tables` and `global-market` for data only the private data hub has),
what it **writes** (`read-only` / `workspace` / `finhack-project`) and whether it **must pass the gate**.

In the Chinese original's table, "market" stands for the read-only mounted market directory (`quantman.finhack_market_readonly`,
reached through the own finhack project's `data/market`) and "analysis interpreter" for the `$QUANTMAN_PYTHON` that carries
pandas / pyarrow; tasks marked "research workspace" run no finhack backtest, so their report's `rule_mode` declaration must say
"not backtested".

Tasks marked "options data" depend on option quotes already collected under `data/options/` of the QuantMan data root:
`quantman data fetch-options --exchanges SSE` (needs a tushare token), or `quantman data import-options` for CSV files in
the same format; `quantman data options-status` shows what is there.

## How a run works

```bash
quantman init                                   # once: data root, task library and tool packs, own finhack project, panel mount
quantman doctor                                 # what the environment is missing (finhack, finhack service, analysis interpreter)
quantman task run buyhold-benchmark --yolo      # up to two rounds by default: gate fails → feed the per-gate result back, resume
quantman task run buyhold-benchmark --yolo --resume   # continue the previous session (required tasks run the gate first)
echo $?                                         # 0 = done (for a required task = gate passed)
```

- **`--yolo`**: by default the engine asks for permission before writing files or running commands; unattended runs need
  `--yolo`. On the command line **there is no platform policy layer underneath** — the constraints are the engine rules
  (`$HELMOPC_HOME/AGENT.md`, i.e. `<data root>/engine_home/AGENT.md`: write only the workspace and the own finhack project, market data is read-only, do not call
  finhack directly, trading is read-only) and the engine deny rules (below). The event stream lands in `work/stream.jsonl`,
  so every tool call can be audited afterwards.
- **Workspace**: one directory per run, `~/.quantman/research/<timestamp-slug>/` — `artifacts/` deliverables, `notes/`
  process records, `work/` scripts and result files (backtest run records in `work/finhack_runs/`).
- **Exit code**: for a required task the verdict belongs to the gate — after the research finishes
  `quantman gate check <workspace>` runs automatically and its exit code is the result, recorded in `work/verdict.json`
  (what `quantman sessions` / `status` and the dashboard show). The engine saying "done" does not count: we have seen the model degrade
  into gibberish and still finish with `success` — the gate caught it. Conversely, a run cut off by a gateway rate limit
  whose artefacts already pass the gate counts as done. Non-gate tasks take the engine's exit code — so a round cut off by
  `--timeout` exits with `124`; a required task that timed out is **still concluded by the gate** (usually `1`). To tell whether a
  run timed out, read `exit_code` (`124`) and `timed_out` in `work/session.json`.
- **Feedback and resume** (`--attempts`, default 2): when the gate fails, or the engine hits `--max-turns` or `--timeout`,
  the per-gate result is fed back as a new instruction to the **same session** (the event stream is appended, so the audit
  chain stays intact). `--resume` is the manual way to continue a previous run.
- **Wall-clock limit** `--timeout <seconds>`: the engine runs in its own process group; on timeout the whole group is
  terminated (no orphans) and that round's exit code is 124 (for a required task the command line's
  final exit code still belongs to the gate, see above). We have met a model gateway whose first-response timeouts made the engine hang
  indefinitely — without a wall clock someone has to kill it by hand. The dashboard defaults to 4 hours.

## Other people's research directories (required when deployed next to your own research)

QuantMan often shares a machine with the user's own research. Observed in practice: to confirm a data convention (label
definition, price adjustment) the agent would `grep` the experiment directory holding the panel and read other people's
scripts — unpublished research that must not end up in an artefact. Two layers of constraint:

```bash
quantman init --private-dir /path/to/their/research --private-dir /path/to/their/strategies …
```

1. **Rules** (engine rules): data files are read only through QuantMan's mount points (`finhack_project/data/market`,
   `$QUANTMAN_PANEL` — `quantman init --panel` mounts the panel read-only at `data/panel.parquet` in the data root);
   other people's scripts, notes and experiment logs are neither read nor cited.
2. **Engine deny rules** (`$HELMOPC_HOME/settings.json`, not waived by `--yolo`): Read / Grep / Glob / Edit / Write on the
   registered directories are denied by path, Bash commands mentioning the path are denied, and so are recursive scans
   rooted at the parent of a private directory (`grep -r` / `find` / `rg` / `tree` / `du`). The engine's Bash rule only
   denies when every sub-command matches — pipes and multi-part commands are its blind spot.
3. **In-process command guard** (`quantman/packs/extensions/qm_guard.py`, an engine `PreToolUse` hook) closes that gap: it
   checks a command segment by segment — `find … | head`, `cd … && cat …`, private paths inside a heredoc, writing private
   paths into `.py` / `.sh` files are all blocked with the reason stated. The data files themselves (the panel) are
   allowed; the finhack source tree is unaffected. All three forms occurred in real runs.

Still not caught: splitting a path apart and reassembling it, or referring to it through a variable — which is why the
rule ("do not read other people's research") is the first line and the two mechanisms are the safety net.

## Launching from the dashboard

After `quantman serve`, open the "Tasks" page: every task in the library shows its text and a "Launch" button. A few hard
constraints live in the code:

- **only library tasks can be launched** (the web side takes no free-form prompt, so there is no "arbitrary instruction +
  skip permissions" entrance);
- **one run per task at a time** (the shared finhack project and workspace naming do not survive concurrent writes) — the CLI, the web
  and MCP share one per-task run lock: while a CLI run holds it, web / MCP launches are refused and a second CLI run exits with code `6`;
  the refusal names whether the run holding the lock was launched from the CLI, the web or MCP; the lock is released automatically
  when the process exits;
- a launch is its own process group, so a control-plane restart does not kill it; logs go to
  `~/.quantman/var/task-runs/<token>.log`, visible and cancellable on the page (SIGTERM to the whole group, SIGKILL after
  a grace period — the engine may be holding backtest or analysis subprocesses);
- without "allow autonomous execution" the engine cannot write files, so everything except read-only tasks stalls on a
  permission prompt; with it there is no platform policy layer underneath, and the constraints are the engine rules and
  deny rules;
- the gate verdict in the runs table comes from `quantman gate check` (reading backtest results is slow — press
  "re-check the gate" on demand); "—" means that study wrote no declarations (it is not a gate-kind task).

## Budget, stopping to ask, steering (2026-12-14)

**Budget** lives in the task's front matter:

```yaml
budget: {max_turns: 60, max_backtests: 6, max_tokens: 3000000, max_resumes: 2, task_timeout_s: 3600}
```

- `max_turns`: the turn cap handed to the engine; `--max-turns` on the command line wins. `max_backtests`: **a hint for the researcher
  and the UI** — nothing in the code base enforces it; the number of backtests is covered by the report's `cumulative_backtests`
  declaration, which the gate checks against the backtest records in the workspace. The `max_turns` / `max_backtests` / `task_timeout_s`
  in effect for a round are recorded in `work/session.json` (the engine's own default when neither the command line nor the task gives
  `max_turns`; `null` if the engine's default cannot be read).
- `max_tokens`: when the cumulative token count (cache reads and writes included) is reached, **no further automatic
  resume** (exit code 5, usage recorded in `work/budget.json`); at 80% the next round's instruction becomes a "forced
  wrap-up" — only check artefacts, complete declarations and conclude; no new analysis.
- `max_resumes`: cap on automatic resumes (replaces the default of 2 when `--attempts` is not given).
- `task_timeout_s`: how many seconds a single sub-agent the researcher dispatches (reviewer, risk officer, investigator)
  may run, 30–86400. A sub-agent cut off at the deadline returns nothing — a hard-coded 300 seconds once cut off the
  independent reviews of two research tasks six times in a row. Resolution, highest first:
  `quantman task run --task-timeout` > the task's `budget.task_timeout_s` > `engines.helmopc.task_timeout_s` in the data
  root's `config.yaml` (the environment variable `HELMOPC_TASK_TIMEOUT_S` is equivalent) > the engine default of 3600.
  The value that won is recorded as `task_timeout_s` in `work/session.json`, with `task_timeout_source` naming the layer it came from
  (`flag` / `task` / `env` / `default`); an invalid environment variable falls back to the default, and that is what gets recorded. The researcher can also pass a smaller
  `timeout_s` to `Task` when it delegates. Requires an engine that understands `--task-timeout` (loadn since 2026-12-15; every HelmOPC release does): the
  `task_timeout` probe in `quantman doctor` warns honestly.

**Stopping to ask**: in unattended research, when the researcher hits a question only you can settle (which of two tables'
convention to use, scope trade-offs, whether to pay for more data) it writes `work/ASK.md` and finishes the round; the
run stops with exit code 3 and the record shows "waiting for your answer". Answer in the detail page (or
`quantman task run <id> --resume --note "your answer"`); the answer becomes the next round's instruction. If it is still
unsure it asks again — a report built on a guessed convention is void even if it passed the gate.

**Steering**: while a study is running, the input bar on the detail page takes a one-line remark ("use adjusted prices",
"stop and ask me if the convention is unclear"); the engine reads it before the next model call. Remarks that were not read
by the end of that round are carried into the task on resume.

## Research declarations: which attempt, which model, what it remembers (2026-12-16)

The gate catches look-ahead in the code, but not two other things: **how many attempts it took to find a good result for
the same question** (multiple testing), and **whether the model that wrote the report had already seen, in its training data,
what happened after the backtest window** (parametric look-ahead — the model's weights remember the later prices and
earnings, so in-sample results are inflated, and no statistical correction fixes that). Only the report can declare these;
the gate then checks what can be checked.

Every report gets a "Research declarations" section right after "Conclusions first", and the same content goes into five
keys of `attestations.json`:

```json
{"attempt": 3, "cumulative_backtests": 12, "model": "glm-4.6", "knowledge_cutoff": "2025-04", "backtest_start": "2018-01-02"}
```

| Key | Meaning | What the gate checks |
|---|---|---|
| `attempt` | which attempt this is | greater than 1 (or many backtests) while the report never mentions multiple testing → reminder |
| `cumulative_backtests` | backtests run on this question so far, abandoned candidates included | fewer than the backtest records in this workspace → "the ledger under-counts" |
| `model` | the model that wrote the report | differs from the model the engine actually used (session record) → reminder (wrap model names in backticks in the report: a name like glm-4.6 carries a decimal point and the numbers gate would treat it as a number to trace) |
| `knowledge_cutoff` | the model's knowledge cutoff (`YYYY-MM`; write `unknown` if you cannot find it — do not guess) | unknown → reminder; only a real date is compared with the next row |
| `backtest_start` | first day of the sample / backtest window (`null` if no backtest) | **earlier than the knowledge cutoff → flagged red**: returns inside that window are no evidence of "no look-ahead" |

```bash
quantman gate check <workspace> --diagnostics   # [!] reminder / [‼] risk: neither affects the verdict; recorded with it when a task finishes, same on the dashboard's "Evidence" tab
```

Flagged red does not mean the conclusion is wrong: it requires the report to state that "the model may remember what happened
after this date" and to show a comparison that uses only data after the cutoff — the conclusion is downgraded to a
hypothesis and is not evidence of performance. When `quantman task run` feeds results back for a resume, the missing items
are handed to the researcher to complete. Shrinking performance by the number of attempts waits until the ledger has enough
data; for now it is recorded, not adjudicated.

## Writing your own task

A task is a markdown file under `tasks/` in the data root (if that exists it takes precedence; otherwise the repo's
`quantman/packs/tasks/` is read):

```markdown
---
id: my-factor-check            # lowercase letters / digits / hyphens, same as the file name
title: one-line title
needs: [panel, analysis-python]  # optional: what this task depends on
gate: required                 # required = concluded by quantman gate check; none = no backtest and no report numbers
writes: workspace              # read-only / workspace (writes only the research workspace) / finhack-project (also writes strategies into the own finhack project)
---
Research question: … (one falsifiable sentence)

Method:
1. …
2. … (which artefacts to leave: the report under artifacts/, records under notes/, scripts and results under work/)

Definition of done: …; if it does not hold or is not significant, say so.
```

State four things clearly and the agent does well: the research question (falsifiable), method constraints (convention,
window, in/out of sample), artefacts (where, named what) and the definition of done (the gate / which sentences must be
there). Ask it to mark anything uncertain as "to be confirmed" instead of guessing.

`needs` is a hint for people and the UI, and it decides which list a task shows up in: `market` (daily bars are enough),
`analysis-python`, `panel`, `options-data`, `unitrader`, `finhack`, plus `delisted` (delisted stocks), `hub-tables` (base
tables) and `global-market` (FX / crypto / convertible bonds) for data only the private data hub has. Only tasks whose needs
are limited to the first two count as "runs on open data alone" (`quantman task list --data open`). The vocabulary is closed: a value
outside it (usually a typo in `analysis-python`) is named and the task file is rejected on load — the same treatment as a bad `gate` /
`writes` — instead of silently dropping out of that list.

You can also launch a single sentence without a task file: `quantman research "your research question" --yolo`.

## Design notes

- **Why conclude with the gate**: an agent's self-assessment is not trustworthy; the exit code is the verdict. The gate is
  deterministic standard-library code: declarations complete, backtests matched with the rule version valid on each day,
  a universe that includes delisted stocks, no look-ahead constructs, and every number in the report traceable to a
  backtest result, a run parameter or a **registered evidence file** (`evidence` in `attestations.json`: script → result
  file → report number; a result older than its script fails).
- **Why read-only tasks also need `--yolo`**: the engine asks permission for every command; "read-only" means the task
  writes nothing outside the workspace.
- **Why `$QUANTMAN_PYTHON`**: QuantMan's own environment does not carry pandas; panel analysis uses finhack's interpreter
  (the same pandas as the backtests) and writes no bytecode cache — the finhack source tree is read-only by convention.
