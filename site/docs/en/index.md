---
layout: home

title: QuantMan · open-source quantitative research agent
titleTemplate: ':title'
description: An open-source quantitative research agent. Give it a research task and it returns a verifiable report — the researcher fetches data, writes code and runs backtests; independent reviewers and a deterministic gate decide whether the numbers hold up.

hero:
  name: QuantMan
  text: Give it a research task. Get back a report you can audit.
  tagline: An open-source quantitative research agent. The researcher fetches data, writes code, runs backtests and makes charts; independent reviewers check the work, and a deterministic gate decides whether every number traces back to a script and a result file.
  actions:
    - theme: brand
      text: Quick start
      link: /en/#quickstart
    - theme: alt
      text: What it does
      link: /en/#features
    - theme: alt
      text: GitHub
      link: https://github.com/woldy/quantman

features:
  - icon: 🛡️
    title: Verifiable reports
    details: A deterministic gate — not the model's own judgement — decides whether a study passes — required attestations, versioned backtest rules, delisted stocks in the universe, no look-ahead, and every decimal in the report traceable to a result file or a registered piece of evidence.
  - icon: 📚
    title: 33 built-in research tasks
    details: Options, futures, factors, portfolios, volatility, convertible bonds and funds, macro, cross-asset. Every task states what data it needs, where it writes and how it is accepted. 24 of them run on open market data alone.
  - icon: 🔬
    title: Independent review, not self-assessment
    details: Two reviewer agents — an auditor and a risk officer — check each study — is the conclusion supported, does the method hold up, are costs and sensitivities handled. Their timeouts, turn limits and budgets are configurable.
  - icon: 🧮
    title: Beyond equities
    details: A numerical stack for option and fixed-income pricing, asset pricing, portfolio optimisation, volatility and option-strategy backtests; integrates qlib, finhack and open-source libraries such as alphalens, empyrical, skfolio and TA-Lib, cross-checked against them in tests.
  - icon: 🌏
    title: Works on open data by default
    details: No private data required — one command pulls A-share, index, ETF, futures and US/HK daily bars into your own data root. If a private data hub is present it is mounted read-only and labelled as such.
  - icon: 📈
    title: Visible and steerable
    details: Every study shows its conclusion, process, evidence and files on one page; attempts at the same question sit side by side; seven benchmark cases with known ground truth watch whether conclusions are right. You can interject while it runs; it stops and asks when only you can decide.
  - icon: 🔌
    title: Fits your workflow
    details: Declarative custom tools (a dozen lines of YAML), an MCP server for Claude Code or Cursor, scheduled jobs and a cost panel. Trading is read-only in this release — quotes, accounts, positions, orders and fills.
  - icon: 🧩
    title: Open source, all three layers
    details: The agent layer loadn (Apache-2.0), the quant research layer finhack, and this repository (GPL-3.0-or-later). No proprietary service required — you choose the model endpoint.
---

<p class="qm-hero-shot">
  <img src="/assets/screenshots/overview.jpg" alt="QuantMan dashboard overview">
</p>

<div class="qm-badges">
  <img src="https://github.com/woldy/quantman/actions/workflows/ci.yml/badge.svg" alt="CI status">
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg" alt="License GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg" alt="Python 3.11 / 3.12">
  <img src="https://img.shields.io/badge/status--pre--alpha-orange.svg" alt="Pre-Alpha">
</div>

## What it does {#features}

QuantMan is an agent that does quantitative research on its own. Give it a task — "does low-volatility work in A-shares in 2023", "is the moving-average crossover still useful on the CSI 300", "does minimum-CVaR keep its edge out of sample" — and it returns a report, backtest results, charts and every script, then submits to the deterministic gate.

<div class="qm-shots">
  <figure>
    <img src="/assets/screenshots/studies.jpg" alt="Studies: all records, cases, by question">
    <figcaption>Studies — three views of the same work: all records, cases (conclusion first), and by question</figcaption>
  </figure>
  <figure>
    <img src="/assets/screenshots/run-result.jpg" alt="A single study: conclusion, process, evidence, files">
    <figcaption>A single study — conclusion / process / evidence / files / context on one page</figcaption>
  </figure>
  <figure>
    <img src="/assets/screenshots/tasks.jpg" alt="Task library grouped by domain">
    <figcaption>The task library: 33 task briefs grouped by domain, each with data needs, acceptance gate and budget</figcaption>
  </figure>
  <figure>
    <img src="/assets/screenshots/bench.jpg" alt="Research benchmark with known ground truth">
    <figcaption>The benchmark: seven synthetic cases with known ground truth, watching whether conclusions are right</figcaption>
  </figure>
