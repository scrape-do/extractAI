# extractAI minimal: the Laya endpoint, the listing engine and the autoparser core

For engineers and AI agents putting Scrape.do's AI parsing into the production stack.

1. One HTTP service. It takes a page's HTML (Scrape.do has already fetched it) or a URL, plus a page type. It returns every field with its value, confidence and source element.
2. **Tier 1, Laya:** one small fine-tuned model per page type picks each field's value among the page's candidates. It takes about 0.2-0.3 s per page on a GPU and 3-5 s on CPU.
3. **Tier 2, the autoparser:** after about 10 pages of a site, the writer model (an OpenAI-compatible API; a local open model by default) writes a declarative parser for it (a JSON spec, no code). The parser then serves that site in about 25 ms on CPU, and Laya re-checks it on every K-th request.
4. **Listing pages** (search, category and results pages) are a third page type, `listing_page`: the answer is every list on the page, entry by entry, with the engine that answered and a page confidence (sure / likely / flagged). See [Listing pages](#listing-pages).
5. Models live under `models/` and are described by `models/manifest.json` (the models contract). They can be swapped while serving.
6. Self-contained: nothing here imports the extractAI repo. `SOURCES.md` maps every file to its origin at commit `0699557`; `docs/` holds the background facts; `skills/parser-builder/SKILL.md` explains the parser builder for engineers and their AI agents, whatever model they use.

## Architecture

```
  Scrape.do stack ── POST /v1/parse {page_type, url, html} ──────────────► Laya (tier 1) ─► fields
                 │      page_type listing_page ─► listing engine: rules (CPU) ─► Laya-listing ─► lists + confidence
                 └── POST /v1/scrape {page_type|auto, url, html} ─► autoparser (tier 2)
                                                                │ key = host | page_type | pattern | template
                                                                │ (template signature + URL words; the page-type
                                                                │  router only when they cannot decide; a parser
                                                                │  serves only pages inside its template)
             ┌──────────────── route by the key's state ────────┴──────────────────┐
     LEARNING / BUILDING / REPAIRING                         ACTIVE / DEGRADED
             │                                               │            every K-th request
             ▼                                               ▼                    ▼
       Laya (GPU or CPU, one lock) ── sample ─► stack    parser (CPU, ~25 ms) ◄─ overlap ─► Laya check
                                                 │ N_LEARN (10) pages             < 0.80: K=10 · < 0.50: repair
                                                 ▼
                            parser builder: the writer model writes a JSON spec,
                            validated on every sample (+ screenshots if playwright is installed)
  models/manifest.json ─► core/models.py: load (sha256), smoke parse, POST /v1/admin/reload swaps, shadow model
  data/ (AP_DATA_DIR): autoparser.db (SQLite), writer_ledger.jsonl (spend), events.jsonl, shadow/*.jsonl
```

| Path | What |
|---|---|
| `server.py` | FastAPI app and entry point (`python server.py`): routes, tokens, body-size limit |
| `core/config.py`, `core/models.py`, `core/laya.py`, `core/metrics.py` | tier 1: settings, the models contract, the Laya wrapper and its lock, request metrics |
| `core/templates.py`, `signature.py`, `pagetype.py` | tier 2 keys for sites with several structures: the page's template signature (about 3 ms), which key it belongs to, the router when needed, `page_type_mismatch` (docs/INTEGRATE.md section 5) |
| `core/service.py`, `routing.py`, `urlkey.py`, `parser_runtime.py`, `sources.py`, `overlap.py`, `checks.py`, `writer.py`, `htmlreduce.py`, `backend.py`, `visual.py`, `store.py`, `fetcher.py`, `events.py`, `settings.py`, `secrets_env.py` | tier 2 |
| `engine/` | the Laya engine: page model, candidates, both readers (copied unchanged from `ai/`) |
| `listing/`, `core/listing.py` | the listing engine: the rule system and the Laya-listing path (copied from the research folder by `tools/listing_sync.py`), `lserve.py` (one page through it), and its place in the models contract |
| `smoke/` | made-up pages each model must parse before it serves |
| `tests/` | 239 unit tests (no network, no GPU, no weights; they write only to a temp folder) |
| `tools/` | checks: against the full repo, hot reload, parser runtime, builder dry run; listing: `package_listing.py` (build a model folder), `compare_listing.py` (equality and latency), `listing_sync.py` (refresh the copied code) |
| `docs/` | `MODELS.md`, `LAYA-SERVING.md` (copies), `RULES-AND-GAPS.md` (rules and known gaps, quoted) |
| `skills/parser-builder/SKILL.md` | **how the parser builder works and how to build or port it with any model**: inputs, output contract, prompts, the loop, a provider adapter, model qualification, our findings for product, real-estate and listing pages, safety, training labels |
| `bundle.py` | builds the hand-over folder: this code + models + filled manifest |

## Setup

Python 3.13. Run from this folder. Each step has a check, and you do not go on until it passes. Every install step
checks every file's sha256 (`--require-hashes`); only the Linux CUDA torch step cannot (`requirements-cuda.txt` says why).

| # | CPU | GPU (NVIDIA, driver for CUDA 13) | Check |
|---|---|---|---|
| 1 | `py -3.13 -m venv .venv` (Linux: `python3.13 -m venv .venv`) | same | `.venv/Scripts/python -V` shows 3.13 |
| 2 | `python -m pip install --no-cache-dir --no-deps --require-hashes --index-url https://download.pytorch.org/whl/cpu -r requirements-cpu.txt` | Windows: `python -m pip install --no-cache-dir --no-deps --require-hashes --index-url https://download.pytorch.org/whl/cu130 -r requirements-cuda.txt`; Linux: `python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cu130 torch==2.14.1+cu130` | `python -c "import torch; print(torch.__version__, torch.cuda.is_available())"`: `+cpu False` / `+cu130 True` |
| 3 | `python -m pip install --no-cache-dir --require-hashes -r requirements.txt` | same | `python -m pip check` clean; `python -m unittest discover -s tests` reports 239 tests OK (some skip without the builder extras and without `models/`) |
| 4 | models: install the model packs from the repo root (`python scripts/addons.py install <folder>`, [ADDONS.md](../ADDONS.md)), write their manifest (`python scripts/serve.py manifest`) and point `SDOAI_MODELS_DIR` at that folder (`SCRAPE_AI_MODELS`); `python scripts/serve.py minimal <model>` does this and starts the server with the model's serving line ([docs/INTEGRATE.md](../docs/INTEGRATE.md)) | same | `<SDOAI_MODELS_DIR>/manifest.json` exists and names the installed models (`pr-v21b1` for products) |
| 5 | `cp .env.example .env`, fill `SDOAI_ADMIN_TOKEN`, `SDOAI_API_TOKEN`, `WRITER_BASE_URL` (parser builds; default a local server at `http://127.0.0.1:11434/v1`), `WRITER_API_KEY` (only if that server needs one) and `SCRAPE_DO_TOKEN` (only to fetch pages sent without HTML) | same | `.env` is never committed; see Security |
| 6 | `PYTHONHASHSEED=0 SDOAI_DEVICE=cpu python server.py --port 8080` | `PYTHONHASHSEED=0 SDOAI_DEVICE=cuda python server.py --port 8080` | `GET /healthz` returns 200 `{"ok": true}` after 10-50 s (503 while loading) |
| 7 | `GET /v1/models` with `Authorization: Bearer <SDOAI_ADMIN_TOKEN>` | same | each page type with a model: `"state": "ready"`, `"smoke": {"ok": true}`, `device` cpu / cuda:0 |
| 8 | `POST /v1/parse` with a page (below) and `Authorization: Bearer <SDOAI_API_TOKEN>` | same | `data` filled, `metadata.model` = the model's id (`pr-v21b1` for products) |
| 9 (optional) | `python -m pip install --require-hashes -r requirements-builder.txt` and `python -m playwright install chromium` | same | the parser builder renders screenshots (setting `VISUAL_CHECK`) |

Docker: `Dockerfile.cpu`, `Dockerfile.cuda` (mount the models read-only at `/models` and a writable `/data`). **Untested**: Docker is not installed on the PC this was built on. The images hold the service only: `tests/` and `tools/` stay out of them, so the "Checks after a change" run on a host checkout.

| Tested here | Not tested |
|---|---|
| Windows 10, Python 3.13, torch 2.14.1+cpu (clean venv from these files) and 2.14.1+cu130 (RTX 3060, driver for CUDA 13), transformers 4.57.6 | Linux, Docker, other Python or torch versions, transformers 5.x, AMD or Apple GPUs |

## Security

The service does no TLS and no rate limiting of its own: run it behind the company gateway (TLS, rate limits,
client auth), never directly on a public address.

| Routes | Who may call them | Token |
|---|---|---|
| `POST /v1/parse`, `POST /v1/scrape` | the Scrape.do stack | `SDOAI_API_TOKEN`: when set, `Authorization: Bearer <token>` is required; when empty, anyone who reaches the port can parse (and spend Scrape.do credits and the writer model's tokens) |
| `GET /healthz` | load balancer | none; it reveals only ready/loading per page type |
| `GET /v1/models`, `GET /v1/metrics`, `POST /v1/admin/reload`, `GET /v1/state`, `GET /v1/keys/{key}`, `POST /v1/keys/{key}/retry`, `GET /v1/requests`, `GET /v1/requests/{id}`, `GET`/`POST /v1/settings` | operators only (internal) | `SDOAI_ADMIN_TOKEN`; **without it these routes answer 403**. `SDOAI_ADMIN_LOCAL=1` lets loopback clients (127.0.0.1, ::1) in without a token, for a developer box; a request carrying `X-Forwarded-For`, `Forwarded`, `X-Real-IP` or `X-Forwarded-Host` never gets that bypass, because behind a reverse proxy on the same host every client looks like loopback |

| Rule | Detail |
|---|---|
| Tokens | long random strings (`python -c "import secrets; print(secrets.token_urlsafe(32))"`), from the secret store or `.env`, different for API and admin; compared in constant time |
| Bind address | the default is 127.0.0.1. Bound beyond loopback (`--host 0.0.0.0`, the Dockerfiles) without `SDOAI_API_TOKEN`, the server prints a warning at start: parsing is open to anyone who reaches the port |
| Why internal routes are sensitive | `/v1/keys`, `/v1/requests` and `/v1/state` return page URLs and extracted values (real-estate pages carry agents' names and phones); `/v1/settings` changes spend and thresholds; reload swaps models |
| Request size | bodies over `SDOAI_MAX_BODY_MB` (default 20) get 413 |
| Off by design | OpenAPI and `/docs` are disabled; secrets are never logged (`core/secrets_env.py` redacts them) |
| Parser specs | declarative JSON, no code executed; known gap: a spec's regex runs without a time limit (docs/RULES-AND-GAPS.md, G19) |

## API

| Method | Path | Token | Body or answer |
|---|---|---|---|
| POST | `/v1/parse` | API | `{page_type, url, html?, use_markup?}` -> `{data, fields: {name: {value, confidence, source, element}}, metadata}` |
| POST | `/v1/parse`, page type `listing_page` | API | `{page_type, url, html?, entity?, engine?, confidence?, include_lids?}` -> `{page_type, engine, confidence, data: {entity, lists, pagination}, metadata}` ([Listing pages](#listing-pages)) |
| POST | `/v1/scrape` | API | tier 2: `{page_type, url, html?}` (`page_type` may be `"auto"`: the service decides it) -> `{data, metadata{route laya/parser/both, key, key_parts, resolution, page_type_mismatch, parser_version, K, state, fieldConfidence, sources, missing, overlap?, ms, request_id}}` (fields: docs/INTEGRATE.md section 5). For `listing_page` it answers exactly as `/v1/parse` does, with `metadata.route` = `listing`: no per-site parser is built automatically. With `"auto"`: 422 when the router says the page is none of the page types; 503 when it names a type with no model here ("the page looks like X, and no model for X is installed here", or "... no model serves X here" for a type this process does not load), with `metadata.looks_like` = X |
| GET | `/healthz` | none | 200 when every page type that has a model in the manifest is loaded, and the page-type router too when this process asks it (`ROUTER_MODEL` set, tier 2 on, setting `ROUTER` not `off`: it loads at the start, after the models), else 503; `router` says `off`, `not loaded`, `loading`, `ready` or `error` (a failed load: 200, and `"auto"` decides without the router as before, until a restart; `/v1/models` gives the error); `degraded` names a listing page type that runs on the rules alone although `rules+laya` is the setting |
| GET | `/v1/models` | admin | manifest path and sha256, per page type the active model (id, sha256, trained, eval, device, load time, smoke result; for a listing model also its engines and why Laya-listing is not loaded), shadow, request count, GPU and RAM use |
| GET | `/v1/metrics` | admin | since start: requests per endpoint, page type, route (for listing pages: the engine), model and status; p50/p95/max latency; `listing`: pages per confidence level and the hosts with the most flagged pages; JSON, or `?format=prometheus` |
| POST | `/v1/admin/reload` | admin | re-reads the manifest, swaps what changed; 200 when every swap worked, 409 with the reason otherwise (old models keep serving) |
| GET | `/v1/state`, `/v1/keys/{key}`, `/v1/requests?key=`, `/v1/requests/{id}` | admin | tier 2 state: totals and spend, one site's parsers, checks and jobs, its requests |
| POST | `/v1/keys/{key}/retry` | admin | a site that used its 4 build attempts learns again |
| GET, POST | `/v1/settings` | admin | tier 2 thresholds (`{"N_LEARN": 10}`; `{"reset": true}`) |

Errors: 400 bad body, unknown page type, entity or engine, 401 wrong or missing token, 403 internal route with no admin token configured, 413 body too big, 503 page type without a loaded model (or still loading, or `engine: "rules+laya"` asked for while Laya-listing is not loaded), 502 fetch failed, 500 engine error. Every error body carries its message under both `error` and `detail` (one shape on every route); a body that is not a JSON object gets FastAPI's 422, whose `detail` stays its list of problems.

```json
POST /v1/parse
{"page_type": "ecommerce_product", "url": "https://shop.example.com/products/trailrunner-2", "html": "<html>...</html>"}

200
{"data": {"title": "Trailrunner 2 Running Shoe", "price": 129, "currency": "USD", "in_stock": true, "...": "..."},
 "fields": {"price": {"value": 129, "confidence": 1.0, "source": "laya:1.00",
                      "element": "//span[contains(concat(' ',normalize-space(@class),' '),' price ')]"}, "...": {}},
 "metadata": {"page_type": "ecommerce_product", "model": "prod-v5", "model_sha256": "f24fd95e0b05763a",
              "fieldConfidence": {"...": 0.97}, "sources": {"...": "agree:0.97"}, "elements": {"...": "//h1"},
              "ms": {"laya": 316, "total": 316}, "fetch": null}}
```

| Page type | Fields |
|---|---|
| `ecommerce_product` (prod-v5) | title, price, original_price, currency, in_stock, rating, review_count, brand, sku, description, image, breadcrumbs |
| `real_estate_listing` (re-elements) | title, price, currency, bedrooms, bathrooms, area, address, description, image |
| `listing_page` (listing-r1) | not fields of one item but lists of entries: see [Listing pages](#listing-pages) |

`source` says where a value came from: `laya:p` (the model, p = its probability), `agree:0.97` (the model and the page's markup agree), `structured:0.95/0.84` (the markup won), `page`, `only-candidate`. `confidence` is derived from it exactly as the autoparser does today (`core/laya.py field_conf`). `element` is a replayable XPath of the element a confident value came from.

## Models contract

The contract is shared with the re-training process, so keep it stable and change it only together with that process.

```
models/
  manifest.json
  <page_type>/<model_id>/    model.safetensors, rl_agent_config.json, encoder/config.json,
                             tokenizer/tokenizer.json, tokenizer/tokenizer_config.json
                             optional: fields.json, smoke.json + its html, questions.json, report.json, train_report.json
  listing_page/<model_id>/   a listing model (manifest "kind": "listing", built by tools/package_listing.py): the same
                             checkpoint files, plus ranker.json, scorecard.json, fnet.safetensors, decode.json, gate.json,
                             model_card.json, smoke.html, smoke.json
```

```json
{"schema": 1, "updated": "2026-11-10T20:14:00",
 "page_types": {
  "ecommerce_product": {"active": "prod-v5", "shadow": null, "shadow_sample": 0.0,
     "models": {"prod-v5": {"sha256": "<sha256 of model.safetensors>", "files": {"tokenizer/tokenizer.json": "<sha256>", "...": "..."},
                            "trained": "2026-10-24", "base": "jhu-clsp/mmBERT-base",
                            "eval": {"fields_right_new_sites_first_10_pages": 0.81, "...": "..."},
                            "source": "<where these weights came from>"}}},
  "real_estate_listing": {"active": "re-elements", "...": "..."},
  "listing_page": {"active": "listing-r1", "shadow": null, "shadow_sample": 0.0,
     "models": {"listing-r1": {"kind": "listing", "sha256": "<sha256 of model.safetensors>", "files": {"ranker.json": "<sha256>", "...": "..."},
                               "trained": "2026-11-12", "eval": {"sealed_test": {"...": "..."}, "dev": {"...": "..."}}}}}}}
```

| Rule | Detail |
|---|---|
| Layout | a model is the folder `models/<page_type>/<model_id>/`; ids match `[A-Za-z0-9][A-Za-z0-9._-]*` |
| Required per model | `sha256` = sha256 of `model.safetensors`. Optional: `files` (sha256 of every other file, checked too), `trained`, `base`, `eval` (free-form numbers), `source` (no machine paths), `kind` (`fields`, the default: a field specialist; `listing`: a listing model folder) |
| Per page type | `active` (model id or null), `shadow` (model id or null), `shadow_sample` (0 to 1), `models`, `note` |
| Start | each active model: sha256 checked before the weights are read, loaded on `SDOAI_DEVICE`, smoke parse must pass, then it serves |
| Reload | `POST /v1/admin/reload`: a changed active model loads next to the old one, passes the smoke parse, then replaces it in one assignment. On any failure (bad manifest, missing file, sha256 mismatch, smoke fail) the old model keeps serving, with its own field list, and the answer says why. A model's `fields.json` is used for its smoke parse and becomes the page type's field list only at the swap. `active: null` unloads the page type |
| During a reload | requests keep being served by the old model. A request takes its model only once it holds the model lock, so requests queued across the swap parse with the new one and the old model is freed after the parse in hand. The smoke parse goes ahead of queued requests (priority lock), so a reload waits for one parse at most, not for the queue |
| Smoke parse | `<model>/smoke.json` (+ its html) if the model ships one, else `smoke/<page_type>.json`. Passes when the parse runs and every `expect` field is equal (eval.same); a page type with no smoke page needs one filled field |
| Shadow | `shadow` + `shadow_sample` 0.05: 5% of requests are parsed again by the shadow model after the answer is ready (same lock, so it costs one parse of capacity); differences go to `data/shadow/<page_type>.jsonl`. Values are logged for numbers, codes and flags only; text fields are logged as "differs" (privacy) |
| Listing models | every file in `files` is hashed before anything is read. A rules file (`ranker.json`, `scorecard.json`, `decode.json`, `gate.json`, `fnet.safetensors`, the smoke page) that is missing or changed refuses the model. A checkpoint file (`model.safetensors`, `rl_agent_config.json`, `encoder/`, `tokenizer/`) that is missing or changed, or a load that fails (no memory), only keeps Laya-listing out: the rules serve, and `/healthz`, `/v1/models` and every response say so. The smoke parse runs through every loaded engine. A reload swaps as for the other models, with one more rule: it never takes `rules+laya` away (if the serving model has Laya-listing loaded and the new one cannot load it, the old one stays and the reload answers 409). A listing model cannot be a `shadow`; compare two with `tools/compare_listing.py` |
| Never | edit model files in place: in a bundle the weights and tokenizer are hard links to the packs folder. Write a new model folder and switch the manifest |
| Write the manifest | atomically (write `manifest.json.tmp`, then rename), then call reload |

Reload measured under load (GPU RTX 3060, `tools/reload_check.py`, 4 clients sending real product pages without pause,
prod-v5 swapped for a 34 MB test model and back, then two broken entries):

| Reload | Took | Requests during the test | Failed | Max latency while reloading |
|---|---|---|---|---|
| prod-v5 -> test model -> prod-v5 | 2.1 s, 2.4 s | 60 | 0 | 2.5 s (p50 0.7 s at that load) |
| to an entry with a wrong sha256 | 0.6 s, 409, old kept | 38 | 0 | |
| to a model whose smoke parse fails | 2.0 s, 409, old kept | 38 | 0 | |
| earlier run, prod-v5 -> a full copy -> prod-v5, 2 clients | 4.5 s, 2.5 s | 93 | 0 | 2.7 s |

| Memory during a reload | Measured |
|---|---|
| VRAM | the new model loads next to the old one: +1.31 GB per page type swapped. prod-v5 + the 34 MB model: 1.83 GB torch reserved peak; prod-v5 + a full copy: 3.0 GB reserved peak (about 3.4 GB on the card with the CUDA context) |
| RAM | the load passes through the CPU (fp16 file, then an fp32 copy) on top of the serving process: **3.8-3.9 GB working-set peak** for a one-model GPU process that sits at 1.9-2.3 GB while serving |
| Without that headroom | reload during low traffic, or run two processes behind the balancer and restart them one after the other |

## Listing pages

A listing page is a search, category or results page: it holds lists of entries (products, homes, jobs, articles,
search results), not one item. For `page_type: "listing_page"` the service returns every list it finds: the main
results list with its entries in page order, each entry's type (`organic` or `sponsored`) and fields, and the other
lists (sponsored blocks, recommendations). It also says which engine answered and how far to trust the page.

### Two engines

| Engine | In plain words | Needs |
|---|---|---|
| `rules` | Finds the groups of repeated cards, ranks them with a 27-number scorecard, uses the page's own embedded data when the page's elements confirm it, and labels ads by what the card shows (a "Sponsored" badge, an ad link, ad markup) | CPU only; no model (the scorecard is one small JSON file) |
| `rules+laya` | Runs the rules first. Then Laya-listing (the same small model as the other two page types, fine-tuned on 2,200 labelled pages of 85 sites and 1,464 weakly labelled pages) reads the cards with the rules' answer in front of it and decides per card: an entry or not, an ad or not, the first and the last entry. The rules' list is changed only where the model is very sure; the ad labels are the model's. A second reading, with the rules' answer hidden, feeds the page confidence | the Laya-listing checkpoint (644 MB) and, in practice, a GPU |

`SDOAI_LISTING_ENGINE` chooses: `rules+laya` (the default) or `rules` (Laya-listing is never loaded). One request can
ask for either with `"engine"`. When Laya-listing cannot load (no memory, a missing or changed file, a failed smoke
parse), the rules answer and say so: `metadata.engine_note` in every response, `degraded` in `/healthz`, and the
reason in `/v1/models`.

### How good it is

The sealed test: 120 pages from 120 sites never used before, sealed on 11 Nov 2026 and scored once on 12 Nov 2026
with the settings fixed beforehand. "Fully right" means the main list has exactly the right entries, each with the
right type.

| Sealed test, 120 pages | `rules` | `rules+laya` |
|---|---|---|
| Pages fully right | 72 (60.0%) | 73 (60.8%) |
| First and last entry right | 75.0% | 75.0% |
| Entries: precision / recall / F1 | 0.952 / 0.954 / 0.953 | 0.950 / 0.970 / 0.960 |
| Type right (organic or sponsored) | 95.8% | 96.9% |
| Ads: precision / recall | 0.48 / 0.22 | 0.76 / 0.31 |

| Read it like this | |
|---|---|
| The two engines are equally good on whole pages | 73 against 72 pages is +0.8 points, with a 95% interval from -3.3 to +5.0: inside the noise. First and last entry: no difference at all |
| The gains seen during development did not carry over | on the 93 development pages `rules+laya` looked 4 pages and 9 points of first-and-last better (table below). Its settings were chosen on those pages, and on new sites the gain is gone |
| What `rules+laya` adds | better ad labels (when it says "sponsored" it is right 76% of the time, against 48%; it finds 31% of the ads, against 22%), a few more entries found (recall 0.970 against 0.954), and the page confidence below |
| What `rules+laya` costs | about 1.7 s more per page at the median on the GPU (2.6 s against 0.9 s), and the GPU itself (1.3 GB of VRAM for the weights, up to 1 GB more while a page is read). On CPU it is too slow for a waiting client (table "Speed and memory") |
| `rules` | CPU only, about as accurate on whole pages, weaker ad labels, and no confidence |
| A control, not shipped | the small measurements net alone, with no text model, scored 74 of 120 on the same test (ads 0.94 / 0.24): the text model is not what carries the page result |
| The default | `rules+laya` whenever Laya-listing is loaded, for the confidence and the ad labels. On a host without a GPU set `SDOAI_LISTING_ENGINE=rules` |

Development pages, for the record only. **The settings were chosen on these pages**, so these numbers flatter
`rules+laya`; never quote them without the sealed row next to them.

| | `rules` dev (93 pages) | `rules+laya` dev (93 pages) | `rules` sealed (120) | `rules+laya` sealed (120) |
|---|---|---|---|---|
| Pages fully right | 50 (53.8%) | 54 (58.1%) | 72 (60.0%) | 73 (60.8%) |
| First and last entry right | 66.7% | 75.3% | 75.0% | 75.0% |
| Entries F1 | 0.849 | 0.880 | 0.953 | 0.960 |
| Type right | 95.7% | 99.3% | 95.8% | 96.9% |
| Ads: precision / recall | 0.25 / 0.20 | 0.98 / 0.50 | 0.48 / 0.22 | 0.76 / 0.31 |

### The page confidence, and what to do with it

The confidence is the most useful new output. It does not make a page better; it tells good pages from bad ones.
`rules+laya` runs seven checks on its own answer and counts how many pass: 7 of 7 is `sure`, 6 is `likely`, 5 or
fewer is `flagged`. The `rules` engine cannot rate a page: its answers carry `unrated`.

| Confidence | Share of sealed pages | Fully right | First and last right | What to do |
|---|---|---|---|---|
| `sure` | 41 of 120 (34%) | 85% | 98% | use the answer |
| `likely` | 28 of 120 (23%) | 82% | 86% | use the answer |
| `sure` or `likely` | 69 of 120 (57%) | 84% | 93% | |
| `flagged` | 51 of 120 (43%) | 29% | 51% | do not trust the list as it is. Send the site to the per-site parser builder (`skills/parser-builder/SKILL.md`, 5.3): a parser written for the site on a few of its pages is the fix. `GET /v1/metrics` lists the hosts with the most flagged pages under `listing.flagged_hosts` |
| `unrated` | | | | the `rules` engine answered, or the request said `"confidence": false` |

On those 69 `sure` or `likely` pages the rules alone are also fully right on 58: the confidence finds the pages that
both engines get right, it is not the model fixing them. On the development pages the same levels read 95% (`sure`,
20 pages) and 93% (`sure` or `likely`, 41 pages); the gate was fitted on those pages.

| Check (`metadata.confidence.failed` names the ones that did not pass) | Passes when |
|---|---|
| `final=hidden` | a second reading, with the rules' answer hidden from the model, gives the same list |
| `types=rules` | the final types (organic / sponsored) are the ones the rules gave |
| `net` | a small net that sees only each card's measurements agrees on every card (entry or not) |
| `sib` | no card of the list's usual template is left out |
| `plain` | no final card is sponsored or carries an ad cue. So a page with ads in its results is `likely` at best |
| `no-clash` | the page's own data and the counts it states ("1-24 of 310") do not contradict the list |
| `one-box` | every final card sits in the list's usual container |

### Weak spots

| Where it fails | What happens |
|---|---|
| News front pages, search engine result pages | multi-section pages: the entries are spread over several blocks, and both engines pick one main block and read around it. About 16 of the 39 wrong development pages were of this kind |
| Some job boards | named as a weak spot by the research run; no single cause is recorded |
| Ads | most ads are still missed: 31% found with `rules+laya`, 22% with `rules` (sealed test). An ad whose only sign is a drawn label (an image or SVG) or a heading outside the card has no cue in the card for either engine |
| Pages without a list (a product page, an article) | an empty `lists` or a wrong small list, `flagged`. Send only listing pages |
| Pages built in the browser | the HTML must already hold the cards: send the rendered page |

### Request and answer

| Request field | Values | Default |
|---|---|---|
| `entity` | what the entries are: `product`, `listing` (homes, cars, classifieds), `job`, `article`, `serp`, `generic`. It selects the extra fields read per entry | `generic` |
| `engine` | `rules` or `rules+laya` for this request; 503 when `rules+laya` is asked for and not loaded | the best loaded engine |
| `confidence` | `false` skips the second reading: about 0.25 s (10%) faster at the median, the page comes back `unrated` | `true` |
| `include_lids` | `true` adds `lid` to every container and entry: the element's index in the parsed page (preorder), for debugging and for `tools/compare_listing.py` | `false` |

Fields per entry: `title`, `url`, `image`, `price`, `rating`, `review_count`, `badge` when the card has them, plus per
entity: product `original_price`, `brand`; listing `location`, `beds`, `baths`, `area`, `date`; job `company`,
`location`, `salary`, `date`; article `date`, `author`, `snippet`, `category`; serp `snippet`, `display_url`; generic
`snippet`, `date`. Values are the card's own text, not normalised.

```json
POST /v1/parse
{"page_type": "listing_page", "url": "https://shop.example.com/shoes/running", "html": "<html>...</html>", "entity": "product"}

200
{"page_type": "listing_page", "engine": "rules+laya", "confidence": "flagged",
 "data": {"entity": "product", "pagination": {},
  "lists": [{"role": "main", "container": {"xpath": "/html/body/main/ul[2]"}, "confidence": 0.52,
    "items": [{"position": 1, "type": "organic", "confidence": 0.996, "type_confidence": 1.0,
               "fields": {"title": "Trailrunner 2 Running Shoe", "url": "https://shop.example.com/products/trailrunner-2",
                          "image": "https://shop.example.com/images/trailrunner-2.jpg", "price": "$129.00",
                          "review_count": "4.6 out of 5 (128 reviews)", "brand": "Northpeak"}},
              {"position": 2, "type": "sponsored", "confidence": 0.999, "type_confidence": 1.0,
               "fields": {"title": "Cloudstep Road Shoe", "badge": "Sponsored", "...": "..."}}, "..."]}]},
 "metadata": {"page_type": "listing_page", "model": "listing-r1", "model_sha256": "16c220422ffd5295",
              "engine": "rules+laya", "engine_note": null,
              "confidence": {"level": "flagged", "value": 0.52, "checks_passed": 5, "checks_total": 7, "failed": ["net", "plain"]},
              "list_source": "laya", "ms": {"listing": 6858, "model": 6764, "total": 6860}, "fetch": null}}
```

This is the smoke page of the model folder, answered on CPU (hence the 6.9 s).

| Answer field | Meaning |
|---|---|
| `engine`, `confidence` | the engine that answered; `sure`, `likely`, `flagged` or `unrated` |
| `data.lists[].role` | `main` (the results), `sponsored` (a block of ads outside the results), `recommendations` |
| `items[].type` | `organic` or `sponsored` (an ad inside the list) |
| `items[].confidence` | the model's probability that the card is an entry (`null` from the `rules` engine) |
| `items[].type_confidence` | how sure the type is; with `rules`, the rules' own value, and `evidence` shows the cue they saw |
| `metadata.confidence` | the level, its value (the share of development pages with that many checks passed that were fully right), the checks passed and the failed ones |
| `metadata.engine_note` | set when the rules answered although `rules+laya` is the setting, with the reason |
| `metadata.list_source` | `laya`: the model's card decisions were applied to the rules' list; `rules`: the rules' list was kept as it was |

Privacy: phone numbers and e-mail addresses are masked in everything the model reads (`[phone]`, `[email]`), and
contact blocks are left out of the card texts. The answer's `fields` are the page's own text: a card that prints an
agent's name returns it, so treat listing answers of real-estate and job sites like the pages themselves.

### Swapping in a retrained model

| # | Step | Check |
|---|---|---|
| 1 | Build the model folder from the trained round: `python tools/package_listing.py --ckpt <checkpoint dir> --fnet <round>.fnet.pt --sel <round>.sel.json --gate <round>.gate.json --ranker <ranker2.json> --name listing-r2 --out models/listing_page [--sealed <numbers.json>]`. `--scorecard` (default: `fam_scorecard.json` next to `--ranker`) is the second scorecard, the one whose view the model reads | the last line printed is the folder; it holds 14 files, no `.pt`, and `model_card.json` lists every file's sha256 |
| 2 | If the research code changed with the round (`python tools/listing_sync.py --repo <extractAI> --check` says so), refresh the copies with the same command without `--check`, then run the unit tests | 239 tests OK |
| 3 | Add the model to `models/manifest.json`: `listing_page.models.<id> = {"kind": "listing", "sha256": <model.safetensors>, "files": {<every other file>: <sha256>}, "trained": ..., "eval": ...}` and `"active": "<id>"`. `bundle.py` writes this entry from `model_card.json`; write the file atomically | `python -c "from core import models; models.read_manifest()"` raises nothing |
| 4 | `POST /v1/admin/reload` | `swapped`; `GET /v1/models` shows the new id, `engines: ["rules", "rules+laya"]`, smoke ok for both. On 409 the old model is still serving and the answer says why |
| 5 | Compare old and new on your own pages: before the swap `python tools/compare_listing.py --base <url> --pages <folder> --save old/`, after it `--ref old/` | the pages that changed are listed; read them before trusting the new model |

A reload loads the new model next to the old one: about +1.3 GB of VRAM (or RAM on CPU) until the old one is freed.
A model id is never reused: a new round gets a new folder.

### Same answers as the research code

Measured on 12 Nov 2026 with `tools/compare_listing.py` against the outputs the research run saved for the 93
development pages (the bundle's server, all three models loaded). Equal means: the same entries in the same order, the
same types, the same other lists and the same confidence level.

| Check | Pages | Equal | Detail |
|---|---|---|---|
| `rules`, CPU | 93 | **93** | entries, types, other lists and every field. Asked a second time: 93 of 93 identical |
| `rules+laya`, GPU (RTX 3060, fp16), `PYTHONHASHSEED=0` | 93 | **89** | entries 91, types 91, other lists 93, confidence level 91. Asked a second time on the same process: 93 of 93 identical |
| `rules+laya`, CPU (fp32), `PYTHONHASHSEED=0` | 24 | **23** | the one page is catho.com.br (below). Against the GPU answers of the same 24 pages: 24 of 24 identical, so fp32 on CPU and fp16 on the GPU give the same answers |
| `rules+laya`, GPU: a second start with `PYTHONHASHSEED=1` against the first start | 93 | **86** | nothing changed but Python's hash seed, and 7 pages answer differently (entries on 4, ad labels on 2, level on 3). The research run moves the same way from one process to the next |

The four pages that differ, and why (each cause was checked directly):

| Page | Differs in | Cause |
|---|---|---|
| a job board (catho.com.br), a property site (realestate.co.nz), a news front (sozcu.com.tr) | one ad label and the level; two ad labels; two more entries | **Hash order.** The research code writes a line into the model's input that lists eight class names of the list's "usual card". Among equally frequent names it takes them in set order, which follows Python's hash seed, so the line differs from one process to the next, in the research run too. The model reacts to it: a card's probability moves by up to 0.5. Fed the research run's own line, the bundle gives the research run's probabilities within 0.0002 to 0.012 on these three pages, and no decision differs |
| a news front (nzz.ch; also one of the 7 pages that move with the hash seed) | one entry and the level | **Element lifetime.** The research code names page elements by Python object id. With labels loaded (the development run) its scorer happened to hold every element; without labels (the sealed test, and serving) nothing holds them while the extra card pool of a multi-block page is built, ids get reused, and 7 of this page's 43 cards read with other text. Holding the elements gives 43 of 43 cards identical to the development run |

What this means for running it:

| Point | Detail |
|---|---|
| Same code, same numbers | where the input is the same, the bundle's probabilities equal the research run's to the third decimal, on CPU (fp32) and GPU (fp16) |
| Set `PYTHONHASHSEED=0` | then the same page gives the same answer after every restart. The Dockerfiles set it; `python server.py` prints a note when it is missing, and `/v1/models` shows `hash_seed_fixed`. Without it about 1 page in 13 can answer differently after a restart (last row above) |
| Serving runs the label-free path | the path the sealed test measured, unchanged. Both causes above are in the research code and are reported to its owner: a fixed order for that line (the model should not depend on it at all: 7 of 93 pages do), and holding the page's elements in `pools_on_demand` and the rules path (one job-board page gains a sponsored block of 7 when they are held). Either fix changes what the model reads, so it belongs with a retraining or at least a re-test, not in this folder |
| One more edit than planned | `ll_feat.build` keeps the page's elements alive without the scorer (SOURCES.md): without it 2 of 24 pages differed |

### Speed and memory

Measured 12 Nov 2026 on the build PC (RTX 3060 12 GB, Ryzen 7 5700X, 16 threads, shared with other jobs), through
`POST /v1/parse` with a sequential client, on the 93 development pages (real listing pages: 0.1 to 5 MB of HTML, 0.8 MB at the median).
"Model" is the time inside Laya-listing; the rest is Python: finding the cards, building the model's input, reading the
fields.

| Setup | Engine | p50 per page | p95 per page | Of which the model (p50 / p95) |
|---|---|---|---|---|
| GPU, all three models loaded | `rules` | 0.90 s | 4.4 s | none |
| GPU, all three models loaded | `rules+laya` | 2.6 s | 9.1 s | 0.64 s / 1.4 s |
| GPU, all three models loaded | `rules+laya`, `"confidence": false` (40 pages) | 2.3 s | 10.5 s | 0.40 s / 0.74 s |
| CPU only | `rules` | 1.0 s | 4.4 s | none |
| CPU only, listing model alone | `rules+laya` (24 pages) | 21 s | 95 s | 19 s / 85 s |

| Memory | Measured |
|---|---|
| GPU process, all three models loaded | VRAM: 3.93 GB of weights at rest (1.31 GB per model); 4.96 GB peak while listing pages are read; torch keeps freed blocks, so up to 6.7 GB stays reserved on the card. RAM: 2.4 GB resident, 3.8 GB peak (during the load) |
| CPU process, rules engine only (`SDOAI_LISTING_ENGINE=rules`, `SDOAI_PAGE_TYPES=listing_page`) | 0.26 GB resident, 0.31 GB peak |
| CPU process, listing model alone with `rules+laya` | 1.9 GB resident after the load, 2.0 to 2.6 GB while serving, **4.8 GB peak** on large pages (a smaller `SDOAI_LISTING_BUDGET` should lower the peak; not measured) |
| CPU process, all three models | not measured here (the PC had no room for it next to other jobs). From the parts: about 5.3 GB at rest (3.8 GB for the two field models, measured on 11 Nov, plus 1.4 GB) and 7 to 8 GB at the peak of a large listing page |

| Read it like this | |
|---|---|
| Most of a listing page's time is Python, not the model | the page is parsed three to five times per request (the research path does each step in its own process). Reusing one parse per request is the obvious next speed-up; it was left out to keep the path identical to the tested one |
| The tail is long | pages with hundreds of cards take 5 to 10 s on the GPU, a minute and more on CPU |
| On a host without a GPU | use `rules`: 1 s against 21 s, and nearly the same pages right |
| One listing page at a time per process | product and real-estate pages wait for one model batch of a listing page, not for the whole page |

## Operating notes

| Topic | What to know |
|---|---|
| Writer server and spend | Parser builds (create and repair) call the writer model on the OpenAI-compatible server at `WRITER_BASE_URL` (default `http://127.0.0.1:11434/v1`); `WRITER_API_KEY` only if that server needs one. `JOB_COST_CAP` caps one job ($6). `AP_WRITER_BUDGET_USD` (default 25): no new build once the cost of all jobs in this database (`data/autoparser.db`, table `jobs`) reaches it; then Laya keeps serving. Costs come from `WRITER_PRICE_IN` / `WRITER_PRICE_OUT` ($ per million tokens, default 0). Every API call is also in `data/writer_ledger.jsonl`. Without a reachable writer server, builds fail at the call and Laya serves everything |
| Laya-written parsers (`LAYA_RULES`, off by default) | `AP_LAYA_RULES=1`: after `LAYA_RULES_N` (5) Laya reads of a key, its parser is induced in process from Laya's own answers (markup paths and the engine's locators, kept only where they hold on N-1 of the N pages): no writer call, no cost. A field without a rule is read by Laya on that request; every K-th page still runs Laya in full. A speed feature: the rules copy Laya's mistakes. Off, nothing changes (`tests/test_laya_rules.py`) |
| Privacy | real-estate pages carry agents' names and phone numbers: keep page HTML, values and `data/` out of shared logs, tickets and training exports. `STORE_HTML` (off) would keep sample HTML on disk; the shadow log keeps no text values |
| Training data | If you train on labels from AI-written parsers, use a model whose licence allows training on its outputs. Labels from page markup are free to use. Failure capture (training data) is left out of this serving folder |
| One lock per process | one parse at a time per process (one GPU; on CPU torch already uses every core per parse). Scale by processes or machines; one process can load a subset with `SDOAI_PAGE_TYPES`. Listing pages have a second lock of their own (one listing page at a time: the rules part runs outside the model lock, every model batch inside it), so a long listing page does not hold product pages back for its whole length |
| Tier 2 state | SQLite in `AP_DATA_DIR`, per process; sample HTML for a key's stack lives in memory (a restart refills it). Several replicas need a shared store and one job queue first (gap G17, docs/RULES-AND-GAPS.md). Until then run tier 2 as one process, or tier 1 only (`SDOAI_AUTOPARSER=0`) behind a balancer |
| Checks off the request path | today a check request ("both") waits for Laya. Moving checks to a background worker is the planned change (docs/LAYA-SERVING.md) |
| Metrics | `GET /v1/metrics?format=prometheus` (admin token): scrape it; counters are in memory and restart at zero |
| Log and data rotation | nothing here rotates or expires anything (gap G20). `data/events.jsonl` grows ~1-2 KB per request: rotate it with the host's log rotation, or `AP_EVENTS_LOG=0`. `data/shadow/*.jsonl`: rotate the same way. `data/autoparser.db`: the `requests`, `outputs` and `comparisons` tables grow per request; delete rows older than your retention (keep `keys`, `parsers`, `jobs`). Logs to stdout are uvicorn warnings only |
| Fetching | with `html` in the body nothing is fetched. Without it: one Scrape.do call (1 credit, 10 with `super` on a blocked page) |

## Sizing

Measured 10 Nov 2026 on the build PC (RTX 3060 12 GB, Ryzen 7 5700X 8 cores / 16 threads, shared with other jobs), through this endpoint with a sequential client (HTTP and the HTML in JSON included), with the October models. The 4090 and CPU-thread rows come from docs/LAYA-SERVING.md. The December models were timed on 17 Dec, per page type: [docs/LAYA-SERVING.md](../docs/LAYA-SERVING.md).

| Setup | Products p50 | Real estate p50 | Pages/s, one process | RAM (RSS / peak) | VRAM |
|---|---|---|---|---|---|
| GPU RTX 3060, one model | 287 ms | 162 ms | 2.8 products, 6.8 listings | 1.9 / 2.8 GB | 1.3 GB weights, 1.65 GB torch peak, ~1.8-1.9 GB on the card with the CUDA context |
| GPU RTX 3060, both models (LAYA-SERVING) | 270 ms | 190 ms | 4.3 mixed | 2.9 GB peak | ~3.2 GB estimated (2 x 1.3 + context + activations) |
| GPU RTX 4090 (spec, Oct) | 120 ms mixed | | 2.3; 8.3 with 4 processes | | 8.5 GB at 4 processes |
| CPU, 16 threads busy box, one model | 5.1 s | 3.3 s | 0.20 products, 0.38 listings (~0.025-0.05 per core) | 2.2 / 2.7 GB | |
| CPU, both models in one process (`SDOAI_DEVICE=cpu`, no `SDOAI_PAGE_TYPES`; measured by the reviewer, 11 Nov) | | | | **about 3.8 / 4.1 GB** | |
| CPU, 8 threads (LAYA-SERVING) | 5.2 s | 3.1 s | 0.25 mixed | 4.1 GB with both models | |

| Rule of thumb | Value |
|---|---|
| Memory per loaded model | 1.31 GB (fp32) in VRAM on a GPU, or in RAM on CPU |
| A reload needs | one more model's memory per page type swapped, plus the RAM peak above (see Models contract, Memory during a reload) |
| Laya share of traffic in steady state | 0.5-4% of requests (K = 25 to 200); learning sites 100% for ~10-20 pages |
| 1M requests/day, 1,000 sites | one RTX 3060-class GPU at 1-11% busy; on CPU 0.25-2 eight-core boxes (docs/LAYA-SERVING.md) |
| Recommended | Laya on 1 GPU (L4 / T4 / RTX 3060 class or better) + 1 standby; parsers, routing and fetch on CPU; CPU-only Laya fine for checks, too slow (3-5 s) for a client waiting on a new site |

## What is core (and what was left out)

| Module | Core? | Why |
|---|---|---|
| engine/ (engine, candidates, cand_modes, fields, dates, product_finders) | yes | Laya's page model, candidates and post-rules: the model alone is not the parser |
| engine/spans.py, page_shot.py | kept | spans: imported by the engine (off, SPANS=0); page_shot: the builder's screenshots |
| core/laya.py, models.py, config.py, metrics.py | yes | tier 1: one wrapper, the models contract, settings, metrics |
| listing/ (18 copied files + lserve.py), core/listing.py | yes | the listing engine: both engines, the confidence, the fields of each entry; training, scoring and the evaluation sets stay in the research folder |
| routing, urlkey, store, service | yes | the state machine, keys, storage and request path of tier 2 |
| parser_runtime, sources | yes | runs the per-site parsers (declarative, no code executed) |
| overlap, checks | yes | Laya checks of live parsers and acceptance of new ones |
| writer, htmlreduce | yes | the parser builder (the writer model over an OpenAI-compatible API) and its prompt input |
| backend | yes | site JSON endpoints as a referee in builds (off with `AP_BACKEND_CHECK=off`) |
| visual | yes, optional deps | screenshot verification of builds; skipped when playwright is not installed |
| fetcher | yes, trimmed | only for requests without HTML; replay cache removed |
| events | yes | the request path emits events; the file is optional |
| agent_brain, custom, failures, demo_run, ui, playground, replay cache | no | demo-only, or training data capture: training, not serving (SOURCES.md) |

## Checks after a change

All of these run on a host checkout of this folder; the Docker images do not carry `tests/` or `tools/`.

| Check | Command |
|---|---|
| Unit tests (239) | `python -m unittest discover -s tests` (host checkout; not in the Docker images) |
| Listing: same answers as before, and latency | `tools/compare_listing.py --base <url> --pages <folder> --ref <reference folder> [--engine rules]` (reference: research outputs, or answers saved with `--save`) |
| Listing: the copied code is the research code | `tools/listing_sync.py --repo <extractAI checkout> --check` |
| Same answers as the full repo (needs the extractAI repo and its venv) | `tools/compare_engine.py ref ...`, `svc ...`, `diff ...` (field values, confidences, sources, elements) |
| Hot reload under traffic, and failed reloads | `tools/reload_check.py --models-dir models --to <id> [--expect-fail] --token <admin> --api-token <api>` |
| Parser runtime against the repo | `tools/tier2_compare.py pick/run/diff` |
| Builder up to the API call, nothing spent | start without a key, `AP_BACKEND_CHECK=off AP_VISUAL_CHECK=false`, then `tools/builder_dry_run.py --token <admin> --api-token <api>` |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `/healthz` 503 for a minute after start | models loading (10-50 s, CPU slower), then the page-type router when the process has one (`"router": "loading"`); `GET /v1/models` shows the state |
| 403 on an internal route | no `SDOAI_ADMIN_TOKEN` configured: set one (or `SDOAI_ADMIN_LOCAL=1` on a developer box) |
| 401 | missing or wrong `Authorization: Bearer` token (admin token for internal routes, API token for parse/scrape) |
| 503 "no model serves X" | the manifest has no active model for X, `SDOAI_PAGE_TYPES` leaves it out, or its load failed (`/v1/models` shows the error) |
| load error "SHA-256 mismatch" | the files changed after the manifest was written: re-hash (`bundle.py` refreshes) or restore the files |
| smoke parse failed | the new model got the made-up page wrong: compare its output with `smoke/<page_type>.json`; the old model keeps serving |
| `torch.cuda.is_available()` False on a GPU box | the CPU wheel was installed, or the driver is older than CUDA 13: reinstall torch from the cu130 index |
| Windows: CPU run still uses the GPU | `CUDA_VISIBLE_DEVICES=""` deletes the variable on Windows: use `SDOAI_DEVICE=cpu` (sets `-1`) |
| `/healthz` shows `degraded` for `listing_page`, answers say `engine: rules` with an `engine_note` | Laya-listing did not load: `/v1/models` gives the reason under `laya_listing.why_not` (no memory on the device, a checkpoint file missing or not matching the manifest, the smoke parse). The rules keep serving; fix the cause and reload or restart |
| 503 "the rules+laya engine is not loaded here" | the request asked for `engine: "rules+laya"` on a process that runs the rules only (`SDOAI_LISTING_ENGINE=rules`, or the case above): leave `engine` out or ask for `rules` |
| listing pages take 10 s and more | `rules+laya` on CPU. Set `SDOAI_LISTING_ENGINE=rules` on hosts without a GPU, or send `"engine": "rules"` |
| the same listing page gets a slightly different answer after a restart | `PYTHONHASHSEED` is not fixed (Listing pages, Same answers as the research code): start the process with `PYTHONHASHSEED=0` |
| many `flagged` pages for one site | expected on sites the generic model reads badly: build a per-site list parser for it (Listing pages, the page confidence) |
| out of memory on reload | no headroom for a second copy of the model (Models contract, Memory during a reload): reload at low traffic, or roll processes |
| builds never start | `/v1/state` shows the key in LEARNING: fewer than `N_LEARN` (10) pages so far, the budget is reached, or `jobs` = 4 (use `/retry`) |
| build fails with "writer server unreachable" | start the writer server at `WRITER_BASE_URL` (or point it at one), and set `WRITER_API_KEY` if that server needs one; the site's key retries after 10 more pages |
| 502 on a request without html | no `SCRAPE_DO_TOKEN`, or the page is blocked: send the HTML your stack already fetched |

## Dependencies and security

Every package is pinned with the sha256 of every published wheel: `requirements.txt` (50 packages), `requirements-cpu.txt` /
`requirements-cuda.txt` (torch), `requirements-builder.txt` (optional). On 10 Nov 2026 each exact version was checked on
OSV and PyPI (upload date, not yanked, wheel present). All 55 files passed `pip download --require-hashes`, and the clean
CPU venv was installed with `--require-hashes` from the same hashes.

Bumped to fixed versions: certifi 2026.10.18, filelock 4.2.1, opentelemetry-api 1.45.1, setuptools 84.1.0, and pillow 13.0.0 (builder extras).

**Still open: transformers 4.57.6** has 11 OSV advisories (5 HIGH; the fixes are in 5.x, and 3 have no fix). They concern Hub downloads with remote code, `Trainer`, `save_pretrained` and generation. This service loads only local checkpoints and calls none of those, and its answers were verified on 4.57.6. Test transformers 5.x before production.

Not checked: the CUDA runtime wheels torch pulls on Linux (cuda-toolkit, nvidia-*, triton).
