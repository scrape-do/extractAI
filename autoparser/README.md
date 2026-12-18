# Autoparser

Laya parses a site's first pages and fills a stack per URL pattern. The writer model writes a declarative parser from that stack.
The parser then serves the traffic, and Laya re-checks it every K-th request; K grows while the parser holds up.

```
 client ── POST /v1/scrape {url, page_type} ──▶ autoparser
                                                   │ 1 fetch: Scrape.do (live / record) or replay cache
                                                   │ 2 key = host | page_type | URL pattern  (/products/{slug})
                                                   ▼
            ┌──────────────── route by the key's state ────────────────┐
  LEARNING / BUILDING / REPAIRING            ACTIVE / DEGRADED
            │                                 │                    every K-th request
            ▼                                 ▼                           ▼
      ┌──────────┐  sample   ┌────────┐   ┌──────────┐  overlap   ┌──────────┐
      │   Laya   │──────────▶│ stack  │   │  parser  │◀──────────▶│   Laya   │
      │ (GPU, 1  │           │ per key│   │ (CPU,    │  >=.95 x3: │  check   │
      │  at once)│           └───┬────┘   │ parallel)│  K up      └──────────┘
      └──────────┘   N_LEARN     │        └────▲─────┘  <.80: K=10, DEGRADED
                     samples     ▼             │        <.50 or <.80 x2: REPAIR
                            ┌──────────┐  spec │
                            │  writer  │───────┘  validated on every stack sample
                            │  agent   │          (agreement >= 0.85)
                            └──────────┘
   respond {data, metadata{route laya|parser|both, key, parser_version, K, fieldConfidence, overlap?}}
```

## Run it

| Step | Command (from `extractAI\autoparser`) |
|---|---|
| Start | `$env:PYTHONUTF8=1; $env:PYTHONIOENCODING="utf-8"; ..\.venv\Scripts\python.exe server.py` (port 8077; Laya loads in 10-40 s) |
| Open the UI | http://127.0.0.1:8077 |
| Parse specific URLs now | http://127.0.0.1:8077/playground (each URL is a real `POST /v1/scrape`; live or replay) |
| Record pages once (credits) | UI: Mode = `record`, Start demo run · or `..\.venv\Scripts\python.exe demo_run.py --urls demo_urls.json --mode record --concurrency 4` |
| Demo (no credits) | UI: Mode = `replay`, **Reset**, **Start demo run** (95 URLs x `DEMO_ROUNDS`) |
| Show a repair | UI: **Break** on an active card (selectors point at nothing; the next request is a check) |
| Stop | `Stop-Process -Id (Get-Content data\server.pid)` |
| Tests | `..\.venv\Scripts\python.exe -m unittest discover -s tests` (116 tests) |

**Demo with the final lists:** put them in `demo_urls.json` (format below), run one `record` pass the day before
(about 1 credit per page, 10 when a page needs the super proxy), then demo in `replay`. A URL that is not in the replay
cache fails with 404 in replay mode. Each domain needs at least `N_LEARN` (10) URLs; 20-25 is better.

```json
{"ecommerce_product": {"shop.com": ["https://shop.com/products/a", "..."]},
 "real_estate_listing": {"zillow.com": ["https://www.zillow.com/homedetails/.../123_zpid/", "..."]}}
```

## API

| Method | Path | Body / answer |
|---|---|---|
| POST | `/v1/scrape` | `{url, page_type, mode?}` -> `{data, metadata{route, page_type, key, parser_version, K, state, fieldConfidence, overlap?, fetch, ms, request_id}}` |
| GET | `/v1/state` | totals, every key's card data, settings, Laya status, demo run status |
| GET | `/v1/keys/{key}` | one key: parsers (all versions with spec), last 20 comparisons, jobs, samples, recent requests |
| GET | `/v1/events` | SSE stream of every step (`request`, `fetch.done`, `route`, `laya.done`, `parser.done`, `sample`, `check`, `writer.*`, `parser.activated`, `state.changed`, `k.changed`, ...) |
| POST | `/v1/reset` | drop parsers, stacks, counters (keeps settings, replay cache, writer ledger) |
| GET / POST | `/v1/settings` | `{NAME: value}` changes settings (saved to `data/settings.json`); `{"reset": true}` = defaults |
| POST | `/v1/demo/start`, `/v1/demo/stop` | the UI's Start/Stop (same code as `demo_run.py`) |
| POST | `/v1/keys/{key}/break` | demo control: corrupt the active parser, `{check_next: true}` |

