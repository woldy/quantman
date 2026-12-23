# Model endpoint (LLM)

QuantMan is an agent: it uses an LLM to read the task, call tools and write the report. **The first thing to do after
installing is to configure the model endpoint** — without one no research task can run (`quantman doctor` reports it as a
failed required item).

There is exactly one place for it: the `engines.helmopc` section of `$QUANTMAN_HOME/config.yaml` (default
`~/.quantman/config.yaml`). The command line (`quantman research`) and dashboard sessions read the same file — this gap
was closed on 2026-12-14: before that, only the control plane read the config file, so a CLI run kept hitting some other
endpoint after you changed the config.

## One command

Prerequisite: the data root already exists — run `quantman init` first (see [Install and troubleshoot](install.md)).
`model set` only edits the `config.yaml` inside an existing data root; on a fresh data root it exits with code 2 and tells you to run `init`.

```bash
quantman model presets                      # list the built-in presets
quantman model set --preset deepseek --api-key-stdin
# paste the key and press enter (no echo, nothing in the shell history)
quantman model test                         # a real call: list models + one tiny chat
```

Three ways to pass the key, safest first:

| Form | Notes |
|---|---|
| `--api-key-stdin` | reads one line from standard input. `echo "$KEY" \| quantman model set …` or paste interactively (prompted, no echo). An empty line or no input at all (for example `KEY` unset) is an error (exit code 2) and leaves the config untouched. **Recommended** |
| `--api-key-env DEEPSEEK_API_KEY` | reads an environment variable. Best for CI / containers: the key never appears in a process command line |
| `--api-key sk-…` | passed directly. Stays in the shell history; use only in a throwaway container. A blank value is an error (exit code 2) and never silently clears the existing key |

When no `--api-key*` flag is given the existing key is kept (that is how you change only the model); if the terminal is interactive it asks once (no echo; an empty answer skips).

**Pass only what you want to change; everything else keeps the value already in the config** (`provider / base_url / model` follow the same rule as the key):

```bash
quantman model set --model deepseek-reasoner            # switch the model only: address, protocol and key stay as they were
quantman model set --preset zhipu --api-key-stdin       # --preset is how you switch gateway: fields you leave out take the preset's values
```

Without `--preset` nothing is filled in from the default preset. Only when the config holds no endpoint at all (a fresh data root) is the
default preset `zhipu` used, and the output then says which fields it filled.

## Presets

| Preset | Protocol | Base URL | Default model | Notes |
|---|---|---|---|---|
| `zhipu` | openai_compat | `https://open.bigmodel.cn/api/paas/v4` | `glm-4.6` | direct from mainland China; **the default preset** |
| `deepseek` | openai_compat | `https://api.deepseek.com/v1` | `deepseek-chat` | direct from mainland China; reasoning: `deepseek-reasoner` |
| `qwen` | openai_compat | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | compatibility mode |
| `moonshot` | openai_compat | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` | direct from mainland China |
| `siliconflow` | openai_compat | `https://api.siliconflow.cn/v1` | `Qwen/Qwen2.5-7B-Instruct` | aggregates open models |
| `volcengine` | openai_compat | `https://ark.cn-beijing.volces.com/api/v3` | `doubao-1-5-pro-32k-250115` | the model field accepts an endpoint ID |
| `openai` | openai_compat | `https://api.openai.com/v1` | `gpt-4o-mini` | needs a proxy from mainland China |
| `openrouter` | openai_compat | `https://openrouter.ai/api/v1` | `openai/gpt-4o-mini` | aggregating gateway |
| `anthropic` | anthropic | `https://api.anthropic.com` | `claude-sonnet-4-5` | needs a proxy from mainland China |
| `ollama` | openai_compat | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` | local inference; `ollama pull` first |
| `vllm` | openai_compat | `http://127.0.0.1:8000/v1` | `Qwen/Qwen2.5-7B-Instruct` | local / intranet inference |

A preset only fills in the three fields `provider / base_url / model`; **every one of them can be overridden with
`--provider / --base-url / --model`**:

```bash
quantman model set --preset zhipu --model glm-4.5-air --api-key-stdin
quantman model set --provider openai_compat --base-url https://my-gw.internal/v1 --model my-model --api-key-env MY_KEY
```

## Two protocols

