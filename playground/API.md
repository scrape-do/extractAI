# Laya playground API (backend contract)

The UIs code against this. Fields may be added later; none is renamed. Everything is JSON over
`http://127.0.0.1:8765`, CORS is not needed (the UIs are served by the same server).

```
python playground/server.py --mock          # no models, no keys, no network: an example run on three made-up shops
python playground/server.py                 # live: the router and the 12 models, the parser writer on your provider
python playground/server.py --port 8766     # another port
python playground/server.py --mock --ui acme  # / opens an added UI folder, playground/ui/acme/
```

Pages: every folder `playground/ui/<name>/` with an `index.html` is served at `/<name>/` and at `/ui/<name>/` (its own
files under it, sent with `Cache-Control: no-cache`). `/` opens the default UI: the first of env `PLAYGROUND_UI` or
`PG_UI` (or `--ui`), the one-line file `playground/ui/DEFAULT`, a folder whose `ui.json` says `"default": true`, else
`REPO_DEFAULT` in `core/uis.py`, the repo's page `play`. The repo's page is served at `/` itself (also at `/play/`);
another default is a 307 to `/<name>/` that keeps the query. The page shows a 3D scene or a 2D map (`?view=3d`,
`?view=2d`; `?theme=dark` or `light` for one visit); its common files are at `/shared/` and `/_shared/`. `/ui/` is a
307 to `/`; the list of UI folders is `GET /pg/uis`. The addresses of the designs before 18 Dec are 307s that keep
the query: `/v1/` to `/?view=2d`, `/v3/` to `/?view=3d`, `/v2/` to `/`. How to add a UI: README.md, "Add your own UI
or brand". (Until 17 Dec the pages were `/a/`, `/b/`, `/c/` and `/brand/`; those folders left the repo.)

