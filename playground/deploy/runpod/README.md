# Host the playground as a public demo on RunPod

The playground's page (`playground/ui/play/`) in **public mode** (`server.py --public`, code in
`playground/core/public.py` and `public_routes.py`): one shared password, each visitor sees only their own runs,
pages come through Scrape.do with the server's token, the parser writer is an open model (Qwen on vLLM), the
settings are locked. Two ways to run it:

| Mode | Host | Laya | Writer |
|---|---|---|---|
| in-process (`start.sh gpu`) | a GPU pod with the 12 model packs | the demo's own process (`PG_MAX_MODELS=12`) | vLLM, reached at `PG_LLM_BASE_URL` (an ssh tunnel to the Qwen pod) |
| remote (`start.sh cpu`) | a small always-on CPU pod | the Laya serverless endpoint (`PG_LAYA_REMOTE=<id>`, `core/remote_laya.py`) | the Qwen serverless endpoint (`PG_LLM_BASE_URL=https://api.runpod.ai/v2/<id>/openai/v1`) |

## Files

| File | Where it runs | What |
|---|---|---|
| `push_files.py` | operator's machine | the serving files only (`--list` shows them), as one tar over ssh into `/workspace/extractai/app` |
| `make_password.py` | operator's machine | a new password (three words, two digits) and session secret; the host gets only the hash |
| `push_secrets.py` | operator's machine | the host's secrets file over ssh stdin (mode 600): Scrape.do token, writer key, Laya key, password hash, session secret |
| `setup.sh gpu\|cpu` | the host | the Python 3.13 venv from the repo's hash-pinned files, torch (CUDA or CPU), Chromium for the writer's screenshots |
| `start.sh gpu\|cpu [port]` | the host | the server under a restart loop with a `/healthz` watchdog, detached |
| `stop.sh` | the host | stops the loop and the server by their recorded PIDs |
| `examples.json` | (read by the server) | the page's one-click examples: one per page type, public pages of big sites |

Host layout: `/workspace/extractai/{app, venv, models, data, logs, run, ms-playwright, secrets.env, demo.env}`.
Never on the host: `.env` files, `.git`, data folders, training data, evaluation sets.

## Deploy

```
# operator's machine (Git Bash), from the repo root; SSH="root@<ip> -p <port> -i ~/.ssh/<key>"
python playground/deploy/runpod/push_files.py --ssh "$SSH"
python playground/deploy/runpod/make_password.py --dir <secrets folder outside the repo>     # first time only
python playground/deploy/runpod/push_secrets.py --ssh "$SSH" --dotenv <.env with SCRAPE_DO_TOKEN> --secrets-dir <secrets folder>
ssh $SSH 'bash /workspace/extractai/app/playground/deploy/runpod/setup.sh gpu'               # or cpu
ssh $SSH 'cat > /workspace/extractai/demo.env' < demo.env                                     # settings, no secrets
ssh $SSH 'bash /workspace/extractai/app/playground/deploy/runpod/start.sh gpu 8080'          # or cpu 8080
```

`demo.env` (NAME=value lines, no secrets), for example:

```
PG_LLM_BASE_URL=http://127.0.0.1:8000/v1
PG_LLM_MODEL=qwen3.5-27b
PG_TRUST_PROXY=100.64.0.0/10
SCRAPE_AI_MODELS=/workspace/extractai/models
```

The CPU front (remote mode) runs no model: `setup.sh cpu`, `start.sh cpu 8080`, and in `demo.env` the two
endpoints (the ids of your two serverless endpoints) instead of the tunnel; its secrets file carries the endpoint-limited RunPod
key as both `DEMO_LAYA_KEY` and `DEMO_LLM_KEY` (`push_secrets.py --laya-key-file <key file> --llm-key-file <key file>`):

```
PG_LAYA_REMOTE=<laya endpoint id>
PG_LLM_BASE_URL=https://api.runpod.ai/v2/<qwen endpoint id>/openai/v1
PG_LLM_MODEL=qwen3.5-27b
PG_WRITER_REMOTE=<qwen endpoint id>
PG_TRUST_PROXY=100.64.0.0/10
PG_CLIENT_IP_HEADERS=cf-connecting-ip
```

