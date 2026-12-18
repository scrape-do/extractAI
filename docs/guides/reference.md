# Reference

Every script, file and setting of extractAI that you may need, one line each.
Commands run from the repo root with the venv's Python (`.venv/Scripts/python.exe` on Windows, `.venv/bin/python` elsewhere).

1. [Scripts](#1-scripts)
2. [The HTTP service: `minimal/`](#2-the-http-service-minimal)
3. [The playground: `playground/`](#3-the-playground-playground)
4. [Config files](#4-config-files)
5. [Environment variables](#5-environment-variables)
6. [Training and measurement tools](#6-training-and-measurement-tools)
7. [The docs](#7-the-docs)

## Words used here

| Word | Meaning |
|---|---|
| Laya | An open-source library of small *decision models*: given a question and a list of options, the model picks one (with a probability). It never writes text. |
| model, page type | One small model per page type (`ecommerce_product`, `job_posting` ...), most of them fine-tuned Laya models, plus a router that names a page's type. |
| pack | The zip of one model: weights, `SHA256SUMS`, `CARD.md`, `SERVING.md`. Git does not carry the weights. |
| serving line | The environment switches a model was measured with, from `models/serving.json`. One model per process. |
| tier 1, tier 2 | In the HTTP service: the model reads every page; or, after about 10 pages of a site, a language model writes a parser for that site, and the model re-checks it every K-th request. |

## 1. Scripts

| Path | What it does | Start it |
|---|---|---|
| [`scripts/serve.py`](../../scripts/serve.py) `list` | Lists the 12 models: page type, served version, pack, installed or not. | `python scripts/serve.py list` |
| `serve.py check` | Checks each installed model folder against its `SHA256SUMS`; `--hash` re-hashes every file (slow). Exit 1 on a broken model. | `python scripts/serve.py check --hash` |
| `serve.py env` | Prints a model's serving line as environment settings. `--format`: `dotenv` (default), `sh`, `ps`, `cmd` or `json`. | `python scripts/serve.py env event --format sh` |
| `serve.py run` | Runs any command inside a model's serving line, with the engine on `PYTHONPATH`. | `python scripts/serve.py run event -- python my_script.py` |
| `serve.py parse` | Parses HTML files, folders or URLs into JSON lines; `auto` lets the router pick the model page by page. Options: `--out`, `--list`, `--url`, `--fetch` (`direct` or `scrapedo`), `--render`, `--device`, `--threads`, `--alone`; list pages: `--entity`, `--list-engine`. | `python scripts/serve.py parse product page.html --url <its address>` |
| `serve.py manifest` | Writes `manifest.json` (the models contract `minimal/` reads) into the models folder, for the installed field models and list pages. | `python scripts/serve.py manifest` |
| `serve.py minimal` | Writes that manifest, then starts the HTTP service for one field model or list pages. Options: `--port` (8080), `--device`, `--data`, `--admin-local`, `--tier1-only`; anything after `--` goes to `minimal/server.py`. | `python scripts/serve.py minimal product --admin-local` |
| [`scripts/addons.py`](../../scripts/addons.py) `install` | Checks each pack zip's sha256 against `addons/manifest.json`, then extracts it. Takes zips, a pattern or a folder. Refuses an unknown zip, a wrong sha256 or a disk that is too full. | `python scripts/addons.py install packs` |
| `addons.py check` | Says per pack: installed, missing, incomplete or damaged; `--hash` re-hashes the model packs. | `python scripts/addons.py check` |
| `addons.py build` | Builds pack zips and their manifest entries, on the machine that holds the final weights. Scans every file for secrets first; `--dry-run` writes nothing. | `python scripts/addons.py build --out <folder> --only <pack> --final <folder> --cards <folder> --dry-run` |
| `addons.py index` | Adds manifest entries for zips already in `--out` (a build that stopped early). | `python scripts/addons.py index --out <folder>` |
| [`scripts/sync_minimal.py`](../../scripts/sync_minimal.py) | Compares `minimal/engine` and `minimal/listing` with `ai/` and `listing/`, and imports the copy with every switch on. Exit 1 when out of step. | `python scripts/sync_minimal.py` |
| `sync_minimal.py --write --tests` | Copies what differs, then runs three test suites (minimal, autoparser, training) on the CPU. | `python scripts/sync_minimal.py --write --tests` |
| [`listing/guard.py`](../../listing/guard.py) `gpu-run` | The GPU guard: one GPU job at a time on a machine that shares its GPU, and a wait while free memory or disk is low. Windows only; its thresholds, lock file and pause file are fixed in the file. | `python listing/guard.py gpu-run <label> -- <command ...>` |
| `guard.py` (no arguments) | Prints free memory, free disk and what would block a GPU job now. | `python listing/guard.py` |

Every `serve.py` command takes `--models <folder>` in place of `SCRAPE_AI_MODELS`. `env`, `run` and `parse` also take
`--weights <folder>` (your own model, same serving line) and `--candidate` (a candidate line; no model has one now).

## 2. The HTTP service: `minimal/`

The service to deploy. It carries its own copy of the engine and imports nothing else from the repo. Paths below are
under `minimal/`, and its tools run from there. In depth: [minimal/README.md](../../minimal/README.md).

| Path | What it does | Start it, or where it is used |
|---|---|---|
| [`server.py`](../../minimal/server.py) | The FastAPI app: `POST /v1/parse` (tier 1), `POST /v1/scrape` (tier 2), `GET /healthz`, and admin routes such as `/v1/models`, `/v1/admin/reload`, `/v1/metrics`, `/v1/settings`. Flags: `--host` (127.0.0.1), `--port` (8080). | `python server.py --port 8080`, or from the root `python scripts/serve.py minimal <model>` |
| [`core/config.py`](../../minimal/core/config.py) | The tier-1 settings (`SDOAI_*`), read once from the environment at start. | [section 5](#5-environment-variables) |
| [`core/settings.py`](../../minimal/core/settings.py) | Every tier-2 threshold with its default. `AP_<NAME>` overrides a default; `data/settings.json` overrides both. | `GET` and `POST /v1/settings` |
| [`core/models.py`](../../minimal/core/models.py) | The models contract: `<models folder>/<page type>/<model id>/` plus `manifest.json`. Checks sha256, runs a smoke parse, swaps models while serving, runs a shadow model. | `POST /v1/admin/reload`; [Models contract](../../minimal/README.md#models-contract) |
| [`core/parser_runtime.py`](../../minimal/core/parser_runtime.py) | Runs a per-site parser spec: JSON-LD paths, meta tags, selectors, regexes. No generated code runs. | every request a parser answers |
| [`core/checks.py`](../../minimal/core/checks.py) | Checks a new parser on every sample page and decides if it is accepted: screenshots, the site's own backend, the page's own data, the model's confident values. | every parser build |
| [`core/writer.py`](../../minimal/core/writer.py) | The parser builder: the writer model, over an OpenAI-compatible API, writes and repairs a site's spec. | needs a writer server at `WRITER_BASE_URL` |
| `core/` (the rest) | Routing states, site keys and templates, the router call, fetching, SQLite, events, metrics, list pages. | [Architecture](../../minimal/README.md#architecture) |
| `tools/builder_dry_run.py` | Tier 2 end to end at no cost, against a service whose writer cannot be reached (`WRITER_BASE_URL` on a port nothing listens on): pages go in until a parser build starts and stops at the writer call. | `python tools/builder_dry_run.py --plan plan.json --key <key>` |
| `tools/compare_engine.py`, `tools/tier2_compare.py` | This copy against the full repo: the same pages through this service and through `ai/`, field by field (`ref`, `svc`, `diff`); stored parser specs on cached pages (`pick`, `run`, `diff`). | `python tools/compare_engine.py diff ref.jsonl svc.jsonl` |
| `tools/compare_listing.py` | Sends stored list pages to a running service; compares answers and latency with reference outputs. | `python tools/compare_listing.py --base <url> --pages <folder> --ref <folder>` |
| `tools/listing_sync.py`, `tools/package_listing.py` | Copies the list-page code from `listing/` into `minimal/listing` (`--check` compares only); builds a list-page model folder from a trained round (`--dry-run` prints the plan). | [Listing pages](../../minimal/README.md#listing-pages) |
| `tools/reload_check.py` | Swaps a page type's model and back while requests run, and checks that none fails. | `python tools/reload_check.py --models-dir <folder> --to <model id>` |
| [`smoke/`](../../minimal/smoke) | Made-up pages with expected values (product, real estate, list page) for the smoke parse a model must pass before it serves. | also the quick-start page |
| [`skills/parser-builder/SKILL.md`](../../minimal/skills/parser-builder/SKILL.md) | How the parser builder works and how to build or port it with any model: inputs, output contract, prompts, the loop, safety. | for engineers and their AI agents |
| `.env.example`, `requirements*.txt`, `Dockerfile.cpu`, `Dockerfile.cuda` | Key and setting names; hash-pinned installs (torch for CPU or CUDA first, then the rest; `requirements-builder.txt` adds screenshots); container images, not yet tested. | [Setup](../../minimal/README.md#setup) |
| `bundle.py`, `SOURCES.md`, `tests/` | Builds a hand-over folder (code, models, filled manifest); maps each copied file to its source; the unit tests. | `python -m unittest discover -s tests` |

## 3. The playground: `playground/`

A local web page over `minimal/` that shows each step of a request: router, model, parser writer, checks. Paths below
are under `playground/`; commands run from the repo root.

| Path | What it does | Start it, or where it is used |
|---|---|---|
| [`server.py`](../../playground/server.py) `--mock` | Mock mode: no models, no keys, no network. Plays a recorded run on three made-up shops. | `python playground/server.py --mock`, then `http://127.0.0.1:8765` |
| `server.py` (live) | Live mode: the router and the installed models load on first use; runs go through `minimal/`'s tier 2; the parser writer calls the provider you pick, with your key. List pages and reviews stay in mock mode. | `python playground/server.py` |
| `server.py` flags | `--host` (127.0.0.1), `--port` (8765, or `PG_PORT`), `--mock`, `--ui <name>` (the UI folder that opens at `/`). | `python playground/server.py --mock --port 8766` |
| [`ui/play/`](../../playground/ui/play) | The page: the pipeline as a 3D scene or a 2D map (`?view=2d`, `?view=3d`); `tooltips.json` holds every tooltip. | served at `/` |
| `ui/shared/`, `ui/_shared/` | The page's common code (`core.js`), icons, fonts and brand files; the site inspector overlay. | served at `/shared/` and `/_shared/` |
| `core/` | Live and mock mode, the AI providers, state and keys, each model's switches, UI folders, the site inspector. | imported by `server.py` |
| [`skills/parser-writer/SKILL.md`](../../playground/skills/parser-writer/SKILL.md) | What the parser writer must know, with any provider: its input, its one JSON answer, when a spec is accepted. | the writer's instructions; `GET /pg/skill` |
| [`README.md`](../../playground/README.md), [`API.md`](../../playground/API.md) | How to run it, the page, its controls and settings, adding your own UI or brand; the HTTP contract every UI codes against (endpoints, events, live-mode settings). | start here |
| `AGENTS.md`, `tests/` | How AI agents run, test and change it; the test suite (install `pytest` first, it is not in `requirements.txt`). | `python -m pytest playground/tests -q` |
| `data/`, `fixtures/` | Your settings, the provider keys pasted in Settings (`keys.json`, never in git) and the data of live runs; the recorded runs mock mode plays. | `PG_DATA_DIR`, `PG_FIXTURE` |

## 4. Config files

[`models/serving.json`](../../models/serving.json) is the one source of truth for serving: `serve.py` turns an entry
into a process's environment, and `addons.py` builds the packs from it. Top level: `schema`, `updated`, `about`,
`release` (the packs' release tag), `root_env` (`SCRAPE_AI_MODELS`), `common_env` (switches of every field model),
`build_source_env` (`SCRAPE_AI_FINAL`), most with a `*_note`. Each entry under `models` has:

| Field | What it holds |
|---|---|
| `title`, `kind` | The model's name; `fields` (a field model), `list` (list pages), `reviews` or `router`. |
| `page_type` | The engine's page type, for example `ecommerce_product` or `local_business`; null for the router. |
| `arm` | The name of the served version, also its folder name. |
| `folder` | Where the pack installs it under `SCRAPE_AI_MODELS`: `<page type>/<arm>`. |
| `pack`, `card`, `status` | The zip that carries it (`extractai-model-<id>`; null if none yet), its card's file name, `served`. |
| `model_sha256` | The sha256 of `model.safetensors`; `serve.py check` and `addons.py build` compare against it. |
| `env`, `env_note` | The model's own switches, on top of `common_env`, and why they are set. |
| `weights_env` | Router and reviews only: the variable that names their folder. |
| `scores` | The numbers from the card: the set, ours as served, the compared provider, the standing, a note. |
| `source`, `source_files`, `source_note` | For rebuilding the pack: the weights folder under `SCRAPE_AI_FINAL` and the files packed. |
| `previous` | The version served before (product only): its name, sha256, serving line and scores. |
| `candidate` | Optional: another serving line that `--candidate` runs (no model has one now). |

| File | What it holds | Used by |
|---|---|---|
| [`addons/manifest.json`](../../addons/manifest.json) | Every pack zip: `file`, `release`, `vertical`, `about`, `files`, `unpacked_mb`, `zip_mb`, `sha256`, and `model` for a model pack. | `addons.py install`, `check`, `build` |
| [`requirements.txt`](../../requirements.txt) | Pinned packages for Python 3.13: engine, service, playground, research scripts. Install torch first (CPU or CUDA build). | `python -m pip install -r requirements.txt` |
| [`.env.example`](../../.env.example) | Names for the repo's `.env`: `SCRAPE_DO_TOKEN`, the writer's `WRITER_BASE_URL`, `WRITER_API_KEY`, `WRITER_PRICE_IN` and `WRITER_PRICE_OUT`, `SCRAPE_AI_MODELS`, `SCRAPE_AI_RUN`, `RUNPOD_API_KEY`, and eleven `*_TOKEN` keys of other providers (competitor tests only). | copy to `.env`; git ignores it |
| [`minimal/.env.example`](../../minimal/.env.example) | Names for `minimal/.env`: the two service tokens, `SCRAPE_DO_TOKEN`, the writer's `WRITER_BASE_URL`, `WRITER_API_KEY`, `WRITER_PRICE_IN` and `WRITER_PRICE_OUT`, and the `SDOAI_*` and `AP_*` settings with their defaults. | Docker's `--env-file`; section 5 |

## 5. Environment variables

The environment wins over any `.env` file. Root scripts also read the repo's `.env`. `minimal/` reads `minimal/.env`
(or the file in `AP_ENV_FILE`) for its two keys only: every `SDOAI_*` and `AP_*` setting must be in the environment.

| Name | Read by | Default | Meaning |
|---|---|---|---|
| `SCRAPE_AI_MODELS` | `serve.py`, `addons.py`, playground (live) | none: set it | The folder the model packs install into (about 8 GB). |
| `SCRAPE_DO_TOKEN` | `serve.py parse --fetch scrapedo`; `minimal/` for a request without HTML | none | The Scrape.do API token. Never printed. |
| `WRITER_BASE_URL` | `minimal/core/writer.py` | `http://127.0.0.1:11434/v1` | The writer model's OpenAI-compatible server (a local server such as Ollama, vLLM or LM Studio; the model is the `WRITER_MODEL` setting, default `qwen3.5-27b`). Without a reachable server no parser is built and the model answers every page. |
| `WRITER_API_KEY` | same | none | The writer server's key, only if the server needs one. The playground uses the key pasted in its Settings. |
| `WRITER_PRICE_IN`, `WRITER_PRICE_OUT` | same | `0` | $ per million tokens in and out: the builds' cost that the spend cap (`AP_WRITER_BUDGET_USD`) counts. |
| `SDOAI_DEVICE` | `minimal/core/config.py` | `auto` | `cpu`, `cuda` or `cuda:N`. `cpu` hides the GPU. |
| `SDOAI_MODELS_DIR` | same | `minimal/models` | The models contract folder (`serve.py minimal` sets it to `SCRAPE_AI_MODELS`). |
| `SDOAI_PAGE_TYPES` | same | every page type in the manifest | Comma list: load only these in this process. |
| `SDOAI_HOST`, `SDOAI_PORT` | same | `127.0.0.1`, `8080` | Where the service listens. |
| `SDOAI_API_TOKEN` | same | empty: no auth | Bearer token for `/v1/parse` and `/v1/scrape`. |
| `SDOAI_ADMIN_TOKEN`, `SDOAI_ADMIN_LOCAL` | same | empty, `0` | Bearer token for the admin routes; `1` lets loopback clients in without a token. |
| `SDOAI_AUTOPARSER` | same | `1` | `0` = tier 1 only: no `/v1/scrape`, no SQLite, no parser builds. |
| `SDOAI_MAX_BODY_MB`, `SDOAI_TORCH_THREADS`, `SDOAI_SMOKE` | same | `20`, `0`, `1` | Larger request bodies get 413; torch threads on a CPU (`0` = torch's default); `0` skips the smoke parse at load (not advised). |
| `SDOAI_LISTING_ENGINE`, `SDOAI_LISTING_BUDGET` | same | `rules+laya`, `24000` | List pages: `rules` never loads the list model; tokens per model batch. |
| `AP_DATA_DIR` | `minimal/core/settings.py` | `minimal/data` | SQLite, events, spend ledger, saved settings (`serve.py minimal --data` sets it). |
| `AP_<SETTING>` | same | `DEFAULTS` in that file | Any tier-2 setting, for example `AP_N_LEARN` (10 pages before a build), `AP_K_START` (25), `AP_WRITER_BUDGET_USD` (25), `AP_VISUAL_CHECK` (true), `AP_BACKEND_CHECK` (auto), `AP_LAYA_RULES` (false; true: Laya's own answers write each site's parser, no writer call). A value saved by `POST /v1/settings` wins. |
| `AP_ENV_FILE`, `AP_EVENTS_LOG` | `minimal/core/secrets_env.py`, `events.py` | `minimal/.env`, `1` | The file `minimal/` reads its two keys from; `0` keeps events in memory only. |
| `PG_PORT`, `PG_MOCK` | `playground/server.py` | `8765`, `0` | The port; `1` = mock mode (`--mock` sets it). |
| `PG_MODELS_ROOT`, `PG_DEVICE` | playground (live) | none, `auto` | A models folder for the playground alone (wins over `SCRAPE_AI_MODELS`); `cpu` keeps the GPU free. |
| `PG_MAX_MODELS`, `PG_MAX_RSS_MB`, `PG_EST_MODEL_MB` | same | `3`, `3800`, `700` | Models in memory at once; the memory (MB) a load may not pass; the memory one model adds. |
| `PG_DISK_GUARD` | same | none | `<drive>=<GB>`: no model loads while that drive has less free space. |
| `PG_DATA_DIR`, `PG_REPLAY_DIR` | playground | `playground/data`, `autoparser/data/cache` | Settings, keys and live data; the stored pages that replay fetching reads. |
| `PG_FIXTURE`, `PLAYGROUND_UI` (or `PG_UI`), `PG_UI_DIR` | playground | `generic`, none, `playground/ui` | The recorded run mock mode plays (`real`: three real shops); the UI that opens at `/`; the UI folders. |
| `RUNPOD_API_KEY`, `BUDGET_USD` | `runpod/pod.mjs` | none, `50` | The key for renting training GPUs (the environment or the repo's `.env`); the spend cap of the pods in `runpod/ledger.json` (a pod that does not fit is refused). |
| `CUDA_VISIBLE_DEVICES` | torch | unset | `-1` hides every GPU. Use `-1`, not an empty value: on Windows an empty value deletes the variable. `--device cpu` and `SDOAI_DEVICE=cpu` set it. |
| `SPEED` | the engine (`ai/engine.py`, `ai/speed.py`) | `0` | `1`: faster CPU parses with the same field values; no change on a GPU. |
| `PYTHONHASHSEED` | `minimal/` | unset | `0` makes list-page answers repeat across restarts; `serve.py minimal` and the Dockerfiles set it. |
| `LAYA_MODEL_DIRS`, `ROUTER_MODEL`, `LISTING_REVIEWS_MODELS` | the engine, the reviews reader | set by `serve.py` | The weights folder of a field model, of the router, of the reviews model. |
| `CAND_K`, `OPT_FMT`, `LAYA_MAX_LEN` and the other engine switches | the engine | per model, from `serving.json` | Never change them for a served model. Full list: [MODIFY.md, section 2](../MODIFY.md#2-every-environment-switch). |
| `SCRAPE_AI_RUN` | `training/`, `addons.py`, `minimal/tools/compare_engine.py` | a folder of the build machine: set it | The training and evaluation data folder (not published). |
| `SCRAPE_AI_FINAL`, `SCRAPE_AI_CARDS` | `addons.py build` | none | The final weights and the model cards, to rebuild packs. |

## 6. Training and measurement tools

They need your own labelled pages or the training data, which is not published
([RETRAIN.md, section 0](../RETRAIN.md#0-what-you-can-do-with-this-repo-alone)). A *round* is one training attempt
(rows, candidate models, their reads) in one folder; a *gate set* is a fresh set of sites, drawn before the candidate
existed and read once. Python rows: `python <path>` plus the arguments shown; `--help` lists the rest. On a machine
that shares its GPU, start GPU jobs through `listing/guard.py gpu-run`. Step by step:
[decision_bench/README.md](../../decision_bench/README.md), [training/README.md](../../training/README.md).

| Path | What it does | Arguments or command |
|---|---|---|
| [`decision_bench/record.py`](../../decision_bench/record.py) | Records every question the engine asks a model on a page set, with the options and the answers. | `--tasks <tasks.jsonl> --out <trace.jsonl>` |
| `decision_bench/export.py` | Turns recorded traces into answer-free rows that any model can answer (safe to upload). | `--traces a.jsonl,b.jsonl --out eval_rows.jsonl` |
| `decision_bench/subset.py` | Picks a fixed share of training rows by a hash of the page address: every variant gets the same rows. | `--rows <files> --share 0.25 --out <rows>` |
| `decision_bench/mark_repeats.py` | Marks rating and review-count options that a shop prints on its other product pages too. | `--rows-in <rows> --rows-out <rows>` |
| `decision_bench/relabel_pagedata.py`, `relabel_reviews.py`, `relabel_look.py` | Label-policy variants of training rows: the page's own data over "none"; written rules for rating and review count; a vision model's second look (tested by `test_relabel_look.py`). | `--rows-in <rows> --rows-out <rows>` |
| `decision_bench/bake_laya.py` | Trains, answers and reports one variant in Laya's trainer, from any encoder (`hf:`), a published (`laya:`) or a local (`dir:`) checkpoint. | `--arm <name> --base <base> --train <rows> --eval <rows> --out <folder>` |
| `decision_bench/bake_lm.py` | The same with a small language model as the chooser: it scores the option letters and writes no text. | `--arm <name> --model <hub id> --train <rows> --eval <rows> --out <folder>` |
| `decision_bench/pod_bake.py`, `pod/` | Runs a job folder (named `job-bake`) on one rented GPU through `runpod/pod.mjs`, brings the results back, deletes the machine; `pod/` holds the scripts the machine runs. | `up`, `status`, `collect`, `down` |
| `decision_bench/answer_laya.py`, `time_calls.py` | Checks on this machine: answers exported rows with a Laya checkpoint (does a rented machine agree with the serving stack?); time per model call (compare timings from one machine only). | `--model <folder> --eval <rows> --out <answers>` |
| `decision_bench/score.py` | Scores picks question by question against an answer key, or other models' answers to the same questions. | `--trace <trace> --gold <key> [--preds name=<answers>]` |
| `decision_bench/report.py` | The comparison table of a round: every variant's answers on the same recorded questions. | `--round <folder> --against <name>` |
| `decision_bench/ensemble.py`, `full_read.py`, `fillins_what.py` | What several variants answer together; right picks, kept blanks and made-up values per field; where a model returns a rating or review count the page does not show. | see each file's first lines |
| `decision_bench/trace_to_preds.py` | A trace's final values in the bench format, for `bench/score_gold.py` and the competitor scorers. | `--trace <trace> --out <preds>` |
| `decision_bench/read_model.sh`, `round/read_line.sh` | One product model through the engine on the evaluation sets and the competitor pages, through the GPU guard; `read_line.sh` uses the round candidate's serving line (`TAKE` and `TABLE` change its two fitted thresholds). | `bash decision_bench/round/read_line.sh <round folder> <model>` |
| `decision_bench/round/fit_runs.sh`, `fit_dial.py`, `fit_table.py`, `fit_choose.py` | The threshold fit: two engine runs, two fit tables, then the serving line chosen by a written rule. | `bash decision_bench/round/fit_runs.sh <round folder> <model>` |
| `decision_bench/round/gate_read.sh` | The one read of the product gate set by a round's candidate, as served; refuses a second read. | `TAKE=... TABLE=... bash decision_bench/round/gate_read.sh <round folder> <model>` |
| `decision_bench/round/watch_and_collect.sh`, `collect_model.sh` | Brings a finished training home, checksums first, then releases the rented machine. | `bash decision_bench/round/watch_and_collect.sh <round folder> <pod> <results>` |
| [`training/check_env.py`](../../training/check_env.py) | Checks that this machine can run the training loop. | `python training/check_env.py` |
| `training/export_store.py` | Step 1: exports what a live autoparser store captured, as capture records (read-only). | `--db <autoparser.db> --out <file>` |
| `training/build_dataset.py` | Step 2: labels, a split by domain, Laya rows; `--dry-run` writes nothing. | `--export <folder> --page-type <type> --out <round>` |
| `training/launch_runpod.py` | Step 3: trains a round on a rented GPU under a hard cap (`--max-usd`). Pass `--pod-cli runpod/pod.mjs`: the default wrapper reads its key from a file outside the repo. | `--round <round> --page-type <type> --model-id <id> --base <folder> --dry-run` |
| `training/launch_many.py` | Several training runs at once, one pod each, from one plan file. | `plan`, `stage`, `up`, `status`, `collect`, `down` |
| `training/finetune_seed.py` | Runs `runpod/finetune_laya.py` with a chosen training seed, or another trainer setting. | `--seed 2 -- <trainer arguments>` |
| `training/eval_gate.py`, `gate_by_group.py` | Step 4: compares a candidate with the live model on the gate sets, and decides; the same comparison split by kind of site. | `--page-type <type> --live-name <id> --cand-name <id>` |
| `training/package_model.py` | Step 5: packages a trained model into `minimal/`'s models contract and switches it. | `package`, `shadow`, `promote`, `rollback`, `verify` |
| `training/seed_round.py`, `seed_score.py`, `seed_leakcheck.py` | A product round built from a seed corpus; its score with a bootstrap over shops; an independent check that no shop sits in two splits. | `seed_round.py inventory`, `label`, `split`, `rows` ... |
| `training/teacher_labels.py`, `teacher_rows.py` | Labels and rows read off the page by written rules, so the model learns what those rules used to fix after it. | `teacher_rows.py build --rows-out <rows>` |
| `training/brand_rerow.py`, `name_rows.py` | Brand questions rebuilt for a rows file; brand questions made from product names alone. | `brand_rerow.py rerow`, `name_rows.py build` |
| `training/lib.py`, `policy.json`, `gates.json` | Shared helpers; the label policy; the gate rules. | read by the scripts above |
| [`runpod/pod.mjs`](../../runpod/pod.mjs) | RunPod control with a hard budget cap (`BUDGET_USD`, ledger in `runpod/ledger.json`). Without a command it prints its usage. | `node runpod/pod.mjs balance`, `gpus`, `up`, `ssh`, `push`, `run`, `stop`, `pull`, `down`, `watchdog` |
| [`bench/score_gold.py`](../../bench/score_gold.py) | Scores runs, and the markup answer key itself, against the screenshot answer key: right, wrong or empty per field. | `--gold <key> --tasks <tasks> <name>=<run.jsonl>` |
| `competitor-test/gate_set.py`, `gate_quota.py` | Draws a fresh gate set (shops no data of the project has seen, three product pages each) and stores their HTML; picks its 60 shops so that enough pages show a rating and an old price. | `gate_set.py run`, `gate_quota.py select` |
| `competitor-test/gate_tasks.py` | Engine tasks from the stored gate pages: as fetched, and with the structured data hidden. | `<out.jsonl>` |
| `competitor-test/gate_run.py` | Calls the compared providers once per gate page and logs the credits of each call; `tls` retries pages that failed on TLS, once. | `probe`, `run`, `status`, `tls` |
| `competitor-test/gate_score.py`, `gate_batches.py` | Scores ours against the providers: a value table, packs for blind judges, the verdict; splits a judge's work into parts and merges the decisions. | `table`, `pack`, `score`, `selftest` |
| [`ai/make_train.py`](../../ai/make_train.py) | Laya training rows from a corpus, in the exact question format the engine asks, with the page's structured data hidden. | `--corpus <folder> --out <folder>` |

## 7. The docs

| Doc | What it covers |
|---|---|
| [implementation.md](implementation.md), [training.md](training.md) | The two guides next to this page: using the models, and training them further. |
| [USE.md](../USE.md) | Install the code and the packs, parse one page or many, the options, when something fails. |
| [INTEGRATE.md](../INTEGRATE.md) | Seven ways in: Python import, the HTTP service, batch, fetching through Scrape.do, the autoparser, the playground, agents. |
| [stacks/README.md](../stacks/README.md) | Setup guides per stack (Scrapy, browsers, Node, queues, Docker, Kubernetes, the clouds, databases, MCP) and a 5-minute check. |
| [MODIFY.md](../MODIFY.md) | The code map, every environment switch, adding a field, a reader or a page type, keeping `minimal/` in step. |
| [RETRAIN.md](../RETRAIN.md) | Data and labels, rows, training on rented GPUs, measuring, then card, serving entry and pack. |
| [MODELS.md](../MODELS.md) | The 12 models: fields, serving lines, scores, and where the numbers come from. |
| [LAYA-SERVING.md](../LAYA-SERVING.md) | Speed on CPU and GPU, memory, load time, a recommended setup. |
| [TRAINING.md](../TRAINING.md), [ENGINE-V0.md](../ENGINE-V0.md) | History: the training method as proposed in October 2026; the first Node prototype (`server.mjs`, `lib/`, `public/`, `test/`). |
| [ADDONS.md](../../ADDONS.md) | The model packs: what each holds, how to install them, how to build them. |
| [AGENTS.md](../../AGENTS.md) | For AI agents: the repo map, the hard rules, recipes with their expected output, the tests to run. |
| [minimal/README.md](../../minimal/README.md) | The HTTP service in depth: setup, security, API, models contract, list pages, operations, troubleshooting. |
| [listing/README.md](../../listing/README.md) | The list-page model's research: the approaches compared, the output contract, how its answer keys are written. |
