# Scrape.do AI parsing: implementation specification

| Item | Value |
|---|---|
| What | Language- and framework-neutral spec of the AI parsing system (Laya engine + autoparser + parser-builder agent), written from the working Python demo |
| Owner | Scrape.do (AI parsing) |
| Readers | Product / engineering team re-implementing it in another stack |
| Source snapshot | `extractAI/` read on 25 Oct 2026, 22:00-23:10 Istanbul. `autoparser/core/service.py`, `settings.py`, `failures.py` and `tools/*_failures.py` were being edited during the read (changes at 23:02-23:05, `service.py` again at 23:21); this spec describes them as of 23:09, re-checked at 23:24 (gap G1 still present) |
| Related spec | `specs/failure-capture.md` (training-data loop, written alongside this one) |
| Conventions | MUST = needed for the same behaviour. "(inferred)" = not written in code or results, deduced by the author. "(observed)" = behaviour of the code that its comments do not state. Regexes are Python `re` syntax (`\w`, `\d` Unicode-aware, `[^\W\d_]` = any letter) |

**Contents:** 1 Overview · 2 Public API · 3 Page types and fields · 4 Candidate generation · 5 Laya contract · 6 Both-readers reconcile · 7 Autoparser routing · 8 Parser spec v2 · 9 Parser-builder agent · 10 Storage and settings · 11 Evaluation protocol · 12 Gaps and open decisions

---

## 1. Overview

### 1.1 Components

| # | Component | Role | Runs on | Demo source |
|---|---|---|---|---|
| C1 | Fetcher | Page HTML through Scrape.do (plain, then super proxy), or a replay cache | network | `autoparser/core/fetcher.py` |
| C2 | Page model | One normalised DOM + JSON-LD + meta + microdata per page, shared by every reader | CPU | `ai/candidates.py` `Page` |
| C3 | Markup reader | The page's own JSON-LD / meta / itemprop values per field | CPU | `candidates.structured()` |
| C4 | Candidate generator | Up to K options per field from the visible page | CPU | `candidates.py`, `cand_modes.py`, `product_finders.py` |
| C5 | Laya | Fine-tuned non-autoregressive classifier: picks one option per field, answers yes/no | GPU | `laya` library 0.3.28, `ai/engine.py` |
| C6 | Engine | C2-C5 plus post-rules and the both-readers reconcile -> values + per-field source/confidence | CPU+GPU | `ai/engine.py` |
| C7 | Autoparser service | Per-site key, sample stack, routing state machine, checks, K ladder, API | CPU | `autoparser/core/service.py`, `routing.py` |
| C8 | Parser runtime | Executes a declarative per-site parser spec (no generated code) | CPU, ~7 ms/page | `core/parser_runtime.py`, `core/sources.py` |
| C9 | Parser-builder agent | The writer model writes, validates and screenshot-reviews a parser spec | API | `core/writer.py`, `core/checks.py` |
| C10 | Referees | Screenshot renderer (headless Chromium) and the site's public backend endpoint | CPU, network | `core/visual.py`, `ai/page_shot.py`, `core/backend.py` |
| C11 | Store | Keys, requests, outputs, parsers, comparisons, samples, jobs | SQL | `core/store.py` |
| C12 | Failure capture | Pages of sites where Laya is wrong, labelled by the verified parser, for training | disk | `core/failures.py` |
| C13 | Evaluation harness | Screenshot answer key, scorers, sealed set | offline | `bench/` |

### 1.2 Data flow per request (`POST /v1/scrape {url, page_type}`)

```
1 fetch HTML (C1)                                    replay cache | Scrape.do plain -> super on block
2 key = host|page_type|pattern (7.1)                 default pattern "/*" (one key per site + page type)
3 route = f(key state, K counter) (7.5)              laya | parser | both
4a parser/both: run spec (C8) -> values, sources, missing
4b laya/both:   engine (C6) -> values, confidence; sample pushed on the key's stack
5 both: overlap(parser, Laya) -> K ladder / degrade / repair / rollback (7.6-7.10)
6 stack full or repair due -> enqueue builder job (loop A)
7 failure site -> keep the page with the parser's answer as label (loop B)
8 respond {data, metadata}
```

### 1.3 Background loop A: parser build and repair

| Step | Rule |
|---|---|
| Trigger: create | Key in LEARNING holds `N_LEARN` (10) samples with HTML and is past `retry_at` |
| Trigger: repair | A live check below `OVERLAP_BREAK` (0.50) once, or below `OVERLAP_LOW` (0.80) `BAD_STREAK_REPAIR` (2) times in a row |
| Job | The writer model writes a spec; it runs on every sample held (40 max, requests arriving during the job included); screenshot review + backend referee; up to `WRITER_MAX_ATTEMPTS` (4) spec versions; accepted only when every check holds (9.8) |
| Result | Accepted -> ACTIVE (K 25 for a create, 10 for a repair). Rejected repair whose old spec still passes -> old version kept. Else -> LEARNING, retried after `N_LEARN` fresh samples; after `MAX_JOBS_PER_KEY` (4) jobs -> LAYA_ONLY |
| Concurrency | One job per key; 6 jobs in parallel (`AP_WRITER_PARALLEL`) |

### 1.4 Background loop B: training data

| Stage | Rule | Where |
|---|---|---|
| B1 capture | After a parser is accepted, Laya's values on the build pages are graded against the parser (the verified answer). `acc < 0.85` or a field proven wrong by screenshots/backend = failure site. Its pages are kept: build pages, every later page served (parser output as label), up to 100 sitemap pages; 300 max per site. Product pages only (PII) | `core/failures.py`, full rules in `specs/failure-capture.md` |
| B2 export | Kept pages -> training tasks `{url, site_type, truth, label_sources, hidden}`; sealed and eval hosts excluded; 200 per site per round | `tools/export_failures.py` |
| B3 bulk labels | Crawled pages labelled from their own markup + agreeing open-source parsers, then cleaned (5.9) | `bench/common.py`, `ai/multilabel.py` |
| B4 rows | Tasks -> Laya rows in the exact runtime question format (5.9) | `ai/make_train.py` |
| B5 fine-tune | From untuned multilingual Laya, 3 epochs | `runpod/finetune_laya.py` |
| B6 gate | Screenshot answer-key suite + sealed set before a model replaces the live one (11) | `bench/gold_suite.sh`, `bench/lockbox.sh` |
| Blocking before B5 on B1 labels | the writer model's licence (if you train on labels from AI-written parsers, use a model whose licence allows training on its outputs), PII review, poisoning caps | `specs/failure-capture.md` section 5 |

B1-B2 run inside the service; B3-B6 are offline batch jobs today (inferred: no scheduler exists in the code).

### 1.5 Two entry points to the engine

| Entry | Page type | Extras | Use |
|---|---|---|---|
| `POST /v1/scrape` (autoparser) | required, 2 types | routing, parsers, checks | the product |
| `POST /parse` (internal Laya service, `ai/service.py`, port 8766) | optional (engine classifies) | `memory`, `question`, `verify` | engine testing, other page types |

---

## 2. Public API contract

### 2.1 Request

`POST /v1/scrape`, JSON body:

| Field | Type | Required | Rule |
|---|---|---|---|
| `url` | string | yes | absolute http(s) URL |
| `page_type` | string | yes | `ecommerce_product` or `real_estate_listing` |
| `mode` | string | no | `live`, `record`, `replay`; default = setting `MODE` |

```json
{"url": "https://mudderducker.com/products/large-mudguard-santos-trails", "page_type": "ecommerce_product"}
```

### 2.2 Response 200

| Field | Type | Meaning |
|---|---|---|
| `data` | object | Field values. Laya route: every field of the page type (null when empty). Parser routes: only the spec's fields, plus `currency` when read from the price text |
| `metadata.route` | `laya` \| `parser` \| `both` | `both` = parser answered and Laya ran too (a check) |
| `metadata.page_type` | string | echo |
| `metadata.key` | string | routing key (7.1) |
| `metadata.parser_version` | int \| null | spec version that ran (null on the Laya route before any parser) |
| `metadata.K` | int | current check interval of the key (after this request) |
| `metadata.state` | string | key state after this request (7.3) |
| `metadata.fieldConfidence` | object | per field 0..1 or null (2.3) |
| `metadata.fetch` | object | `{source: cache\|live\|endpoint, ms, credits}` |
| `metadata.ms` | object | `{total, laya, parser}` (null when not run) |
| `metadata.request_id` | int | row id in `requests` |
| `metadata.sources` | object | parser routes only: per field the source that served it (`css:h1`, `xpath://h1`, `jsonld:Product:offers.price`, `meta:og:image`, `itemprop:sku`, `endpoint`, `from:price`, `laya`, or null) |
| `metadata.missing` | array | parser routes only: required fields of the page type that are empty in `data` (original_price never listed), including required fields the spec does not cover |
| `metadata.filledFromLaya` | array | check requests only, when non-empty: fields every parser source left empty and Laya filled |
| `metadata.overlap` | number | check requests only: parser vs Laya overlap 0..1 (7.7) |

Laya route (key LEARNING). Values are the engine's real output on this page in the sealed run; ms and ids illustrative:

```json
{"data": {"title": "Large Mudguard | Santos Trails", "price": 25, "original_price": 40, "currency": "USD", "in_stock": true,
          "rating": null, "review_count": null, "brand": "Mudder Ducker", "sku": null,
          "description": "Protect your bike from dirt and debris with Mudder Ducker's long-lasting mudguard.",
          "image": "https://mudderducker.com/cdn/shop/files/mudguard_large_TrailsV2_Inuse.jpg?v=1732635068&width=1920",
          "breadcrumbs": null},
 "metadata": {"route": "laya", "page_type": "ecommerce_product", "key": "mudderducker.com|ecommerce_product|/*",
              "parser_version": null, "K": 25, "state": "LEARNING",
              "fieldConfidence": {"title": 0.97, "price": 0.97, "original_price": 0.96, "currency": 0.97, "in_stock": 0.97,
                                  "rating": null, "review_count": null, "brand": 0.6, "sku": null, "description": 1.0,
                                  "image": 1.0, "breadcrumbs": null},
              "fetch": {"source": "live", "ms": 1840, "credits": 1},
              "ms": {"total": 2010, "laya": 157, "parser": null}, "request_id": 4211}}
```

Parser route (from `tests/test_service_sources.py`):

```json
{"data": {"title": "Austin Boot", "price": 184.95, "sku": null, "image": "https://cdn.x.com/boot-camel.jpg", "currency": "EUR"},
 "metadata": {"route": "parser", "page_type": "ecommerce_product", "key": "shop.example.com|ecommerce_product|/*",
              "parser_version": 1, "K": 25, "state": "ACTIVE",
              "fieldConfidence": {"title": 1.0, "price": 1.0, "sku": null, "image": 0.9, "currency": 1.0},
              "fetch": {"source": "cache", "ms": 1, "credits": 0}, "ms": {"total": 41, "laya": null, "parser": 6},
              "request_id": 4300,
              "sources": {"title": "css:h1", "price": "css:.now", "sku": null, "image": "meta:og:image", "currency": "from:price"},
              "missing": ["in_stock", "brand", "sku", "description"]}}
```

Check request on the same key (Laya ran; `sku` filled from Laya; overlap 3 of 4 monitored fields):

```json
{"data": {"title": "Austin Boot", "price": 184.95, "sku": "AUS-7", "image": "https://cdn.x.com/boot-camel.jpg", "currency": "EUR"},
 "metadata": {"route": "both", "parser_version": 1, "K": 25, "state": "ACTIVE",
              "sources": {"title": "css:h1", "price": "css:.now", "sku": "laya", "image": "meta:og:image", "currency": "from:price"},
              "missing": ["in_stock", "brand", "description"], "filledFromLaya": ["sku"], "overlap": 0.75,
              "fieldConfidence": {"title": 1.0, "price": 1.0, "sku": 0.9, "image": 0.9, "currency": 1.0}, "...": "..."}}
```

### 2.3 fieldConfidence

| Route | Value |
|---|---|
| `laya` | Engine confidence mapped from the field's source tag (6.7) |
| `parser` / `both` | Measured agreement rate of that field on this key: `agreed / judged` over the build's validation (`field_rates`) plus every live check since; null when never judged or value null |
| Laya fill-in on a check | Laya's confidence for that field |

### 2.4 Errors

| HTTP | Body | When |
|---|---|---|
| 400 | `{"detail": "url and page_type are required"}` | missing field |
| 400 | `{"detail": "mode must be live, record or replay"}` | bad mode |
| 400 | `{"error": "page_type must be one of ['ecommerce_product', 'real_estate_listing']"}` | other type |
| 404 | `{"error": "not in the replay cache (record it first)", "metadata": {"key", "page_type"}}` | replay miss |
| 502 | `{"error": "blocked or failed (HTTP 403, 1834 bytes)", "metadata": {"key", "page_type"}}` | fetch blocked/failed after escalation; any upstream status other than 404 maps to 502 |
| 500 | `{"error": "Laya failed: <message>"}` | Laya raised and no parser result exists (incl. model not loaded after 600 s) |

A parser exception is not an error: the request falls back to Laya (`route` becomes `both`). Secrets are redacted from every error and event.

### 2.5 Other endpoints

| Method | Path | Answer |
|---|---|---|
| GET | `/v1/state` | totals (requests, Laya calls, parser calls, `laya_saved_pct` = parser-only / requests, writer jobs and cost, median ms per route, credits), every key's card, settings, Laya status |
| GET | `/v1/keys/{key}` | one key: all parser versions with spec, `parser_check` (build checks, sources per field, endpoint, monitor, rollback), last 20 comparisons, jobs, samples, last 15 requests |
| GET | `/v1/requests?key=&limit=300&offset=0` | requests of a key, newest first, with check overlap |
| GET | `/v1/requests/{id}` | request row, Laya and parser outputs (with confidence, meta), check per field, spec |
| GET | `/v1/events?history=60` | SSE stream; each event `{id, ts, type, ...}`; ping every 15 s |
| GET / POST | `/v1/settings` | read; `{NAME: value}` updates (400 on unknown name/bad value); `{"reset": true}` restores defaults |
| POST | `/v1/reset` | delete keys, stacks, parsers, requests, jobs (settings, caches, writer ledger and failure store survive) |
| POST | `/v1/keys/{key}/break` | demo: point every selector at nothing, next request is a check |
| POST | `/v1/demo/start\|stop\|pause\|resume` | demo driver |

Event types: `request fetch.done fetch.failed route parser.done parser.error laya.done laya.error sample check repair.triggered done key.new state.changed k.changed writer.started writer.call writer.validated writer.revalidated writer.capped writer.stuck writer.failed parser.activated parser.kept parser.rolled_back parser.broken visual.started visual.pages visual.rendered backend.checked laya.failure failure.harvested failure.harvest_error reset settings.changed server.started demo.*`.

### 2.6 Internal engine endpoint (`ai/service.py`)

