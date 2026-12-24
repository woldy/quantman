# Install and troubleshoot

Four routes, easiest first. Each one says how to confirm it worked; if something goes wrong, jump to
[troubleshoot by error message](#troubleshoot-by-error-message). (Commands are identical to the
[Chinese original](../install.md); only the prose is translated.)

| Your situation | Take |
|---|---|
| Just want to use it, and Docker is available | Route 1 (one command; the prebuilt image ships finhack) |
| Just want to use it, in your own Python environment | Route 2 (pip install from PyPI, or the wheel from the release page: no source checkout, no Node) |
| Want to change what is inside the image, or need an arm64 image | Route 3 (build from source) |
| Want to change the code | Route 4 (source checkout + editable install) |

**The easiest install**: `pip install "quantman[lab,lab-quantlib,open-data]"` (Python 3.11+; the brackets add the numerical stack, QuantLib and the open-data interfaces — drop what you do not need).
The bare `pip install quantman` also works — chat and research run once an endpoint is configured — but it has no numerical stack
(no indicators, no `lab` recipes), cannot download open data, cannot generate the demo data and cannot run the benchmark (`bench run`); when something is missing, the command
tells you which group to install for your install form. To change the code or the image, use routes 3 / 4 below; a package of that name on
another channel is not published by this project.

## Route 1: one-line script (prebuilt image — the easiest)

```bash
curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --with-demo
# open http://127.0.0.1:8793 when it finishes; the script prints the URL, the command that reads the access token, and the doctor result (not the token itself)
```

