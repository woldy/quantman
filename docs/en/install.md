# Install and troubleshoot

Three routes, easiest first. Each one says how to confirm it worked; if something goes wrong, jump to
[troubleshoot by error message](#troubleshoot-by-error-message). (Commands are identical to the
[Chinese original](../install.md); only the prose is translated.)

## Route 1: Docker Compose (recommended)

```bash
git clone https://github.com/woldy/quantman.git && cd quantman
cp .env.example .env            # fill in the model endpoint (the key goes into .env only, never into the repo)
docker compose up -d --build
# open http://127.0.0.1:8793
docker compose exec quantman quantman demo seed     # optional: sample data, to see what the product looks like
```

- The default image ships finhack (isolated environment `/opt/fh`), so nothing else is needed on the host;
  the build machine must reach GitHub and PyPI. Details and offline packages: [Deployment](../deploy.md) (Chinese).
- Confirm: `docker compose exec quantman quantman doctor` — the four required probes `llm`, `loadn_engine`,
  `loadn_seams`, `finhack` all show ✓.

## Route 2: one-line script (prebuilt image; the image is published with the first tagged release)

```bash
curl -fsSL https://raw.githubusercontent.com/woldy/quantman/main/install.sh | sh -s -- --with-demo
```

The script does four things: checks for docker and compose; puts a `compose.yaml` (pulling the prebuilt image from
`ghcr.io/woldy/quantman`) and an `.env` template under `~/quantman`; asks for your model endpoint and writes it into
`.env`; runs `docker compose up -d`. It prints the URL and the `doctor` result when done.
Read it before running: [install.sh](https://github.com/woldy/quantman/blob/main/install.sh).

## Route 3: pip (from a source checkout)

```bash
python3.12 -m venv .venv                                 # Python 3.11–3.12; see step 0 of the README quick start if the system has none
.venv/bin/pip install -e ".[dev,lab,lab-quantlib,open-data]"     # numerical stack / QuantLib / open-data interface; drop what you do not need. loadn (>=0.7.96) is installed from PyPI as a dependency
(cd web && npm ci && npm run lint && npm run build)      # the dashboard is a built front end — a source checkout has to build it (needs Node; about 10 seconds)
.venv/bin/quantman init && .venv/bin/quantman demo seed && .venv/bin/quantman model set --preset deepseek --api-key-stdin
.venv/bin/quantman doctor && .venv/bin/quantman serve    # port taken: serve --port 18793
```

Windows: `python3.12` → `py -3.12`, `.venv/bin/` → `.venv\Scripts\`.

finhack is not installed by pip: to run backtest tasks, build an environment following
[finhack environment](../finhack-environment.md) (Python 3.11.5–3.13, from source), or use the Docker image that ships it.
Without finhack, 30 of the 33 built-in tasks do not depend on it (`quantman task list --no-finhack`; 24 of them run on open data
alone: `quantman task list --data open`). Which of those run on your machine still depends on the market / panel / options data
you have — the "needs:" part of each line in the task list says what it wants. With open data only, run `quantman data fetch-open`
first to pull daily bars into the data root.

## Support boundary

| Platform | Status |
|---|---|
| Linux (Ubuntu 22.04 / Debian 12) | verified: pip, Compose, in-image finhack through to a real backtest |
| macOS / Windows | the CLI and the process layer are adapted, **not verified on real machines**; Docker Desktop can run the image |
| Python | 3.11–3.12 (QuantMan); finhack's environment is separate, 3.11.5–3.13 |
| CPU architecture | images are published for amd64 only; on arm64 run `docker compose build` yourself |

## Troubleshoot by error message

**After `docker compose up` the browser cannot open 127.0.0.1:8793**
Read the log first: `docker compose logs --tail=80 quantman`. Most often the first start is still initialising
(creating the data root and starting the finhack service takes a dozen seconds). When `docker compose ps` shows
`Restarting`, the log usually says that `config.yaml` failed to parse or a variable in `.env` is still empty.

**`doctor` says the model endpoint is not configured**
This is a required item: QuantMan does research with an LLM, nothing runs without one. In the container, set
`LOADN_PROVIDER / LOADN_BASE_URL / LOADN_API_KEY / LOADN_MODEL` in `.env` (the two protocol shapes are in `.env.example`),
then `docker compose up -d`; with a pip install use `quantman model set --preset <preset> --api-key-stdin`.
A note about falling back to `~/.claude/settings.json` means "you are borrowing another tool's configuration — it stops
working on any other machine".

**`model test` returns 401 / 404 / 429**
401: wrong or missing key. 404: wrong address — the OpenAI-compatible shape usually ends in `/v1`, the Anthropic shape is
`…/api/anthropic`; a model name carrying a client marker such as `[1m]` is rejected by the gateway (it is stripped
automatically). 429: account rate limit or usage cap — add a second gateway under "Settings → endpoint pool"; when one is
rate-limited the run switches endpoint and resumes automatically.

**`docker compose build` cannot fetch things**
The build installs loadn from PyPI and takes finhack's source from GitHub. If GitHub is unreachable, use a local finhack source
package (`deploy/make-finhack-tarball.sh <commit>`, run on a machine that has a finhack checkout) and put it under
`deploy/finhack/` — the build picks it up automatically. If PyPI is unreachable, use a local loadn source package:
`deploy/make-loadn-tarball.sh <commit>`, then set `LOADN_SPEC=loadn[webui] @ file:///tmp/loadn-src/loadn-<commit>.tar.gz`
in `.env`. If PyPI is slow, give the build a mirror:
`docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`.

**`finhack server run` does not start / the page says finhack is unreachable (503)**
When `finhack check --target=data` passes inside the image but the service will not start, it is usually a system library:
finhack's HTTP service loads lightgbm, which needs `libgomp.so.1` — do not drop `libgomp1` if you edit the Dockerfile.
The log is in the data volume at `/data/var/finhack-server.log`: `docker compose exec quantman tail -40 /data/var/finhack-server.log`.

**Market data is not mounted: `doctor` or init says the market source does not exist**
Mount the market directory read-only into the container (uncomment that line in `compose.yaml`; the in-container path
defaults to `/mnt/market`). If the data root already existed before you mounted it, add it with:
`docker compose run --rm quantman quantman init --finhack-market /mnt/market`. 30 of the 33 built-in tasks do not need it.

**`pip install` complains about the Python version**
QuantMan needs 3.11+; finhack needs 3.11.5–3.13 (3.10 and below, and 3.14, do not work). The three interpreters can be
different ones. Ubuntu 22.04 ships 3.10; when `python3.12` is missing, install it first:
`sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt update && sudo apt install python3.12 python3.12-venv`.

**`pip install "loadn[webui] @ git+https://github.com/…"` fails (`git clone … exit code 128`, TLS connection was non-properly terminated)**
This step pulls GitHub over HTTPS with git and fails when the network cannot reach it or drops midway. Configure a proxy
for git and retry (`git config --global http.proxy http://127.0.0.1:7890`, with your port), or switch to a network that
reaches GitHub. **Do not switch to GitHub's "Download ZIP / tarball" and pip install that**: the archive contains a symlink
pointing at a path on the maintainer's machine (`vendor-refs`) and pip refuses it outright —
`ERROR: Invalid member in the tar file … 'vendor-refs' is a link to an absolute path`. This is a known issue in the upstream
loadn repository; the pin here changes once it is fixed.

**After `quantman init` you still get the "dashboard not built" placeholder page**
A source checkout has to build the front end first (`cd web && npm ci && npm run build`), then run `quantman init` again —
it switches the front-end directory in the config from the placeholder to `web/dist` (the output says
"config.yaml updated (front-end directory: web_placeholder → dist)"). Older versions only printed the new directory on a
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
When `8793` (dashboard) or `5000` (finhack service) is taken, set `QUANTMAN_PORT=18793` / `FINHACK_HOST_PORT=15000` in `.env`.

**Remote access needs a token**
Inside the container the service listens on `0.0.0.0`; non-loopback addresses require an access token:
`docker compose exec quantman cat /data/var/server_token`. To reach it by domain name or IP, also add that name to
`server.extra_hosts` in `/data/config.yaml`, then restart the container.

**Using QuantMan from your own IDE / agent**
`quantman mcp` exposes it as an MCP stdio server (read-only + launch tasks): put
`{"command": "quantman", "args": ["mcp"]}` into your client's MCP configuration (for a Docker deployment use
`docker compose exec -i quantman quantman mcp`). See [MCP](../mcp.md) (Chinese).

**Anything else**
`quantman doctor --online` lists the real status of every required item; if that does not help, open an issue with the
`doctor` output attached.