`POST /parse {html, url, memory?, question?, verify?}` -> `{site_type, site_confidence, data, source, locators, answer, confidence, trace{laya_calls, candidates, ms, verify?}}`. `memory = {"site_type": str, "locators": {field: locator}}` skips classification and replays saved locators. `question = {"text", "type": noul|choice|score, "options": [..]}`. `GET /health` -> device, GPU, loaded. One request at a time (lock).

---

## 3. Page types and field catalogue

### 3.1 Page types

19 site types exist in the engine (`ai/fields.py SITE_TYPES`): `ecommerce_product, ecommerce_listing, real_estate_listing, real_estate_search, job_posting, job_search, news_article, news_index, local_business, hotel_or_travel, event, recipe, vehicle_listing, media_title, financial_quote, software_package, course, reference_article, other`. The autoparser accepts only `ecommerce_product` and `real_estate_listing`; only these two have specialist models, required fields, checks and measured results. The others are engine-only (generalist model).

### 3.2 ecommerce_product

| Field | Kind | Req. | Laya question (verbatim) | Notes |
|---|---|---|---|---|
| title | title | R | Which is the main title of this page? | |
| price | price | R | Which is the current selling price of the main product? | number; currency split off |
| original_price | price | O | Which is the old or list price before discount (not the current price)? | never from markup; kept only if Laya conf >= 0.3, > price and <= 10x price |
| currency | currency | R | (none: derived) | ISO 4217 |
| in_stock | bool | R | Is the main product in stock and available to buy? | yes/no question |
| rating | rating | - | Which is the product's average star rating? | 0 < v <= 10 |
| review_count | count | - | Which is the number of reviews or ratings of the product? | int |
| brand | org | R | Which is the brand or manufacturer of the product? | shop-name check (6.5) |
| sku | code | R | Which is the product code, SKU, UPC or ASIN? | empty under Laya conf 0.7; label cleaner |
| description | text | R | Which text is the description of the main product? | <= 1000 chars |
| image | image | R | Which is the main photo of the product? | absolute URL |
| breadcrumbs | breadcrumbs | - | (none) | list of strings |

R = required (always filled from the best option when Laya says "none", 5.5; must be filled by a parser on every page that shows it). O = optional (left empty unless Laya conf >= `OPTIONAL_MIN` 0.3). The builder and checks also require `original_price` whenever the page shows a struck-through price.

### 3.3 real_estate_listing

| Field | Kind | Req. | Laya question |
|---|---|---|---|
| title | title | R | Which is the main title of this page? |
| price | price | R | Which is the asking price or rent of the property? |
| currency | currency | R | (derived) |
| bedrooms | beds | R | How many bedrooms? |
| bathrooms | baths | R | How many bathrooms? |
| area | area | R | Which is the floor area of the property? |
| address | address | R | Which is the property's address? |
| description | text | - | (none: markup or finder only) |
| image | image | - | (none) |

### 3.4 Other page types (engine only, compact)

| Type | Fields (kind) |
|---|---|
| job_posting | title, company (org), location (address), salary (price, O), currency, remote (bool), date_posted (date), description |
| news_article | title, author (person), published (date), section, description, image |
| local_business | title, rating, review_count, address, phone, price_range, description |
| hotel_or_travel | title, price (O), currency, rating, review_count, address, description, image |
| event | title, start_date, venue (address), price (O), currency, organizer (org), description |
| recipe | title, description, ingredients (list), instructions (steps), total_time, prep_time, cook_time, servings, calories, rating, review_count, author, category, cuisine, image |
| vehicle_listing | title, price, currency, mileage, year, dealer (org), description, image |
| media_title | title, rating, review_count, release_date, creator (person), price (O), currency, description, image |
| financial_quote | title, price, currency, change_percent (percent), market_cap (bigmoney) |
| software_package | title, version, license, description |
| course | title, provider (org), rating, review_count, duration, description |
| reference_article | title, description, image |
| listings (5 types + other) | title, description, items (repeated records: name, url, price, currency, image, rating, review_count) |

### 3.5 Normalisation per kind

All text is whitespace-collapsed first (`\s+` -> one space, trimmed). "Empty" everywhere means `null`, `""`, `[]` or `{}` (boolean false is a value).

**Numbers (`to_number`)**, applied after removing spaces and NBSP / narrow NBSP:

| Pattern at the end of the string | Rule | Example |
|---|---|---|
| `\d[.,]\d{3}[.,]\d{1,2}$` or `\d\.\d{3},\d{1,2}$` | separator that comes last is the decimal; the other is removed | `1.299,00` -> 1299; `1,299.00` -> 1299 |
| `,\d{1,2}$` and no `.` | comma is the decimal | `14,95` -> 14.95 |
| else | commas removed | `1,299` -> 1299; `4.6` -> 4.6 |

Then keep `[\d.\-]`, parse as float, return an integer when whole. **Price numbers** add one rule first: a full match of `\d{1,3}(?:\.\d{3})+` is dot-grouped thousands (`1.299 €` -> 1299, `Rp 150.000` -> 150000).

**Price text (`parse_price`)**: first match of

```
NUM_RE   = (\d{1,3}(?:[,.\s]\d{3})+(?:[.,]\d{1,2})?|\d{1,7}(?:[.,]\d{1,2})?)
PRICE_RE = {CUR_RE}\s?{NUM_RE}(?!\d)  |  (?<![\d.,]){NUM_RE}\s?{CUR_RE}
CUR_RE   = alternation of the CUR keys, longest first; a key containing a letter must not touch another letter
           ((?<![^\W\d_])KEY(?![^\W\d_])), so "FORM 12" is not ringgit
```

-> `{value, currency}` with `currency = CUR[symbol]`. Text with no digit returns nothing. A bare number is accepted only by finders that target price elements: `(from|dès|ab|desde|da|od|от)? NUM *?` -> `{value, currency: null}`.

CUR table (symbol -> ISO): `$ USD, US$ USD, € EUR, £ GBP, ¥ JPY, ₺ TRY, TL TRY, ₹ INR, Rs. INR, Rs INR, ₨ PKR, C$ CAD, A$ AUD, NZ$ NZD, NT$ TWD, HK$ HKD, S$ SGD, MX$ MXN, R$ BRL, ฿ THB, zł PLN, zl PLN, Kč CZK, ₽ RUB, руб RUB, ₴ UAH, грн UAH, ₪ ILS, ₫ VND, ₩ KRW, kr SEK, CHF CHF, Rp IDR, RM MYR, S/ PEN, lei RON, Ft HUF, ₦ NGN, KSh KES, ₱ PHP, ₸ KZT, лв BGN, ৳ BDT`, plus the ISO codes `PLN SEK NOK DKK CZK RUB BRL MXN THB AED SAR IDR MYR SGD HKD NZD ZAR PHP VND KRW HUF RON BGN ILS EGP NGN KES PKR COP CLP ARS PEN UAH KZT TWD` mapping to themselves.

**Superscript cents** (page model, before any text is read): a `<sup>` with no children whose text fully matches `\s*\d{2}\s*`, where the text right before it ends in a digit (`\d\s*$`) and not in decimals (`[.,]\d{1,2}\s*$`), gets a separator inserted: `,` when the text before ends in `\.\d{3}` (`1.299<sup>00</sup>` -> `1.299,00`), else `.` (`215<sup>00</sup>` -> `215.00`, not 21500).

**Currency** (product, both readers on; first rule that yields a value wins):

| # | Rule | Source tag |
|---|---|---|
| 1 | Markup currency (JSON-LD `offers.priceCurrency`, `offers.0.priceCurrency`, `priceCurrency`; meta `product:price:currency`, `og:price:currency`; itemprop `priceCurrency`) equals the price text's symbol currency | `agree:0.97` |
| 2 | Markup currency exists (overrides the symbol) | `structured` |
| 3 | Currency of the price text Laya picked | `price` |
| 4 | Rule 3 gave USD from a bare `$`, the host TLD is in DOLLAR_TLDS and the page text (first 20,000 chars) has no `US$` / `USD` -> local dollar | `price+tld` |
| 5 | Required field still empty and a price exists: most common 3-letter currency among the page's short texts (first 3,000 units) | `inferred:page` |
| 6 | Else the TLD table | `inferred:tld` |

With markup hidden (Laya alone) rules 1-2 are skipped. DOLLAR_TLDS: `ar ARS, mx MXN, cl CLP, co COP, uy UYU, au AUD, ca CAD, nz NZD, sg SGD, hk HKD, tw TWD`. TLD table: `de fr es it nl pt gr at be ie fi sk si lt lv ee eu hr -> EUR; uk GBP; pl PLN; cz CZK; ro RON; hu HUF; se SEK; dk DKK; no NOK; ch CHF; tr TRY; ru RUB; ua UAH; in INR; jp JPY; au AUD; ca CAD; nz NZD; br BRL; ar ARS; mx MXN; ph PHP; za ZAR; il ILS; ae AED; sa SAR; id IDR; my MYR; sg SGD; th THB; vn VND; kr KRW; cn CNY; us USD; bg BGN; rs RSD; cl CLP; co COP; pe PEN`. In the parser runtime: a `currency` field's own source wins; else the price source's symbol (`from:price`). A currency text resolves to ISO when it is a known 3-letter code, else via the CUR table.

**Availability (bool)**: markup text lower-cased: contains `instock`, `in stock`, `telecommute`, or equals `true`/`yes` -> true; contains `outofstock`, `soldout`, `discontinued`, or equals `false`/`no` -> false; anything else (PreOrder, BackOrder, LimitedAvailability, InStoreOnly) -> empty. Laya's yes/no: `P(true) >= 0.5` -> true. Parser DOM sources: `bool_mode exists` = true iff the selector matches any node; `match` = true iff the regex matched the selected text (empty when nothing matched at all).

**Rating**: patterns tried in order on the text: `star-rating (One..Five)` -> 1-5; `N(.d)? (out of|/) (5|10)`; `d,dd (of|von|sur|de|su|z|из|от|van|af|av) (5|10)`; `(5|10) üzerinden N`; `(rated|rating|bewertung|calificación|valoración|avaliação|valutazione|ocena|puan|рейтинг|beoordeling|hodnocení):? N`; `d.dd (stars|★|sterne|étoiles|estrellas|estrelas|stelle|gwiazd..|yıldız|звезд..|sterren|stjerner|stjärnor|hvězd..)`; `[★⭐] N`; else a leading bare number. Comma -> dot. Valid only when `0 < v <= 10`.

**Review count**: `N[KkMm]? (global)? WORD` with WORD in `reviews ratings votes customer reviews değerlendirme yorum bewertungen rezensionen kundenrezensionen avis évaluations reseñas opiniones valoraciones avaliações recensioni opinii recenzji ocen opinie отзыв.. оцен.. beoordelingen recensies anmeldelser omdömen recensioner arvostelua hodnocení recenzí` (singular/plural variants as in the code); K = x1000, M = x1,000,000; `1.234` / `1,234` grouped -> 1234. In an element named as a review count, a bare `(1.234)` or `1,234` is accepted.

**Code (sku)**: a value with a leading label is cut to the value (`^[^\d:：#]{2,30}[:：#]\s*(\S.*)$` when the rest has a digit); 2-60 chars. Element candidates also require <= 3 words and `\d|^[A-Z0-9][A-Z0-9\-_./]{2,}$`. After Laya picks, `clean_code` strips label prefixes (`(?:kod|kód|code|codice|c[oó]digo|cod|product|produkt|produktu|prod|item|art|artikel|artikelnummer|ref|r[eé]f[eé]rence|referencia|refer[eê]ncia|model|modelo|sku|mpn|ean|gtin|upc|isbn(?:-1[03])?|nr|no|number|nummer|towaru|termékkód|арт|артикул|код|товара|stok|kodu|ürün)(?:[.:#：\s-]+)` repeated at the start), cuts at `,` `;` or ` EAN|GTIN|UPC|MPN|ISBN`, strips ` :#.-`, and keeps the result only if it has a digit or is upper-case (`Kod towaru 100062` -> `100062`).

**Org (brand)**: leading `visit the`, `brand:`, `sold by`, `by` and trailing ` store` removed. **Person**: leading `by|written by|author:|directed by|recipe by` removed; rejected when it contains a standalone number or is over 80 chars. **Title**: 3-200 chars for element candidates (2-300 in the runtime); `<title>` candidate = text before the first ` | `, ` - `, ` – `, ` — `, ` : `. **Text**: <= 1000 chars; JSON-LD HTML stripped and entities decoded. **Image**: resolved against the page URL; first item of a list; `url|contentUrl|thumbnail|@id` of an object.

**Real estate**: beds `(\d+(?:\.\d)?)\s*(?:bd|beds?|bedrooms?)\b`; baths `(\d+(?:\.\d)?)\s*(?:ba|baths?|bathrooms?)\b`; area `(\d[\d,]*)\s*(sq\.?\s?ft|sqft|square feet|m²|m2|sq\.?\s?m)` -> `{value, unit}` (JSON-LD `floorSize`: unitCode FTK/SQF -> sqft, MTK/SQM -> m2, else unitText); address: any 6-160 char text with a digit, else the strict US/UK pattern; JSON-LD PostalAddress -> `street, locality, region, postcode, country` joined by `, `.

### 3.6 Post-rules (after all fields are read)

| Rule | Where | Detail |
|---|---|---|
| Old price above price | engine + runtime | `original_price` dropped unless both are numbers and `original_price > price` |
| Old price at most 10x | engine only | dropped when `original_price > 10 * price` (product ids, other products) |
| Instalment / unit prices excluded | element candidates (4.5) | `4 x $38.75`, `12 cuotas de`, `ab 9,99 € / Monat`, `1,20 €/100 g` never become price options |
| Code clean | engine | `clean_code` on every `code` field (switch `CODE_CLEAN`, on) |
| Brand check | engine, product | 6.5 |
| SKU minimum | engine | Laya pick below 0.7 confidence -> empty, source `laya-unsure:<conf>` (markup still fills it in both-readers mode) |

---

## 4. Candidate generation

### 4.1 Page model (must be identical for Laya, finders, parser runtime and checks)

1. Parse HTML (lenient HTML parser; empty input -> `<html></html>`).
2. Drop `script` (except `application/ld+json`), `style`, `noscript`, `svg`, `template`.
3. Parse every JSON-LD script (invalid JSON skipped), flatten lists and `@graph` into one node list, then drop the scripts.
4. Insert a line break before and after every block element (`p div li ul ol h1-h6 tr td th table thead tbody tfoot section article header footer nav aside br dt dd dl form blockquote pre figure figcaption main address option button label hr caption summary details fieldset legend`) so neighbouring blocks never glue (`449Naaptol.com`).
5. Superscript cents fix (3.5).
6. `meta`: first `content` per `property|name|itemprop`. `itemtypes`: last path segment of every `@itemtype`. `itemprops`: elements per itemprop name. `title_tag`: `<title>` text.
7. `text`: body text, whitespace collapsed per line, empty and consecutive duplicate lines removed.
8. `units` ("small"): every element under body, in document order, with <= 6 child elements, tag not in `head option select nav footer button script style svg noscript`, text 1-300 chars. Built once per page and shared (observed: the cache keeps the first list built whatever length cap later callers ask for; in the served configuration the first caller asks for 300).
9. `attr_els`: elements with class/id/itemprop/data-testid/data-test/rel/aria-label, <= 25 children, not img/input, text 1-160 chars.
10. `label_els`: units with tag in `dt th td span div li p strong b label h2-h6 small em` whose own text (full text for dt/th) is 1-40 chars.

