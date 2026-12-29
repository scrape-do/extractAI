# AGENTS.md: working on the code of extractAI

For contributors and the AI agents they work with. Commands run from the repo root; `python` is the Python of the repo's
virtual environment (`.venv\Scripts\python.exe` on Windows, `.venv/bin/python` elsewhere).

Only here to install extractAI or to use it for someone? Read [SETUP.md](SETUP.md) instead.

## From a fresh clone to a parsed page

| # | Step | Command | Done when |
|---|---|---|---|
| 1 | Python 3.13 | `python3.13 -m venv .venv` (Windows: `py -3.13 -m venv .venv`), activate it, then `pip install -e .` | `extractai --version` answers |
| 2 | Engine and a model | `extractai setup --yes --types product` | it reads the sample page and prints a table with the price 89.95 |
| 3 | Tests | the suites in [Tests](#tests-before-calling-anything-done) | all OK |
| 4 | A single model, without the command | set `SCRAPE_AI_MODELS` to `~/.extractai/models`, then `python scripts/serve.py parse product minimal/smoke/ecommerce_product.html --url https://shop.example.com/products/trailrunner-2` | one JSON line with the title `Trailrunner 2 Running Shoe` and the price `129` |

Then: the parts and how they fit [docs/dev/engine.md](docs/dev/engine.md), changing code
[docs/dev/modify.md](docs/dev/modify.md), training [docs/dev/training.md](docs/dev/training.md).

## Contributing

- Changes come in as pull requests: one change per pull request, with the reason for it.
- Maintainers review every pull request before it is merged. They may ask for changes, a test or a measurement.
- Run the suites in [Tests](#tests-before-calling-anything-done) before you open one, and say in the pull request
  which ones you ran and what they printed. After a change in `ai/` or `listing/`, run
  `python scripts/sync_minimal.py --write --tests` (recipe R4).
- A change to what a model answers comes with its numbers: held-out pages first, then a fresh set (R4, R5).
- The hard rules below hold for every pull request.

## Repo map

| Path | What | Guide |
|---|---|---|
| `extractai/` | what users touch: command, HTTP API, MCP server, Python client, setup. Starts one worker process per model | [engine.md](docs/dev/engine.md) |
| `install.sh`, `install.ps1`, `Dockerfile`, `scripts/release.py` | installing and releasing | [docs/dev](docs/dev/README.md#make-a-release) |
| `models/serving.json` | the 12 models: pack, folder, every switch, scores. The one source of truth for serving | [models.md](docs/dev/models.md) |
| `scripts/serve.py` | run a model with its serving line: `list`, `check`, `env`, `run`, `parse` (batch, `auto`), `manifest`, `minimal` | [engine.md](docs/dev/engine.md) |
| `scripts/addons.py`, `addons/manifest.json` | install and check packs (sha256 first); build them | [model packs](docs/dev/model-packs.md) |
| `scripts/sync_minimal.py` | keep `minimal/engine` and `minimal/listing` equal to `ai/` and `listing/` | [modify.md](docs/dev/modify.md#6-keep-minimal-in-step) |
| `ai/` | the engine: page model, options, the models' questions, answer rules, readers behind switches, the router | [modify.md](docs/dev/modify.md) |
| `listing/` | list pages (rules + Laya-listing) and the reviews reader; `listing/guard.py` (the shared-GPU guard) | `listing/README.md` |
| `minimal/` | an HTTP service with one model per process (tier 1) and parsers for single sites (tier 2); `minimal/engine`, `minimal/listing` are copies | [minimal/README.md](minimal/README.md) |
| `autoparser/` | the first service, with a dashboard and demo; its tests also cover `ai/` | [autoparser/README.md](autoparser/README.md) |
| `playground/` | web UI and API over `minimal/`; UI folders under `playground/ui/` | [playground/README.md](playground/README.md) |
| `training/`, `decision_bench/`, `runpod/` | rows, training on rented GPUs, comparing runs | [retraining.md](docs/dev/retraining.md) |
| `bench/` | scorers and tools for answer keys | [retraining.md](docs/dev/retraining.md#4-measure) |
| `docs/` | for users. `docs/dev/` is for contributors, `docs/recipes/` has examples for other tools | [docs](docs/README.md) |
| `server.mjs`, `lib/`, `public/`, `test/` | the first prototype in Node.js, kept for reference | |

## Hard rules

1. **Secrets.** Keys live in `.env` (never committed; `.env.example` lists the names) or the environment. Scripts
   read them; never print, log, copy, commit or pack a value. `scripts/addons.py build` scans every file for key
   values and token patterns and stops on a hit.
2. **Changes go through a reviewed pull request.** Never put keys, pack contents, models, data or run outputs in one
   (rules 1 and 8).
3. **The GPU guard.** On a machine that shares one GPU between jobs, start every GPU job through
   `python listing/guard.py gpu-run <label> -- <command>`: one GPU job at a time, and it waits while memory or disk is
   low. Never start GPU work around it. `--device cpu` (serve.py) or `SDOAI_DEVICE=cpu` (minimal) keeps a job off the
   GPU.
4. **Measurement.** A model or reader is judged on a fresh set that was drawn, with its rules written down, before the
   candidate existed. It is read once, and values that differ go to two blind judges. Never train or tune on a
   held-out set. Answer keys and judges' decisions are for testing only. If you train on labels from AI-written
   parsers, use a model whose license allows training on its outputs. Details: [retraining.md](docs/dev/retraining.md#4-measure).
5. **The model is the product.** Gains go into the trained model. Reader code may offer more options from the live
   page; it never overrules the model's answer, and nothing built from training or corpus data is read when
   serving. A new switch is off by default, and with it off the output is byte-identical (prove it).
6. **Personal data.** Pages carry people's names, phones and e-mails (agents, reviewers, forum users). Keep them out
   of reports, docs, logs you share, screenshots and test fixtures: pick another page rather than alter values.
7. **One model per process**, with its serving line from `models/serving.json` (`serve.py` does this). Never run a
   model on another model's switches: its numbers hold only for its own line.
8. **Big files stay out of git:** models, data, packs, run outputs (`.gitignore`). Packs change through
   `scripts/addons.py build` and a new release.
9. **Processes:** stop only the process ID you started; never by name or image (other jobs run the same programs).

## The first service (`autoparser/`)

`autoparser/` is the first service, with a dashboard and demo. The twelve models serve through `extractai`, `scripts/serve.py`
and `minimal/`. Its code stays: its tests also cover the engine in `ai/`, and `scripts/` reads keys through
`autoparser/core/secrets_env.py`. It runs with your own models and page cache: `cd autoparser && python server.py` (port 8077,
`AP_PORT` to change), then `http://127.0.0.1:8077/playground`; settings and API in
[autoparser/README.md](autoparser/README.md). The server writes its PID to `autoparser/data/server.pid`; stop it by
that PID (on Windows the venv launcher is a second process). Fresh-install settings to know:

| Setting | Fresh default | What to know |
|---|---|---|
| `MODE` | `replay` | fetches from the cache only; `live` (each fetch costs Scrape.do credits) or `record` (live, and saves to the cache) |
| `PARSER_BRAIN` | `api` | `api`: the writer model builds parsers over an OpenAI-compatible API (`WRITER_BASE_URL`, default `http://127.0.0.1:11434/v1`, a local server such as Ollama, vLLM or LM Studio; `WRITER_API_KEY` only if the server needs one); `agent`: coding agents answer each build's turns over HTTP |
| `WRITER_BUDGET_USD` | 25 | no new parser build once the spend reaches it (prices from `WRITER_PRICE_IN` / `WRITER_PRICE_OUT`, $ per million tokens, default 0) |

## Recipes

"Expect" is what each recipe prints on a computer without a GPU.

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
| Python | `serve.apply("<model>")` then `import engine` ([engine.md](docs/dev/engine.md#from-python)) | `engine.parse(...)["data"]` filled |
| HTTP | `python scripts/serve.py minimal <model> --port 8080 --admin-local` | `GET /healthz` 200 after the load; `POST /v1/parse` answers with `data`, `fields`, `metadata.model` = the arm |
| Batch | `python scripts/serve.py parse <model> <folder> --out out.jsonl`; `parse auto ...` for unknown page types | one JSON line per page |
| Playground | `python playground/server.py --mock --port <port>` | `GET /pg/health` answers; UI at `/` |

### R4. Modify the engine

1. Add the change behind a new switch, off by default ([modify.md](docs/dev/modify.md), sections 3 to 5).
2. Prove "off = unchanged" on stored pages of every page type, and add a unit test next to
   `autoparser/tests/test_r2_readers.py`.
3. `python scripts/sync_minimal.py --write --tests`. Expect the files it copied, `every copy is up to date`,
   `minimal/engine imports with every switch on` and three suites OK; a second run without `--write` prints
   `engine  24 of 24 files the same` (more if you added an engine file to its `ENGINE` list).
4. Measure the switch on the model's own held-out pages, then on a fresh set (R5) before it joins a serving line.

### R5. Retrain (and the dry run)

The full round: [retraining.md](docs/dev/retraining.md) (its section 0 says what you need) and the command table in
[decision_bench/README.md](decision_bench/README.md). A dry run costs nothing:

```
python decision_bench/bake_laya.py --help
python decision_bench/pod_bake.py --help
node runpod/pod.mjs                          # prints its commands; renting needs RUNPOD_API_KEY and BUDGET_USD
```

Expect: the two help texts and `pod.mjs`'s usage (no API call). Rebuilding a model pack
(`python scripts/addons.py build --out <folder> --only extractai-model-event --final <folder> --cards <folder> --dry-run`)
runs only where the final weights and cards are, in the layout each model's `source` in `models/serving.json` names
(an installed pack is not that layout); there it prints `scanning 11 files` and `0 with hits` and writes no zip.

## Tests before calling anything done

```
python -m unittest discover -s tests -t .                   # the command, the API, the installers' setup, the docs
cd minimal && python -m unittest discover -s tests          # Ran 235 tests ... OK
cd autoparser && python -m unittest discover -s tests       # Ran 232 tests ... OK
python -m unittest discover -s training/tests               # Ran 24 tests ... OK
python -m unittest discover -s listing/tests                # Ran 28 tests ... OK
python -m unittest discover -s training/listing/src/listing/tests   # Ran 15 tests ... OK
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

`minimal/` carries its own copies, so it runs without the rest of the repo.
`minimal/engine/` mirrors 24 files of `ai/` byte for byte (no data files); `minimal/listing/` holds verbatim,
patched and trimmed copies of `listing/` made by `minimal/tools/listing_sync.py`. `scripts/sync_minimal.py` checks
both (exit 1 when out of step), copies with `--write`, imports the copy with every switch on, and runs the suites
with `--tests`. `minimal/tools/compare_engine.py` compares the answers of the copy and of `ai/` on your pages.

## Where to read next

| Task | Read |
|---|---|
| The 12 models: serving lines and scores | [models.md](docs/dev/models.md) |
| Speed and memory, on a CPU or a GPU | [speed.md](docs/dev/speed.md) |
| Writing the parser builder for any model provider | [playground/skills/parser-writer/SKILL.md](playground/skills/parser-writer/SKILL.md), [minimal/skills/parser-builder/SKILL.md](minimal/skills/parser-builder/SKILL.md) |
| The list-page model | [listing/README.md](listing/README.md), [training/listing/README.md](training/listing/README.md) |
| Retraining from what a running service has seen | [training/README.md](training/README.md) |