**Live mode** loads the models the way an outside team installs them. `models/serving.json` (read through
`scripts/serve.py`) names each model's folder, pack, sha256 and serving line; `SCRAPE_AI_MODELS` names the folder the
packs were installed into (the environment, else the repo's `.env`; docs/USE.md and ADDONS.md). There is no built-in
folder.

```
$env:SCRAPE_AI_MODELS = "$HOME\extractai-models"       # bash: export SCRAPE_AI_MODELS=...; or a line in .env
python scripts/addons.py install packs                 # once: every pack zip in that folder (ADDONS.md)
python playground/server.py                            # live
```

On a machine whose GPU is shared, start the server through the guard (one GPU job at a time):

```
.venv\Scripts\python.exe listing\guard.py gpu-run playground -- .venv\Scripts\python.exe playground\server.py
```

| Env | Default | What |
|---|---|---|
| `SCRAPE_AI_MODELS` | none (the repo's `.env` if it has the line) | the folder the model packs went into; each model sits in the folder its serving.json line names, with `SHA256SUMS` (checked before a load) |
| `PG_MODELS_ROOT` | none | the same, for the playground alone; wins over `SCRAPE_AI_MODELS` |
| `PG_MAX_MODELS` | 3 | models in memory at once (the router counts); the least recently used goes out first |
| `PG_MAX_RSS_MB` | 3800 | a load that would pass this unloads first |
| `PG_DISK_GUARD` | none | e.g. `D:=6`: no model loads while D: has less than 6 GB free (where the page file grows); a 503 says so |
| `PG_DEVICE` | `auto` | `cpu` to keep the GPU free (about 4 s per page instead of 0.3 s) |
| `PG_DATA_DIR` | `playground/data` | config, keys, minimal's database, events and the switch cache; give a second server its own |
| `PG_REPLAY_DIR` | `autoparser/data/cache` | the stored pages that `fetch.mode: "replay"` reads (`<sha1 of the URL>.html.gz`) |

Each model parses under its own serving line (its `env` on top of `common_env`), as `scripts/serve.py` would run it
alone: the server measures once, in a child process, which engine settings that line changes (cached per serving.json
and engine version in `<PG_DATA_DIR>/switches/`) and applies them around each parse, one parse at a time. Models load
on first use (router about 10 s, a page model about 15 s), `/pg/parse` then answers in about 0.3 s on the GPU.

Mock mode only, for now: `listing_page` (it has a pack, but the playground does not call minimal's listing engine yet)
and `reviews` (it has a pack, but minimal's service does not call the reviews reader yet). For those, and for any model
not installed, `/pg/models` says `"state": "not live"` with the reason in `"note"`, `/pg/health` lists them under
`live.not_live`, and a live parse answers 501 with the reason. Pages are fetched by this machine (plain HTTP,
`fetch.mode: "live"`), from the stored pages (`"replay"`), or sent by the caller (`"html"`); never through our
Scrape.do account.

Tests: `.venv\Scripts\python.exe -m pytest playground\tests -q` (mock and live endpoints with stub models, the
provider adapters against recorded answers, keys never in a response, event or file; no network, no paid call).

## Conventions

- **Errors:** a non-2xx status with `{"detail": "<one sentence>"}` (400 bad input, 404 unknown, 409 busy, 503 not
  ready). Show `detail` as it is.
- **Keys** never appear in any response, event or log: only masks like `"sk-a...9xQ"`.
- **Mock mode** answers every endpoint; responses carry `"mock": true` where the answer is recorded, not computed,
  and `"simulated": true` where it stands in for work that did not happen (Test connection, Parse once). It plays one
  of two fixtures: `generic` (the default: three made-up shops, built by `fixtures/make_generic.py` from the other one)
  or `real` (`fixtures/run_demo.jsonl` and `parse_samples.json`: a run assembled by `fixtures/build_fixtures.py` from
  stored pages of three real shops). Pick with env `PG_FIXTURE=generic|real`, or `"fixture"` in the default UI's
  `ui.json`. Both are illustrative: the router scores, option scores and the repair are assembled, not measured.
- **Times** (`t`) are Unix seconds (float). Durations are `*_ms` (integers).
- **Page types** (model ids): `ecommerce_product`, `real_estate_listing`, `listing_page`, `news_article`,
  `job_posting`, `vehicle_listing`, `hotel_or_travel`, `local_business`, `reviews`, `event`, `discussion`; the router
  is `router`. Router classes (the keys of `router.scores`) are the same names except `list_page` (= `listing_page`)
  and `none` (not one of the 11 types).
- **Site key:** `host|page_type|pattern`, e.g. `homeware.example|ecommerce_product|/*`. One per site and page type.
- **Site states:** `LEARNING` (Laya answers, the stack fills), `BUILDING` (the writer works; Laya still answers),
  `ACTIVE` (the parser answers; Laya re-checks every K-th request), `DEGRADED` (a check failed; K at the bottom rung),
  `REPAIRING` (the writer repairs), `LAYA_ONLY` (no parser could be built; Laya keeps answering).
- **Routes:** `laya` (the model read the page), `parser` (the site's parser read it), `both` (a check: both read it
  and were compared).

## Endpoints

### GET `/pg/health`

```json
{"ready": true, "mock": true, "models_loaded": [], "device": "none (mock)", "version": "0.1.0",
 "fixtures": ["run_generic.jsonl"]}
```
Both modes add `"live"`: what live mode needs and whether this machine has it, without folder paths:

```json
"live": {"models_folder": "set", "ready": ["ecommerce_product", "news_article", "router"],
         "not_live": {"listing_page": "no pack yet: the model is still being improved (models/serving.json), so mock mode only"},
         "problems": [], "how": "Install the model packs (ADDONS.md), set SCRAPE_AI_MODELS to their folder, then start playground/server.py without --mock."}
```
Live also adds `"loading": ["ecommerce_product"]`, `"memory_mb": 1830`, `"max_loaded": 3` and `"note"` (one sentence
for a banner: why a model cannot load right now, else the first problem, else which models stay in mock mode).
`ready` is true when the server answers; a model loads on first use.

### GET `/pg/models`

```json
[{"id": "ecommerce_product", "name": "Product", "kind": "page_type",
  "fields": ["title", "price", "original_price", "currency", "in_stock", "rating", "review_count", "brand", "sku",
             "description", "image", "breadcrumbs"], "enabled": true, "loaded": false},
 {"id": "router", "name": "Page-type router", "kind": "router", "fields": ["page_type"], "enabled": true,
  "loaded": false}]
```
12 entries. Live adds `"weights"` (the model's folder under `SCRAPE_AI_MODELS`, e.g. `"ecommerce_product/pr-v21b1"`),
`"pack"` (the pack name, `null` when there is none yet), `"serving"` (its id in models/serving.json), `"installed"`,
`"state"` (`"not loaded"`, `"loading"`, `"ready"`, `"error"`, or `"not live"`) and, when there is something to say,
`"note"` (why it is not live).

### GET `/pg/config`

```json
{"router": {"enabled": true},
 "models": {"ecommerce_product": true, "real_estate_listing": true, "listing_page": true, "news_article": true,
            "job_posting": true, "vehicle_listing": true, "hotel_or_travel": true, "local_business": true,
            "reviews": true, "event": true, "discussion": true, "router": true},
 "use_markup": true,
 "fetch": {"mode": "live"},
 "autoparser": {"n_learn": 10, "k_start": 25, "k_ladder": [10, 25, 50, 100, 200],
                "double_check": {"enabled": false, "at_request": null, "method": "both"},
                "screenshots": {"enabled": true, "pages": 3}},
 "llm": {"provider": "local",
         "models": {"openai": "gpt-6.3-astra", "google": "gemini-4-carbon", "local": "qwen3.5-27b"},
         "base_url": "http://127.0.0.1:11434/v1", "effort": "high", "max_output_tokens": 32000,
         "local_thinking": false, "max_images": 2,
         "keys": {"openai": "sk-p...x9Q", "google": null, "local": null}},
 "replay": {"speed": 1.0, "loop": false}}
```
- `fetch.mode`: `live` (this machine fetches the page with a plain HTTP GET), `replay` (stored pages only; in mock mode
  the recorded run), `html` (the caller sends the page's HTML).
- `double_check.at_request`: the request number of a site at which one extra check runs (`null` = every K-th request
  only); `method`: `laya` (Laya re-reads the page), `backend` (the site's public JSON endpoint referees), `both`.
- `llm.base_url` is used by the `local` provider (any OpenAI-compatible server: Ollama `http://127.0.0.1:11434/v1`,
  LM Studio `http://127.0.0.1:1234/v1`, vLLM `http://127.0.0.1:8000/v1`).
- `replay.speed`: 1 = the recorded pace (about 105 s for the demo run), 2 = twice as fast.

### POST `/pg/config`

Any part of the config; it is merged and the whole config comes back (same shape as GET). `{"reset": true}` restores
the defaults. `llm.keys` is ignored here (use `/pg/keys`). A bad value is a 400 naming the field:

```json
{"autoparser": {"n_learn": 5, "k_ladder": [5, 10, 25]}, "router": {"enabled": false}}
-> 200 {...whole config...}
{"autoparser": {"k_ladder": [10, 5]}}
-> 400 {"detail": "autoparser.k_ladder must be a rising list of whole numbers"}
```

### POST `/pg/keys`, DELETE `/pg/keys/{provider}`

```json
POST {"provider": "openai", "key": "sk-proj-..."}   -> {"provider": "openai", "masked": "sk-p...x9Q"}
DELETE /pg/keys/openai                             -> {"provider": "openai", "masked": null}
```
Stored in `playground/data/keys.json` on this machine only (gitignored). Never echoed, never logged; only the chosen
provider receives its key, only when the parser writer or the test button calls it. `local` takes an optional key
(vLLM `--api-key`).

### POST `/pg/llm/test`

One tiny call to the provider (its free model-list call), only when the user clicks.

```json
POST {"provider": "local"}   (optional "model", and for local "base_url")
-> {"ok": true, "provider": "local", "model": "qwen3.5-27b", "latency_ms": 412, "error": null,
    "model_listed": true}
-> {"ok": false, "provider": "google", "model": "gemini-4-carbon", "latency_ms": 233,
    "error": "the key was refused (401): check it in Google AI Studio"}
```
Mock mode makes no call: `{"ok": true, "provider": "local", "model": "qwen3.5-27b", "latency_ms": 412,
"error": null, "mock": true, "simulated": true, "note": "demo: no call made"}` when a key is stored (or the provider is
local), else `ok: false` with `"error": "no google key stored (POST /pg/keys)"`. **`simulated: true` means nothing was
called: show "demo: no call made", never the latency as a real result.** Live answers carry `"simulated": false`.

### POST `/pg/parse`

One page, synchronous: `{url, html?, page_type?: "auto" | <model id>}`. `auto` asks the router (when it is on);
with the router off, or a page type given, that type's model reads the page.

```json
{
 "request_id": "mock-510502814",
 "url": "https://rentals.example/r/3001",
 "key": "rentals.example|real_estate_listing|/*",
 "page_type": "real_estate_listing",
 "router": {
  "used": true,
  "pick": "real_estate_listing",
  "confidence": 0.991,
  "scores": {
   "ecommerce_product": 0.001,
   "real_estate_listing": 0.991,
   "list_page": 0.002,
   "news_article": 0.0008,
   "job_posting": 0.0007,
   "vehicle_listing": 0.0004,
   "hotel_or_travel": 0.0006,
   "local_business": 0.0016,
   "reviews": 0.0003,
   "event": 0.0004,
   "discussion": 0.0009,
   "none": 0.0003
  }
 },
 "model": {
  "id": "real_estate_listing",
  "name": "Real-estate listing"
 },
 "fields": [
  {
   "name": "title",
   "value": "#125: Riverside",
   "confidence": 1.0,
   "source": "laya",
   "options": [
    {
     "value": "#125: Riverside",
     "score": 0.962
    },
    {
     "value": "1195 sq. ft Furnished Apartment for Rent in Riverside,…",
     "score": 0.0228
    },
    {
     "value": "Rentals Example",
     "score": 0.0106
    },
    {
     "value": "Loading...",
     "score": 0.0046
    }
   ]
  },
  {
   "name": "bedrooms",
   "value": 4,
   "confidence": 1.0,
   "source": "laya",
   "options": [
    {
     "value": 4,
     "score": 0.962
    },
    {
     "value": "1195",
     "score": 0.0228
    },
    {
     "value": "4",
     "score": 0.0106
    },
    {
     "value": "03",
     "score": 0.0046
    }
   ]
  },
  "... one entry per field of the model"
 ],
 "route": "laya",
 "timings_ms": {
  "fetch": 2558,
  "router": 31,
  "laya": 80,
  "parser": null,
  "total": 2669
 },
 "mock": true,
 "url_requested": "https://rentals.example/x",
 "notes": [
  "mock mode: an illustrative answer on a made-up shop (fixtures/parse_samples_generic.json)"
 ]
}
```
- `fields[]`: one per field of the model, in the model's order. `value` may be null (the page shows none).
  `confidence` 0-1 or null. `source`: `laya` (the model's pick), `markup` (the page's own JSON-LD or meta, when
  `use_markup` is on and it agrees), `parser` (a site parser answered), null (empty).
- `options[]`: what the model was offered for the field, best first, `score` 0-1; the first option is the pick unless
  `source` is `markup`.
- `router.used` false: `scores` is `{}` and `note` says why (router off or a page type was given).
- `route`: `laya` here (a single parse never builds a parser; `/pg/run` does).
- Mock: `"mock": true` and `"simulated": true`, the stored answer for the URL, its host or its page type (the URL
  you sent is in `url_requested`; `url` is the stored page's).

### POST `/pg/run`, POST `/pg/run/stop`

```json
POST /pg/run {"urls": ["https://shop.example/p/1", "https://shop.example/p/2"], "page_type": "auto", "repeat": 3}
-> {"run_id": "run-152645-9e29", "mock": false, "requests": 6}
POST /pg/run/stop -> {"stopped": true}
```
The requests go one by one through the autoparser path (router, Laya, stack, writer, checks, K). Progress arrives on
`/pg/events`. Mock mode plays the recorded run whatever the URLs (`"mock": true`, `"requests": 42`; optional
`"speed": 2`, `"loop": true`). A second run while one is going: 409.

### GET `/pg/state`

```json
{
 "counters": {
  "requests": 42,
  "laya": 27,
  "parser": 21,
  "both": 6,
  "saved_pct": 35.7,
  "jobs": 4,
  "jobs_ok": 4,
  "cost_usd": 1.2763,
  "checks": 6,
  "repairs": 1,
  "errors": 0
 },
 "sites": [
  {
   "key": "homeware.example|ecommerce_product|/*",
   "host": "homeware.example",
   "page_type": "ecommerce_product",
   "state": "ACTIVE",
   "n": 17,
   "stack": 9,
   "n_learn": 6,
   "k": 10,
   "overlap": [
    1.0,
    1.0
   ],
   "laya_n": 9,
   "parser_n": 10,
   "checks_n": 2,
   "parser_version": 1,
   "job": null,
   "last_url": "https://homeware.example/p/1002",
   "cost_usd": 0.2156,
   "fields": [
    "title",
    "price",
    "original_price",
    "..."
   ],
   "note": ""
  }
 ],
 "running": false,
 "run_id": "run-152815-67c0",
 "mock": true
}
```
- `saved_pct`: share of requests the parser answered alone (no Laya call).
- `sites[].overlap`: the last checks' agreement, oldest first (0-1). `stack`: samples held. `n`: requests so far.
- `cost_usd`: what the parser writer spent (from the provider's reported tokens and its price).

### GET `/pg/uis` (added 17 Dec)

The UI folders and the default: `{"default": "play" | "<name>" | null, "why": "<how it was picked>", "uis": [{"name",
"title", "description", "url", "default"}]}` (`null`: nothing matched, for example `PLAYGROUND_UI` names no folder;
`/` then serves the repo's page).

### GET `/pg/skill` (added 17 Dec)

The parser writer's instructions: `{"name": "parser-writer", "path": "playground/skills/parser-writer/SKILL.md",
"text": "<the file>"}` (read-only; edit the file to change them).

### GET `/pg/shots/{group}/{name}`

A screenshot: `group` is `demo` (the fixtures' drawn page cards, `.svg`, and the real fixture's `.png`) or `live` (the
live mode's outlined screenshots). `.png`, `.jpg`, `.webp`, `.svg`.

### POST `/pg/reset`

Drops parsers, stacks, counters and the event backlog -> `{"ok": true}` (and a `run.reset` event).

### GET `/pg/events` (SSE)

`EventSource("/pg/events")`. One JSON per `data:` line; an `id:` line carries `seq`. Reconnect with
`/pg/events?since=<last seq>` to get what was missed (the last 1,000 events are kept). A `: ping` comment every 15 s.
`GET /pg/events/recent?n=200` returns the backlog as a JSON list (for a page that opens mid-run).

Every event: `{seq, t, type, run_id, request_id, key, data}`. `request_id` is set on the events of one request
(`run_id:rNNN`), null on site-level events (writer, parser, K). `key` is the site key (null on run-level events).
Unknown types may appear later: ignore them.

Live mode adds: `route` (minimal's routing decision: `route`, `k`, `version`, `state`), `state.change` (`frm`, `to`,
`why`), `writer.call.start` / `writer.call` (one model call of the writer: `phase` write or review, `provider`,
`model`, `secs`, `tokens_in`, `tokens_out`, `cost_usd`), `model.loading` / `model.loaded` / `model.unloaded`
(`model`, `load_s`, `rss_mb`), `parser.rollback`. In live mode `request.start` carries no `key` (the router has not
decided yet): `result` and the events after it carry it.

Order for one request: `request.start` -> `fetch.done` -> `router.scores` -> (`model.options` -> `model.pick`, when
Laya reads the page) -> (`laya.check`, on a check request) -> `result` -> `stack.update`. Site-level events
(`writer.*`, `check.result`, `shot.ready`, `parser.active`, `k.change`, `repair.start`) come between requests, as they
happen. Added types: `run.start`, `run.done`, `run.stopped`, `run.reset`, `error`.

| type | when | data |
|---|---|---|
| `run.start` | a run begins | `urls`, `sites`, `requests`, `page_type`, `config` |
| `request.start` | a request begins | `url`, `host`, `n` (request number on this site), `page_type` (asked) |
| `fetch.done` | the page is in | `source` (`live`, `replay`, `request`), `ms`, `bytes`, `level` |
| `router.scores` | the router decided | `used`, `pick`, `page_type` (the model that reads it), `confidence`, `scores`, `ms` |
| `model.options` | Laya was offered options | `model`, `name`, `fields: [{name, options: [{value, score}]}]` |
| `model.pick` | Laya picked | `model`, `ms`, `fields: [{name, value, confidence, source}]` |
| `result` | the answer went out | `route`, `version`, `data`, `confidence`, `source`, `ms`, `state`, `k` |
| `stack.update` | a sample joined the stack | `n`, `n_learn`, `state` |
| `writer.start` | the writer starts | `reason` (`create`, `repair`), `samples`, `provider`, `model`, `skill`, `version`, `state` |
| `writer.attempt` | one spec version was checked | `attempt`, `fields`, `agreement`, `coverage`, `checked`, `ok`, `tokens_in`, `tokens_out`, `cost_usd`, `why` |
| `check.result` | a check of the new parser | `check` (`samples`, `screenshots`, `backend`), `ok` (true, false, null = not run) + its numbers |
| `shot.ready` | a screenshot is ready | `url` (PNG under `/pg/shots/`), `page_url`, `letter`, `outlined`, `attempt` |
| `writer.done` | the job ended | `ok`, `reason`, `version`, `attempts`, `agreement`, `cost_usd`, `secs`, `fields`, `validated_on`, `error` |
| `parser.active` | a parser version serves the site | `version`, `k`, `fields`, `sources` (per field, the parser's sources), `validated_on`, `reason` |
| `laya.check` | Laya re-read a parser page | `overlap`, `k`, `version`, `bad`, `per_field: {name: {parser, laya, ok}}`, `state` |
| `k.change` | K moved | `frm`, `to`, `why` |
| `repair.start` | a check failed hard | `overlap`, `version`, `bad` |
| `run.done` | the run ended | `requests`, `laya`, `parser`, `saved_pct` |
| `error` | something failed | `stage` (`fetch`, `router`, `laya`, `parser`, `writer`), `message` |

## Event examples (from the recorded run, long values cut)

### `run.start`

```json
{
 "seq": 100,
 "t": 1797510415.636,
 "type": "run.start",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": null,
 "data": {
  "urls": [
   "https://homeware.example/p/1001",
   "https://jewelry.example/p/2001",
   "https://rentals.example/r/3001",
   "... 39 more"
  ],
  "sites": [
   "homeware.example",
   "jewelry.example",
   "rentals.example"
  ],
  "requests": 42,
  "page_type": "auto",
  "config": {
   "n_learn": 6,
   "k_start": 3,
   "k_ladder": [
    2,
    3,
    5,
    10
   ],
   "k_after_repair": 2,
   "good_streak_up": 1
  }
 }
}
```

### `request.start`

```json
{
 "seq": 101,
 "t": 1797510415.736,
 "type": "request.start",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r001",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "url": "https://homeware.example/p/1001",
  "host": "homeware.example",
  "n": 1,
  "page_type": "auto"
 }
}
```

### `fetch.done`

```json
{
 "seq": 102,
 "t": 1797510415.836,
 "type": "fetch.done",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r001",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "source": "replay",
  "ms": 5381,
  "bytes": 451305,
  "level": "plain"
 }
}
```

### `router.scores`

```json
{
 "seq": 103,
 "t": 1797510415.936,
 "type": "router.scores",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r001",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "used": true,
  "pick": "ecommerce_product",
  "page_type": "ecommerce_product",
  "confidence": 0.9831,
  "scores": {
   "ecommerce_product": 0.9831,
   "real_estate_listing": 0.0015,
   "list_page": 0.0087,
   "news_article": 0.0017,
   "job_posting": 0.0004,
   "vehicle_listing": 0.0003,
   "hotel_or_travel": 0.0007,
   "local_business": 0.0011,
   "...": "4 more"
  },
  "ms": 31
 }
}
```

### `model.options`

```json
{
 "seq": 104,
 "t": 1797510416.036,
 "type": "model.options",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r001",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "model": "ecommerce_product",
  "name": "Product",
  "fields": [
   {
    "name": "review_count",
    "options": [
     {
      "value": null,
      "score": 0.62
     }
    ]
   },
   {
    "name": "description",
    "options": [
     {
      "value": "Filter",
      "score": 0.962
     },
     {
      "value": "Buy the Pool Filter 1000 at the Homeware Example shop for the best pri...",
      "score": 0.038
     }
    ]
   },
   {
    "name": "image",
    "options": [
     {
      "value": "https://homeware.example/img/1001.png",
      "score": 0.962
     },
     {
      "value": "https://homeware.example/img/1001.png:md",
      "score": 0.0259
     },
     {
      "value": "https://homeware.example/img/pay.png",
      "score": 0.0121
     }
    ]
   },
   "... 9 more"
  ]
 }
}
```

### `model.pick`

```json
{
 "seq": 105,
 "t": 1797510416.136,
 "type": "model.pick",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r001",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "model": "ecommerce_product",
  "ms": 209,
  "fields": [
   {
    "name": "review_count",
    "value": null,
    "confidence": null,
    "source": null
   },
   {
    "name": "description",
    "value": "Filter",
    "confidence": 1.0,
    "source": "laya"
   },
   {
    "name": "image",
    "value": "https://homeware.example/img/1001.png",
    "confidence": 1.0,
    "source": "laya"
   },
   "... 9 more"
  ]
 }
}
```

### `result`

```json
{
 "seq": 106,
 "t": 1797510416.236,
 "type": "result",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r001",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "route": "laya",
  "version": null,
  "data": {
   "review_count": null,
   "description": "Filtro",
   "image": "https://homeware.example/img/1001.png",
   "breadcrumbs": [
    "Home",
    "Repuestos",
    "Repuestos jardín",
    "Pool Filter 1000"
   ],
   "title": "Pool Filter 1000 Filter",
   "price": 20.9,
   "original_price": null,
   "rating": null,
   "...": "4 more"
  },
  "confidence": {
   "review_count": null,
   "description": 1.0,
   "image": 1.0,
   "breadcrumbs": 1.0,
   "title": 0.97,
   "price": 1.0,
   "original_price": null,
   "rating": null,
   "...": "4 more"
  },
  "source": {
   "review_count": null,
   "description": "laya",
   "image": "laya",
   "breadcrumbs": "laya",
   "title": "laya",
   "price": "laya",
   "original_price": null,
   "rating": null,
   "...": "4 more"
  },
  "ms": {
   "fetch": 5381,
   "parser": null,
   "laya": 209
  },
  "state": "LEARNING",
  "k": 3
 }
}
```

### `stack.update`

```json
{
 "seq": 107,
 "t": 1797510416.336,
 "type": "stack.update",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r001",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "n": 1,
  "n_learn": 6,
  "state": "LEARNING"
 }
}
```

### `writer.start`

```json
{
 "seq": 108,
 "t": 1797510416.436,
 "type": "writer.start",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "reason": "create",
  "samples": 6,
  "provider": "local",
  "model": "qwen3.5-27b",
  "skill": "parser-writer",
  "version": 0,
  "state": "BUILDING"
 }
}
```

### `writer.attempt`

```json
{
 "seq": 109,
 "t": 1797510416.536,
 "type": "writer.attempt",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "attempt": 1,
  "reason": "create",
  "fields": [
   "title",
   "price",
   "original_price",
   "... 7 more"
  ],
  "agreement": 0.9839,
  "coverage": 0.9818,
  "checked": 30,
  "ok": true,
  "tokens_in": 42369,
  "...": "2 more"
 }
}
```

A failed attempt (the writer tries again):

```json
{
 "seq": 110,
 "t": 1797510416.636,
 "type": "writer.attempt",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "jewelry.example|ecommerce_product|/*",
 "data": {
  "attempt": 1,
  "reason": "create",
  "fields": [
   "title",
   "price",
   "original_price",
   "... 9 more"
  ],
  "agreement": 0.84,
  "coverage": 1.0,
  "checked": 29,
  "ok": false,
  "tokens_in": 33111,
  "...": "3 more"
 }
}
```

### `check.result`

```json
{
 "seq": 111,
 "t": 1797510416.736,
 "type": "check.result",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "check": "samples",
  "ok": true,
  "n": 30,
  "agreement": 0.9839,
  "required": {
   "title": [
    30,
    30
   ],
   "price": [
    30,
    30
   ],
   "currency": [
    30,
    30
   ],
   "in_stock": [
    30,
    30
   ],
   "brand": [
    30,
    30
   ],
   "sku": [
    30,
    30
   ],
   "image": [
    30,
    30
   ]
  },
  "conflicts": 0,
  "by_ref": {
   "laya": [
    178,
    182
   ],
   "page data": [
    26,
    26
   ],
   "screenshot": [
    40,
    40
   ]
  }
 }
}
```

```json
{
 "seq": 111,
 "t": 1797510416.736,
 "type": "check.result",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "check": "screenshots",
  "ok": true,
  "pages": 4,
  "judged": 40,
  "ok_fields": 40,
  "wrong": 0,
  "missing": 0,
  "share": 1.0
 }
}
```

```json
{
 "seq": 111,
 "t": 1797510416.736,
 "type": "check.result",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "check": "backend",
  "ok": null,
  "platform": "nextjs",
  "recipe": null,
  "note": "no endpoint recipe for platform nextjs",
  "requests": 0
 }
}
```

### `shot.ready`

```json
{
 "seq": 112,
 "t": 1797510416.836,
 "type": "shot.ready",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "url": "/pg/shots/demo/homeware_example_A.png",
  "page_url": "https://homeware.example/p/1003",
  "letter": "A",
  "outlined": [
   "title",
   "price",
   "original_price",
   "... 7 more"
  ],
  "attempt": 1
 }
}
```

### `writer.done`

```json
{
 "seq": 113,
 "t": 1797510416.936,
 "type": "writer.done",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "ok": true,
  "reason": "create",
  "version": 1,
  "attempts": 1,
  "agreement": 0.9839,
  "cost_usd": 0.2156,
  "secs": 12.7,
  "fields": [
   "title",
   "price",
   "original_price",
   "... 7 more"
  ],
  "...": "1 more"
 }
}
```

### `parser.active`

```json
{
 "seq": 114,
 "t": 1797510417.036,
 "type": "parser.active",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "version": 1,
  "k": 3,
  "fields": [
   "title",
   "price",
   "original_price",
   "... 7 more"
  ],
  "sources": {
   "title": [
    "jsonld: name",
    "dom: (//div[a[i[@name='house']]]//a/p)[last()]",
    "meta: og:image:alt"
   ],
   "price": [
    "dom: //div[@id='pricing-detail']//*[@data-testid='price']",
    "jsonld: offers.price",
    "meta: product:sale_price:amount"
   ],
   "original_price": [
    "dom: //div[@id='pricing-detail']/..//*[not(@data-testid='price')][not(ancestor-or-self:...",
    "meta: product:price:amount"
   ],
   "currency": [
    "jsonld: offers.priceCurrency",
    "meta: product:price:currency"
   ],
   "in_stock": [
    "jsonld: offers.availability",
    "dom: //h1/..//button[@data-testid='add-to-basket'][not(ancestor::*[@id='recommended-pro..."
   ],
   "brand": [
    "jsonld: brand.name",
    "meta: product:brand",
    "dom: //h1/..//button[@data-testid='add-to-basket'][@data-brand!='']/@data-brand"
   ],
   "sku": [
    "jsonld: sku",
    "dom: //div[@id='product-reference']",
    "meta: product:retailer_item_id"
   ],
   "description": [
    "dom: //div[@id='description']/div[1]"
   ],
   "...": "2 more"
  },
  "validated_on": 30,
  "reason": "create",
  "rollback_version": null
 }
}
```

### `laya.check`

```json
{
 "seq": 115,
 "t": 1797510417.136,
 "type": "laya.check",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r028",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "overlap": 1.0,
  "k": 3,
  "version": 1,
  "bad": [],
  "per_field": {
   "description": {
    "parser": "Canapé abatible",
    "laya": "Canapé abatible",
    "ok": true
   },
   "image": {
    "parser": "https://homeware.example/img/1004.png",
    "laya": "https://homeware.example/img/1004.png",
    "ok": true
   },
   "breadcrumbs": {
    "parser": [
     "Home",
     "Descanso",
     "Canapés abatibles",
     "Storage Bed Base 160x180"
    ],
    "laya": [
     "Home",
     "Descanso",
     "Canapés abatibles",
     "Storage Bed Base 160x180"
    ],
    "ok": true
   },
   "title": {
    "parser": "Storage Bed Base 160x180, extra-strong wood frame with a large storage capa...",
    "laya": "Storage Bed Base 160x180, extra-strong wood frame with a large storage capa...",
    "ok": true
   },
   "price": {
    "parser": 399,
    "laya": 399,
    "ok": true
   },
   "sku": {
    "parser": "P80715",
    "laya": "P80715",
    "ok": true
   },
   "in_stock": {
    "parser": true,
    "laya": true,
    "ok": true
   },
   "currency": {
    "parser": "EUR",
    "laya": "EUR",
    "ok": true
   }
  },
  "state": "ACTIVE"
 }
}
```

### `k.change`

```json
{
 "seq": 116,
 "t": 1797510417.236,
 "type": "k.change",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r028",
 "key": "homeware.example|ecommerce_product|/*",
 "data": {
  "frm": 3,
  "to": 5,
  "why": "good check (overlap 1.00): K moves up a rung"
 }
}
```

### `repair.start`

```json
{
 "seq": 117,
 "t": 1797510417.336,
 "type": "repair.start",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r029",
 "key": "jewelry.example|ecommerce_product|/*",
 "data": {
  "overlap": 0.556,
  "version": 1,
  "bad": [
   "image",
   "price",
   "in_stock",
   "currency"
  ]
 }
}
```

### `run.done`

```json
{
 "seq": 118,
 "t": 1797510417.436,
 "type": "run.done",
 "run_id": "run-152645-9e29",
 "request_id": null,
 "key": null,
 "data": {
  "requests": 42,
  "laya": 27,
  "parser": 21,
  "saved_pct": 35.7
 }
}
```

### `error`

```json
{
 "seq": 140,
 "t": 1797510409.1,
 "type": "error",
 "run_id": "run-152645-9e29",
 "request_id": "run-152645-9e29:r007",
 "key": "shop.example|ecommerce_product|/*",
 "data": {
  "stage": "fetch",
  "message": "HTTP 403 from shop.example (blocked)",
  "url": "https://shop.example/p/7"
 }
}
```