### 4.2 Per-field order in the engine (`engine.parse`)

Page type given (autoparser) -> fields of that type. For each field, in catalogue order:

| Step | Kind / condition | Action |
|---|---|---|
| 1 | items | repeated records (listings only) |
| 2 | breadcrumbs | JSON-LD BreadcrumbList names, else first element whose class contains "breadcrumb" (case-insensitive) or `aria-label=breadcrumb`: its `a`/`li` texts, deduped, < 60 chars |
| 3 | field has a saved locator in `memory` | replay it; value found -> done (source `memory`) |
| 4 | currency | skip (post-rules) |
| 5 | markup visible (`USE_MARKUP`) | markup reader (4.3). Both-readers field (product: title price in_stock brand sku rating review_count) -> keep the markup value aside, continue. Other fields -> value found = done (source `structured`) |
| 6 | bool | skip (asked as yes/no after the loop) |
| 7 | all others | candidates (4.4-4.6); any candidate and the field has a question -> ask Laya (all fields in one call); a single candidate and no question and not optional -> take it (`only-candidate`); else empty |
| 8 | after loop | one Laya call for all choice questions, one for all yes/no fields still empty, then reconcile (6), brand check, code clean, currency, old-price rules |

### 4.3 Markup reader

JSON-LD nodes ranked by type order `Product JobPosting NewsArticle Article BlogPosting Recipe Event Hotel LodgingBusiness LocalBusiness Restaurant Movie Book VideoGame SoftwareApplication MobileApplication Course Car Vehicle SingleFamilyResidence House Apartment Residence RealEstateListing Offer TVSeries SoftwareSourceCode WebPage`, others last; nodes of type `BreadcrumbList WebSite SearchAction Organization ItemList ImageObject` skipped (except for kind org). First path that yields a value, then meta keys, then itemprop. Path rule: dotted keys; a digit indexes a list; a list met on a plain key gives its first element.

| Kind | JSON-LD paths | Meta keys |
|---|---|---|
| title | name, headline, title | og:title, twitter:title |
| price | offers.price, offers.lowPrice, offers.0.price, price, baseSalary.value.value, baseSalary.value.minValue, offers.priceSpecification.price | product:price:amount, og:price:amount, price |
| currency | offers.priceCurrency, offers.0.priceCurrency, priceCurrency, baseSalary.currency | product:price:currency, og:price:currency, priceCurrency |
| rating | aggregateRating.ratingValue | |
| count | aggregateRating.reviewCount, aggregateRating.ratingCount | |
| org | brand.name, brand, hiringOrganization.name, organizer.name, manufacturer.name, publisher.name, provider.name, seller.name, offers.seller.name | og:site_name |
| code | sku, gtin13, gtin12, gtin, mpn, productID | |
| text | description | description, og:description, twitter:description |
| image | image.url, image.0, image, thumbnailUrl | og:image, twitter:image |
| bool | offers.availability, offers.0.availability, jobLocationType | product:availability, og:availability, availability |
| beds / baths / area | numberOfRooms, numberOfBedrooms / numberOfBathroomsTotal / floorSize.value | |
| address | address, jobLocation.address, location.address, location.name, jobLocation.0.address | |

Itemprop fallback names: the field's itemprop alias (`title->name, review_count->reviewCount, rating->ratingValue, currency->priceCurrency`), then the last segment of each JSON-LD path. Value = `content`/`datetime`/`href` for meta/link/time, else `content` or text. `original_price` is never read from markup.

### 4.4 Finder candidates (`dom_candidates`, up to 15 per field)

| Kind | Candidates, in order |
|---|---|
| image | image finder (4.6), 12 |
| text | description finder (4.6), 8 |
| original_price | struck prices (4.6) + every price-parser candidate |
| title | `h1` texts (first 3, <= 300 chars), `<title>` prefix, then site names (copyright line, header logo text/alt, `<title>` suffix, domain name in the text) |
| org, person | hint candidates (first 11), site names, parser candidates |
| others | hint candidates + parser candidates |