`page_type`: `ecommerce_product` or `real_estate_listing`. Fields per type: `ai/fields.py` FIELDS.

## Routing rules

| State | Served by | Leaves when |
|---|---|---|
| LEARNING | Laya; sample on the stack | stack >= `N_LEARN` -> writer job (create) -> BUILDING |
| BUILDING | Laya; sample on the stack | spec validated -> ACTIVE (K = `K_START` 25); rejected -> LEARNING, retry after `N_LEARN` new samples |
| ACTIVE | parser; every K-th request also Laya ("both") | check < `OVERLAP_LOW` -> DEGRADED, K = 10 |
| DEGRADED | parser, checks every 10 | check >= `OVERLAP_HIGH` -> ACTIVE; < `OVERLAP_BREAK` once or < `OVERLAP_LOW` twice in a row -> REPAIRING |
| REPAIRING | Laya; sample on the stack | writer repair job (latest samples + old spec + failing checks) validated -> ACTIVE, K = `K_AFTER_REPAIR` 10 |
| LAYA_ONLY | Laya | never (`MAX_JOBS_PER_KEY` used, or writer budget reached) |

**K ladder:** 10 -> 25 -> 50 -> 100 -> 200. Three checks >= 0.95 in a row move K one rung up; a check < 0.80 drops it
to 10. A check between 0.80 and 0.95 resets both streaks.

**Overlap** (a check) = agreed / union of fields either side filled, per field `eval.same`. **Agreement** (accepting a
spec) = parser values equal to Laya's confident values (confidence >= 0.5) over every stack sample.

