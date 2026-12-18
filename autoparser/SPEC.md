# Autoparser demo: spec (24 Oct 2026, for the live demo on 26 Oct)

The demo runs live: reset every saved parser, send requests for ~50 domains (product pages and US
real-estate listing pages), and show on screen how the system starts on Laya, collects a per-domain stack, has an AI
agent write a parser, then routes traffic to the parser and only re-checks it with Laya every K-th request, with K
adapting to how well the parser holds up. It must later be ported into Scrape.do's backend (language unknown), so the
design must be plain, documented and language-agnostic: REST API, SQL tables, a declarative JSON parser spec.

## Flow
```
client --POST /v1/scrape {url, page_type}--> autoparser
   1 fetch the page through Scrape.do (or the replay cache)
   2 key = host + page_type + URL pattern (path with ids/slugs generalised, e.g. /products/{slug})
   3 route by the key's state:
        LEARNING   -> Laya parses; sample (url, html ref, Laya output) goes on the key's stack
                      when the stack reaches N_LEARN (default 10) -> writer job builds a parser (async) -> BUILDING
        BUILDING   -> Laya parses (as LEARNING) until the parser is validated -> ACTIVE (K = K_START = 25)
        ACTIVE     -> the parser parses; every K-th request ALSO runs Laya: overlap score parser vs Laya
                      overlap >= 0.95 three checks in a row -> K up the ladder 10 -> 25 -> 50 -> 100 -> 200 (cap)
                      overlap < 0.80 -> K = 10 (state DEGRADED, still parser)
                      overlap < 0.50 once, or < 0.80 twice in a row -> writer REPAIR job with the latest samples -> new
                      parser version (Laya serves the key until it is validated)
   4 respond {data, metadata{route: laya|parser|both, page_type, key, parser_version, K, fieldConfidence, overlap?}}
```
All thresholds are settings (env or POST /v1/settings), shown in the UI.

## Pieces
- **Laya**: in-process, `sys.path` to `extractAI/ai`, `import engine`; `engine.parse(html, url, memory={"site_type": page_type},
  hide_structured=not USE_MARKUP)`. USE_MARKUP default false for the demo (Laya does the work; the page's own JSON-LD is
  hidden). Env: `LAYA_MODEL_DIRS="ecommerce_product=<dir>,real_estate_listing=<dir>"`, `CAND_MODE=elements`, `SPANS=0`,
  `PYTHONUTF8=1`. Call `engine.preload_specialists()` at startup. One GPU: serialise Laya calls with a lock; parsers run
  in parallel on CPU. Until the specialists arrive, use the October generalist `laya-ml-r5b` for both types (stand-in).
  Output fields per type: `ai/fields.py` FIELDS; per-field confidence is in `source` as "laya:0.87".
- **Scrape.do**: `https://api.scrape.do/?token=...&url=...`; token from the repo's `.env`
  (SCRAPE_DO_TOKEN; parse the file, never print or log it). Modes: `live`, `record` (live + save html to the replay
  cache), `replay` (from cache only; the safe demo mode).
- **Writer agent**: a language-model API (in this copy an OpenAI-compatible server at `WRITER_BASE_URL`), model `WRITER_MODEL`, key WRITER_API_KEY from the same .env if the server needs one (never print it).
  Input: the key's samples (url, a reduced HTML: scripts/styles/svg/comments stripped, whitespace collapsed, capped;
  plus Laya's output with confidences). Output: a parser spec (below). Validate it on every stack sample; accept at
  agreement >= 0.85 with Laya's confident fields; otherwise one retry with the failures fed back. Log tokens and cost per job.
- **Parser spec** (declarative, portable; no generated code is executed):
  `{"key", "version", "page_type", "fields": {"<field>": {"xpath": ["..."], "css": ["..."], "attr": null|"content"|"href"|...,
  "regex": null|"...", "kind": "title|price|rating|count|code|org|text|..."}}, "created_by": "writer", "reason": "create|repair",
  "agreement", "validated_on"}`. Runtime: lxml; first selector that yields a value wins; values normalised with the same
  per-kind cleaners Laya's candidates use (`candidates._clean_value`), so parser and Laya outputs compare like for like.
- **Overlap**: per field, `eval.same(a, b)` over the union of fields either side filled; overlap = agreed / union.
- **Storage**: SQLite `autoparser/data/autoparser.db`. Tables: `keys` (key, host, page_type, pattern, state, k, n_requests,
  n_since_check, parser_version, good_streak, bad_streak), `requests` (id, ts, key, url, route, fetch_ms, laya_ms,
  parser_ms, status), `outputs` (request_id, source laya|parser, data json, confidence json), `parsers` (key, version,
  spec json, reason, agreement, created_ts, writer_tokens_in, writer_tokens_out, cost_usd), `comparisons` (request_id, key,
  overlap, per_field json), `samples` (key, request_id, html_path). HTML is stored only when STORE_HTML is on
  (gzip files under `autoparser/data/html/`); off by default, one switch to turn on.
- **API**: `POST /v1/scrape`, `GET /v1/state`, `GET /v1/keys/{key}`, `GET /v1/events` (SSE stream of every step),
  `POST /v1/reset` (drop parsers, stacks, counters), `POST /v1/settings`. FastAPI + uvicorn are installed in
  `extractAI/.venv`.
- **UI** at `/` (static HTML/JS, no build step): a simple schematic with animated request tokens:
  Client → Scrape.do → website → **Laya** or **Parser** → domain stack → **Writer agent** (lights up while building or
  repairing). Below it, one card per key: stack fill (n / N_LEARN), state badge (Learning / Building / Active /
  Degraded / Repairing), current K, overlap sparkline, Laya vs parser request counts. A top strip: requests, Laya
  calls, parser calls, "Laya calls saved %", writer jobs and cost, median latency per route. Controls: Reset, Start/stop
  demo run, Store-HTML toggle, mode (live / replay). Scrape.do colours: navy #0D004B, yellow #F9D94A, light ground.
  No links that open new tabs, no scroll-jacking, readable on a projector.
- **Demo driver**: `autoparser/demo_run.py --urls demo_urls.json --concurrency 4 --mode replay|live|record`;
  `demo_urls.json` = `{"ecommerce_product": {"shop.com": [urls...]}, "real_estate_listing": {...}}`, round-robin across
  domains so stacks fill in parallel. The final demo lists come separately; for tests pick 2-3 real shops and
  collect ~25 product URLs each from their sitemaps through Scrape.do.

## Done means
- End-to-end run in record then replay mode on 2-3 domains x ~25 pages: stacks fill, the writer builds parsers, traffic
  moves to parsers, K moves, a forced break (e.g. corrupt one parser spec) triggers a repair. Evidence: event log,
  DB rows, screenshots of the UI at three moments (learning, building, active).
- Unit tests for the routing state machine, the K ladder, the parser runtime and the URL-pattern key.
- `autoparser/README.md`: one diagram, the API, tables, parser spec, routing rules, settings, how to run the demo, and
  porting notes for Scrape.do's backend. Short, tables over paragraphs.
- `autoparser/PROGRESS.md` updated at every milestone (write it as you go).