**Hint candidates**: `<time>` (date), `<address>`, `a[rel=author]`; elements whose attributes contain a hint word (org: brand company employer organizer organiser seller dealer provider store manufacturer publisher developer hiring partner vendor merchant; code: sku asin upc model-number item-number product-id mpn p-code product-code productcode product_code item-code itemcode article-number artnr art-nr product-reference product-ref part-number partnumber model-no ref-no; price: price cost amount salary pay; rating: rating stars score; count: review-count reviewcount rating-count ratingcount reviews ratings votes; address: address location street locality venue neighborhood), value through the kind cleaner, up to 40; then label/value pairs: a label element whose text is exactly a known label (or `Label: value`) and the value in the same text, a child, or the next sibling (or the parent's next sibling). Label lists (multilingual, verbatim in `candidates.LABELS`): org has brand/manufacturer/seller/sold by/marke/hersteller/marque/fabricant/marca/merk/marka/üretici/produttore/producent/бренд/производитель and more; code has sku/asin/upc/model/mpn/isbn/ean/gtin/product code/part number/item #/art.-nr./artikelnummer/réf./código/codice/kod produktu/stok kodu/ürün kodu/артикул/modelo/modell/kód and more. A `Label:` text whose label is not in the list yields nothing (`Company Number: 1129` is not a company).

**Parser candidates**: rating first scans up to 30 elements whose class contains rating/star (class + text + aria-label + title). Then every unit whose text parses for the kind, keeping the deepest element (skip an element when a child parses to the same value), up to 60, deduped, first 12.

**Locator** per candidate (for memory and as a hint to the builder): up to 3 ancestor levels; an id without 3+ digits ends the path; otherwise tag + up to 2 stable classes (`contains(concat(' ',normalize-space(@class),' '),' c ')`), unstable = 2+ digits, prefixes `css- sc- jsx- emotion- tw-`, or `__xxxxx` hash suffix. **Context** = the parent's text (first 90 chars) + ` [class: <stable classes of element and parent>]`.

### 4.5 Element candidates (served mode `CAND_MODE=elements`, `CAND_K=10`)

Not used for kinds image, text and for original_price (finders only).

1. Start with the finder candidates (4.4) in their order. They are not filtered by steps 3-4 (observed).
2. For each unit `i` of `n` (4.1 step 8): `v = value(kind, text)`; skip when empty.
3. price: skip when `instalment(el, text)` (below).
4. count: skip unless the element's/parent's attributes or the text contain a count keyword (`review rating count bewertung avis opinion recensioni degerlendirme yorum opinie отзыв`): a cart badge "1" is not a review count.
5. Score: `3 x (number of field keywords in hay) + (title: +4 for h1, +1 for h2) + (1 - i/n)`. hay = class, id, itemprop, data-testid, aria-label of the element and its parent + the text, lower-cased.
6. code: every unit whose whole text is a code label (`CODE_LABEL_ONLY`, e.g. `SKU:`, `Artikelnummer`, `Model No.`, `Артикул`, `Stok Kodu`) adds the value next to it (next sibling, else parent's next sibling, else its tail) with score `20 + (1 - i/n)`; its context = `"<label> <value>"`.
7. Sort by score desc, then document position; append values not seen (string compare) until K options; dedupe by JSON value; return the first K.

Field keywords: title `title name product heading headline titel titre titulo nome nazwa baslik urun`; org `brand marke marque marca merk marka manufacturer hersteller fabricant fabricante producent vendor maker бренд производитель`; code `sku mpn model code art ref item part ean gtin upc isbn kod codigo codice artikel nummer stok артикул`; price `price preis prix precio prezzo preco cena fiyat prijs pris цена amount sale offer current final`; rating `rating stars star score bewertung note valoracion puan ocena рейтинг`; beds `bed bd bedroom schlafzimmer chambre dormitorio habitacion camere sypialn oda`; baths `bath ba bathroom badezimmer salle bano bagni lazienk banyo`; area `sqft "sq ft" square area size living m2 m² wohnflache surface superficie metraz`; address `address street location city zip adresse direccion indirizzo adres lokalizacja`.

Instalment test: true when the text matches INSTALMENT, or starts `\s*\d{1,2}\s*[x×]\s*(?:de\s*)?\D{0,4}\d`; else in the parent's text, the up-to-40 chars before this amount, cut to the words after the previous number, match INSTALMENT or are just `x`/`x de`; or the 25 chars after start with `/mo|/month|/mes|/monat|/kg|/100 g` or `x N`.

```
INSTALMENT = \b\d{1,2}\s*[x×]\s*$ | \b\d{1,2}\s*[x×]\s*(?:de\s*)?[^\d\s]{0,3}\s*$ | payments?\s+of | instal+ments?\s+of | interest[- ]free
  | afterpay|klarna|sezzle|affirm|zip\s*pay|atome|tabby|tamara|shop\s*pay | pay\s+in\s+\d | cuotas | parcelas? | \d\s*rate\s+da
  | raten | taksit | rat[ay]\b | per\s+month | /\s*mo(?:nth)?\b | al\s+mes | par\s+mois | pro\s+monat | monatlich | mensual | /\s*mes\b
  | /\s*\d*\s*(?:kg|g|l|ml|m2|m²|st|stk|pcs?)\b | per\s+(?:kg|100\s*g|litre|liter|unit)          (case-insensitive)
```

### 4.6 Dedicated product finders

| Finder | Elements | Filters | Score | Cap |
|---|---|---|---|---|
| image | first 400 of `body img`, `source[srcset]`, `a[href*=.jpg/.jpeg/.png/.webp]`; src from `data-zoom-image data-large_image data-large data-full data-original data-src data-lazy-src data-srcset srcset src` (widest srcset entry; data: URIs skipped) | not .svg/.gif; hay (class, id, alt, parent class/id, file name) has none of `logo icon flag payment sprite avatar banner badge rating star social placeholder loader spinner pixel tracking visa mastercard paypal cart close arrow`; width/height attribute not < 120 | `3 x good words (product gallery main zoom primary featured slide hero image photo carousel media produkt produit producto urun galeri bild foto) + 2 x (alt words of 3+ letters shared with <title>) + 2 if max(w,h) >= 400 + (1 - i/N)` | 12 |
| description | div/section/article/p/span/td with <= 40 children, text 60-6000 chars | class/id names a description (`description desc details product-info productinfo overview about beschreibung descripcion descrizione opis aciklama açıklama omschrijving beskrivning описание tab-content summary`) or a `<p>` of 120+ chars; dedupe on first 120 chars | `4 x named + min(len,1500)/500 + (1 - i/N)`; value = first 1000 chars | 8 |
| struck price | `del s strike`, or any element whose class/id matches `old was regular compare list before strike crossed rrp uvp msrp antes barr eski vorher statt original retail normal prev former price--del price-del` | text <= 60 chars, parses as a price; dedupe by value | document order | 8 |

Image identity (used by every comparison): `norm_image` = lower-case scheme+host, path without size suffix (`[-_](\d{2,4}x\d{2,4}|\d{2,4}x|x\d{2,4}|small|medium|large|thumb(nail)?|grande|compact|master|big|zoom|full)|@\dx` before the extension), no query/fragment. `image_key` = file stem without size/scaled/`e\d{10,}` suffix, used when >= 8 chars and not a placeholder name; two URLs are the same photo when their `norm_image` or `image_key` match.

### 4.7 Option label format and option tags

Options are keyed `c0 .. c{n-1}` plus `none: "none of these"`. Each label:

```
label = value_text[:80] + (" " + tags if tags else "") + " | " + context[:100]
value_text = JSON (no ASCII escaping) for objects/lists, else str(value)
example:  {"value": 98, "currency": "USD"} [sale] [near title] | $98.00 $120.00 [class: price now]
```

Option tags (`OPTION_FLAGS`, off by default; models v7/v8 were trained with them on, v5 without: serving MUST match training):

| Tag | Kind | Test (on the tag/class/id of the element and up to 7 ancestors) |
|---|---|---|
| `[struck-through]` | price | element is del/s/strike, or one of the first 3 levels is, or their class/id matches STRUCK (`old was compare regular strike struck crossed line-through before list-price rrp uvp original antes alt vorher ancien prezzo-pieno price-old old-price full-price` as whole tokens) |
| `[sale]` | price | not struck and first 3 levels match SALE (`sale special final current now offer promo discount actual reduced price-new new-price`) |
| `[labelled code]` | code | parent's first 60 chars match `sku mpn ean gtin upc isbn art.-nr item # model ref código codice kod артикул код` |
| `[near title]` | all | unit index within 25 units of the first h1 unit |
| `[related products]` | all | any of the 8 levels matches `related recommend similar upsell cross-sell recent also-like carousel swiper slider you-may product-grid products-list bundle accessor complete-the frequently` |

### 4.8 Constants

| Name | Value | Meaning |
|---|---|---|
| CAND_K | 10 (served), 20 engine default | options per field ("10 were as accurate as 20", 24 Oct) |
| unit text cap | 300 chars (effective) | 4.1 |
| unit children | <= 6 | |
| finder cap | 15 (12 image, 8 description, 8 struck) | |
| parser scan cap | 60 elements, first 12 kept | |
| code label score | 20 + position | labelled codes outrank everything |
| keyword weight | 3 per keyword | |
| h1 / h2 bonus | 4 / 1 | title only |
| near-title window | 25 units | option tag |
| SPANS | off (served) | GLiNER span candidates for org/address/phone/code/count/person, up to 4 per field, threshold 0.2 |

---

## 5. Laya model contract

### 5.1 Library and files

| Item | Value |
|---|---|
| Library | `laya` 0.3.28 (Apache-2.0, Convai Innovations); base weights `convaiinnovations/laya` on Hugging Face, folder `multilingual` |
| Load | `agent = laya.load(model_dir)`; `agent.predict(state, questions, max_len=N)` (alias of `system_one`): all questions answered in one forward pass |
| Router | without a model dir: `laya.Router(preload=True)` routes by language between the english and multilingual checkpoints |
| Model dir | `model.safetensors` (644 MB), `rl_agent_config.json`, `encoder/config.json`, `tokenizer/{tokenizer.json, tokenizer_config.json}`, `questions.json`, `report.json`, `train_report.json` |
| Config (prod-v5) | encoder `jhu-clsp/mmBERT-base`, head_layers 2, max_len 1024, head_max_len 256, max_prefixes 6, amp bf16, fitted temperatures [choice 1.686, score 1.0, noul 1.511] |
| Specialists | one dir per page type: `LAYA_MODEL_DIRS="ecommerce_product=<prod-v5>,real_estate_listing=<re-elements>"`; other types -> `LAYA_MODEL_DIR` or the router. Two types on one dir MUST share one loaded instance. Load all at startup (10-40 s) |
| Live models | product v5 (`prod-v5`); real estate `re-elements` (R2) |

A re-implementation in another language can keep Laya as a Python service behind an internal API (the README's porting note); the contract below is that API.

### 5.2 Questions per page (page type given)

| Call | Questions | State | max_len |
|---|---|---|---|
| picks | one `choice` per field with candidates and a question: `{"type": "choice", "instructions": <field question>, "criteria": {"c0": label, ..., "none": "none of these"}}` | summary_state, 400 chars of text | 512 |
| yes/no | one `noul` per bool field still empty: `{"type": "noul", "instructions": <question>}` | summary_state, 300 chars, plus `evidence` | 512 |
| page type (only when not given) | `site_type` choice over SITE_TYPES descriptions (filtered, 5.10) | summary_state 900 chars + `structured_types` | 512 |
| verify (optional, off) | one noul per value | `{url, title, page_type}` | 1024 |
| user question (optional) | noul / choice / score | summary_state 5000 chars + `extracted`, `price_note` | 2048, multilingual |

State objects:

```json
summary_state = {"url": "...", "title": "<title>[:200]", "h1": "first two h1 texts [:120 each] joined ' / '",
                 "description": "meta description or og:description [:300]", "text": "page text [:chars]"}
yes/no state  = summary_state + {"evidence": "up to 6 snippets of 160 chars around 'in stock', 'out of stock', 'sold out',
                 'add to cart', 'add to basket', 'unavailable', 'available' joined ' … '"}
```

### 5.3 Outputs

```json
{"answers": {
  "price":    {"type": "choice", "choice": "c2", "probabilities": {"c0": 0.01, "c1": 0.02, "c2": 0.95, "none": 0.02},
               "confidence": 0.81, "answer_confidence": 0.93, "action": {"act_probability": 0.97}},
  "in_stock": {"type": "noul", "noul": 0.92, "confidence": 0.92, "answer_confidence": 0.9, "action": {}}}}
```

| Key | Meaning | Used by the engine |
|---|---|---|
| choice | key of the most probable option | yes |
| probabilities | per option | required fill |
| confidence | choice/score: `1 - H(p)/log(k)` (normalised entropy); noul: `max(p, 1-p)` | yes: every `laya:<x>` confidence on a choice is this number |
| answer_confidence | calibrated (temperature + binning) | no (gap 12) |
| noul | P(true) | yes |

### 5.4 Interpretation rules

| Rule | Value |
|---|---|
| Choice `cN` with N < number of options | take option N; source `laya:<confidence>` |
| Choice `none` on a required field (REQUIRED_FILL on) | take the real option with the highest probability; source `laya-fill:<that probability>` |
| Choice `none` otherwise | empty, source `laya:none` |
| Optional field | empty unless confidence >= `OPTIONAL_MIN` 0.3 |
| Per-field minimum | `LAYA_FIELD_MIN` = `sku=0.7`: below -> empty, source `laya-unsure:<conf>`; measured: SKUs under 0.7 were invented on 2 of 3 pages without a visible code and kept 1% of the right ones (screenshot key, 25 Oct) |
| A lone candidate | still asked (Laya may answer none): unchecked single candidates were 12% wrong |
| Yes/no | value `noul >= 0.5`; source `laya:<noul>` (a probability, not a confidence) |
| Remember | a pick with confidence >= `REMEMBER_AT` 0.6 stores its locator (memory for replay, hint for the builder) |

### 5.5 Batching and throughput

- One page = 1 picks call + at most 1 yes/no call (all fields batched inside each call). Page-type given saves the classification call.
- The demo serialises Laya behind one lock per GPU. Measured on one RTX 4090 (v5 class model): 1 worker 2.3 pages/s, 2 workers 4.3, 4 workers 8.3 (8.5 GB); linear, so ~6 workers = ~1M pages/day per GPU. Per page p50 0.12 s / p95 0.23 s (one worker). CPU work (page model + candidates) is most of the latency: p50 92 ms / p95 320 ms after the per-text parse cache.
- `laya` also offers `predict_batch(states, questions)` (several states, one question set) and `Router.predict_batch` (heterogeneous); the engine does not use them (inferred opportunity: picks differ per page, so only the Router variant fits).
- Parse caches: price, rating and count parsing are cached per text (200k entries); skip any text without a digit.

### 5.6 Training rows (`ai/make_train.py`), the contract that keeps training and serving equal

| Row kind | State / questions | Expected |
|---|---|---|
| type | classify_question (all SITE_TYPES) | declared type |
| pick | `summary_state(400)`, `pick_questions(asks)`: same candidates and labels as serving (`field_candidates`, same CAND_MODE, CAND_K, SPANS, OPTION_FLAGS) | `cN` of the candidate equal to the label (`eval.same`), else `none`; a required field whose label is not among the candidates is dropped (never a "none" lesson, `DROP_NONE_MISS`) |
| pick (bool) | yes/no state with evidence, noul per bool field | the label boolean |
| verify | context-check noul per candidate | true for the right one; each wrong one kept with probability `2/len(cands)` |

Specialists train on pick rows only (`--kinds pick`). Split by host: `md5(host) % 10 == 0` -> test, unless held-out sets are given; hosts of every test/dev/sealed set are excluded from training.

### 5.7 Labels (`bench/common.py`)

| Step | Rule |
|---|---|
| Input page | `hidden` = served HTML minus `<script type=application/ld+json>`, every `<meta>` except charset/viewport, and the attributes `itemprop itemscope itemtype itemid property typeof vocab resource`. The model never sees markup at training |
| Page type | only pages that declare their type in JSON-LD (structured_type starts with `ld:`) |
| Consensus | a label is confident when 2+ sources agree, or the only source is the page's markup and the value is visible on the page |
| Product extras | currency (upper, 3 chars), availability, image (`norm_image`), description (first 300 chars) from markup; original_price = the single struck price above `1.01 x price` |
| clean_truth | drop implausible values: address >= 6 chars with a digit; phone 7-15 digits; rating 0-10; price/count > 0; image http URL > 12 chars; text >= 30 chars; currency `[A-Z]{3}`; bool must be boolean. With `visible_only`: drop values the hidden page never shows (numbers in English, decimal-comma and space-grouped forms; image stem present; first 60 chars of a description; currency code or symbol). Junk brand: a menu word (home, shop, store, products, catalog, главная, inicio, startseite, accueil, anasayfa ...), `@handle`, > 40 chars, or the product title itself |

### 5.8 Fine-tuning (`runpod/finetune_laya.py`)

`laya.train.finetune(train.jsonl, base, out, TrainConfig(epochs=3, loss="soft-ce", shuffle_options=("choice",), micro_batch=8, grad_accum=8))`, library default learning rates (encoder 2.5e-5, head 1e-4), base = untuned multilingual. Reports test accuracy before/after. v5: 25,121 pages, 110,514 training items, 1 h 50 on one 4090; test questions 4,917: before 19.9%, after 84.2% (pick 85.4%).

### 5.9 Page type when not given (engine only)

`structured_type`: the page's own JSON-LD type maps to a page type (Recipe, JobPosting, Product/ProductGroup/IndividualProduct, Car/Vehicle, residences, hotels, media, Course, news, local business, SoftwareSourceCode); media on dev hosts -> software_package; Product on a real-estate URL -> real_estate_listing; with ItemList, a listing URL or 3+ nodes -> the listing type unless one node's name matches the page heading (>= 6 chars, length ratio >= 0.6) on a non-home, non-listing URL. Without markup: ingredients + steps -> recipe; 5+ ItemList items -> listing; 12+ priced cards on a product URL -> product. Else Laya chooses (listing URLs restrict the choices; software_package removed except on dev hosts); a markup-declared type has confidence 1.0.

---

## 6. Both-readers reconcile (product pages, `BOTH_READERS=1`, markup visible)

### 6.1 Scope and preferred reader

| Field | Both readers | Wins a disagreement |
|---|---|---|
| price | yes | markup |
| in_stock | yes | markup |
| review_count | yes | markup |
| title | yes | Laya (visible page) |
| brand | yes | Laya |
| sku | yes | Laya |
| rating | yes | Laya |
| currency | special (3.5) | markup |
| description, image, breadcrumbs | no | markup first, Laya only when markup is empty |
| original_price | no | Laya only (markup never read) |

The winner per field is the reader that was right more often on the screenshot answer key for that field (25 Oct).

### 6.2 Algorithm (per field with a markup value `s` and Laya's value `l`, source tag `t:c`)

```
if l not empty and agree(l, s):            keep l;  source = "agree:"  + max(c, 0.97)
elif l empty:                               take s;  source = "structured:0.95"
elif field == price and |s*1000 - l| < 1:   keep l   (markup "62.099" = the page's $62.099, a thousands dot)
                                                     source = t + ":" + min(c, 0.50)
elif field in PREFER_MARKUP or t == "laya-fill":
                                            take s;  source = "structured:0.84"
else:                                       keep l;  source = t + ":" + min(c, 0.50)
```

Taking `s` also takes its locator; a markup price object's currency becomes the price currency.

`agree(a, b)`: booleans by identity; two numbers equal within `max(0.011, 0.5% of b)`; else both lower-cased with `[\W_]+` -> space, equal, or one (> 3 chars) contained in the other as whole words.

### 6.3 Brand check (product, `BRAND_CHECK` on)

1. Shop names = og:site_name, every `<title>` part after the first (split on ` | - – — : `), first label of the host without `www.`; letters and digits only, lower-case, > 3 chars.
2. Brand `b` is a shop name when equal to one, or (`len > 4`) contains or is contained in one.
3. Then search the page text (first 30,000 chars) for a brand line: `(^|\n)\s*(brand|merk|marke|marque|marca|marka|značka|бренд|производитель|виробник|fabricante|hersteller|fabricant|producent|manufacturer|μάρκα|κατασκευαστής)(\s*[:：]\s*|\s*\n\s*)([^\n]{2,40})`; value = text before 2+ spaces or ` | ` ` / `, trimmed of ` .,;`. First value that is not a shop name wins: source `brand-line:0.85`.
4. Else keep the brand, source `<tag>-shopname:` + `min(c, 0.60)` (never "sure").

### 6.4 Confidence values and calibration

| Situation | Tag | Confidence | Calibrated on (code comment) | Re-measured on the sealed set (v5 + both readers, 176 pages; this spec's author, method in 11.6) |
|---|---|---|---|---|
| Both readers agree | `agree` | 0.97 (or Laya's own if higher) | demo set, 299 pages / 25 shops: 97% right | 97.7% right, 615 values |
| Markup only (Laya empty) | `structured` | 0.95 | ~95% | 90.0%, 10 values |
| Disagreement, markup wins | `structured` | 0.84 | 84% | 85.9%, 78 values |
| Disagreement, Laya wins | `laya` / `laya-fill` | <= 0.50 | "keeps at most 0.5" | Laya < 0.7: 33.3%, 39 values |
| Brand = shop name | `*-shopname` | <= 0.60 | not measured (inferred: chosen) | agree-shopname 93.9% (82); laya-shopname 40.7% (27) |
| Brand line found | `brand-line` | 0.85 | not measured (inferred: chosen) | 1 value |
| Markup, field outside both readers | `structured` | 1.0 | - | 100%, 25 values |

### 6.5 Confidence exposed by the API (`autoparser/core/laya.field_conf`)

| Source tag | fieldConfidence |
|---|---|
| `<tag>:<x>` with tag in `[a-z]+(-[a-z]+)*` (laya, laya-fill, agree, structured, brand-line, *-shopname) | x; for `laya`/`laya-fill` on a boolean value: `abs(2x - 1)` (x is a probability) |
| `page`, `only-candidate`, `structured`, `memory` | 1.0 |
| currency with any other tag (`price`, `price+tld`, `inferred:*`) | the price's confidence, or 1.0 without a price |
| value empty | null |

### 6.6 Confidence tiers

| Tier | Rule (night report, 25 Oct) | Fresh shops (145) | Demo shops (299 pages) | Sealed (176 pages) |
|---|---|---|---|---|
| sure | Laya and the page's own data agree (`agree:*`) | 68% of values, 99.0% right | 57%, 98.5% | 56% of filled values, 97.7% right |
| check | they disagree, only one has a value, or the brand is the shop's name | 24%, 82% | | 27%, 86.2% (inferred mapping: `structured:*`, `*-shopname`, `brand-line`, plain markup, derived currency) |
| unsure | Laya alone, low confidence | 8%, 56% | | 5%, 39.4% (Laya <= 0.5) |
| (unassigned) | Laya alone, confidence > 0.5 | | | 11%, 48.3%: decision needed (12, D5) |

The tiers are not in code; the API returns only the number. Proposed thresholds (inferred): sure >= 0.97 with tag `agree`; check 0.6-0.96; unsure < 0.6 or Laya alone.

---

## 7. Autoparser: keys, routing and checks

### 7.1 Key

`key = host + "|" + page_type + "|" + pattern`; host lower-cased without `www.`.

| KEY_MODE | Pattern | Why |
|---|---|---|
| `host` (default) | `/*` | per-pattern keys split 10 of 50 sites into stacks that never filled (24 Oct rehearsal) |
| `pattern` | path generalised per segment (below) | finer, more keys |

Pattern rules (query and fragment ignored; segments containing `=` and empty segments dropped): split a `.html .htm .php .asp .aspx .jsp` extension and keep it; digits only or a UUID -> `{id}`; no word break (`- _ . + ~ %`) and has a digit and length >= 6 -> `{id}`; `\d+[_-][a-z]+` or `[a-z]+[_-]?\d+` (not a locale) -> `{id}`; a word break (and not a locale `^[a-z]{2}([-_][a-z]{2,4})?$`) or longer than 24 -> `{slug}`; the last segment -> `{id}` when digits-only else `{slug}`; else lower-cased as written. Tests are the contract: `/products/mens-wool-runners -> /products/{slug}`, `/us/en/p/poang-...-10580070/ -> /us/en/p/{slug}`, `/homedetails/.../124843289_zpid/ -> /homedetails/{slug}/{id}`, `/JBL-Vibe-Beam/dp/B0DN45YMP6/ref=sr_1_2 -> /{slug}/dp/{id}`, `/catalogue/red-shoe_123.html -> /catalogue/{slug}.html`, `/ -> /`.

### 7.2 Sample stack

Every request on which Laya ran pushes `{rid, url, html (compressed), laya values, laya confidence, locators}`; the stack keeps the last `max(STACK_MAX, 2 x N_LEARN)` = 40. A job sees one sample per URL (the latest). HTML is held in memory only (disk only with `STORE_HTML`), so a restart empties stacks.

### 7.3 States

| State | Served by | Stack grows | Meaning |
|---|---|---|---|
| LEARNING | Laya | yes | collecting samples |
| BUILDING | Laya | yes | create job running |
| ACTIVE | parser; every K-th request also Laya (check) | on checks | parser trusted |
| DEGRADED | parser, K = 10 | on checks | a low check |
| REPAIRING | Laya | yes | repair job running or waiting for samples |
| LAYA_ONLY | Laya | yes | job budget or writer budget used up (terminal until reset) |

### 7.4 Transitions

| From | Event | Condition | To | Counters |
|---|---|---|---|---|
| LEARNING | sample added | held >= N_LEARN (10), samples_seen >= retry_at, no job running, budget left, jobs < 4 | BUILDING (no parser yet) / REPAIRING (a parser existed) | jobs += 1 |
| LEARNING | sample added | jobs >= MAX_JOBS_PER_KEY (4) | LAYA_ONLY | |
| BUILDING / REPAIRING | job accepted | | ACTIVE | K = 25 (create) / 10 (repair); n_since_check = 0; streaks 0; version = max + 1 |
| REPAIRING | repair rejected, old spec passes checks without screenshots on the latest samples | | ACTIVE (old version kept) | K = 10 |
| BUILDING / REPAIRING | job rejected | jobs < 4 | LEARNING | retry_at = samples_seen + N_LEARN |
| BUILDING / REPAIRING | job rejected | jobs >= 4 | LAYA_ONLY | |
| ACTIVE / DEGRADED | check, overlap >= OVERLAP_HIGH (0.95) | | ACTIVE | good_streak += 1, bad_streak = 0; good_streak = 3 -> K up one rung, good_streak = 0 |
| ACTIVE / DEGRADED | check, 0.80 <= overlap < 0.95 | | unchanged | both streaks = 0 |
| ACTIVE / DEGRADED | check, overlap < 0.80 | not repair | DEGRADED | bad_streak += 1, good_streak = 0, K = 10 |
| ACTIVE / DEGRADED | check, overlap < 0.50, or bad_streak reaches 2 | jobs < 4, budget left, held >= 10 | REPAIRING (job starts) | jobs += 1, bad_streak = 0, K = 10 |
| same | same | held < 10 | REPAIRING, pending | jobs unchanged; repair starts when 10 samples are held |
| same | same | jobs >= 4 / writer budget reached | LAYA_ONLY | |
| ACTIVE / DEGRADED | check < 0.80 within the first ROLLBACK_CHECKS (5) checks of a new version, a previous version exists and scores >= 0.95 on the same page | | ACTIVE on the previous version | K = 10, streaks 0, n_since_check 0; the failing check does not count |
| BUILDING / REPAIRING | server restart | | LEARNING | retry_at = 0 |

### 7.5 Routing per request

```
n_requests += 1
if state not in (ACTIVE, DEGRADED): route = laya
else: n_since_check += 1
      if n_since_check >= K: n_since_check = 0; route = both
      else: route = parser
```

The first check is the K-th parser request after activation (`[10, 20, 30]` with K = 10). A missing spec forces `laya`; a parser exception turns the request into `both` for Laya's answer.

### 7.6 K ladder

`K_LADDER = [10, 25, 50, 100, 200]`. Up = next rung above K (200 is the cap). Down = 10 at once on any check below 0.80. New parser 25, repaired or rolled-back parser 10.

### 7.7 Overlap of a check

```
fields  = parser's fields (+ currency when the spec reads a price)        OVERLAP_SCOPE=parser
          minus spec.monitor.skip_laya
for each field:
  both empty                                  -> not judged
  Laya empty                                  -> not judged         (OVERLAP_LAYA_EMPTY=skip; "count" = disagreement)
  Laya confidence < 0.8                       -> not judged         (OVERLAP_MIN_CONF)
  else ok = parser not empty and same(parser, Laya)
overlap = ok / judged   (1.0 when nothing judged)
cross-check: each skip_laya field with 2+ non-empty sources on this page -> judged: ok = every source agrees with the first
             (kind-aware agree, 9.8); overlap recomputed over everything judged
```

`same(a, b)` (from `ai/eval.py`): booleans by equality; lists element-wise, lower-cased; two http URLs by `norm_image` or `image_key`; two ISO instants with offsets within 60 s; two dates the same day (one day apart allowed when only one side carries a time); numbers within `max(0.011, 1% of b)`, or within 0.051 when `|b| <= 10`; strings lower-cased, trimmed of ` ,.;:|-–—`, equal or one (> 3 chars) inside the other, or the same as whole words with punctuation removed.

The comparison uses the parser's own output (before any Laya fill-in). Each check updates the field's agreement stats (fieldConfidence) and keeps the last 6 failing checks for a repair prompt.

Why these defaults: on 62 stored checks of a run, the spec-literal rules (`all`, min conf 0, empty counts) gave 12 degrades and 3 instant repairs from Laya's noise; the defaults gave 5 and 1, and a broken parser still scores 0.

### 7.8 Laya fill-in and "missing"

On a check request, a parser field whose every source is empty, whose rule has `fallback: "laya"`, is filled with Laya's value when Laya's confidence >= `LAYA_CONFIDENT` (0.5) and the field is not in `monitor.skip_laya`. On parser-only requests Laya does not run, so the field stays empty and is listed in `metadata.missing` (when required).

### 7.9 Budgets and concurrency

| Budget | Value |
|---|---|
| Writer spend since the last reset | `WRITER_BUDGET_USD` 25: no new job at or above it (all-time spend kept separately) |
| Per job | $6 hard cap (`JOB_COST_CAP`): the conversation stops, best attempt reported |
| Jobs per key | 4 (create + repairs) |
| Parallel jobs | 6; screenshot workers 2; side tasks 4; harvests 2 |
| Backend referee | 6 endpoint requests per job, stop after 3 good pages |
| Scrape.do | 1 credit plain, 10 with super proxy (escalation on block) |
| Failure capture | 300 pages per site, 100 harvested |

### 7.10 Fetch

Replay: cache only (miss = 404). Live/record: plain Scrape.do GET (`token`, `url`, plus `SCRAPEDO_PARAMS`), then `super=true` when blocked (if `SCRAPEDO_ESCALATE`). Blocked = status != 200, or body < 2,000 chars, or body < 60,000 chars matching `captcha|access denied|robot check|are you a (human|robot)|px-captcha|cf-chl|verify you are human|unusual traffic|request unsuccessful|pardon our interruption`. A 404/410 without a block marker stops escalation. Credits from the `scrape.do-request-cost` header. Timeout 90 s. Record mode writes the cache.

### 7.11 Endpoint-first (optional, off)

`ENDPOINT_FIRST`: when the next request would be a parser request and the spec has a validated endpoint recipe, answer from the site's JSON endpoint without fetching the page (only `endpoint` sources run); fall back to the page when the endpoint fails or a covered required field is empty.

---

## 8. Parser spec format v2

### 8.1 JSON Schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ParserSpec v2",
  "type": "object",
  "required": ["fields"],
  "properties": {
    "key": {"type": "string"},
    "version": {"type": "integer", "minimum": 1},
    "page_type": {"enum": ["ecommerce_product", "real_estate_listing"]},
    "format": {"const": 2},
    "fields": {
      "type": "object", "minProperties": 1,
      "propertyNames": {"description": "a field name of the page type (section 3)"},
      "additionalProperties": {"oneOf": [{"$ref": "#/$defs/rule"}, {"$ref": "#/$defs/rule_v1"}]}
    },
    "endpoint": {"type": "object", "properties": {
      "platform": {"type": "string"}, "name": {"type": "string"}, "template": {"type": "string"},
      "market": {"type": ["object", "null"], "properties": {"country": {"type": "string"}, "currency": {"type": "string"}}},
      "pages": {"type": "integer"}, "judged": {"type": "integer"}, "agree": {"type": "integer"},
      "fields": {"type": "array", "items": {"type": "string"}}, "validated": {"type": "boolean"},
      "credits": {"type": "integer"}, "note": {"type": "string"}}},
    "monitor": {"type": "object", "properties": {
      "skip_laya": {"type": "array", "items": {"type": "string"}}, "cross_check": {"type": "boolean"}}},
    "excluded": {"type": "array", "items": {"type": "object", "required": ["url", "why"],
                 "properties": {"url": {"type": "string"}, "why": {"type": "string"}}}},
    "created_by": {"const": "writer"}, "model": {"type": "string"}, "reason": {"enum": ["create", "repair"]},
    "agreement": {"type": "number"}, "coverage": {"type": "number"}, "validated_on": {"type": "integer"},
    "validated_requests": {"type": "array", "items": {"type": "integer"}, "maxItems": 60},
    "field_rates": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}},
    "checks": {"type": "object", "description": "check report summary (9.8)"},
    "visual": {"type": "object"}, "job_id": {"type": "integer"}, "rollback_version": {"type": ["integer", "null"]},
    "laya_grade": {"type": "object"}, "notes": {"type": "string"}, "broken": {"type": "boolean"}
  },
  "$defs": {
    "kind": {"enum": ["title", "price", "currency", "bool", "rating", "count", "org", "code", "text", "image", "breadcrumbs",
                      "beds", "baths", "area", "address"]},
    "rule": {"type": "object", "required": ["kind", "sources"], "properties": {
      "kind": {"$ref": "#/$defs/kind"},
      "fallback": {"enum": ["laya", null]},
      "sources": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/source"}}}},
    "rule_v1": {"type": "object", "required": ["kind"], "properties": {
      "kind": {"$ref": "#/$defs/kind"}, "xpath": {"type": "array", "items": {"type": "string"}},
      "css": {"type": "array", "items": {"type": "string"}}, "attr": {"type": ["string", "null"]},
      "regex": {"type": ["string", "null"]}, "bool_mode": {"enum": ["exists", "match", null]}}},
    "source": {"oneOf": [
      {"type": "object", "required": ["type", "path"], "properties": {"type": {"const": "jsonld"},
        "path": {"type": "string", "minLength": 1}, "ld_type": {"type": ["string", "null"]}, "regex": {"type": ["string", "null"]}}},
      {"type": "object", "required": ["type", "name"], "properties": {"type": {"const": "meta"},
        "name": {"type": "string", "minLength": 1}, "regex": {"type": ["string", "null"]}}},
      {"type": "object", "required": ["type", "name"], "properties": {"type": {"const": "itemprop"},
        "name": {"type": "string", "minLength": 1}, "attr": {"type": ["string", "null"]}, "regex": {"type": ["string", "null"]}}},
      {"type": "object", "required": ["type"], "properties": {"type": {"const": "dom"},
        "xpath": {"type": "array", "items": {"type": "string"}}, "css": {"type": "array", "items": {"type": "string"}},
        "attr": {"type": ["string", "null"]}, "regex": {"type": ["string", "null"]},
        "bool_mode": {"enum": ["exists", "match", null]}},
        "anyOf": [{"properties": {"xpath": {"minItems": 1}}}, {"properties": {"css": {"minItems": 1}}}]},
      {"type": "object", "required": ["type"], "properties": {"type": {"const": "endpoint"}, "field": {"type": "string"}}}
    ]}
  }
}
```

### 8.2 Runtime semantics

| Step | Rule |
|---|---|
| Page | built exactly as 4.1 (the same tree Laya reads; scripts/styles/svg dropped, block line breaks, sup cents) |
| Sources | tried in list order; the first non-empty value serves the field (`used` = its label, `source` = its type). On check requests every source is evaluated (`per_source`) for the conflict check |
| jsonld | nodes of `ld_type` (one type or `A|B`, searched to depth 4, any nesting) in document order, or the main-entity ranking without ld_type (BreadcrumbList, WebSite, SearchAction, Organization, ItemList, ImageObject, SiteNavigationElement skipped). Path: `.` keys, digit index, `*` maps over a list (value becomes a list), list on a plain key = first item. Optional regex on the raw value (group 1). First node with a non-empty normalised value wins |
| meta | `<meta>` by property/name/itemprop, exact then case-insensitive |
| itemprop | first element with that itemprop: `attr`, else `content`, `href` (link), `src` (img), else text (not for meta) |
| dom | XPath 1.0 selectors in order, then CSS; first selector yielding a non-empty value wins. Value = `attr` or the element's text (XPath may select attributes/text() directly; numbers/booleans from XPath functions become strings). List kinds (breadcrumbs, list, steps) take every match, consecutive duplicates removed |
| regex | case-insensitive, dot matches newline; keeps the first non-null group, else the whole match; invalid regex = empty |
| endpoint | the field's value from the endpoint mapper (only when the service passes endpoint values) |
| Normalise | image -> absolute URL; text -> first 1000 chars; title -> first 300 chars (>= 2 chars); currency -> ISO (3.5); bool -> 3.5; everything else -> the same per-kind cleaner Laya's candidates use (3.5), then for numeric kinds a plain number fallback (`to_number`); JSON-LD values: HTML stripped and entities decoded for title/org/address/text, numbers kept, codes stringified (<= 80 chars), area `{value, unit}`, availability URLs -> booleans |
| Price | a price value `{value, currency}` -> the number; its currency fills `currency` when that field is empty (`used.currency = from:price`) |
| Old price | dropped unless numeric and above the price |
| A failing selector | counts as empty (never an error); an unknown source type is a spec error |

### 8.3 What "missing" means

| Level | Definition |
|---|---|
| runtime `missing` | spec fields whose every source was empty on this page |
| runtime `fallback` | the subset whose rule says `fallback: "laya"` (every field the writer wrote does) |
| API `metadata.missing` | required fields of the page type (original_price excluded) empty after Laya fill-in, including required fields the spec does not cover |
| check | an empty parser field where Laya is confident counts as a disagreement |

### 8.4 Shape validation (before a spec runs or is stored)

Reject when: no fields; a field name not in the page type; a rule with no source; an unknown source type; a dom source with no selector; a jsonld source without a path; a meta/itemprop source without a name; an XPath that does not compile; a CSS selector that does not compile; a regex that does not compile.

### 8.5 Safety rule

No model-written code is ever executed. A spec is data: selectors, dotted paths, attribute names and regexes, interpreted by a fixed runtime. Unknown source types are refused (a `{"type": "python", "code": ...}` source is a test case). Inferred hardening for a port: run regexes with a time limit or a linear-time engine (the demo uses Python `re`, which can backtrack).

### 8.6 Example (format 2, shortened)

```json
{"key": "shop.example.com|ecommerce_product|/*", "version": 2, "page_type": "ecommerce_product", "format": 2,
 "fields": {
   "price": {"kind": "price", "fallback": "laya", "sources": [
     {"type": "dom", "xpath": [], "css": [".price .now"], "attr": null, "regex": null, "bool_mode": null},
     {"type": "jsonld", "ld_type": "Product", "path": "offers.price", "regex": null},
     {"type": "endpoint"}]},
   "currency": {"kind": "currency", "fallback": "laya", "sources": [
     {"type": "meta", "name": "product:price:currency", "regex": null}]},
   "in_stock": {"kind": "bool", "fallback": "laya", "sources": [
     {"type": "jsonld", "ld_type": "Product", "path": "offers.availability", "regex": null},
     {"type": "dom", "xpath": ["//button[@name='add' and not(@disabled)]"], "css": [], "attr": null, "regex": null, "bool_mode": "exists"}]}},
 "monitor": {"skip_laya": ["sku"], "cross_check": true},
 "endpoint": {"platform": "shopify", "name": "shopify_product_js", "template": "{origin}/products/{handle}.js?country={market}",
              "market": {"country": "AU", "currency": "AUD"}, "pages": 3, "judged": 12, "agree": 12, "fields": ["price"], "validated": true},
 "created_by": "writer", "model": "qwen3.5-27b", "reason": "repair", "agreement": 1.0, "coverage": 0.92, "validated_on": 30,
 "rollback_version": 1}
```

---

## 9. Parser-builder agent

### 9.1 Job input and side tasks

| Input | Content |
|---|---|
| samples | every sample the key holds at job start (one per URL): URL, HTML, Laya values, confidences, locators |
| old spec, failing checks | repairs only: current spec fields (<= 12,000 chars) and the last 6 failing live checks (<= 6,000 chars) |
| samples_fn | the key's stack now: new requests during the job are validated too |

Started in parallel with the first model call: plain screenshots of `VISUAL_PAGES + 2` (5) diverse samples; backend endpoint check for the first 3 of them.

### 9.2 Model call

| Parameter | Value |
|---|---|
| Model | `qwen3.5-27b` (`WRITER_MODEL`) on an OpenAI-compatible server: `POST {WRITER_BASE_URL}/chat/completions` |
| Mode | `max_tokens` 64,000; the schema of 9.5 as `response_format` (the reply is one JSON object); effort `xhigh` only for providers that take an effort |
| Errors | refusal, `max_tokens` stop, API status/connection errors -> the job fails with the redacted message (client retries 3, timeout 900 s) |
| Caching | breakpoints: system prompt (same for every job while the settings are), the samples block of the first turn, and the last block of the latest user turn; no others |
| Prices used for accounting ($/M tokens) | `WRITER_PRICE_IN` (input) and `WRITER_PRICE_OUT` (output) from the environment, default 0 |
| Ledger | every call: ts, key, attempt, phase, model, stop reason, secs, tokens, cost (never reset) |

### 9.3 System prompt (verbatim; `@ACCEPT@` = AGREEMENT_ACCEPT as a percentage, `@EXCLUDE@` = EXCLUDE_MAX)

```text
You build web-page parsers for a scraping API. A parser is a declarative JSON spec that a small runtime
executes on every page of one site and page type; no code you write is executed. It will run on thousands of pages of
the site, so it must be right on every page the site has, not only on the samples you see. Accuracy matters more than
speed: the build takes as long as it needs.

What you get: sample pages of the site, each with its URL, a reduced HTML, the page's JSON-LD as flat `path = value`
lines, and the output of Laya, a fast AI extractor that served these pages until now. Laya is usually right but not
always: it sometimes picks a related product, an announcement bar, a size guide or the wrong price. Treat its output as
a strong hint, never as the truth. The truth is what the page visibly shows for its MAIN item (the product, or the
listing), not for recommendations, recently viewed items, bundles, menus or the footer.

Spec: per field, an ordered list of sources. The runtime tries them in order and the first one that yields a value
serves the field, so later sources are backups: give a field 2-3 independent sources whenever the page offers them
(e.g. a DOM element and the JSON-LD), so a template change that breaks one source does not empty the field. Every
source of a field is also run on every sample and they must agree with each other. Source types:
- jsonld: {"path": "offers.price", "ld_type": "Product"} - a dotted path into the page's JSON-LD (see the JSON-LD
  lines per sample). A digit indexes a list (offers.0.price), "*" maps over a list (itemListElement.*.name), a list met
  on a plain key gives its first item. ld_type picks the node type ("Product", "Product|ProductGroup",
  "BreadcrumbList"; found at any depth); null = the page's main entity. Values are normalised by the field's kind
  (availability URLs -> true/false, "1299.00" -> 1299, HTML stripped from text).
- meta: {"name": "og:image"} - a <meta> tag by property / name / itemprop.
- itemprop: {"name": "sku", "attr": null} - the first element with that itemprop: its content attribute (or attr),
  else its text.
- dom: {"xpath": [...], "css": [...], "attr": null, "regex": null, "bool_mode": null} - XPath selectors in order, then
  CSS; the first selector that yields a non-empty value wins. The value is the element's text (whitespace collapsed,
  block elements separated by newlines) or the attribute named by attr; an XPath may also select an attribute or
  text() directly. regex (case-insensitive) keeps group 1 (or the whole match). Bool fields: bool_mode "exists" (true
  when the selector matches anything, false otherwise) or "match" (true when regex matches the selected text).
Unused keys of a source are null / []. Text values are normalised by the field's kind with the cleaners Laya uses, so
select text in the form the page shows it ("$185", "4.6 out of 5", "1,234 reviews", "4 bd"); do not pre-strip symbols.
A price whose text holds a currency symbol also fills currency. An old price that is not above the price is dropped.
The DOM is the full page with scripts, styles, noscript and svg removed; <meta> tags are available. The HTML you see is
reduced (attributes trimmed, long pages cut to the regions around the values): write selectors for the full page.

Choosing sources:
- price: what the buyer pays now for the main item as shown (the sale price when on sale). JSON-LD offers.price is a
  good backup but can be another variant, a range's low end or stale; when it differs from the visible price, the
  visible price is right.
- currency: "$" alone is ambiguous (USD, AUD, CAD, NZD, MXN, ...) and "kr" too: when the page states the ISO code
  (JSON-LD offers.priceCurrency, meta product:price:currency or og:price:currency, "AUD" next to the price), give
  currency its own source with that code first; the price text's symbol is only a fallback.
- original_price: only a struck-through / "was" / compare-at price of the main item, never the current price.
- in_stock: the main item's availability (JSON-LD offers.availability, an enabled add-to-cart button, a sold-out label).
- sku, brand: the main item's own (JSON-LD sku / mpn / brand.name, itemprop, a labelled spec row), never one of a
  related item, a size, a category, or the shop's own name unless the shop is the brand.
- description: the main item's description (the DOM block, with JSON-LD description or meta description as backups).
- image: the main item's photo (og:image, JSON-LD image, or the first gallery image).
- Selectors must hold on every page of the site: ids, itemprop, data-* attributes, stable class names and structure;
  no hashed or build-generated classes (css-1x2y3z, sc-abc123, jsx-123, random suffixes), no positional indexes into
  long lists, no text that names one specific item.

Required fields, which must not be empty on any page that shows them:
  ecommerce_product: title, price, currency, in_stock, brand, sku, description, image; original_price whenever the
    page shows a struck-through / old price
  real_estate_listing: title, price, currency, bedrooms, bathrooms, area, address, description, image
Include other fields when the pages show them consistently.

A parser is accepted only when all of this holds on every sample the site has sent so far (pages you have not seen
included), and it is re-checked whenever new pages arrive:
1. Values equal the best reference for each value: your own screenshot verdicts first, then the site's backend API
   (when one was found), then the page's own JSON-LD / microdata (for values your parser read from the DOM), then
   Laya's confident values (left out for fields where the stronger references show Laya is wrong on this site).
   At least @ACCEPT@ of the judged values must agree.
2. Required fields are filled on every page that shows them (proof: JSON-LD / meta / itemprop on the page, your
   screenshot verdict "missing", or Laya with high confidence).
3. No two sources of a field disagree on any page: a disagreement is a defect, so fix the wrong source or drop it.
4. Screenshot review: you see rendered pages with the element each field came from outlined and labelled with the
   field name, and you confirm each value; every value you judge must be confirmed.
Samples that are not a page of this type at all (the URL redirected to the home page or a category, a 404 page, an
empty shell) can be set aside in not_product_pages with the reason; at most @EXCLUDE@ of the samples.
Live, the parser serves the traffic and Laya re-checks it every K-th request on the fields where Laya proved reliable.

Response (one JSON object):
- fields: the full spec, every field you include with all its sources. In a review turn: [] keeps the current spec
  unchanged; otherwise return the full corrected spec.
- verdicts: one per (page, field) you were asked to judge in the last message; [] when it had no screenshots.
- not_product_pages: sample URLs that are not pages of this type, with the reason ([] if none).
- screenshot_requests: up to 3 sample URLs you want rendered and judged next, e.g. to settle a disagreement where you
  believe the reference is wrong ([] if none).
- notes: one or two short sentences on what you relied on.
```

### 9.4 First user turn (content blocks)

1. Samples block (cached): `URL pattern (key)`, page type; one line per field: `- name (kind K, required): <question> [<kind help>]`; per field Laya stats over the samples (`filled N, confident N (>= 0.5), distinct values N`); then per sample: URL, Laya's values with confidences, Laya's elements for confident picks (up to 8 `field -> locator`), JSON-LD flat `path = value` lines (values cut at 90 chars; 3,500 chars for samples with HTML, 1,500 otherwise; WebSite, SearchAction and SiteNavigationElement nodes left out; lists cut to 3 items plus `path.* = (N items)`), and for the first `WRITER_HTML_SAMPLES` (5) samples the reduced HTML (9.12), for the rest `(HTML not shown; your parser is validated on this page too.)`.
2. Repairs only: the current spec, the recent failing live checks, `Write a corrected spec for the samples above (they are the latest pages).`
3. `Write the parser spec for this site and page type (verdicts: [], since no screenshots yet).`

Kind help appended to each field line: price "the current price the buyer pays, as shown ('$1,299.00'); the currency symbol in the same text fills currency"; currency "ISO code; filled from the price text's symbol, or give it its own source (...)"; bool "yes/no; a DOM source needs bool_mode 'exists' ... or 'match' ..."; breadcrumbs "a selector matching every crumb element in order, or JSON-LD BreadcrumbList itemListElement.*.name"; beds "text like '4 bd'"; baths "'3 ba'"; area "'1,884 sqft', or JSON-LD floorSize"; image "main image URL (attr src/content/href, og:image, JSON-LD image)"; others one short line each (`core/writer.py KIND_HELP`).

### 9.5 Structured output schema (one schema for every call of a job)

```json
{"type": "object", "additionalProperties": false,
 "required": ["fields", "verdicts", "not_product_pages", "screenshot_requests", "notes"],
 "properties": {
  "fields": {"type": "array", "items": {"type": "object", "additionalProperties": false, "required": ["name", "kind", "sources"],
    "properties": {"name": {"enum": ["<field names of the page type>"]}, "kind": {"enum": ["<kinds of the page type>", "text"]},
      "sources": {"type": "array", "items": {"type": "object", "additionalProperties": false,
        "required": ["type", "path", "ld_type", "name", "xpath", "css", "attr", "regex", "bool_mode"],
        "properties": {"type": {"enum": ["jsonld", "meta", "itemprop", "dom"]},
          "path": {"type": ["string", "null"]}, "ld_type": {"type": ["string", "null"]}, "name": {"type": ["string", "null"]},
          "xpath": {"type": "array", "items": {"type": "string"}}, "css": {"type": "array", "items": {"type": "string"}},
          "attr": {"type": ["string", "null"]}, "regex": {"type": ["string", "null"]},
          "bool_mode": {"enum": ["exists", "match", null]}}}}}}},
  "verdicts": {"type": "array", "items": {"type": "object", "additionalProperties": false,
    "required": ["page", "field", "verdict", "shown_value", "note"],
    "properties": {"page": {"type": "string"}, "field": {"enum": ["<field names>"]},
      "verdict": {"enum": ["ok", "wrong", "missing", "not_shown"]},
      "shown_value": {"type": ["string", "null"]}, "note": {"type": ["string", "null"]}}}},
  "not_product_pages": {"type": "array", "items": {"type": "object", "additionalProperties": false, "required": ["url", "why"],
    "properties": {"url": {"type": "string"}, "why": {"type": "string"}}}},
  "screenshot_requests": {"type": "array", "items": {"type": "string"}},
  "notes": {"type": "string"}}}
```

(The demo writes `anyOf [string, null]` for the nullable members.) The response becomes a v2 spec: fields keyed by name, only the keys of each source type kept, empty selectors removed, every field `fallback: "laya"`.

### 9.6 Review turn

| Part | Content |
|---|---|
| Per page (letters A, B, C ... in first-seen order) | `Page X: <url> (N screenshot tile(s), top of the page first; boxes = the element each field came from, labelled with the field name)` + the image tiles |
| Values | per page: every field with a value or required: `field: <value> [DOM, outlined 'field' \| from the price text \| <source label>] -> JUDGE` or `-> already judged <verdict>`; then `Laya read: ...` with confidences; `Site backend API (<recipe>): ...` |
| Instructions (verbatim) | `ok` the value is what the page shows (for an empty value: the page shows no such value) · `wrong` the page shows a different value; put the value it shows in shown_value · `missing` the parser is empty but the page shows the value; put it in shown_value · `not_shown` the parser has a value the screenshot does not show (e.g. a SKU that is not printed). Use the page letter. Prices: compare the number and the currency the page shows for the main item; text: the beginning of the text is enough; image: is the outlined image the main item's photo |
| Check report | agreement vs needed, by reference, coverage, required filled per field, source conflicts, backend agreement, fields where Laya proved wrong, what is not accepted yet, failures grouped by kind and field (4 examples each, 40 lines max) |
| Extra HTML | reduced HTML (12,000 chars) of up to 2 failing pages the writer has not seen |
| Tail | not last: fix and return the full spec, or `fields: []`; ask for screenshots in `screenshot_requests` if a reference looks wrong. Last attempt: verdicts only, `fields: []` |
| Spec cannot run | `Your spec cannot run: <error>. Return the full corrected spec.` |

A verdict binds to the value it judged: when a later spec changes that value on that page, the verdict is stale and the value must be judged again.

### 9.7 Loop

```
spec = write()                                                  # call 1
for attempt in 1..WRITER_MAX_ATTEMPTS (4):
    samples = stack now (new requests included)
    report = validate(spec, samples, references)                 # 9.8
    if report.accepted: done (ok)                                # e.g. a fix that changed no judged value
    pages = screenshot pages needing a verdict + pages the writer asked for (max 6)
    render pages with outlines; reply = review(pages, report, last = attempt == 4)
    fold verdicts, set-aside pages, screenshot requests
    report = validate(spec, samples, references + new verdicts)
    keep the best attempt by (accepted, screenshot ok share, lowest required fill rate, -conflicts, agreement)
    if report.accepted:
        re-validate on the stack now; still accepted (or no new samples) -> done (ok)
    stop if spend >= $6, or the reply has no new spec and no screenshot requests
    if reply.fields: spec = reply.fields
not ok -> report the best attempt (the key goes back to LEARNING)
```

At most 1 write + 4 review calls per job. A fix written in the last review cannot be judged.

### 9.8 Acceptance rules (`checks.validate`)

Per (page, covered field), references in order of strength; the strongest present judges:

| # | Reference | Condition |
|---|---|---|
| 1 | screenshot verdict | verdict ok/wrong/missing on this exact value; truth = the value (ok) or `shown_value` |
| 2 | backend endpoint | field in REFEREE_FIELDS, endpoint and parser both have a value |
| 3 | page data (JSON-LD/microdata/product meta) | field in REFEREE_FIELDS, parser value did not come from jsonld/itemprop; meta never counts for title/org; brand only from `brand.name`, `brand`, `manufacturer.name`, itemprop brand |
| 4 | Laya | confidence >= 0.5 |

REFEREE_FIELDS: product `price original_price currency in_stock sku brand`; real estate `price bedrooms bathrooms area`.

Weak-reference demotion: a weak reference (Laya, page data) that the strong one (screenshot, endpoint) contradicts on a field 2+ times and on 30%+ of the comparisons is not used for that field on this site (`laya_unreliable`, `page_data_unreliable`: ex-VAT JSON-LD prices, cheapest-variant og:price, Laya's related-item SKUs). Laya "junk": a field where every screenshot page with a confident Laya value (>= 0.8) shows no such value.

Kind-aware `agree` (referees, source cross-check): empty never agrees; booleans by equality; numeric kinds and objects within `max(0.011, 1%)`; image by file name without size suffix (`_800x`, `-thumb`, `_grande` ...); currency case-insensitive; code letters and digits only, equal; lists: the shorter equals the end of the longer (a trail with or without Home); text: first 60 letters/digits equal when >= 30; else `same` (7.7).

Accepted when no reason applies:

| Reason | Rule |
|---|---|
| nothing judged | 0 judged values |
| agreement | agreed / judged < `AGREEMENT_ACCEPT` 0.85 |
| coverage | (scope covered) parser's fields hold < `COVERAGE_MIN` 0.5 of Laya's confident values |
| required | any required field filled on < `REQUIRED_FILL_MIN` 100% of pages that show it; "shows it" = page data, a screenshot `missing`, or Laya >= `REQUIRED_LAYA_CONF` 0.8 (not junk/unreliable fields); a screenshot `ok` on an empty value removes the requirement |
| conflicts | share of 2+-source values where a source disagrees with the first > `SOURCE_CONFLICT_MAX` 0 |
| set aside | pages the writer set aside > `EXCLUDE_MAX` 30% of samples |
| stale | (screenshot pages exist) any value with a value or a required field on a screenshot page has no verdict for its current value |
| screenshots | judged ok share < `VISUAL_MIN_OK` 100% (`not_shown` and optional `missing` do not count) |

### 9.9 Finishing the spec

- Endpoint: per field, judged = pages with both endpoint and parser values; a field whose every judged value agrees gets an `{"type": "endpoint"}` source appended; the recipe is stored with its market and `validated = pages >= 2 and agree/judged >= 0.9`.
- `monitor.skip_laya` = `laya_unreliable` + fields where Laya, at the live threshold (0.8), agreed on < 70% of >= 3 judged pages: live checks do not compare these with Laya, they cross-check the field's own sources.
- `excluded` = set-aside pages with reasons.
- Stored with: version, reason, agreement, coverage, validated_on, validated_requests (last 60), field_rates, checks summary, visual verdicts, rollback_version, laya_grade.

### 9.10 Backend recipes (public, unauthenticated GETs only; no cookies or tokens)

| Platform | Fingerprint in HTML | Endpoint | Mapper |
|---|---|---|---|
| shopify | `cdn\.shopify\.com\|Shopify\.theme` | `{origin}{locale prefix}/products/{handle}.js?country={CC}`; CC and currency from `Shopify.country` / `Shopify.currency.active` in the page, else the stored market | variant = `?variant=` id, else first available, else first; price and compare_at in cents / 100; original_price only if > price; in_stock = available; brand = vendor; sku = variant sku; image = featured_image |
| woocommerce | `/wp-content/plugins/woocommerce\|woocommerce-` | `{origin}/wp-json/wc/store/v1/products?slug={last path segment}` | prices in minor units (`currency_minor_unit`); price, regular_price (original if higher), price_range min; currency_code; is_in_stock; average_rating; review_count; brands; sku; categories -> breadcrumbs |
| union_street_media (real estate) | `usmre\.com\|unionstreetmedia` | `{origin}/api/listings/?listingId={id from /listing/<id>/}&standardStatus=Active,Active Under Contract,Pending,Coming Soon,Closed` | listPrice (USD), bedroomsTotal, bathrooms = total or full + 0.5 x half, buildingAreaTotal sqft, address.display |

Other fingerprints (no recipe yet): prestashop, opencart, salesforce_cc, insales, nextjs, magento, bigcommerce, wordpress, custom. Platform = majority over the first 12 samples. A page counts when the mapper returns >= 3 fields. Replay mode reads the endpoint cache only (404s cached too).

### 9.11 Screenshots

| Item | Value |
|---|---|
| Source | the stored HTML (no second fetch): scripts and noscript removed, `<base href=page URL>` inserted after `<head>` |
| Browser | headless Chromium, viewport 1280 x 1400, JS on, only document/stylesheet/image/font requests allowed |
| Timing | content load 15 s, then `load` up to 8 s; shoot what rendered |
| Tiles | 1400 px tall, up to 3, shrunk to 1024 px wide; sent: tile 1 plus any tile holding a visible outlined box, max 3 |
| Outlines | one labelled 3 px box per element (fields on one element share `price+currency`); colours cycle through 10; images from JSON-LD/meta are outlined via the `<img>` whose src/srcset/data-src contains the file stem |
| Page choice | `VISUAL_PAGES` (3) of 5 candidates: richest page first (most Laya-filled fields), then each next one farthest by Jaccard over features (filled fields, booleans, body classes, size bucket); a blank render (grayscale 96x105 stddev < 6) is skipped |

### 9.12 HTML reduction for the prompt

Drop script, style, noscript, svg, template, iframe, link, canvas, video, audio, object and comments. Keep attributes `id class itemprop itemtype itemscope href src content property name type value datetime alt title aria-label role rel for data-testid data-test data-qa data-price data-product-id data-sku data-id data-component data-section-type data-qa-id lang` and any other `data-*` <= 40 chars (not data-src/srcset); href/src/content cut at 160, class at 120. Head = `<title>` + up to 40 metas (4,000 chars). Collapse whitespace. Over the cap (30,000): windows around the first 3 occurrences of each Laya value (number forms `1,299.00`, `1299.00`, `1,299`, `1299`; text first 60 and first 25 chars) and the first `<h1`, half-width `max(800, min(6000, budget / (2 x hits)))`, merged, starting at a tag boundary, joined by `<!-- ... cut ... -->`.

### 9.13 Cost and time per build

| Agent | Jobs | Time per job | Source |
|---|---|---|---|
| First agent (no screenshots, effort high, 1 retry) | 21 (24 Oct) | 12-56 s | README |
| Current agent (screenshots, backend, effort xhigh, 4 attempts), accepted creates | 59 (25 Oct) | 90-717 s, median 186 s | `data/events.jsonl` |
| Current agent, failed (non-budget) | 4 of 63 | up to 966 s | same |
| Offline rebuild of 8 sites | 8 | 2-9 min | night report |

---

## 10. Storage, retention and settings

### 10.1 Tables

| Table | Columns | Notes |
|---|---|---|
| keys | key PK, host, page_type, pattern, state, k, n_requests, n_since_check, parser_version, good_streak, bad_streak, n_laya, n_parser, n_checks, jobs, samples_seen, retry_at, last_overlap, note, created_ts, updated_ts | the only hot row per request |
| requests | id PK, ts, key, url, route, fetch_ms, laya_ms, parser_ms, total_ms, status (pending/ok/fetch_failed/laya_failed), fetch_source, credits, parser_version, k, error | index key |
| outputs | request_id, source (laya/parser), data JSON, confidence JSON, meta JSON (parser: used, source, missing, fallback, filled_from_laya) | |
| parsers | (key, version) PK, spec JSON, reason, agreement, created_ts, writer_tokens_in, writer_tokens_out, cost_usd, active | one active per key |
| comparisons | request_id, key, overlap, per_field JSON `{field: {parser, laya, ok, skipped?, check?, sources?}}`, parser_version, ts | index key |
| samples | key, request_id, url, html_path (null unless STORE_HTML), ts | |
| jobs | id PK, key, reason, status (running/ok/kept old/failed/dropped (reset)), started_ts, ended_ts, n_samples, attempts, agreement, version, model, tokens_in, tokens_out, cache_read, cache_write, cost_usd, error, coverage, attempt_log JSON, checks JSON, visual JSON, backend JSON, validated_on | spend = SUM(cost_usd) |

Files: replay cache (`cache/<sha1(url)>.html.gz` + `index.jsonl`), endpoint cache (`cache/endpoints/`), `events.jsonl`, `writer_ledger.jsonl`, `credits.json`, `settings.json`, screenshots `shots/<key>/<job>/<letter>-a<attempt>-t<n>.png`, failure store `failures/<host>__<page_type>/{meta.json, pages.jsonl, html/}`.

### 10.2 Retention (as built)

| Data | Kept |
|---|---|
| keys, requests, outputs, parsers, comparisons, samples, jobs | until `POST /v1/reset` (deletes every row); no TTL |
| sample HTML | memory, last 40 per key; disk only with STORE_HTML (deleted on reset) |
| replay and endpoint caches, events log, writer ledger, screenshots | forever (never pruned) |
| failure store | survives resets; retention policy not set (suggested 12 months, deletion on request: `specs/failure-capture.md`) |
| in-memory | last 400 events, 500 latencies per route, 40 overlaps and 6 failing checks per key |

A production port needs TTLs for requests/outputs and the caches (inferred).

### 10.3 Autoparser settings (`AP_<NAME>` env < `settings.json` < `POST /v1/settings`; type-checked; `OVERLAP_BREAK <= OVERLAP_LOW <= OVERLAP_HIGH` enforced)

| Name | Default | Meaning |
|---|---|---|
| KEY_MODE | host | host: one parser per site + page type; pattern: per URL pattern |
| N_LEARN | 10 | samples before a build |
| STACK_MAX | 40 | samples held per key |
| AGREEMENT_ACCEPT | 0.85 | agreement to accept a parser |
| AGREEMENT_SCOPE | covered | covered (parser's fields + COVERAGE_MIN) or all |
| COVERAGE_MIN | 0.5 | share of Laya's confident values the parser must cover |
| LAYA_CONFIDENT | 0.5 | Laya value counts as confident |
| MAX_JOBS_PER_KEY | 4 | jobs before LAYA_ONLY |
| REQUIRED_FILL_MIN | 1.0 | required filled on pages that show them |
| REQUIRED_LAYA_CONF | 0.8 | Laya confidence that proves a page shows a field |
| SOURCE_CONFLICT_MAX | 0.0 | allowed share of disagreeing sources |
| EXCLUDE_MAX | 0.3 | share of samples the writer may set aside |
| VISUAL_CHECK | true | screenshot review |
| VISUAL_PAGES | 3 | pages judged per job |
| VISUAL_MIN_OK | 1.0 | share of screenshot verdicts that must be ok |
| BACKEND_CHECK | auto | auto (cache only in replay) / live / off |
| BACKEND_MAX_REQUESTS | 6 | endpoint requests per job |
| ENDPOINT_FIRST | false | serve parser requests from the endpoint |
| ROLLBACK_CHECKS | 5 | checks during which a new version can roll back |
| K_START / K_AFTER_REPAIR | 25 / 10 | K at activation |
| K_LADDER | [10, 25, 50, 100, 200] | rungs (rising list) |
| OVERLAP_HIGH / OVERLAP_LOW / OVERLAP_BREAK | 0.95 / 0.80 / 0.50 | good / degrade / repair at once |
| GOOD_STREAK_UP / BAD_STREAK_REPAIR | 3 / 2 | streaks |
| OVERLAP_SCOPE | parser | parser's fields or all |
| OVERLAP_MIN_CONF | 0.8 | Laya values under this are not judged |
| OVERLAP_LAYA_EMPTY | skip | skip or count |
| WRITER_MODEL | qwen3.5-27b | on the server at `WRITER_BASE_URL` (below) |
| WRITER_EFFORT | xhigh | low, medium, high, xhigh, max |
| WRITER_MAX_TOKENS | 64000 | per call |
| WRITER_MAX_ATTEMPTS | 4 | spec versions per job |
| WRITER_HTML_SAMPLES / WRITER_HTML_CHARS | 5 / 30000 | samples shown as HTML / cap each |
| WRITER_RETRY_LOW_OVERLAP | true | unused by the current loop (gap 12) |
| WRITER_BUDGET_USD | 25.0 | spend since reset |
| MODE | replay | live, record, replay |
| SCRAPEDO_ESCALATE | true | retry blocked pages with super=true |
| SCRAPEDO_PARAMS | {} | extra Scrape.do params |
| FETCH_TIMEOUT_S | 90 | |
| USE_MARKUP | true | both readers; false = Laya alone, markup hidden |
| STORE_HTML | false | sample HTML on disk |
| FAILURE_CAPTURE | true | grade Laya on every accepted parser |
| FAILURE_LAYA_ACC | 0.85 | failure-site threshold |
| FAILURE_MAX_PAGES / FAILURE_HARVEST_PAGES | 300 / 100 | pages kept / harvested per site |
| FAILURE_PAGE_TYPES | ecommerce_product | |
| DEMO_* | urls file, concurrency 32, focus 6, focus max 20, stagger 40, rounds 3, delay 20 ms | demo driver only |

Process env: `AP_WRITER_PARALLEL` 6, `AP_SHOTS_PARALLEL` 2, `AP_DATA_DIR`, `AP_PORT` 8077; the writer: `WRITER_BASE_URL`
(default `http://127.0.0.1:11434/v1`), `WRITER_API_KEY` (only if the server needs one), `WRITER_PRICE_IN` / `WRITER_PRICE_OUT`
($ per million tokens, default 0).

### 10.4 Engine settings (environment)

| Name | Engine default | Served (autoparser) | Meaning |
|---|---|---|---|
| LAYA_MODEL_DIRS | - | product=prod-v5, real estate=re-elements | specialists |
| LAYA_MODEL_DIR / LAYA_CHECKPOINT | - / auto | - | general model / router choice |
| LAYA_MAX_LEN | 512 | 512 | token budget of field calls |
| CAND_MODE / CAND_K | finders / 20 | elements / 10 | candidate source / options |
| SPANS | 1 | 0 | span-model candidates |
| OPTION_FLAGS | 0 | 0 (v5) | option tags; 1 for v7/v8 |
| BOTH_READERS | 0 | 1 | reconcile (needs markup visible) |
| REQUIRED_FILL | 1 | 1 | required fields never "none" |
| LAYA_OPTIONAL_MIN | 0.3 | 0.3 | optional fields |
| LAYA_FIELD_MIN | sku=0.7 | sku=0.7 | per-field minimum |
| LAYA_REMEMBER_AT | 0.6 | 0.6 | locator memory |
| LAYA_VERIFY_MIN | 0.35 | (verify off) | context check rejection |
| INSTALMENT_FILTER, COUNT_NEEDS_WORD, CODE_STRICT, CODE_CLEAN, BRAND_CHECK | 1 | 1 | page-reading fixes of 25 Oct |
| FORCE_TYPE | - | - | page type for benchmarks |

### 10.5 What a product model is shown (round v10, 27 Nov 2026)

Every switch below is off by default: with them off the engine answers as before. They change what the model reads
(its options and the page summary), so **a model is served with the switches it was trained with**; the training rows
are built by the same code (`training/teacher_rows.py`, `ai/make_train.py`). Nothing here reads a list or a table
built from training data: each one hands the model something the page being parsed shows. Product pages only.

| Name | Values | What the model gets |
|---|---|---|
| BRAND_OPTS | 2, 3, 4 | brand options in front of the page's short elements, read from this page only (`ai/brand_read.options_live`): a brand row, a brand element, words of the product title that the page also prints as an entry of their own, the title's start, the shop's name as printed. 3: more of the title's own words (up to 18 options). 4: also the name in the web address and the parts of the browser title beside the product's name. (1 is the older variant, made for a brand name list that was removed on 18 Dec 2026; not for a v10 model) |
| STOCK_EVIDENCE | 1, 2 | for the yes/no questions: the page's stock signals as text (buy button and its state, availability words, the page data's value). 2: the evidence stands first in the summary, so a long title cannot push it past the 512 tokens |
| MARKUP_OPTS | 1, 2 | the value of the page's own data is one of the options, marked "page data", and the model decides (no reconcile step for these fields). 2: the mark also says when the visible page prints that value nowhere |
| OPT_FMT | 2 | compact option text ("433 EUR", marks before the text), so more of each option fits the 256 tokens the question gets |
| OPTION_FLAGS | 1 | marks on options (struck through, labelled code, in a related-products block) |
| LIVE_OPTS | `review0+codes+oldprice` | options read live: a zero where the page prints "0 reviews"; codes printed beside a code label; a struck price beside the price, marked on both |
| PRICE_CUR_EXT, BRAND_RANK | 1 | more printed currencies in the price reader; brand options that the title contains move up (both from 26 Nov) |

After the model has answered (small and fixed, no page-specific rule):

| Name | Values | What it does |
|---|---|---|
| LAYA_TAKE_MIN | `field=p,...` | an optional field for which "none" scored highest: the best real option is returned when its probability is at least p (source `laya-take`). With LAYA_OPTIONAL_MIN / LAYA_FIELD_MIN this is the dial between leaving a field empty and answering it |
| LAYA_DATA_STANDS | `field=c,...` | with MARKUP_OPTS: an answer that differs from the page's own data with a confidence under c gives way to that data (source `structured-stands`) |
| READ_FIXES | `sku,currency,tidy` | no answer of the model is replaced: a picked code loses a label or bracket still attached (`sku`, `tidy`); the currency, which is not a question the model answers, is read off the price it picked: the code printed beside it, the page's own data, the country's currency for a bare amount (`currency`). (`1` / `2` are the rule sets of 26 Nov, which overrule the model: not for a model trained with the switches above) |
| BRAND_CHECK | 0 | the 25 Oct brand check is off for these models (it replaced shop-name brands) |

Serving line of a model in row format v5 (v6: `BRAND_OPTS=4`):
`PRICE_CUR_EXT=1 BRAND_RANK=1 BRAND_OPTS=3 STOCK_EVIDENCE=2 MARKUP_OPTS=2 OPT_FMT=2 OPTION_FLAGS=1
LIVE_OPTS=review0+codes+oldprice BRAND_CHECK=0 READ_FIXES=sku,currency,tidy`, with the dial and the table measured for
that model (the round's `REPORT.md` names them). `minimal/tests/test_live_inputs.py` covers each switch.

---

## 11. Evaluation protocol

### 11.1 Screenshot answer key (`bench/gold_label.py`)

| Item | Rule |
|---|---|
| Input | the page rendered from its markup-stripped HTML (9.11 renderer, 2 tiles of 1400 px at 1024 px) + its visible text (9,000 chars starting 1,500 before the h1) |
| Labeller | an AI model, effort high, structured output |
| Rules | only what a shopper sees; ignore related products, cart, banners, coupons and instalments; price = current price of the default selection (sale price when on sale), as a number; original_price = struck/"was" price; currency = ISO of the displayed price ("$" decided from the shop's country); in_stock null when the page says neither; brand + `brand_where` (label/title/shop/none); sku copied exactly + its label; rating/review_count only when a number is shown; `page_ok` false for non-product pages |
| Product schema | page_ok, title, price, price_text, price_note, original_price, currency, in_stock, brand, brand_where, sku, sku_label, rating, review_count, notes |
| Real estate | title, price, price_text, currency, bedrooms, bathrooms (total shown, 2.5), area + area_unit (not lot size), address |

### 11.2 Scoring (`bench/score_gold.py`)

Pages with `page_ok`. Fields: title, price, original_price, currency, in_stock, brand, sku, rating, review_count (real estate: title, price, currency, bedrooms, bathrooms, area, address). Per field on pages that show it: right / wrong / empty; on pages that do not: "filled anyway" (cannot be judged). brand with `brand_where = none` counts as not shown. Match: title `same` or `same` of the part before ` | `; sku equal after removing whitespace `- _ .` and lower-casing; prices, rating, beds, baths, area within `max(0.011, 0.5%)`; review_count integer equality; currency upper-case; else `same`. Image and description are not judged by the key.

### 11.3 Sets

| Set | Pages judged | Shops | Use |
|---|---|---|---|
| demo | 299 | 25 held-out shops | tuning reference |
| fresh | 145 | 145 never-seen shops | tuning reference |
| real-traffic test | 134 | | Laya alone |
| training sample | 192 | | label quality |
| real estate | 85 | | listing model |
| **sealed (lockbox)** | 176 (179 labelled, 932 shown values) | 25 shops outside every crawl, eval set, demo, fresh set and explorer list; 8 pages a shop | release gate |

Sealed protocol (`bench/lockbox.sh`): fetch -> tasks with raw and hidden HTML -> answer key (<= 200 pages, 8 per shop) -> every model run with markup hidden and with both readers, plus the demo configuration (all 25 Oct fixes off) -> scored once. Nobody looks at its errors before that scoring, and no rule is tuned on it afterwards. `bench/gold_suite.sh` runs every model the same way on demo, fresh and real-traffic sets.

### 11.4 Acceptance targets

Sealed set, product (176 pages, 932 shown values):

| Run | Right | Wrong | Empty |
|---|---|---|---|
| markup-built key (old answer key) | 83.3% | 2.9% | 13.8% |
| v5 as in the 24 Oct demo (fixes off, markup hidden) | 79.5% | 17.3% | 3.2% |
| v5, Laya alone (markup hidden, fixes on) | 79.6% | 16.5% | 3.9% |
| **v5 + both readers (live)** | **89.5%** | **8.8%** | 1.7% |
| v6 / v7 / v8 + both readers | 89.8 / 88.8 / 89.4% | 8.6 / 9.4 / 9.1% | |

Per field, v5 + both readers, sealed:

| Field | Shown | Right | Wrong | Empty | Filled where not shown |
|---|---|---|---|---|---|
| title | 176 | 95.5% | 4.5% | 0% | 0/0 |
| price | 165 | 93.3% | 6.7% | 0% | 7/11 |
| original_price | 24 | 33.3% | 62.5% | 4.2% | 32/152 |
| currency | 165 | 100% | 0% | 0% | 7/11 |
| in_stock | 158 | 98.7% | 1.3% | 0% | 18/18 |
| brand | 144 | 78.5% | 21.5% | 0% | 32/32 |
| sku | 65 | 76.9% | 23.1% | 0% | 54/111 |
| rating | 10 | 100% | 0% | 0% | 43/166 |
| review_count | 25 | 40.0% | 0% | 60.0% | 21/151 |

| Target | Value |
|---|---|
| "sure" values (sealed) | 56% of filled values, **97.7% right** (615 values) |
| "sure" values (fresh / demo) | 68% at 99.0% / 57% at 98.5% |
| Fresh shops, v5 + both readers + final rules | 88.8% right / 8.3% wrong |
| Demo shops, same | 88.1% / 8.3% (from 78.0% / 19.3%) |
| Real-traffic test, Laya alone (v5) | 74.2% / 18.9% |
| Real estate, R2 (85 pages) | 86.3% right / 9.0% wrong; price 73.0%; beds 93%, baths 89%, area 95%; address 85.4% |
| Parser builder (8 rebuilt sites) | 466 of 466 screenshot values confirmed (old parsers: 53 wrong + 20 missing) |
| Laya latency, one 4090 worker | p50 0.12 s / p95 0.23 s |
| Parser runtime | < 20 ms per page target; p50 7 ms on ~400 kB pages; parser route p50 38 ms vs Laya route p50 1.1 s (run 3, replay) |
| Laya calls saved | 85% (run 3), 94% (run 1) |

### 11.5 Older field-accuracy suite (markup-built key)

`bench/compare_fields.py` and `ai/eval.py` score against labels built from each page's own markup (hidden from the model): v5 77.7% on held-out demo shops (742 pages, 4,185 labels), 77.0% real-traffic test, 85.8% marked-up test; stress tests with classes scrambled 74.6% and attributes removed 74.1%. The screenshot key showed this key misses values (price absent on 44% of demo pages that show one) but is rarely wrong, so it under-reports both errors and gains.

### 11.6 How the sealed tier numbers in 6.4 and 6.6 were computed

By the author of this spec, from `bench/results/laya-laya-lb-v5-both.jsonl` and `gold/gold_lockbox.jsonl` (in the run folder) with `score_gold.match`: each filled value is grouped by its engine source tag; `sure` = tag `agree:*`. Scripts in the session scratchpad, not in the repo.

---

## 12. Known gaps and open decisions

### 12.1 Gaps found in code and results

| # | Gap | Evidence | Effect |
|---|---|---|---|
| G1 | **Fixed 25 Oct, 23:45.** Failure capture graded nothing in the running service: `service._run_job` passed the stored report summary, which has no per-page `outputs`, to `failures.grade`. Now `writer.run_job` returns `outputs` (per validated page, kept out of the stored spec) and the service grades with them; regression test `test_accepted_job_returns_the_outputs_failure_capture_grades` | `writer.py` return value, `service.py` grade call | was: loop B silent |
| G2 | original_price is the weakest field: 33% right / 62.5% wrong on the sealed set, filled on 32 of 152 pages without one | sealed score | wrong discounts |
| G3 | Brand 78.5%, SKU 76.9% (SKU filled on 54 of 111 pages that show none), review count 60% empty | sealed score | |
| G4 | Instalment, code-strictness and count-word filters apply only to element candidates, not to the finder candidates that come first and can fill all K slots (sealed sample: SKU `$25.00` at Laya 0.98) | `cand_modes.element_candidates` | wrong options reach Laya |
| G5 | The 10x old-price rule exists in the engine, not in the parser runtime | `engine.py` 564 vs `parser_runtime.run` | parser can return product ids as old price |
| G6 | Currency rule 4 (local dollar) cannot apply to `inferred:page`, which is computed later | `engine.py` 545-557 | dead branch |
| G7 | Availability values other than InStock/OutOfStock/SoldOut/Discontinued read as empty (PreOrder, BackOrder, LimitedAvailability, InStoreOnly, OnlineOnly) | `norm_value` | required field empty |
| G8 | Area shape differs by source: number from engine markup, `{value, unit}` from DOM and the runtime's JSON-LD | `LD_KEYS area`, `norm_structured` | unit lost |
| G9 | Builder prompt says real estate requires description and image; checks and fields.py do not | `writer.SYSTEM` vs `fields.py` | prompt/check mismatch |
| G10 | `fieldConfidence` on Laya choices is normalised entropy, not the calibrated `answer_confidence` laya returns; calibration of the both-readers numbers rests on the demo set (agree 0.97 held on sealed; markup-only 0.95 measured 90% on 10 values; shop-name 0.6 under-states agree-shopname at 93.9%) | 5.3, 6.4 | thresholds on confidence are approximate |
| G11 | No tier rule for Laya-alone values above 0.5 (11% of sealed values, 48% right); tiers are not in the API | 6.6 | clients cannot act on tiers |
| G12 | Setting `WRITER_RETRY_LOW_OVERLAP` no longer read; README out of date (says USE_MARKUP false, effort high, 32k tokens, one retry, 49 tests; code: true, xhigh, 64k, 4 attempts) | `settings.py`, `README.md` | porting from the README gives other behaviour |
| G13 | Laya route responses carry no `sources` or `missing`; parser routes return only spec fields: response shape depends on the route | `service.scrape` | clients must handle both |
| G14 | Live checks use Laya as the referee although Laya is wrong ~10% of the time: noise repairs (5 on two sites in run 2) are damped by min conf 0.8, skip-empty and `skip_laya`, not removed | README run 2 | spend on false repairs |
| G15 | Client-rendered pages screenshot blank with scripts off; with no renderable page the visual check is skipped and acceptance needs no screenshot verdict | `reasons()` only checks `if v["pages"]` | SPA sites get weaker builds |
| G16 | Sample HTML is memory-only: a restart empties stacks; repairs wait for 10 fresh Laya samples | README, `defer_repair` | Laya load after restarts |
| G17 | One GPU lock, one SQLite connection, in-process state: no horizontal scaling as built | `laya.py`, `store.py` | port needs a queue and a shared store |
| G18 | Engine requests still open: confidence of "none" dropped (`laya:none`); bool source is a probability; specialist loaded twice when types share a dir (worked around) | PROGRESS.md | |
| G19 | Regex in specs runs on a backtracking engine with no time limit | `parser_runtime._apply_regex` | inferred ReDoS risk |
| G20 | No retention or TTL on requests, caches, screenshots or the failure store | 10.2 | storage growth, PII |
| G21 | `Page.small()` caches the first unit list whatever cap later callers pass (effective 300 chars) | 4.1 | must be replicated or fixed deliberately |

### 12.2 Open decisions

| # | Decision | Options | Recommendation (source) |
|---|---|---|---|
| D1 | Rebuild the 50 demo parsers with the current agent | A all 50 (~40 min) · B only sites with known wrong values · C let repairs do it | A before the demo (night report) |
| D2 | Price of a sold listing (real estate) | A sold price · B list price · C both fields | C: price = list, sold_price = sold (night report) |
| D3 | Brand on own-brand shops | A shop name is the brand · B empty unless a brand is printed | A, flagged "check" (night report) |
| D4 | Parser labels as training data at scale | A 500 shops · B 2,000 shops · C not now | A after v8 shows the label fixes (night report); blocked on the writer model's licence (failure-capture spec) |
| D5 | Tier of Laya-alone values with confidence > 0.5 | A check · B unsure · C keep by field (title check, others unsure) | B until a per-field threshold is measured: 48% right on the sealed set (author) |
| D6 | Expose tiers in the API | A `fieldTier` next to `fieldConfidence` · B document thresholds only | A (author, inferred) |
| D7 | Old-price 10x rule in parsers | A add to the runtime · B leave to the builder | A, same behaviour on both routes (author) |
| D8 | Real-estate failure capture | A after a PII review · B never | A (settings comment) |
| D9 | Next accuracy lever | A more training on markup labels · B better labels (labels from AI-written parsers: 258/259 right, SKU coverage 16% -> 43%, brand 54% -> 98%) | B: v5-v8 plateaued within ~1.5 points (PRODUCT-RESULTS) |
| D10 | Image and price recall | candidate recall first: image 73%, price 88% | PRODUCT-RESULTS "Open" |
| D11 | Confidence thresholds for v5 | redo per-field thresholds (B answered 27.6% of fields at 96.7% precision at 0.92; per-field 46.5% at 97.2%; brand never reaches 95%) | PRODUCT-RESULTS "Open" |