Defaults narrow both to what Laya is sure of (the stand-in model is confident but inconsistent on some fields; the
spec's literal rules are one setting away):

| Rule | Default | Spec-literal setting | Effect on the 62 stored checks of run 2 |
|---|---|---|---|
| fields judged in a check | the parser's own fields (`OVERLAP_SCOPE=parser`) | `all` | |
| Laya values judged | confidence >= 0.8 (`OVERLAP_MIN_CONF`) | `0` | |
| field Laya left empty | not judged (`OVERLAP_LAYA_EMPTY=skip`) | `count` | |
| checks < 0.80 (degrade) / < 0.50 (repair) | **5 / 1** with the defaults | | **12 / 3** with 0.5 + count |
| spec acceptance | agreement on the parser's fields + coverage >= 0.5 (`AGREEMENT_SCOPE=covered`) | `all` | allbirds gets no parser with `all` |

A broken parser still fails a check at once: it is empty where Laya is sure. `tools/check_variants.py` re-scores the
stored checks under every variant.

## Settings

All in the UI's Settings panel; env `AP_<NAME>` or `POST /v1/settings`.

| Name | Default | Meaning |
|---|---|---|
| `N_LEARN` | 10 | samples before the writer builds a parser |
| `AGREEMENT_ACCEPT` | 0.85 | agreement needed to accept a spec |
| `AGREEMENT_SCOPE` | covered | `covered`: judged on the fields the parser includes, with `COVERAGE_MIN`; `all`: every field (spec's literal rule) |
| `COVERAGE_MIN` | 0.5 | share of Laya's confident values the parser's fields must hold |
| `LAYA_CONFIDENT` | 0.5 | Laya confidence that makes a value "confident" |
| `OVERLAP_SCOPE` | parser | `parser`: checks on the parser's fields; `all`: every field |
| `OVERLAP_MIN_CONF` | 0.8 | Laya values under this confidence are left out of a check (0 = all) |
| `OVERLAP_LAYA_EMPTY` | skip | a field Laya left empty: `skip` (not judged) or `count` (a disagreement, spec) |
| `OVERLAP_HIGH` / `OVERLAP_LOW` / `OVERLAP_BREAK` | 0.95 / 0.80 / 0.50 | good check / degrade / repair at once |
| `GOOD_STREAK_UP` / `BAD_STREAK_REPAIR` | 3 / 2 | checks in a row to move K up / to repair |
| `K_START` / `K_AFTER_REPAIR` / `K_LADDER` | 25 / 10 / [10,25,50,100,200] | K values |
| `MAX_JOBS_PER_KEY` | 4 | writer jobs per key, then LAYA_ONLY |
| `WRITER_MODEL` / `WRITER_EFFORT` / `WRITER_MAX_TOKENS` | qwen3.5-27b / high / 32000 | the writer model, on the OpenAI-compatible server at env `WRITER_BASE_URL` (default `http://127.0.0.1:11434/v1`); `WRITER_API_KEY` only if it needs one |
| `WRITER_HTML_SAMPLES` / `WRITER_HTML_CHARS` | 5 / 30000 | samples shown as reduced HTML (all are validated) / cap per sample |
| `WRITER_RETRY_LOW_OVERLAP` | true | also retry an accepted spec whose overlap on the samples is < 0.95 |
| `WRITER_BUDGET_USD` | 25 | no new writer job once the spend since the last reset reaches this (all-time spend: `data/writer_ledger.jsonl`; prices from `WRITER_PRICE_IN` / `WRITER_PRICE_OUT`, $ per million tokens, default 0) |
| `MODE` | replay | `live`, `record` (live + save to cache), `replay` (cache only) |
| `SCRAPEDO_ESCALATE` / `SCRAPEDO_PARAMS` | true / {} | retry a blocked page with `super=true` / extra params, e.g. `{"geoCode": "us"}` |
| `USE_MARKUP` | false | let Laya read the page's own JSON-LD/meta |
| `STORE_HTML` | false | gzip every sample's HTML to `data/html/` |
| `DEMO_URLS` / `DEMO_CONCURRENCY` / `DEMO_ROUNDS` / `DEMO_DELAY_MS` | demo_urls.json / 4 / 20 / 150 | the UI's demo run |

## Parser spec

Declarative JSON, no code executed. Runtime (`core/parser_runtime.py`, lxml): per field, `xpath` list then `css` list;
the first selector with a non-empty value wins; value = `attr` or the element's text; `regex` keeps group 1; then the
same per-kind cleaners Laya's candidates use (`candidates._clean_value`), so the two outputs compare like for like.

```json
{"key": "zillow.com|real_estate_listing|/homedetails/{slug}/{id}", "version": 1, "page_type": "real_estate_listing",
 "fields": {"price": {"xpath": ["//span[@data-testid='price']"], "css": [], "attr": null, "regex": null,
                      "kind": "price", "bool_mode": null},
            "title": {"xpath": ["//h1"], "css": [], "attr": null, "regex": null, "kind": "title", "bool_mode": null}},
 "created_by": "writer", "model": "qwen3.5-27b", "reason": "create", "agreement": 1.0, "coverage": 1.0,
 "validated_on": 10, "validated_requests": [41, 45, "..."], "field_rates": {"price": [10, 10]}, "notes": "..."}
```

| Rule key | Values |
|---|---|
| `xpath`, `css` | lists of selectors, tried in order |
| `attr` | null (text) or an attribute: `content`, `href`, `src`, `aria-label`, ... |
| `regex` | null or a pattern; group 1 (or the whole match) |
| `kind` | `title price currency bool rating count org code text image breadcrumbs beds baths area address` |
| `bool_mode` | bool fields: `exists` (true when the selector matches) or `match` (true when `regex` matches the text) |

Post-processing as in the engine: a price's currency symbol fills `currency`; an old price not above the price is dropped.

## Storage (SQLite `data/autoparser.db`)

| Table | Columns |
|---|---|
| keys | key, host, page_type, pattern, state, k, n_requests, n_since_check, parser_version, good_streak, bad_streak, n_laya, n_parser, n_checks, jobs, samples_seen, retry_at, last_overlap, note |
| requests | id, ts, key, url, route, fetch_ms, laya_ms, parser_ms, total_ms, status, fetch_source, credits, parser_version, k, error |
| outputs | request_id, source (laya / parser), data json, confidence json |
| parsers | key, version, spec json, reason, agreement, created_ts, writer_tokens_in, writer_tokens_out, cost_usd, active |
| comparisons | request_id, key, overlap, per_field json, parser_version, ts |
| samples | key, request_id, url, html_path (gzip under `data/html/` when `STORE_HTML`, else null) |
| jobs | id, key, reason, status, n_samples, attempts, agreement, coverage, version, model, tokens in/out, cache read/write, cost_usd, attempt_log json, error |

Files beside it: `cache/` (replay HTML + `index.jsonl`), `events.jsonl` (every event), `writer_ledger.jsonl` (every writer
call, never reset), `credits.json` (Scrape.do credits used), `settings.json`, `server.pid`.

## The writer model

| Item | Value |
|---|---|
| Call | `POST {WRITER_BASE_URL}/chat/completions` (an OpenAI-compatible server), model `WRITER_MODEL` (default `qwen3.5-27b`), structured output (the JSON schema per page type as `response_format`) |
| Input | per sample: URL, Laya's values + confidences + Laya's element xpaths; 5 of 10 samples as reduced HTML (scripts/styles/svg/comments out, attributes trimmed, windows around Laya's values, 30k chars max) |
| Validation | spec run on every stack sample; accept at agreement >= 0.85 and coverage >= 0.5; one retry with the disagreements fed back |
| Caching | breakpoint 1: system prompt (same for every job); breakpoint 2: the samples block (re-read by the retry) |

**Tokens and time per writer job** (21 jobs measured on 24 Oct: 12 create, 9 repair, 4 domains):

| Job | Tokens in (mostly cache write) | Tokens out (incl. thinking) | Time |
|---|---|---|---|
| create | 33k-61k | 0.7k-5k | 18-56 s |
| repair | 25-55k | 1k-5k | 12-54 s |
| the retry call inside a job (reads the cached samples) | +40-50k cache read | +0.5-1.3k | +5-12 s |

`WRITER_BUDGET_USD` (spend since the last reset, default 25) stops new jobs at the limit.

## Porting notes (Scrape.do backend)

| Piece | Port as | Notes |
|---|---|---|
| URL key | pure function (`core/urlkey.py`, 40 lines) | rules in its docstring; unit tests are the contract |
| State machine | pure functions (`core/routing.py`) | no I/O; 20 unit tests cover routing, ladder, jobs |
| Parser runtime | any lxml/XPath engine | XPath 1.0 + CSS; port `_clean_value` per kind or call a shared cleaner service |
| Overlap / agreement | `core/overlap.py` | needs `eval.same` semantics (numbers within 1%, dates same day, substring for text) |
| Tables | SQL as listed | `keys` row is the only hot row per request |
| Writer job | async worker / queue | input + output are JSON; the prompt is `core/writer.py` SYSTEM |
| Laya | keep as a service | the only GPU part; one call per learning/check request |
| Events | log / queue topic | UI only |

## Files

| Path | What |
|---|---|
| `server.py` | FastAPI app, UI static files, SSE |
| `core/` | settings, secrets_env, urlkey, fetcher, laya, parser_runtime, overlap, routing, store, events, writer, htmlreduce, service |
| `ui/` | index.html, style.css, app.js (no build step) |
| `demo_run.py`, `demo_urls.json` | demo driver + test lists (allbirds, brooklinen, ikea: 25 each; zillow: 20) |
| `tools/` | collect_urls (sitemaps), writer_try (offline job + scoring), screenshots (Playwright), evidence |
| `tests/` | unit tests: routing + K ladder, parser runtime + overlap, URL key |
| `docs/screens/`, `docs/evidence/` | UI screenshots and run evidence |

## Evidence (24 Oct)

| Run | What | Result | Files |
|---|---|---|---|
| 1 record + replay + break | 95 URLs live through Scrape.do (record), then 1,900 replay requests, then Break on brooklinen | 4 parsers built (agreement 0.90-1.00), K 25 -> 100/200, Laya calls saved 94%, break -> check 0.00 -> repair v2 in 12 s | `docs/evidence/run1-*`, `docs/screens/run1/` |
| 2 reset + replay | the demo flow from the UI, older overlap rules (0.5, empty counts) | 9 jobs, 5 noise repairs on allbirds/IKEA, Laya calls saved 80% | `docs/evidence/run2-*`, `docs/screens/run2/` |
| 3 reset + replay (final rules) | the demo flow from the UI + Break on zillow | 4 creates + 1 repair (the forced one), K up to 100, Laya calls saved 85%, parser p50 38 ms vs Laya p50 1.1 s | `docs/evidence/run3-final-*`, `docs/screens/*.png` |
| 4 restart + break | server restart (stacks empty), Break on brooklinen | repair waited for 10 fresh Laya samples, then v2 in 17 s | `data/events.jsonl` |

Screenshots (1600 x 1000, real Chromium via Playwright): `docs/screens/learning.png`, `building.png`, `active.png`,
`repairing.png`.

## Known limits

- The stand-in Laya (`laya-ml-r5b`) is confident but inconsistent on some fields (allbirds sku, IKEA review count), so
  parsers there cover 2-6 fields. The specialists should raise coverage; nothing else changes when they arrive
  (`LAYA_MODEL_DIRS`).
- Sample HTML lives in memory unless `STORE_HTML` is on: after a restart a key in LEARNING refills its stack first.
- One Laya call at a time (one GPU): learning traffic is ~0.3-0.8 s per page in replay; parser traffic ~30 ms.
