# QuantMan

> An open-source **quant research agent**: [loadn](https://github.com/loadn-ai/loadn) is its sole agent framework,
> [finhack](https://github.com/FinHackCN/finhack) is its quant research backend, and tools such as qlib plug in
> through a small set of governed paths. License: GPL-3.0-or-later.
> **Pre-Alpha.** `doctor` / `init` / `serve` / `research` work; see the status table below.

## How it is put together

| Layer | What | License |
|---|---|---|
| Agent | loadn: agent engine + web control plane + security stack | Apache-2.0 |
| Quant research | finhack: data, factors, mining, training, backtesting (external program, called over CLI / HTTP) | GPL-3.0 / commercial dual license |
| Product | this repo: `quantman` CLI, `web/` dashboard, `packs/` tool packs | GPL-3.0-or-later |

QuantMan never imports finhack and never ships it. It calls an externally installed finhack as a separate program,
inside a finhack project it owns; market data is mounted **read-only** by symlink. ARTEX was studied for design ideas
only (general agent kernel + domain product); no ARTEX code is included.

## Quick start (development)

```bash
python3.12 -m venv .venv
# loadn's two white-label seams ship in v0.7.94; before that release, install loadn from source:
.venv/bin/pip install "loadn[webui] @ git+https://github.com/loadn-ai/loadn.git@<commit>"
.venv/bin/pip install -e ".[dev]"
.venv/bin/quantman doctor          # read-only health check: loadn engine / seams / finhack / finhack server
.venv/bin/quantman init            # data root, config, tool packs, own finhack project (idempotent)
.venv/bin/quantman serve           # http://127.0.0.1:8793 (build the dashboard first, see below)
.venv/bin/quantman research "test the low-volatility factor on A-shares in 2023" --provider fake   # fake = zero tokens
```

Dashboard (React 19 + Vite + TypeScript):

```bash
cd web && npm ci && npm run lint && npm run build   # output: web/dist; `quantman init` picks it up
```

Deployment: `cp .env.example .env && docker compose up -d --build` — see [docs/deploy.md](docs/deploy.md).

## What you get

- **Research sessions.** loadn drives the research; the agent has six domain tools (`FinhackCLI`, `FinhackAPI`,
  `QuantPanel`, `QuantBacktest`, `QuantReport`, `QuantTrade`), five skills and five digital employees.
- **Guarded execution.** Commands that would write the shared market directory (`collector`, `kline cache`) are
  refused; backtests default to `FINHACK_RULE_MODE=versioned`; every run leaves a record.
- **Deterministic research gates.** `quantman gate check <workspace>` verifies attestations, rule mode, a
  delisting-inclusive universe, look-ahead patterns, and that every decimal/percentage in the report traces back
  to a result file. Exit code is the verdict.
- **Trading is read-only.** Market data, account, positions, orders and trades only. Order placement is not
  implemented and there is no switch to enable it.
- **A tool registry.** `quantman tools doctor` probes every registered external tool.

## Status

| Capability | State |
|---|---|
| `doctor`, `init`, `serve`, `research`, `finhack --`, `loadn --`, `gate check`, `tools` | implemented |
| dashboard: overview, sessions (create + live stream + messages), backtests, factors, data | implemented |
| `status` / `sessions` / `cost` | not implemented |
| finhack inside a container | not provided / not verified |

## Documentation

- [Architecture and acceptance records](docs/) · [Deployment](docs/deploy.md) · [Tool integration](docs/tool-integration.md) · [Compatibility matrix](docs/compatibility.md) · [finhack environment](docs/finhack-environment.md)

## License and trademark

GPL-3.0-or-later (see LICENSE). "QuantMan" is a trademark of its owner; the license does not grant trademark rights
(see TRADEMARK.md). Upstream attributions are in NOTICE.
