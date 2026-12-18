# AGENTS.md: working in extractAI

For contributors and the AI agents they use. What the repo is: [README.md](README.md). Read this file, then the
guide for your task. Commands run from the repo root; `python` is the repo venv's Python (`.venv\Scripts\python.exe`
on Windows, `.venv/bin/python` on macOS and Linux).

## From a fresh clone to a parsed page

| # | Step | Command or action | Done when |
|---|---|---|---|
| 1 | Python | `py -3.13 -m venv .venv` (Windows) or `python3.13 -m venv .venv`; torch first (`--index-url https://download.pytorch.org/whl/cpu`, or `.../cu130` on an NVIDIA GPU with CUDA 13 drivers), then `python -m pip install -r requirements.txt` | `python -c "import torch, laya; print(torch.cuda.is_available())"` runs |
| 2 | Models folder | set `SCRAPE_AI_MODELS` (environment, or a line in `.env`) to a folder with about 8 GB free | `python scripts/serve.py list` prints the folder |
| 3 | Packs | the twelve `extractai-model-*.zip` of the release `models-2026-12` in one folder, then `python scripts/addons.py install <that folder>`. Never extract a pack by hand: install checks each sha256 first. More: [ADDONS.md](ADDONS.md) | `python scripts/addons.py check` shows the twelve model packs `installed` |
| 4 | A parse | `python scripts/serve.py parse product minimal/smoke/ecommerce_product.html --url https://shop.example.com/products/trailrunner-2` | a JSON line with the title `Trailrunner 2 Running Shoe` and the price `129` |
| 5 | Tests | the suites in [Tests](#tests-before-calling-anything-done) | minimal 239, autoparser 232, training 24, all OK |
| 6 | Service | `python scripts/serve.py minimal <model> --port 8080 --admin-local` | `GET http://127.0.0.1:8080/healthz` returns 200 |

Then: using the models [docs/USE.md](docs/USE.md), integrating them [docs/INTEGRATE.md](docs/INTEGRATE.md),
changing code [docs/MODIFY.md](docs/MODIFY.md), retraining [docs/RETRAIN.md](docs/RETRAIN.md).

## Contributing

- Changes come in as pull requests: one change per pull request, with the reason for it.
- Maintainers review every pull request before it is merged. They may ask for changes, a test or a measurement.
- Run the suites in [Tests](#tests-before-calling-anything-done) before you open one, and say in the pull request
  which ones you ran and what they printed. After a change in `ai/` or `listing/`, run
  `python scripts/sync_minimal.py --write --tests` (recipe R4).
- A change to what a model answers comes with its numbers: the model's held-out pages, then a fresh set (R4, R5).
- The hard rules below hold for every pull request.

## Repo map

| Path | What | Guide |
|---|---|---|
| `models/serving.json` | the 12 models: pack, folder, every switch, card, scores. The one source of truth for serving | [docs/MODELS.md](docs/MODELS.md) |
| `scripts/serve.py` | run a model with its serving line: `list`, `check`, `env`, `run`, `parse` (batch, `auto`), `manifest`, `minimal` | [docs/USE.md](docs/USE.md) |
| `scripts/addons.py`, `addons/manifest.json` | install and check packs (sha256 first); build them | [ADDONS.md](ADDONS.md) |
| `scripts/sync_minimal.py` | keep `minimal/engine` and `minimal/listing` equal to `ai/` and `listing/` | [docs/MODIFY.md](docs/MODIFY.md#6-keep-minimal-in-step) |
| `ai/` | the engine: page model, options, the models' questions, answer rules, readers behind switches, the router | [docs/MODIFY.md](docs/MODIFY.md) |
| `listing/` | list pages (rules + Laya-listing) and the reviews reader; `listing/guard.py` (the shared-GPU guard) | `listing/README.md` |
| `minimal/` | the HTTP service to deploy (tier 1 models, tier 2 autoparser); `minimal/engine`, `minimal/listing` are copies | [minimal/README.md](minimal/README.md) |
| `autoparser/` | the original service with dashboard and demo (October models); its tests also cover `ai/` | [autoparser/README.md](autoparser/README.md) |
| `playground/` | web UI and API over `minimal/`; UI folders under `playground/ui/` | [playground/README.md](playground/README.md) |
| `training/`, `decision_bench/`, `runpod/` | rows, training on rented GPUs, reading candidates | [docs/RETRAIN.md](docs/RETRAIN.md) |
| `bench/`, `competitor-test/` | scorers, answer-key tools, gates against other providers | [docs/RETRAIN.md](docs/RETRAIN.md#4-measure) |
| `docs/` | USE, INTEGRATE, MODIFY, RETRAIN, MODELS, LAYA-SERVING, TRAINING (history), ENGINE-V0 (history) | |
| `server.mjs`, `lib/`, `public/`, `test/` | the first Node prototype, kept for reference | [docs/ENGINE-V0.md](docs/ENGINE-V0.md) |

## Hard rules

1. **Secrets.** Keys live in `.env` (never committed; `.env.example` lists the names) or the environment. Scripts
   read them; never print, log, copy, commit or pack a value. `scripts/addons.py build` scans every file for key
   values and token patterns and stops on a hit.
2. **Changes go through a reviewed pull request.** Never put keys, pack contents, models, data or run outputs in one
   (rules 1 and 8).
3. **The GPU guard.** On a machine that shares one GPU between jobs (the Windows PC these models were built on, and
   any set up like it), start every GPU job through `python listing/guard.py gpu-run <label> -- <command>`: one GPU
   job at a time, and it waits while memory or disk is low. Never start GPU work around it. `--device cpu` (serve.py)
   or `SDOAI_DEVICE=cpu` (minimal) keeps a job off the GPU.
4. **Measurement.** A model or reader is judged on a fresh set drawn and pre-registered (`PREREG.md`) before the
   candidate existed, read once, with values that differ judged by two or more blind judges. Never train or tune on
   a held-out set. Labels written by an AI model or agent (answer keys, judges' decisions) are for evaluation only.
   If you train on labels from AI-written parsers, use a model whose licence allows training on its outputs.
   Provider calls: one per page, each call and its credits logged, no retry loops. Details: [docs/RETRAIN.md](docs/RETRAIN.md#4-measure).
5. **The model is the product.** Gains go into the trained model. Reader code may offer more options from the live
   page; it never overrules the model's answer, and nothing built from training or corpus data is read when
   serving. A new switch is off by default, and with it off the output is byte-identical (prove it).
6. **Personal data.** Pages carry people's names, phones and e-mails (agents, reviewers, forum users). Keep them out
   of reports, docs, logs you share, screenshots and test fixtures: pick another page rather than alter values.
7. **One model per process**, with its serving line from `models/serving.json` (`serve.py` does this). Never run a
   model on another model's switches: the numbers in the cards hold only for their own line.
8. **Big files stay out of git:** models, data, packs, run outputs (`.gitignore`). Packs change through
   `scripts/addons.py build` and a new release.
9. **Processes:** stop only the process ID you started; never by name or image (other jobs run the same programs).

## The October service (`autoparser/`)

`autoparser/` is the first service, with its dashboard (27 Oct 2026). It was built for the October product and
real-estate models (prod-v5, re-elements) and a recorded page cache, which are not part of this release; the
December models serve through `minimal/` and `scripts/serve.py`. Its code stays: its tests also cover the engine in
`ai/`, and `scripts/` reads keys through `autoparser/core/secrets_env.py`. Steps, if you bring your own models and
cache: `cd autoparser && python server.py` (port 8077, `AP_PORT` to change), then
`http://127.0.0.1:8077/playground`; settings and API in
[autoparser/README.md](autoparser/README.md). The server writes its PID to `autoparser/data/server.pid`; stop it by
that PID (on Windows the venv launcher is a second process). Fresh-install settings to know:

| Setting | Fresh default | What to know |
|---|---|---|
| `MODE` | `replay` | fetches from the cache only; `live` (each fetch costs Scrape.do credits) or `record` (live, and saves to the cache) |
| `PARSER_BRAIN` | `api` | `api`: the writer model builds parsers over an OpenAI-compatible API (`WRITER_BASE_URL`, default `http://127.0.0.1:11434/v1`, a local server such as Ollama, vLLM or LM Studio; `WRITER_API_KEY` only if the server needs one); `agent`: coding agents answer each build's turns over HTTP |
| `WRITER_BUDGET_USD` | 25 | no new parser build once the spend reaches it (prices from `WRITER_PRICE_IN` / `WRITER_PRICE_OUT`, $ per million tokens, default 0) |

## Recipes

Each recipe was run on 17 Dec 2026 (Windows 10, Python 3.13.5, CPU); "Expect" is what it printed.

### R1. Install and check the models

```
set SCRAPE_AI_MODELS=<folder with 8 GB free>        # bash: export ...; PowerShell: $env:SCRAPE_AI_MODELS = "..."
python scripts/addons.py install <folder holding the extractai-model-*.zip>
python scripts/addons.py check
python scripts/serve.py check --hash
```

Expect, per pack: `[n/12] <pack>: checking sha256 of 649.3 MB ...`, then `<pack>: sha256 ok, 11 files: models/ ->
<folder>` (reviews: 7 files; list pages: 19); `check` prints `installed` for the twelve `extractai-model-*` packs;
`serve.py check --hash` prints `ok (10 files, sha256 checked)` per model (the files its `SHA256SUMS` lists; reviews: 6;
list pages: 18).

### R2. Parse one page

```
python scripts/serve.py parse product minimal/smoke/ecommerce_product.html --url https://shop.example.com/products/trailrunner-2
```

Expect: one JSON line with `"title": "Trailrunner 2 Running Shoe"`, `"price": 129`, `"currency": "USD"`; on
standard error `product: 1 pages, model load ... s`.

### R3. Integrate

| Into | Command | Expect |
|---|---|---|
| Python | `serve.apply("<model>")` then `import engine` ([docs/INTEGRATE.md](docs/INTEGRATE.md#1-python-import-of-the-engine)) | `engine.parse(...)["data"]` filled |
| HTTP | `python scripts/serve.py minimal <model> --port 8080 --admin-local` | `GET /healthz` 200 after the load; `POST /v1/parse` answers with `data`, `fields`, `metadata.model` = the arm |
| Batch | `python scripts/serve.py parse <model> <folder> --out out.jsonl`; `parse auto ...` for unknown page types | one JSON line per page |
| Playground | `python playground/server.py --mock --port <port>` | `GET /pg/health` answers; UI at `/` |

### R4. Modify the engine

1. Add the change behind a new switch, off by default ([docs/MODIFY.md](docs/MODIFY.md), sections 3 to 5).
2. Prove "off = unchanged" on stored pages of every page type, and add a unit test next to
   `autoparser/tests/test_r2_readers.py`.
3. `python scripts/sync_minimal.py --write --tests`. Expect the files it copied, `every copy is up to date`,
   `minimal/engine imports with every switch on` and three suites OK; a second run without `--write` prints
   `engine  24 of 24 files the same` (more if you added an engine file to its `ENGINE` list).
4. Measure the switch on the model's own held-out pages, then on a fresh set (R5) before it joins a serving line.

### R5. Retrain (and the dry run)

The full round: [docs/RETRAIN.md](docs/RETRAIN.md) (its section 0 says what a team without the training data can
do) and the command table in [decision_bench/README.md](decision_bench/README.md). A dry run touches no paid
service:

```
python decision_bench/bake_laya.py --help
python decision_bench/pod_bake.py --help
node runpod/pod.mjs                          # prints its commands; renting needs RUNPOD_API_KEY and a budget
```

Expect: the two help texts and `pod.mjs`'s usage (no API call). Rebuilding a model pack
(`python scripts/addons.py build --out <folder> --only extractai-model-event --final <folder> --cards <folder> --dry-run`)
runs only where the final weights and cards are, in the layout each model's `source` in `models/serving.json` names
(an installed pack is not that layout); there it prints `scanning 11 files` and `0 with hits` and writes no zip.

## Tests before calling anything done

```
cd minimal && python -m unittest discover -s tests          # Ran 239 tests ... OK (skipped=1)
cd autoparser && python -m unittest discover -s tests       # Ran 232 tests ... OK
python -m unittest discover -s training/tests               # Ran 24 tests ... OK (skipped=1)
python -m unittest discover -s listing/tests                # Ran 28 tests ... OK (skipped=1)
python -m unittest discover -s training/listing/src/listing/tests   # Ran 15 tests ... OK (skipped=1)
python decision_bench/test_relabel_look.py                  # one "ok" line per case, then ALL-OK 0
python scripts/sync_minimal.py                              # engine 24 of 24 files the same; every copy is up to date
python scripts/serve.py check --hash                        # every installed model ok
```

Set `CUDA_VISIBLE_DEVICES=-1` for the suites on a machine whose GPU is busy (`-1`, not empty: an empty value deletes
the variable on Windows). On Windows, keep `TEMP` and `TMP` on the same drive as the checkout: 7 autoparser tests
error with `path is on mount 'C:', start on mount 'E:'` otherwise (a relative path in `autoparser/core/visual.py`).
The playground's suite needs `pytest` (not in `requirements.txt`): `python -m pytest playground/tests -q`
([playground/README.md](playground/README.md)); its screenshot tests need `playground/shots/`, which is not in git.
The labelers' suite needs it too: `python -m pytest -q labelers/test_labelers.py` (offline: the normalize tests and
the cached fixtures).

## How `ai/` is kept in step with `minimal/`

`minimal/` is the service that gets deployed; it carries its own copies so it never imports the research folders.
`minimal/engine/` mirrors 24 files of `ai/` byte for byte (no data files); `minimal/listing/` holds verbatim,
patched and trimmed copies of `listing/` made by `minimal/tools/listing_sync.py`. `scripts/sync_minimal.py` checks
both (exit 1 when out of step), copies with `--write`, imports the copy with every switch on, and runs the suites
with `--tests`. `minimal/SOURCES.md` maps each copy to its source; `minimal/tools/compare_engine.py` compares answers
of the copy and the research code on your pages.

## Where to read next

| Task | Read |
|---|---|
| The 12 models: serving lines and scores | [docs/MODELS.md](docs/MODELS.md) |
| Deploying the service, on a CPU or a GPU | [minimal/README.md](minimal/README.md), [docs/LAYA-SERVING.md](docs/LAYA-SERVING.md) |
| Writing the parser builder for any model provider | [playground/skills/parser-writer/SKILL.md](playground/skills/parser-writer/SKILL.md), [minimal/skills/parser-builder/SKILL.md](minimal/skills/parser-builder/SKILL.md) |
| The list-page model | [listing/README.md](listing/README.md), [training/listing/README.md](training/listing/README.md) |
| Retraining every quarter (the November loop) | [training/README.md](training/README.md) |
| The full system spec | [specs/ai-parsing-spec.md](specs/ai-parsing-spec.md) |