Size: one Python process serves every visitor (the work is mostly waiting on Scrape.do and the endpoints); 8 vCPU and
16 GB RAM carry 50+ visitors at once (the GIL-bound page work, lxml and up to 4 screenshot browsers), 4 vCPU and
8 GB is the floor.

## Restart, stop, logs

```
ssh $SSH 'bash /workspace/extractai/app/playground/deploy/runpod/stop.sh'
ssh $SSH 'bash /workspace/extractai/app/playground/deploy/runpod/start.sh gpu 8080'
ssh $SSH 'tail -n 50 /workspace/extractai/logs/demo.log'                       # the server (secrets scrubbed)
ssh $SSH 'tail -n 50 /workspace/extractai/data/public/requests.log'            # one line per page, no content, no IPs
```

## Rotate the password or the secrets (no code change)

```
python playground/deploy/runpod/make_password.py --dir <secrets folder>      # new password + new session secret
python playground/deploy/runpod/push_secrets.py --ssh "$SSH" --dotenv <.env with SCRAPE_DO_TOKEN> --secrets-dir <secrets folder>
ssh $SSH 'bash /workspace/extractai/app/playground/deploy/runpod/stop.sh; bash /workspace/extractai/app/playground/deploy/runpod/start.sh gpu 8080'
```

A new session secret signs everyone out (`--keep-sessions` keeps it). A new Scrape.do token or endpoint key: update
its source file, then the same `push_secrets.py` and restart.

## Settings (environment or `demo.env`; defaults in `core/public.py`)

| Name | Default | What |
|---|---|---|
| `PG_PRODUCT_NAME` | extractAI | the name in the title, the header and the login page |
| `PG_PUBLIC_RUN_WORKERS` | 4 in-process, 64 remote | runs read at once (in-process, Laya still reads one page at a time) |
| `PG_PUBLIC_WRITER_PARALLEL` | 3 in-process, 32 remote | parser-writer jobs at once |
| `PG_PUBLIC_MAX_URLS`, `PG_PUBLIC_MAX_REPEAT` | 100, 10 | sanity bounds on one run (no usage limits: no per-IP rate, no daily caps, no queue cap) |
| `PG_PUBLIC_N_LEARN`, `PG_PUBLIC_K_START`, `PG_PUBLIC_K_LADDER` | 3, 5, 5,10,25,50 | the writer starts at a site's 3rd page; Laya re-checks every K-th |
| `PG_PUBLIC_SHOTS` | 2 | screenshots the writer judges per job (0 = none) |
| `PG_LLM_BASE_URL`, `PG_LLM_MODEL`, `PG_LLM_MAX_TOKENS` | `http://127.0.0.1:8000/v1`, qwen3.5-27b, 12000 | the writer |
| `PG_LAYA_REMOTE` | (empty) | the Laya endpoint's id: remote mode |
| `PG_WRITER_REMOTE` | (empty) | the Qwen endpoint's id: the writer goes through the endpoint's `/run` + `/status` (any length) instead of `PG_LLM_BASE_URL` |
| `PG_PUBLIC_PRELOAD` | 1 | in-process mode: every installed model loads at start, so no visitor waits for a load |
| `PG_TRUST_PROXY` | (empty) | the proxy's addresses (CIDRs); only from them is the client address read from `PG_CLIENT_IP_HEADERS` |
| `PG_LOGIN_FAILS`, `PG_LOGIN_WINDOW`, `PG_LOGIN_LOCK_S` | 8, 900, 900 | wrong passwords from one address in 15 minutes lock it out for 15 minutes |
| `PG_SESSION_DAYS`, `PG_COOKIE_SECURE` | 7, 1 | the session cookie (`__Host-xai_session`: HttpOnly, Secure, SameSite=Lax, host-only) |

## What protects it

Every answer carries HSTS, a CSP that allows only the site's own files (`script-src 'self'` plus a per-page nonce),
`nosniff`, `frame-ancestors 'none'`, `Referrer-Policy: no-referrer` and `X-Robots-Tag: noindex`; robots.txt disallows
everything. Only the routes in `public_routes.py` answer (404 otherwise); no stack trace reaches an answer. URLs:
http(s), public host names that resolve to public addresses, standard ports. Every second fetch (a backend endpoint,
a screenshot's CSS and images) stays on public addresses, and the screenshot browser runs no page script. The
secrets never leave the server: they are scrubbed from answers, events, logs and errors.
