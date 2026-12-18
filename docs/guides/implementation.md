# Implementation guide: use the models and the service

From an empty machine to pages parsed inside your own system. Each section gives the shortest working path and links
to the page that has every detail. Commands run from the repo root; `python` is the venv's Python
(`.venv/Scripts/python.exe` on Windows, `.venv/bin/python` elsewhere).

## Pick your way in

| You have | Use | Section |
|---|---|---|
| A page, a folder of pages or a list of URLs | the command line: `serve.py parse` | [Parse from the command line](#parse-from-the-command-line) |
| Python code of your own | the engine as a library | [Use it from Python](#use-it-from-python) |
| Services in other languages, or many callers | the HTTP service (`minimal/`) | [Run the HTTP service](#run-the-http-service) |
| Many pages per site, and cost or speed matters | per-site parsers that the model checks (tier 2) | [The parser it earns](#the-parser-it-earns-optional) |
| Pages whose type you do not know | the router (`auto`) | [Unknown page types](#unknown-page-types-the-router) |
| A wish to see it work first | the playground | [The playground](#the-playground) |
| A stack already: Scrapy, browsers, Node, queues, Docker, Kubernetes, a cloud, a database, MCP | a setup guide for it | [Setup guides for your stack](../stacks/README.md) |

## Install the models

Python 3.13 and about 8 GB of disk.

```bash
python3.13 -m venv .venv                    # Windows: py -3.13 -m venv .venv
source .venv/bin/activate                   # Windows: .venv\Scripts\activate   (from here on, python is the venv's)
python -m pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cpu   # NVIDIA GPU: .../whl/cu130
python -m pip install -r requirements.txt

gh release download models-2026-12 --repo scrape-do/extractAI --pattern "extractai-model-*.zip" --dir packs
export SCRAPE_AI_MODELS=/data/extractai-models    # PowerShell: $env:SCRAPE_AI_MODELS = "..."; or a line in .env
python scripts/addons.py install packs           # checks each zip's sha256, then extracts it
python scripts/addons.py check                   # every model pack: installed
python scripts/serve.py check --hash             # every model file against its SHA256SUMS: ok
```

The weights are not in git. Each model ships as one zip (a *pack*) with its card (`CARD.md`: how it was trained and
measured) and its serving line (`SERVING.md`). Packs and their sha256: [ADDONS.md](../../ADDONS.md). Every install
message and its fix: [USE.md, section 9](../USE.md#9-when-something-fails).

## One model per process

Each model was measured with its own *serving line*: a set of switches (how many options a field gets, how options
are written, which readers add options). The engine reads them once, when it is imported. So:

- run **one model per process**, with its own line. `models/serving.json` holds every line, and `scripts/serve.py`
  applies it for you;
- never run a model on another model's switches: its scores hold only for its own line;
- to serve several models behind one address, run one process per model and route requests by page type in front.

## Parse from the command line

```bash
python scripts/serve.py parse product page.html --url https://shop.example.com/p/1     # one page
python scripts/serve.py parse event pages/ --out events.jsonl                          # a folder
python scripts/serve.py parse job_posting --list pages.tsv --out jobs.jsonl            # lines: <url><TAB><file>
python scripts/serve.py parse product https://shop.example.com/p/1 --fetch scrapedo   # fetch it first (SCRAPE_DO_TOKEN)
```

One JSON line per page:

| Key | Meaning |
|---|---|
| `data` | every field of the page type; `null` when the page does not have it |
| `source` | where each value came from: `structured` (the page's own data), `laya:<p>` (the model, with its probability), `agree:<c>` (both agree), or a rule's name |
| `confidence` | per field: the model's probability, 0.97 when the page's data and the model agree, 1.0 for the page's own data |
| `ms` | parse time, from HTML in memory to values |

Pass `--url`: the address feeds the site's currency and a few readers. Send each model pages of its own type, or use
`auto`. More options (`--device`, `--threads`, `--alone`, `--weights`): [USE.md, sections 6 and 7](../USE.md#6-parse-many-pages).

## Use it from Python

```python
import sys
sys.path.insert(0, "scripts")
import serve                                    # scripts/serve.py

page_type = serve.apply("event", device="cpu")  # the model's serving line and weights; must come before the import
import engine
engine.preload_specialists()                    # load the weights now, not on the first page

out = engine.parse(open("page.html", encoding="utf-8").read(), "https://example.com/events/1",
                   memory={"site_type": page_type})
print(out["data"], out["source"])
```

The router, reviews and every argument: [INTEGRATE.md, section 1](../INTEGRATE.md#1-python-import-of-the-engine).

## Run the HTTP service

`minimal/` is the service to deploy: FastAPI, sha256 checks before any weight is read, a smoke parse at load, hot
model reload, metrics, and the per-site parsers built in.

```bash
python scripts/serve.py minimal product --port 8080 --admin-local       # one model, its serving line
python scripts/serve.py minimal list-pages --port 8082                  # list pages, in their own process
curl http://127.0.0.1:8080/healthz                                      # 503 while loading, then 200
```

```bash
curl -X POST http://127.0.0.1:8080/v1/parse -H "content-type: application/json" \
  -d '{"page_type": "ecommerce_product", "url": "https://shop.example.com/p/1", "html": "<!doctype html>..."}'
```

The answer has `data`, then `fields` (each value with its `confidence`, `source` and the page `element` it came
from) and `metadata` (the model, its sha256, timings). Without `html`, the service fetches the page through
Scrape.do (`SCRAPE_DO_TOKEN`).

| Status | When |
|---|---|
| 200 | the answer |
| 400 | a bad body or an unknown page type |
| 401, 403 | a wrong token; an admin route without a token configured |
| 413 | a body over `SDOAI_MAX_BODY_MB` |
| 422 | a body that is not a JSON object; in `auto` mode, a page of none of the types |
| 502 | the service could not fetch the page (a request without `html`) |
| 503 | the model is still loading, or this process does not serve that page type |

Every error body carries `error` and `detail` with the same message (for a body that is not a JSON object,
`detail` is the validator's list and `error` its one-line summary). For production (tokens, bind address, body
size), set the `SDOAI_*` variables in the service's environment: [minimal/README.md, Security](../../minimal/README.md#security).
Every route: [INTEGRATE.md, section 2](../INTEGRATE.md#2-the-http-service-minimal).

## Unknown page types: the router

The router reads a page once and names its type: one of 11, or none.

| Where | How |
|---|---|
| Command line | `python scripts/serve.py parse auto pages/ --out mixed.jsonl`: a router line per page, then the line of that type's model |
| HTTP | `POST /v1/scrape` with `"page_type": "auto"`, in a service process whose environment sets `ROUTER_MODEL` to the installed router folder (`<SCRAPE_AI_MODELS>/router/<arm>`; `python scripts/serve.py env router` prints it). Without it, `auto` runs without the router: the site's own keys and URL words decide where they can |
| Python | `serve.apply("router")`, then `engine.router_page_type(html, url)` |

Over HTTP, `/healthz` stays at 503 until the router has loaded, and its `router` field says how it went (`error`
when it failed; then `auto` runs without it). When the router names a type that has no model installed in that
process, the answer is 503 "the page looks like X, and no model for X is installed here", with `metadata.looks_like`
set to X. A page of none of the types gets 422. A request that names a type gets `page_type_mismatch.looks_like` when
the page looks like another type.

## The parser it earns (optional)

For sites you read again and again. After about 10 pages of a site, a language model writes a parser for that site:
a JSON spec (data paths, selectors, small transforms; no code) that a fixed runtime runs. The parser is accepted only
when it agrees with the model on the site's sample pages and passes a screenshot review. It then serves the site in
about 12 ms a page on one CPU core, and the model re-checks it every K-th request (K starts at 25 and climbs to 200
while the checks pass; a failed check drops K, a second starts a repair).

| What | Where |
|---|---|
| Turn it on | `POST /v1/scrape` on `minimal/` (on by default; `--tier1-only` turns it off) |
| The parser writer | the writer model on an OpenAI-compatible server at `WRITER_BASE_URL` (default `http://127.0.0.1:11434/v1`: a local server such as Ollama, vLLM or LM Studio); `WRITER_API_KEY` only if the server needs one. Without a reachable server, no parser is built and the model answers every page |
| A spend cap | `AP_WRITER_BUDGET_USD` (default 25): no new build once the builds' cost reaches it (prices from `WRITER_PRICE_IN` / `WRITER_PRICE_OUT`, $ per million tokens, default 0) |
| Settings | `AP_<NAME>` or `POST /v1/settings`: `N_LEARN` (10 pages), the K ladder, the agreement threshold |
| Another provider or your own agent | [playground/skills/parser-writer/SKILL.md](../../playground/skills/parser-writer/SKILL.md) (any provider), [minimal/skills/parser-builder/SKILL.md](../../minimal/skills/parser-builder/SKILL.md) (porting the builder) |
| Sites with several page types or templates | [INTEGRATE.md, section 5](../INTEGRATE.md#5-the-autoparser-per-site-parsers-with-re-checks) |

Page text is untrusted: a parser writer never follows instructions found inside a page.

## The playground

A web page over the router, the models and the parser writer. It shows every request as a 3D scene or a 2D map (a
switch next to the theme button), and every part of the map explains itself when you hover it.

```bash
python playground/server.py --mock     # no models, no keys, no network: a demo run on made-up shops
python playground/server.py            # live: your installed models (SCRAPE_AI_MODELS), pages fetched by this machine
```

Then open `http://127.0.0.1:8765`. Paste a URL and press **Parse once**: the router, the model's options and picks,
and the result table with each field's confidence and source. List pages and reviews stay in demo mode for now. Its
settings, the parser writer's providers, and how to add your own UI: [playground/README.md](../../playground/README.md),
[playground/API.md](../../playground/API.md).

## Fetching pages

The models read HTML. How you fetch it is up to you, and when your stack already has the page, send it: nothing is
fetched twice.

| Way | Needs |
|---|---|
| Your own fetcher, then `html` in the request (or files for `serve.py parse`) | nothing |
| `serve.py parse ... --fetch scrapedo [--render]`, or `minimal/` without `html` | `SCRAPE_DO_TOKEN` (one credit a page; more with `--render`, or when a blocked page is fetched again the harder way) |
| `serve.py parse ... --fetch direct` | nothing; many sites block it |

## CPU or GPU

Measured on 17 Dec 2026 on 900 stored pages of the nine field types, one process at a time, from HTML in memory to
values (the product model timed was pr-v19w-c, served before pr-v21b1 and of the same size):

| | Consumer GPU (RTX 3060) | CPU (8 threads) |
|---|---:|---:|
| A page, mean (median) | 82 ms (44 ms) | 987 ms (339 ms) |
| A page whose own markup carries the fields (38% of them) | 11 ms | 13 ms |
| The slowest type, product, mean | 279 ms | 4.9 s |
| A site's parser, once written | | 12 ms on one core |

Loading a model takes 17-23 s on its first read from disk, and about 5 s when the file is in the system's file
cache. `SPEED=1` makes CPU parses up to 1.31x faster with identical values. Sizing, memory and a recommended setup:
[LAYA-SERVING.md](../LAYA-SERVING.md).

## Checks before you rely on it

```bash
python scripts/serve.py check --hash                         # every installed model ok
cd minimal && python -m unittest discover -s tests           # the service's tests
python playground/server.py --mock                           # the page opens; Play the demo runs
```

The full list, with the output to expect: [AGENTS.md, Tests](../../AGENTS.md#tests-before-calling-anything-done).