</div>

Screenshots come from the sample data root produced by `quantman demo seed` (synthetic data, no real research content). The dashboard UI is currently in Chinese.

## How it works {#how-it-works}

<div class="qm-steps">
  <div class="qm-step">
    <span class="num">1</span>
    <h3>Task brief</h3>
    <p>A built-in task or one you write: the research question, where the data comes from, what to produce, how it is accepted, and the budget.</p>
  </div>
  <div class="qm-step">
    <span class="num">2</span>
    <h3>Autonomous research</h3>
    <p>The researcher drives seventeen domain tools: fetch data, audit it first, write code, compute, backtest, chart. Every step leaves a trace.</p>
  </div>
  <div class="qm-step">
    <span class="num">3</span>
    <h3>Independent review</h3>
    <p>An auditor and a risk officer each review the work. Conclusions without evidence get sent back.</p>
  </div>
  <div class="qm-step">
    <span class="num">4</span>
    <h3>Deterministic gate</h3>
    <p>Five gates decide; the exit code is the verdict. The gate checks traceability of numbers — the benchmark checks whether conclusions are right.</p>
  </div>
</div>

A model saying "done" does not count as done: a completion check makes sure the claimed artifacts really exist. When only you can decide — which of two tables is the right measure, whether to spend money on more data — the researcher stops and asks.

## Quick start {#quickstart}

You need Python 3.11–3.12, Node 22 (to build the dashboard) and an LLM endpoint (Zhipu, DeepSeek, Qwen, Moonshot, OpenAI, Ollama, vLLM and others are built in).

```bash
git clone https://github.com/woldy/quantman.git && cd quantman
python3.12 -m venv .venv

# Install into the venv (loadn comes from PyPI; you need GitHub and PyPI access)
.venv/bin/pip install -e ".[dev,lab,lab-quantlib,open-data]"

# The dashboard is a built front end — build it from a source checkout (about 10 s)
(cd web && npm ci && npm run build)

# Create the data root, set a model endpoint, check, and serve
.venv/bin/quantman init
.venv/bin/quantman demo seed                 # optional: sample data to see what it looks like
.venv/bin/quantman model set --preset deepseek --api-key-stdin
.venv/bin/quantman doctor
.venv/bin/quantman serve                     # http://127.0.0.1:8793
```

With Docker (the default image bundles finhack):

```bash
cp .env.example .env                         # set the model endpoint here
docker compose up -d --build                 # open http://127.0.0.1:8793
```

Full steps, troubleshooting and cloud deployment are in the docs — currently in Chinese: [安装](/docs/install) · [部署](/docs/deploy). English translations of the docs are welcome.

## Three layers

| Layer | What it is | License |
|---|---|---|
| Agent | [loadn](https://github.com/loadn-ai/loadn): agent engine, web control plane, security stack | Apache-2.0 |
| Quant research | [finhack](https://github.com/FinHackCN/finhack): data collection, factors, mining, training, backtesting (external program, called over CLI / HTTP) | GPL-3.0 / commercial dual licence |
| Product | This repository: the `quantman` CLI, the `web/` dashboard, `quantman/packs/` | GPL-3.0-or-later |

QuantMan never imports finhack. It calls it as a standalone program, keeps backtests in a finhack project of its own, and mounts market data read-only.

## Status and limits

- **Pre-Alpha.** The CLI, the research gate and the dashboard work; interfaces and configuration may still change.
- Best tested on Linux (Ubuntu 22.04 / 24.04). It installs on macOS and Windows but neither has been tested systematically.
- It needs an LLM endpoint. Research quality follows the model: it takes one that can fetch data, write code and say "this cannot be done".
- Trading is read-only in this release: quotes, accounts, positions, orders and fills. Order placement is not implemented and cannot be switched on.
- It is a research tool. Its output is not investment advice.

## Contributing and licence

Code is released under GPL-3.0-or-later. Please open an [issue](https://github.com/woldy/quantman/issues) for problems and read the [contributing guide](https://github.com/woldy/quantman/blob/main/CONTRIBUTING.md) before sending changes; security issues go through [SECURITY.md](https://github.com/woldy/quantman/blob/main/SECURITY.md). See [TRADEMARK.md](https://github.com/woldy/quantman/blob/main/TRADEMARK.md) for the use of the project name and marks, and [GOVERNANCE.md](https://github.com/woldy/quantman/blob/main/GOVERNANCE.md) for how decisions are made.
