# Integrating extractAI into a workflow

Seven ways in, from a function call to a service with per-site parsers. Each starts from installed model packs
([USE.md](USE.md), sections 2 to 4) and `models/serving.json`, so every one runs the models with their cards' serving
lines. Every command below was run on Windows with Python 3.13.5; the outputs are real, trimmed.

| Workflow | When | Section |
|---|---|---|
| Python import of the engine | your own code, one page type per process | [1](#1-python-import-of-the-engine) |
| The HTTP service (`minimal/`) | other services call it; hot-swappable models; per-site parsers optional | [2](#2-the-http-service-minimal) |
| Batch over files or URLs | jobs, back-fills, evaluations | [3](#3-batch-over-a-list-of-urls-or-html-files) |
| Fetching through Scrape.do | pages behind blocks or built by script | [4](#4-fetching-through-scrapedo) |
| The autoparser | many pages per site: a per-site parser serves, the model re-checks | [5](#5-the-autoparser-per-site-parsers-with-re-checks) |
| The playground | a web UI to try pages, watch the router, the options and the parser writer | [6](#6-the-playground) |
| Agent workflows | a language model (any provider) writes and repairs per-site parsers | [7](#7-agent-workflows) |

Setup guides per stack (Scrapy, browsers, Node, Celery, Kafka, Airflow, Docker, Kubernetes, AWS, Google Cloud, Azure, SQL, warehouses, MCP, n8n): [stacks/README.md](stacks/README.md).

**One model per process.** The engine reads its switches when it is imported, and the models need different
values of the same switches. Run one process per model (or per page type), and route requests by page type in front
of them; the router model can name the page type when the caller does not.

## 1. Python import of the engine

```python
import sys
sys.path.insert(0, "scripts")
import serve                                    # scripts/serve.py

page_type = serve.apply("event", device="cpu")  # the card's switches + the installed weights; ai/ on sys.path
import engine                                   # only after apply(): the engine reads its switches at import
engine.preload_specialists()                    # load the weights now, not on the first page

html = open("page.html", encoding="utf-8").read()
out = engine.parse(html, "https://example.com/events/1", memory={"site_type": page_type})
print(out["data"], out["source"])
```

- `serve.apply(model_id, models=None, weights=None, candidate=False, device=None)` sets `os.environ` for that model
  and returns its page type. `device="cpu"` hides the GPU (leave it out to let torch use a GPU; on a machine that
  shares its GPU, go through the GPU guard, AGENTS.md rule 3). It refuses to run after the engine is imported.
- `engine.parse(html, url, memory, hide_structured=False)` returns `site_type`, `data`, `source`, `locators` (a
  replayable location per value), `trace` and `confidence` (set only with `verify=True`). Per-field confidences as
  the HTTP service gives them: `serve.confidences(out["data"], out["source"])`. `hide_structured=True` reads the page
  with its structured data removed (the model alone, for evaluation).
- The router in Python: `serve.apply("router")`, then `engine.router_page_type(html, url)` returns
  `(class, confidence)`; `engine.router_site_type(class, engine.Page(html, url), url)` maps it to the engine's type.
- Reviews: `serve.apply("reviews")`, then `import reviews` and `reviews.read_reviews(html, url, mode="served")`
  (`"model"` for the reader alone).
- Without `serve.py`: `python scripts/serve.py env <model> --format json` prints the variables to set yourself before
  the engine is imported, with `ai/` on `sys.path` (`listing/` too for reviews).

## 2. The HTTP service (`minimal/`)

`minimal/` is the service to deploy: FastAPI, one model per page type from a models folder with a manifest, sha256
checks before any weight is read, a smoke parse at load, hot reload, metrics, and the autoparser (tier 2) built in.
Its full reference is [minimal/README.md](../minimal/README.md); `serve.py` starts it for one model with its line:

```
python scripts/serve.py minimal product --port 8080 --admin-local --data <a writable folder>
```

This writes `<SCRAPE_AI_MODELS>/manifest.json` (minimal's models contract, every installed field model, the
`SHA256SUMS` hashes as the expected digests), then starts `minimal/server.py` with `SDOAI_MODELS_DIR` set to the
models folder, `SDOAI_PAGE_TYPES` set to the model's page type, the model's switches and `PYTHONHASHSEED=0`.
`--admin-local` lets loopback clients use the admin routes without a token (a developer box); `--tier1-only` turns
the autoparser off; `--device cpu` keeps it off the GPU. Production settings (tokens, bind address, body size):
[minimal/README.md](../minimal/README.md#security).

| Method | Path | Token | Body or answer |
|---|---|---|---|
| GET | `/healthz` | none | 200 `{"ok": true, ...}` when the model is loaded (503 while it loads) |
| POST | `/v1/parse` | API (`SDOAI_API_TOKEN` when set) | `{page_type, url, html?, use_markup?}` -> every field's value, confidence, source and element |
| POST | `/v1/scrape` | API | tier 2: `{page_type, url, html?}` (`page_type` may be `"auto"`) -> the answer plus `metadata.route` (`laya`, `parser` or `both`), the site key and its parts, how the key was chosen, K, state (section 5) |
| GET | `/v1/models` | admin | the loaded model, its sha256, device, smoke result, memory |
| GET | `/v1/metrics` | admin | requests, latency percentiles; `?format=prometheus` |
| POST | `/v1/admin/reload` | admin | re-read the manifest and swap a changed model (the old one serves until the new one passes) |
| GET, POST | `/v1/state`, `/v1/keys/{key}`, `/v1/requests`, `/v1/settings` | admin | tier 2 state and settings |

Request and answer (`/v1/parse`, the product model on a CPU, the made-up page `minimal/smoke/ecommerce_product.html`;
`GET /healthz` answered `{"ok":true,"load":"ready","page_types":{"ecommerce_product":"ready"}}` 24 s after the start):

```
POST /v1/parse
{"page_type": "ecommerce_product", "url": "https://shop.example.com/products/trailrunner-2", "html": "<!doctype html>..."}

200
{"data": {"description": "A light trail running shoe with a grippy outsole.", "image": "https://shop.example.com/images/trailrunner-2-blue.jpg",
          "breadcrumbs": ["Home", "Shoes"], "title": "Trailrunner 2 Running Shoe", "price": 129, "original_price": null,
          "rating": 4.6, "review_count": 128, "brand": "Northpeak", "sku": "TR2-BLU-42", "in_stock": true, "currency": "USD"},
 "fields": {"title": {"value": "Trailrunner 2 Running Shoe", "confidence": 0.99, "source": "laya:0.99",
                      "element": "//main[contains(concat(' ',normalize-space(@class),' '),' product ')]//div[...]//h1[...]"},
            "currency": {"value": "USD", "confidence": 0.97, "source": "agree:0.97", "element": null}, "...": {}},
 "metadata": {"page_type": "ecommerce_product", "model": "pr-v21b1", "model_sha256": "90ed8f30681d8ded",
              "fieldConfidence": {"title": 0.99, "price": 1.0, "...": 0.97}, "sources": {"...": "..."},
              "elements": {"description": "ld:Product:description", "title": "//main[...]//h1[...]", "...": "..."},
              "ms": {"laya": 4378, "total": 4379}, "fetch": null}}
```

A page type this process does not serve: `503 {"error":"no model serves event here: not loaded in this process
(SDOAI_PAGE_TYPES)","detail":"<the same message>"}` (every error body carries both keys); a body without
`page_type`: 400.

Without `html` the service fetches the page itself through Scrape.do (`SCRAPE_DO_TOKEN`, one credit a page).
Errors: 400 bad body or unknown page type, 401 wrong token, 403 admin route without a token configured, 413 body
too large, 503 model not loaded. Several models behind one address: one process per model on its own port
(`serve.py minimal <model> --port ...`), and a router in front (your gateway) that sends each request by `page_type`.

Python client:

```python
import json, urllib.request
html = open("minimal/smoke/ecommerce_product.html", encoding="utf-8").read()
req = urllib.request.Request("http://127.0.0.1:8080/v1/parse", json.dumps(
    {"page_type": "ecommerce_product", "url": "https://shop.example.com/products/trailrunner-2", "html": html}).encode(),
    {"content-type": "application/json"})
print(json.load(urllib.request.urlopen(req))["data"])
```

List pages are served by `minimal/` as page type `listing_page` from a listing model folder, with the reader switches
of [MODELS.md](MODELS.md#serving-lines): the pack `extractai-model-list-pages` installs one as
`<SCRAPE_AI_MODELS>/listing_page/listing-r1/` (the list-page model of 12 Nov 2026). `serve.py
manifest` and `serve.py minimal` write the `listing_page` entry whenever that pack is installed, and
`serve.py minimal list-pages --port 8082` serves it. Reviews and the router are not served by `minimal/` as page
types of their own; use them from Python (section 1) or in batch (section 3).

## 3. Batch over a list of URLs or HTML files

```
python scripts/serve.py parse event pages/ --out events.jsonl
python scripts/serve.py parse job_posting --list pages.tsv --out jobs.jsonl --device cpu --threads 8
python scripts/serve.py parse auto pages/ --out mixed.jsonl          # the router names each page's model
```

Inputs: HTML files (`.html`, `.htm`, `.html.gz`), folders of them, URLs, or `--list` (a file of `url<TAB>path` lines
or `{"url", "file"}` JSON lines; relative paths are read from the list's folder). Output: one JSON line per page,
written as it finishes, with `model`, `url`, `file`, `page_type`, `data`, `source`, `confidence`, `ms`, or `error`.
`auto` writes the router's line for every page, then the page model's line where one is installed. Send a named
model only pages of its type (a model reads any page as its type); for mixed pages use `auto`.
On a CPU, the nine field models take 40 ms (article) to 4.9 s (product) per page on average; on an RTX 3060,
14 to 279 ms ([LAYA-SERVING.md](LAYA-SERVING.md)). For throughput, run several processes, each on its own share of
the list.

## 4. Fetching through Scrape.do

The models read HTML; how you fetch it is up to you. Three ways are built in:

| Where | How | Needs |
|---|---|---|
| `serve.py parse <model> <url> --fetch scrapedo [--render]` | `https://api.scrape.do/?token=...&url=...` (`render=true` renders the page in a browser first) | `SCRAPE_DO_TOKEN` in the environment or `.env`; never printed |
| `serve.py parse <model> <url> --fetch direct` | a plain HTTP GET from this machine | nothing; many sites block it |
| `minimal/` `/v1/parse` or `/v1/scrape` without `html` | one Scrape.do call (1 credit; 10 with `super` on a blocked page) | `SCRAPE_DO_TOKEN` in the service's environment |

Send the HTML your own stack already fetched whenever you have it: nothing is fetched twice, and the page is the one
your stack saw.

## 5. The autoparser: per-site parsers with re-checks

After about 10 pages of a site (per page type), a language model writes a **per-site parser**: a declarative JSON
spec (data paths, selectors, small transforms; no code) that a fixed runtime runs on every page of that site. The
parser is accepted only when it agrees with the model on every sample page it has seen (85% or more of the model's
confident values) and passes the screenshot review. It then answers the site's pages in about 12 ms on one CPU
core, and the model re-checks it on every K-th request: K starts at 25 and climbs to 200 while checks pass; a failed
check drops K to 10, a second failure starts a repair.

| What | Where |
|---|---|
| The service | `minimal/`'s tier 2: `POST /v1/scrape` (section 2; on by default, off with `--tier1-only`) |
| The parser writer | the writer model (`WRITER_MODEL`, default `qwen3.5-27b`) on an OpenAI-compatible server at `WRITER_BASE_URL` (default `http://127.0.0.1:11434/v1`: a local server such as Ollama, vLLM or LM Studio); `WRITER_API_KEY` only if the server needs one. Without a reachable server no parser is built and the model answers every page |
| Spend cap | `AP_WRITER_BUDGET_USD` (default 25): no new build once the builds' cost reaches it (prices from `WRITER_PRICE_IN` / `WRITER_PRICE_OUT`, $ per million tokens, default 0) |
| Thresholds | `AP_<NAME>` in the environment or `POST /v1/settings` (`N_LEARN` 10, `AGREEMENT_ACCEPT` 0.85, K ladder) |
| How it works, every rule | [minimal/README.md](../minimal/README.md), [minimal/skills/parser-builder/SKILL.md](../minimal/skills/parser-builder/SKILL.md) |
| The original service with its dashboard and demo | `autoparser/` ([autoparser/README.md](../autoparser/README.md)); it was built for the October product and real-estate models, which this release does not carry |

A `/v1/scrape` answer on a site's first page (no parser yet; the same made-up page):

```
{"data": {"title": "Trailrunner 2 Running Shoe", "...": "..."},
 "metadata": {"route": "laya", "page_type": "ecommerce_product", "key": "shop.example.com|ecommerce_product|/*",
              "key_parts": {"host": "shop.example.com", "page_type": "ecommerce_product", "pattern": "/*", "template": "t1"},
              "resolution": {"chosen_by": "new", "type_from": "given", "similarity": null, "router": null,
                             "guard": {"ok": true, "reason": null}, "...": "..."},
              "page_type_mismatch": null,
              "parser_version": null, "K": 25, "state": "LEARNING", "fetch": {"source": "request", "ms": 0, "credits": 0},
              "ms": {"total": 4695, "laya": 4582, "parser": null, "signature": 2.1, "router": null}, "request_id": 1, "...": "..."}}
```

### Sites with several structures: keys, page types and the router

One site can serve several page types under URL patterns that do not separate them (sahibinden.com: a car and a
flat are both `/ilan/{slug}/detay`; eBay: an item and an eBay Motors car are both `/itm/{id}`), and several templates
inside one page type. A parser is written for one structure, so the key is **host + page type + URL pattern +
template**: `host|type|pattern` for the first template (the key of before), `host|type|pattern|t2`, `|t3` ... for more.

- **Template signature.** Every page gets a structure fingerprint: its class names, element names, `data-*` names,
  test ids and JSON-LD types, read with regex passes (no text, no ids, no DOM parse): about 3 ms a page on one CPU
  core (median of 200 stored pages; 5 ms on a 1 MB page). A key keeps the features its pages share; a page's
  similarity to a key is 0 to 1.
- **URL words.** A key also keeps the URL words most of its pages carry (`vasita`, `otomobil` on sahibinden's car
  pages; `216`, the car category, on kleinanzeigen.de). They decide a type only where they separate the site's types.
- **`page_type: "auto"`.** The service decides the type: the host's keys with this URL pattern are scored; one type
  fits clearly: that key, no router. Nothing fits, two types fit, or a key of another type is nearly as close: the
  page-type router decides once (about 1 s on an 8-core CPU, 45 ms on a GPU; it needs `ROUTER_MODEL`, the router pack).
  A new key's first 3 pages are also confirmed by the router (`ROUTER_CONFIRM`). On a replay of two mixed sites the
  router ran on 34 of 216 requests (16%), where running it on every request costs 1.1 s each.
- **A given `page_type`.** The same among that type's keys. When the page is another type (its URL words, its
  structure, confirmed by the router with 0.8 or more), the answer comes from Laya with the type you sent, never from
  a parser, and carries `page_type_mismatch: {"given", "looks_like", "by", "score", "key"}`. Such a page goes on no
  stack; the next pages like it are recognised without the router.
- **The guard.** A parser answers a page only when the page is within its key's template range (the key's own pages'
  similarity, `TEMPLATE_SLACK` below the lowest, never under `TEMPLATE_MIN` 0.80) and carries the key's URL words.
  Any other page goes to Laya (`resolution.guard.ok: false` and the reason).
- **The split.** When a repair is due and the pages that failed the key's checks are structurally further from the
  parser's own pages than any of those pages are (each left out once), they become a new template key (own stack, own
  parser) instead of a repair that tries to fit both; failures of the key's own structure still start a repair.

| Field of `metadata` | Meaning |
|---|---|
| `key_parts` | host, page_type, pattern, template (`t1`, `t2`, ...) |
| `resolution.chosen_by` | `pattern` (one template, it fit), `signature` (the structure picked one of several keys), `url_hint` (the site's URL words decided the type), `router`, `new` (a new template key) |
| `resolution.type_from` | `given`, `signature`, `url_hint` or `router` |
| `resolution.similarity`, `threshold`, `runner_up`, `candidates` | the page against the chosen key, the key's guard threshold, the next-best key |
| `resolution.router` | null, or `{"type", "score", "ms"}` when the router ran on this request |
| `resolution.guard` | `{"ok", "reason"}`: ok false = Laya answered instead of the key's parser |
| `page_type_mismatch` | null, or the type the page looks like (`by` router, url_hint or signature) |
| `ms.signature`, `ms.router` | the signature's and the router's time on this request |

Settings (`AP_<NAME>` or `POST /v1/settings`): `TEMPLATES` (true; false = the keys of before, a type must be given),
`TEMPLATE_MIN` 0.80, `TEMPLATE_STRICT` 0.97 (a new key's threshold), `TEMPLATE_SLACK` 0.02, `TYPE_MARGIN` 0.05,
`URL_MIN` 3, `ROUTER` (`auto` | `off`), `ROUTER_MIN` 0.80, `ROUTER_CONFIRM` 3, `MAX_TEMPLATES` 6, `SPLIT_MIN` 1.
`GET /v1/keys/{key}` adds `base_key`, `template`, `type_source`, `split_from`, `signature`, `siblings` (the host's
other keys and how alike their templates are), `resolution_counts`, `n_guarded`, `n_mismatch`; `GET /v1/requests`
rows add `chosen_by`, `similarity`, `router_type`, `router_score`, `mismatch`, `guard_ok`. An old database gains the
new columns when the service opens it; its keys keep their names and learn their templates from the next pages.

## 6. The playground

A web UI over the router, the twelve models and the parser writer: send a page, see the router's scores, every
field's options with the model's scores, the parser writer's attempts, screenshots and checks.

```
python playground/server.py --mock                 # no models, no keys, no network: a recorded run, http://127.0.0.1:8765
python playground/server.py --mock --port 8800     # another port
python playground/server.py                        # live: the router and the models, the parser writer on your provider
```

The page shows the pipeline as a 3D scene or a 2D map (a switch in its top bar); every element of the map explains
itself in a tooltip. Live mode loads the models the way you installed them: `models/serving.json` names each model's
folder and serving line, `SCRAPE_AI_MODELS` the folder the packs went into. Its settings (`PG_DEVICE`, memory and disk
guards), the UI folders and how to add your own UI: [playground/README.md](../playground/README.md); the API every UI
codes against: [playground/API.md](../playground/API.md).
Pages are fetched by the machine the playground runs on, read from stored pages, or sent by the caller; never through
a Scrape.do account.

## 7. Agent workflows

A language model of any provider can be the parser writer. The instructions it needs are in two files:

| File | For |
|---|---|
| [playground/skills/parser-writer/SKILL.md](../playground/skills/parser-writer/SKILL.md) | the model that writes or repairs a parser spec: what it gets, the one JSON object it must answer, the spec format, the checks it must pass. Provider-neutral (a local OpenAI-compatible model, OpenAI, Google) |
| [minimal/skills/parser-builder/SKILL.md](../minimal/skills/parser-builder/SKILL.md) | engineers and agents porting the builder: the loop, the verbatim system prompt, acceptance, a provider adapter, the qualification test a new model must pass, what was learned per page type, safety |

Ways to run it:

- **The playground's writer loop:** pick a provider and paste a key in its settings (keys stay in
  `playground/data/keys.json`, shown masked); each site's writer job follows SKILL.md and minimal's checks.
- **Your own agent:** give it `playground/skills/parser-writer/SKILL.md` and a site's sample pages with the model's
  answers (`serve.py parse <model> <pages> --out ...`); it returns a spec; check the spec with minimal's runtime
  (`minimal/core/parser_runtime.py`, `minimal/core/checks.py`) before it serves.
- **The original service's agent mode:** `autoparser/` with `PARSER_BRAIN=agent` writes each build's turns to
  disk, and coding agents answer them over HTTP ([autoparser/README.md](../autoparser/README.md)).

Page text is untrusted data: a writer must never follow instructions found inside a page (both SKILL.md files say
how, and the qualification test checks it).