The script does four things: checks for docker and compose; puts a `compose.yaml` (pulling the prebuilt image from
`ghcr.io/woldy/quantman`) and an `.env` template under `~/quantman`; asks for your model endpoint and writes it into
`.env`; runs `docker compose up -d`. It prints the URL and the `doctor` result when done. The prebuilt image is public and
ships finhack, so nothing else is needed on the host; when it cannot be pulled, the script falls back to building from source and says so.
Read it before running: [install.sh](https://github.com/woldy/quantman/blob/main/install.sh).

**Pinning the stable release**: the script pulls `latest` by default, and `latest` is rewritten on every push to the default branch
(it points at the development version of that moment). For the latest formal release, name the version tag:

```bash
curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --image ghcr.io/woldy/quantman:0.1.6 --with-demo
```

- Confirm: `docker compose -f ~/quantman/compose.yaml exec quantman quantman doctor` — the four required probes `llm`, `engine`,
  `engine_seams`, `finhack` all show ✓. The `llm` probe depends on the key you entered: without one it is `!` (no api_key; research
  tasks get a 401 from the gateway) — fill in `~/quantman/.env` and run `docker compose -f ~/quantman/compose.yaml up -d` again.

## Route 2: pip install (PyPI; no source checkout, no Node)

The dashboard and the tool packs are inside the wheel: after installing, `quantman init` does not report "packs/ not found"
and the home page is not a placeholder. **The easiest way**: `pip install "quantman[lab,lab-quantlib,open-data]"` (on PyPI since 0.1.1). To verify checksums
or install a pinned version, download `quantman-0.1.6-py3-none-any.whl` and `SHA256SUMS` from the
[release page](https://github.com/woldy/quantman/releases/tag/v0.1.6) and, in the download directory:

```bash
sha256sum -c SHA256SUMS --ignore-missing                       # only the wheel was downloaded: the missing sdist is not an error. Verifying the signature: docs/deploy.md
python3.12 -m venv .venv                                       # Python 3.11–3.12; see step 0 of the README quick start if the system has none
.venv/bin/pip install "./quantman-0.1.6-py3-none-any.whl[lab,lab-quantlib,open-data]"   # numerical stack / QuantLib / open data; drop what you do not need from the brackets
.venv/bin/quantman --version                                   # quantman 0.1.6
.venv/bin/quantman init && .venv/bin/quantman demo seed
.venv/bin/quantman model set --preset deepseek --api-key-stdin   # this line prompts for the key, then Enter (no echo); Enter on an empty line is an error, run it again; or feed it with echo 'sk-…' | …
.venv/bin/quantman doctor                                      # a pip install without finhack: the finhack probe is ✗ (exit 1) by design; without a key in the previous step llm is ✗ too
.venv/bin/quantman serve                                       # port taken: serve --port 18793
```

Two things look like a broken install but are expected: without finhack, `quantman init` skips creating the finhack project
(one ⚠ line, exit code 0; add `--skip-finhack` to silence it); at startup `quantman serve` prints
where the auto-generated access-token **file** is, not the token itself — the line reads
`访问令牌已生成：<数据根>/var/server_token（0600；面板要令牌时在本机看它，不在这里打印）` (the command line prints Chinese; it says: token file created, mode 0600,
read it on this machine, it is not printed here). To see the token: `cat ~/.quantman/var/server_token`. Loopback access needs
no token during the grace period; from another machine, enter it when the page asks. The grace period is the 14 days after the
token file was created; once it ends, loopback access needs the token too.

Windows: `python3.12` → `py -3.12`, `.venv/bin/` → `.venv\Scripts\`. For the independent referees or HK/US data, add the extras
inside the same brackets (`lab-factor,lab-perf,lab-portfolio,lab-talib,open-data-yf`).

## Route 3: Docker Compose (build from source)

```bash
git clone https://github.com/woldy/quantman.git && cd quantman
cp .env.example .env            # fill in the model endpoint (the key goes into .env only, never into the repo)
docker compose up -d --build
# open http://127.0.0.1:8793
docker compose exec quantman quantman demo seed     # optional: sample data, to see what the product looks like
```

- The default image ships finhack (isolated environment `/opt/fh`), so nothing else is needed on the host;
  the build machine must reach GitHub and PyPI. Details and offline packages: [Deployment](../deploy.md) (Chinese).
- The build pulls several hundred MB of dependencies from PyPI and GitHub — on a slow network this takes a long time.
  If you just want to use QuantMan, take Route 1 (prebuilt image).
- Confirm: `docker compose exec quantman quantman doctor` — the four required probes `llm`, `engine`,
  `engine_seams`, `finhack` all show ✓. After `cp .env.example .env`, replace `HELMOPC_API_KEY=REPLACE_ME` with your own key:
  left as is, `llm` is ✗ (a placeholder is not a key); run `docker compose up -d` again for the change to take effect.

## Route 4: pip (source checkout, for developers)

```bash
git clone https://github.com/woldy/quantman.git && cd quantman
python3.12 -m venv .venv                                 # Python 3.11–3.12; see step 0 of the README quick start if the system has none
.venv/bin/pip install -e ".[dev,lab,lab-quantlib,open-data]"     # numerical stack / QuantLib / open-data interface; drop what you do not need. HelmOPC (>=0.9.4) is installed from PyPI as a dependency
(cd web && npm ci && npm run lint && npm run build)      # the dashboard is a built front end — a source checkout has to build it (needs Node; about 10 seconds)
.venv/bin/quantman init && .venv/bin/quantman demo seed && .venv/bin/quantman model set --preset deepseek --api-key-stdin   # the last part stops and waits for you to paste the key (no echo)
.venv/bin/quantman doctor                                   # a pip install without finhack: this probe is ✗ (exit 1) by design — go on
.venv/bin/quantman serve                                    # port taken: serve --port 18793
```

Windows: `python3.12` → `py -3.12`, `.venv/bin/` → `.venv\Scripts\`.

finhack is not installed by pip: to run backtest tasks, build an environment following
[finhack environment](../finhack-environment.md) (Python 3.11.5–3.13, from source), or use the Docker image that ships it.
Without finhack, 30 of the 33 built-in tasks do not depend on it (`quantman task list --no-finhack`; 13 of them run on open data
alone: `quantman task list --data open`). Which of those run on your machine still depends on the market / panel / options data
you have — the "needs:" part of each line in the task list says what it wants. With open data only, run `quantman data fetch-open`
first to pull daily bars into the data root.

## Upgrading and rolling back

Back up the data root first (Routes 1 and 3: the data volume; Routes 2 and 4: `~/.quantman`). `quantman init` never rewrites
`config.yaml` wholesale, but there is no automatic migration — before rolling back, check the [changelog](https://github.com/woldy/quantman/blob/main/CHANGELOG.md) of both
versions for changes to configuration or data formats.

| Install | Upgrade | Roll back |
|---|---|---|
| Route 1 (one-line script, prebuilt image) | edit the `image:` tag in `~/quantman/compose.yaml` to the new version, then `docker compose -f ~/quantman/compose.yaml pull && docker compose -f ~/quantman/compose.yaml up -d` | set the tag back to the old version and `up -d` |
| Route 2 (wheel) | download the new wheel and `pip install --upgrade "./quantman-<new version>-py3-none-any.whl[…]"` | install the old wheel again |
| Route 3 (build from source) | `git pull && docker compose up -d --build` | `git checkout v<old version>`, then `up -d --build` again |
| Route 4 (source checkout) | `git pull && pip install -e ".[dev,lab,lab-quantlib,open-data]"`, then rebuild the front end | `git checkout v<old version>`, then reinstall and rebuild the same way |

Rollbacks only work with a version tag or a commit — `latest` and `main` both move.

## Uninstall

There are two layers: the program and the data root. Configuration, keys and research records live in the data root — once it is
gone they are gone, so check first that there is no report or export package you still need.

| Install | Uninstall |
|---|---|
| Route 1 (one-line script, prebuilt image) | in `~/quantman`, `docker compose down -v` (`-v` removes the data volume too), then delete
the `~/quantman` directory; find the image with `docker image ls \| grep quantman` and `docker rmi` it |
| Route 2 (PyPI / wheel) | `pip uninstall quantman`; the engine framework HelmOPC is a separate dependency — `pip uninstall helmopc`
removes it too, but another project may still be using it |
| Route 3 / Route 4 (source) | delete the checkout; Route 4 also needs `pip uninstall quantman` |
| Data root (all routes) | delete `~/.quantman`, or the directory you pointed `QUANTMAN_HOME` at |

A service started under systemd has to be stopped first: `systemctl disable --now <service name>`.

## Environment variables at a glance

Almost everything lives in `config.yaml` (written by `quantman init`). These **environment variables** override it when set;
each row says what happens when the variable is unset. Container deployments put a few of them into `.env` (the template is `.env.example` in the repository root).

| Variable | Purpose | When unset | Notes |
|---|---|---|---|
| `QUANTMAN_HOME` | data root | `~/.quantman` | config, task packs and research workspaces live here |
| `QUANTMAN_PORT` | host port (container) | `8793` | Compose port mapping only; for a source install use `quantman serve --port` |
| `QUANTMAN_INIT_FLAGS` | flags for first-start init (container) | none | read once, at the container's first start |
| `QUANTMAN_BUILD_TARGET` | which image target to build (container) | `app` (finhack included) | `app-slim` for no finhack |
| `QUANTMAN_FINHACK_AUTOSTART` | whether the entrypoint also starts the finhack server (container) | yes | `0` turns it off |
| `QUANTMAN_FINHACK_MARKET` | where the market data is mounted in the container | `/mnt/market` | only a warning when nothing is mounted |
| `QUANTMAN_FINHACK_BIN` | finhack executable | auto-detected in common conda locations | set it with `quantman init --finhack-bin` / `doctor --finhack-bin` |
| `QUANTMAN_FINHACK_SERVER` | base URL of finhack's built-in HTTP server | `http://127.0.0.1:5000` | same meaning as `finhack_server` under the `quantman:` section in the config; the variable wins. `doctor` and `tools doctor` resolve it in the same order. A finhack installed from `main` has `server run` on port `5555` by default (the image pins `0.0.3.dev2`, which uses 5000); `quantman doctor` prints the port it actually probed |
| `HELMOPC_PROVIDER` / `HELMOPC_BASE_URL` / `HELMOPC_API_KEY` / `HELMOPC_MODEL`, `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` (or `ANTHROPIC_API_KEY`) / `ANTHROPIC_MODEL` | model endpoint | the `engines.helmopc` section of `config.yaml` | for one field `HELMOPC_*` wins (the `LOADN_` prefix is the old name and still works); `ANTHROPIC_*` are the names shared with the claude CLI — the engine reads them too and they override the config. Containers: `.env`; source install: `quantman model set` |
| `QUANTMAN_MARKET` | market data directory (read-only) | the mount point created by `quantman init` | a path that does not exist means "no data hub here" |
| `QUANTMAN_DB` | the data hub's sqlite file (read-only) | `<data hub>/db/tushare.sqlite` | for pointing at a single database file |
| `QUANTMAN_PANEL` | panel directory (read-only, private data) | the mount point in the data root | the panel is not part of the open-source release |
| `QUANTMAN_OPTIONS_DIR` | where option quotes are stored | `<data root>/data/options` | written by `quantman data` |
| `QUANTMAN_PACKS` | task pack directory | the bundled `quantman/packs` | for non-editable installs or a different pack set |
| `QUANTMAN_WEB_DIST` | built front-end directory | `<checkout>/web/dist`, then the in-package `static` | `init` writes a placeholder when neither exists |
| `QUANTMAN_PYTHON` | interpreter with pandas / pyarrow | QuantMan's own interpreter | used for panel analysis |
| `QUANTMAN_LAB_PYTHON` | numerical-stack interpreter | QuantMan's own interpreter | not needed with `[lab]` installed |
| `QUANTMAN_UNITRADER` | trading gateway base URL (read-only) | `http://127.0.0.1:8000` | quotes / positions preview; QuantMan never places orders |
| `QUANTMAN_IMAGE_FINHACK` | which finhack executable the container entrypoint uses (container) | `/opt/fh/bin/finhack` (bundled in the image) | only for debugging the bundled finhack environment |
| `QUANTMAN_MARKET_READONLY` | read-only market data mount | derived from the market mount in the config | **internal**: written by `quantman init --finhack-market`, injected when the engine starts; never set by hand |
| `QUANTMAN_PRIVATE_DIRS` | private directories the researcher must not read | derived from `private_dirs` in the config | **internal**: written by `quantman init --private-dir`, injected when the engine starts; never set by hand |
| `QUANTMAN_LAUNCH_REQUEST` | path to the dispatch request file (JSON) | none | **internal**: set by the control plane (web / MCP) when it dispatches a task; on the command line use `quantman task run --request <file>` |
| `TUSHARE_TOKEN` | tushare token | none | never written to disk or printed |
| `QUANTMAN_TUSHARE_CONF` | ini file with `[ts] token=…` | none | alternative to `TUSHARE_TOKEN` |
| `ALPHALENS_PYTHON` / `QUANTSTATS_PYTHON` / `QLIB_PYTHON` | interpreters holding the judge libraries / qlib | auto-detected | see tool integration (Chinese) |
| `HELMOPC_ENGINE_BIN` | engine executable | `helmopc` on `PATH` (the old command name `loadn` also works) | only when swapping the engine |
| `HELMOPC_TASK_TIMEOUT_S` | sub-agent timeout in seconds | engine default (3600) | two higher-priority entry points exist; see docs/tasks.md (Chinese) |
| `FINHACK_RULE_MODE` | which matching rules finhack backtests use (passed to the finhack child process) | backtests started by the research tools get `versioned` injected by QuantMan (match by the rule version valid on the simulated day) | the research gate requires this setting; on the `quantman finhack -- …` pass-through a value you set is forwarded as is, and an unset one is filled with `versioned` as well — the run record notes what was in effect |
| `HELMOPC_SPEC` / `FINHACK_REF` | build arguments: which HelmOPC goes into the image and which finhack commit is taken (container build) | `helmopc[webui]>=0.9.4,<0.10` / the pinned upstream commit | put into `.env`, then `docker compose build`; to point at local source packages when PyPI / GitHub are unreachable, see "`docker compose build` cannot fetch things" below |
| `QUANTMAN_UNIT` | service unit operated by the auto-restart after a merge into the online checkout (`deploy/restart-online.sh`) | `quantman.service` | read only by the hook script; see docs/deploy.md (Chinese) |
| `QUANTMAN_SERVER_TOKEN` | access-token file used to check health after the auto-restart | `~/.quantman/var/server_token` | read-only, never printed; if unreadable the script does not restart |
| `QUANTMAN_TRUST_PROXY` | behind a reverse proxy, take the client address from the `X-Forwarded-For` header | unset: the peer address of the connection is used | set it (to any value other than `0`, which counts as unset) only when the forwarder sits on the same machine and sends that header; without it the control plane only sees the proxy's loopback address and cannot tell local from external |

The rows marked **internal** are not for users: two are written to the config by `quantman init` and injected when the engine starts, one is set by the control plane when it dispatches a task — they are listed only so that every variable the code reads has a documented home; never set them by hand.
A test guards this table (`tests/test_docs_consistency.py`): when the code or a deploy script starts reading a new variable that is missing here, the test fails.

`quantman doctor --online` lists the live status of every required probe, and each line's `←` mark says where the value came from.

## Support boundary

| Platform | Status |
|---|---|
| Linux (Ubuntu 22.04 / Debian 12) | verified: pip, Compose, in-image finhack through to a real backtest |
| macOS / Windows | the CLI and the process layer are adapted, **not verified on real machines**; Docker Desktop can run the image |
| Python | 3.11–3.12 (QuantMan); finhack's environment is separate, 3.11.5–3.13 |
| CPU architecture | images are published for amd64 only; on arm64 run `docker compose build` yourself |
| Install channels | PyPI (`pip install quantman`, since 0.1.1), the wheel and the source archive on the release page, and the GHCR images (`0.1.6` / `slim-0.1.6` and other version tags) |

## Troubleshoot by error message

**After `docker compose up` the browser cannot open 127.0.0.1:8793**
Read the log first: `docker compose logs --tail=80 quantman`. Most often the first start is still initialising
(creating the data root and starting the finhack service takes a dozen seconds). When `docker compose ps` shows
`Restarting`, the log usually says that `config.yaml` failed to parse or a variable in `.env` is still empty.

**`doctor` says the model endpoint is not configured**
This is a required item: QuantMan does research with an LLM, nothing runs without one. In the container, set
`HELMOPC_PROVIDER / HELMOPC_BASE_URL / HELMOPC_API_KEY / HELMOPC_MODEL` in `.env` (the two protocol shapes are in `.env.example`),
then `docker compose up -d`; with a pip install use `quantman model set --preset <preset> --api-key-stdin`.
A note about falling back to `~/.claude/settings.json` means "you are borrowing another tool's configuration — it stops
working on any other machine".

**`model test` returns 401 / 404 / 429**
401: wrong or missing key. 404: wrong address — the OpenAI-compatible shape usually ends in `/v1`, the Anthropic shape is
`…/api/anthropic`; a model name carrying a client marker such as `[1m]` is rejected by the gateway (it is stripped
automatically). 429: account rate limit or usage cap — add a second gateway under "Settings → endpoint pool"; when one is
rate-limited the run switches endpoint and resumes automatically.

**`docker compose build` cannot fetch things**
The build installs HelmOPC from PyPI and takes finhack's source from GitHub. If GitHub is unreachable, use a local finhack source
package (`deploy/make-finhack-tarball.sh <commit> <path to the finhack checkout>`, run on a machine that has a finhack checkout) and put it under
`deploy/finhack/` — the build picks it up automatically. If PyPI is unreachable, use a local HelmOPC source package:
`deploy/make-helmopc-tarball.sh <commit> <path to the HelmOPC checkout>`, then set `HELMOPC_SPEC=helmopc[webui] @ file:///tmp/helmopc-src/helmopc-<commit>.tar.gz`
in `.env`. If PyPI is slow, give the build a mirror:
`docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`.
When the bandwidth is simply too low (several hundred MB of dependencies), do not build from source — take Route 1 and use the prebuilt image.

**`finhack server run` does not start / the page says finhack is unreachable (503)**
When `finhack check --target=data` passes inside the image but the service will not start, it is usually a system library:
finhack's HTTP service loads lightgbm, which needs `libgomp.so.1` — do not drop `libgomp1` if you edit the Dockerfile.
The log is in the data volume at `/data/var/finhack-server.log`: `docker compose exec quantman tail -40 /data/var/finhack-server.log`.

**Market data is not mounted: `doctor` or init says the market source does not exist**
Mount the market directory read-only into the container (uncomment that line in `compose.yaml`; the in-container path
defaults to `/mnt/market`). If the data root already existed before you mounted it, add it with:
`docker compose run --rm quantman quantman init --finhack-market /mnt/market`. 30 of the 33 built-in tasks do not need it.

**`pip install quantman` says `No matching distribution found`**
`pip install quantman` needs Python 3.11+ (on 3.10 it fails with `Could not find a version … (from versions: none)`); pin a version with `pip install quantman==0.1.6`.
Take Route 2: install the wheel from the release page.

**`pip install` complains about the Python version**
QuantMan needs 3.11+; finhack needs 3.11.5–3.13 (3.10 and below, and 3.14, do not work). The three interpreters can be
different ones. Ubuntu 22.04 ships 3.10; when `python3.12` is missing, install it first:
`sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt update && sudo apt install python3.12 python3.12-venv`.

**After `quantman init` you still get the "dashboard not built" placeholder page**
A source checkout has to build the front end first (`cd web && npm ci && npm run build`), then run `quantman init` again —
it switches the front-end directory in the config from the placeholder to `web/dist`. The output is Chinese (so is
the dashboard's own text); the line that matters reads `config.yaml   已更新（前端目录：web_placeholder → dist → <checkout>/web/dist）`
("config.yaml updated: front-end directory web_placeholder → dist"). Older versions only printed the new directory on a
re-run and did not change the config; upgrade to a version that contains the fix.

**A launched task stops as soon as it ends; the detail page says the model endpoint refused the request**
The badge states the reason: "invalid key" (HTTP 401) / "not allowed" / "out of credit" / "wrong address" / "rate-limited" /
"endpoint unreachable". Follow the hint — most often it is checking the key on the Settings page and clicking "Test
connection"; then resume that run from its detail page with your request.

**`quantman data fetch-open` says akshare is not installed**
The open-data interface is an optional dependency: `pip install -e ".[open-data]"` (or `pip install akshare`).
Including that extra in the install command avoids this.

**`quantman init` on Windows / macOS says it cannot create a symbolic link**
The panel and market data are mounted read-only through symlinks: Windows needs developer mode or administrator rights.
When the link cannot be created it is only a warning — the config still records the source path, and the agent can take an
absolute path via `--panel`.

**Port already in use**
When `8793` (dashboard) is taken, set `QUANTMAN_PORT=18793` in `.env`. The finhack service only listens on `5000` inside the
container network and is not published to the host, so a busy host port 5000 has nothing to do with it; `FINHACK_HOST_PORT`
only applies to the standalone finhack image (see [deployment](../deploy.md#独立-finhack-镜像), Chinese).

**Remote access needs a token**
Inside the container the service listens on `0.0.0.0`; non-loopback addresses require an access token:
`docker compose exec quantman cat /data/var/server_token`. To reach it by domain name or IP, also add that name to
`server.extra_hosts` in `/data/config.yaml`, then restart the container.
Behind a reverse proxy (nginx, caddy) the control plane only sees the proxy's loopback address — set `QUANTMAN_TRUST_PROXY=1` on the
service (the proxy must send `X-Forwarded-For`) so it can tell external clients apart; without it, external requests are treated as
loopback during the grace period (14 days). After the grace period a token is always required.

**Using QuantMan from your own IDE / agent**
`quantman mcp` exposes it as an MCP stdio server (read-only + launch tasks): put
`{"command": "quantman", "args": ["mcp"]}` into your client's MCP configuration (for a Docker deployment use
`docker compose exec -i quantman quantman mcp`). See [MCP](../mcp.md) (Chinese).

**Anything else**
`quantman doctor --online` lists the real status of every required item; if that does not help, open an issue with the
`doctor` output attached.