| provider | Where it calls | How the key is sent | Applies to |
|---|---|---|---|
| `openai_compat` | `{base_url}/chat/completions` | `Authorization: Bearer <key>` | most gateways: GLM / DeepSeek / Qwen / OpenAI / Moonshot / Ollama / vLLM |
| `anthropic` | `{base_url}/v1/messages` | `x-api-key: <key>` + `anthropic-version` | Anthropic itself and Anthropic-shaped gateways (such as Zhipu's `/api/anthropic`) |

`base_url` works with or without `/v1`: `openai_compat` adds it when missing, `anthropic` removes it when present.

`provider` accepts only these two values (the aliases `openai` / `openai-compatible` / `claude` work too): `model set --provider` with anything
else exits with code 2 and leaves the config untouched; a value written by hand into `config.yaml` makes `doctor` fail the required item —
the engine does not know it, so the research would only fail later.

## Resolution order

1. Environment variables `HELMOPC_PROVIDER / HELMOPC_BASE_URL / HELMOPC_API_KEY / HELMOPC_MODEL` (containers and CI use this);
2. the `engines.helmopc` section of `config.yaml` (what `quantman model set` writes);
3. when neither exists, the engine falls back to the `env` section of `~/.claude/settings.json` — **`quantman model show`
   says explicitly that this is a fallback**, because it is another tool's settings and stops working on another machine or
   user. An open-source deployment should not depend on it.

The engine also honours `ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN / ANTHROPIC_MODEL` (shared with the claude CLI);
QuantMan treats them as part of the environment layer, so the CLI and the dashboard behave the same. **When only these variables are set and
`provider` appears neither in the environment nor in `config.yaml`, they are resolved with the `anthropic` protocol** (`{base_url}/v1/messages`
with `x-api-key` — the same call the `~/.claude/settings.json` fallback makes); `model show` marks the provider line as inferred from
`ANTHROPIC_…`. If the address is really an OpenAI-compatible gateway, set `HELMOPC_PROVIDER=openai_compat` as well — an explicitly given
provider is never inferred.

## In the dashboard

Sidebar "Settings → model endpoint": picking a preset fills in the three fields, an empty key box means "keep the current
key", and after saving every newly started run uses it at once (a session that is already running keeps the old value).
"Test connection" on the page sends the same request as `quantman model test`.

The key is **write-only**: the API only ever returns a fingerprint (`sk-a…mnop`: first and last 4 characters, shorter keys shown as
`********`; the endpoint pool's CLI and API return the same fingerprint), the file has mode 0600. When calling the API directly, omitting
`api_key` keeps the current key; a blank value gets `400` and changes nothing (the page never sends the field while the box is empty).

## Common errors

| Symptom | Cause | What to do |
|---|---|---|
| `HTTP 401 / 403` | invalid key, a stray prefix or space | paste it again; some gateways want the `Bearer ` prefix and some do not — QuantMan adds `Bearer` itself, do not add it twice |
| `HTTP 404` | wrong address | the OpenAI-compatible shape usually ends in `/v1`; the Anthropic shape must **not** carry `/v1` |
| `connection refused` | service not running / wrong port | local Ollama defaults to 11434, vLLM to 8000; inside a container use the host address, not 127.0.0.1 |
| `connection timed out` | network unreachable / proxy needed | set `HTTPS_PROXY`; reaching OpenAI or Anthropic from mainland China needs an egress proxy |
| `connection failed: cannot resolve <host>` | the domain in `base_url` is misspelt, or DNS on this machine / in the container cannot resolve it (common on intranets) | check the spelling; in a container check DNS and networking; set `HTTPS_PROXY` if a proxy is required |
| `HTTP 429` | rate limit or out of credit | check the account quota and rate limits; keep long-running jobs at a concurrency of 2 or fewer |
| `TLS failed` | certificate / corporate gateway | set `SSL_CERT_FILE` or `HTTPS_PROXY` |

## Relationship with the engine (HelmOPC)

> HelmOPC is the new name of loadn (renamed 2026-12). The official names are the `engines.helmopc` config section, the `HELMOPC_*` environment variables and the `helmopc` command. A data root written by v0.1.0 has `engines.loadn` / `LOADN_*` — upstream keeps accepting both until v1.0, and the first `quantman model set` moves the section to the new name (other keys in it such as `task_timeout_s` / `pass_env` are kept). During the transition QuantMan injects both spellings.

The `engines.helmopc` section is native configuration of the helmopc-web control plane: when it starts the engine it translates
this section into `HELMOPC_*` environment variables for the subprocess. QuantMan does two things: it **generates** this
section in the `init` template and provides CLI entry points such as `model set/test`; and on the CLI research path it
**performs the same injection** (the control plane itself does not handle that path). Both sides read the same source, so "works in the
dashboard, fails on the command line" cannot happen.

## Endpoint pool: several endpoints by priority, automatic switch when rate-limited

With a single endpoint, a gateway's "5-hour usage cap" or an account rate limit interrupts a long study and the only option
is to wait. The endpoint pool turns the response into product behaviour:

```bash
quantman model endpoints                                   # the whole pool: who serves the next run, who is cooling down
quantman model endpoint-add --name spare --preset deepseek --model deepseek-chat --priority 20 --api-key-stdin
quantman model endpoint-test --name spare                  # test just this one (a real call)
quantman model endpoint-remove --name spare
```

- Configured in `engines.endpoints` of `config.yaml` (ascending `priority`; smaller numbers are used first). The original
  `engines.helmopc` is the "default endpoint" (priority 1000) and keeps working — anyone not using the pool changes nothing.
  When a container is configured through environment variables, that is the only endpoint.
- A run takes the first endpoint that is not cooling down. When a round is cut off by a rate limit (decided by reading the
  research workspace's stderr: `[1308]` usage cap → cool down until the reset time in the message; `[1302]` / `HTTP 429`
  rate limit → cool down for 10 minutes), that endpoint is put on cooldown and the next one **resumes the same session**;
  when all of them are cooling down, the run waits for the earliest recovery (`task run --no-wait-endpoints` stops instead,
  exit code 4).
- Cooldowns are recorded in `var/endpoint_cooldown.json`, each one appends a line to `var/endpoint_events.jsonl`;
  dashboard "Settings → endpoint pool" shows the same information and lets you add, remove and test.
- Keys of pooled endpoints are write-only: both the API and the CLI only return a fingerprint (the same one as `model show`: first and last 4 characters).
- When `endpoint-add` updates an existing endpoint, omitting `--priority` keeps its priority (same rule as the key); only a new endpoint gets 100.
  The API `POST /api/qm/llm/endpoints` behaves the same when `priority` is omitted.

There is deliberately no "rotation" (spreading different tasks over different vendors): QuantMan's bottleneck is quota and
rate limits, not parallelism.
