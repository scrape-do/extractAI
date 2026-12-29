# Modifying extractAI: the code map, every switch, adding a field, a reader or a page type

Every change to how a page is read goes in `ai/` (the engine) or `listing/` (list pages and reviews), behind an
environment switch that is off by default, with a test that shows the switch off changes nothing. `minimal/` (the
HTTP service) carries copies of both; `scripts/sync_minimal.py` keeps them in step. The models themselves change only
by retraining ([retraining.md](retraining.md)).

## 1. Code map

| Folder or file | What it is | Read first |
|---|---|---|
| `ai/engine.py` | `parse(html, url, memory, hide_structured)`: page type (memory, `FORCE_TYPE` or the router), the page's structured data, options per field, the model's picks, the answer rules; also the router (`router_page_type`) | its top docstring and the switch blocks |
| `ai/fields.py` | the fields of every page type (`FIELDS`), with kind, question, required or optional | |
| `ai/candidates.py` | the page model (`Page`), the structured-data reader (`structured`), value parsers per kind (`PARSERS`), the older finders | |
| `ai/cand_modes.py` | the options the model sees: `CAND_MODE=elements` reads every short element, ranks it by kind, keeps `CAND_K` | |
| `ai/r2_readers.py`, `ai/date_reader.py`, `ai/re_*.py`, `ai/v21_marks.py`, `ai/brand_*.py`, `ai/fix_*.py`, `ai/stock_*.py` | readers and rules behind switches (section 2) | each file's docstring |
| `ai/speed.py` | `SPEED=1`: one encoder pass per question on a CPU | |
| `ai/make_train.py` | training rows from labelled pages, with the same option builder as serving | |
| `listing/` | list pages (rules, Laya-listing, readers) and the reviews reader (`reviews.py`) | `listing/README.md` |
| `minimal/` | the HTTP service: `server.py`, `core/` (models contract, tier 2), `engine/` and `listing/` (copies) | `minimal/README.md` |
| `minimal/core/templates.py`, `signature.py`, `pagetype.py` | tier 2's keys for sites with several structures: which key a page belongs to (URL words, template signature, the router only when they cannot decide), the guard, `page_type_mismatch` | `templates.py`'s docstring; [engine.md](engine.md) section 5 |
| `autoparser/` | the first service, with a dashboard and demo; the parser builder, routing, checks | `autoparser/README.md` |
| `playground/` | the web UI and its API over `minimal/` | `playground/README.md`, `playground/API.md` |
| `training/`, `decision_bench/`, `runpod/` | retraining: rows, training on rented GPUs, reading models | [retraining.md](retraining.md) |
| `bench/` | scorers and tools for answer keys | [retraining.md](retraining.md#4-measure) |
| `models/serving.json`, `scripts/serve.py`, `scripts/addons.py`, `scripts/sync_minimal.py` | the serving configuration, the runner, the packs, the sync | [engine.md](engine.md) |

## 2. Every environment switch

The engine reads its switches once, when it is imported (`SPEED` at every call). "Used by" names the models whose
serving line sets the switch (`models/serving.json`); "default" means no model sets it. "Common" = every Laya field
model (`common_env`).

### Weights and page type

| Switch | Default | What it does | Used by |
|---|---|---|---|
| `LAYA_MODEL_DIRS` | empty | `page_type=folder,page_type=folder`: one model per page type; a page's questions go to its type's model | every field model (`serve.py` sets it) |
| `LAYA_MODEL_DIR` | empty | one model for every page type without its own | none |
| `FORCE_TYPE` | empty | the page type when the caller gives none (a request's page type still wins) | every field model |
| `OWN_FIELDS` | empty | fields of your own: a JSON file or its text (`ai/own_fields.py`, [Make it yours](../make-it-yours.md)) | none; the installed command sets it from `~/.extractai/own/<page type>/` |
| `LAYA_CHECKPOINT` | `auto` | with no model configured, a general Laya model from the Hugging Face Hub (`auto`, `english`, `multilingual`): it downloads | none; set `FORCE_TYPE` and a model so it never loads |
| `LAYA_MAX_LEN` | 512 | tokens per question row (512 of them for the options) | common: 1024 |
| `ROUTER_MODEL` | empty | the router's folder; `parse()` takes the page type from it when none is given | router |
| `ROUTER_STATE` | empty | `cueL`: a list-cue line and 2,400 characters of text, the state the router was trained on; empty: the older 900-character state | router: `cueL` (never without it) |

### The options the model chooses from

| Switch | Default | What it does | Used by |
|---|---|---|---|
| `CAND_MODE` | `finders` | `elements`: every short element of the visible page can be an option, ranked by the field's kind | common: `elements` |
| `CAND_K` | 20 | options per field | common: 10; job and real estate: 20 |
| `SPANS` | 1 | a span model proposes extra options (it needs its own weights, on the GPU by default) | common: 0 |
| `SPANS_THRESHOLD`, `SPANS_DEVICE`, `SPANS_MODEL`, `SPANS_CHARS` | 0.2, `cuda`, `base`, 4000 | the span model's settings | none |
| `OPTION_FLAGS` | 0 | short tags on each option: struck-through, related products, near the title, labelled code, sale | product, business, discussion: 1 |
| `OPT_FMT` | 1 | how an option is written; `2`: a price as "433 EUR", the tags in short form, class names, then text (the model must be trained with it) | product, business, discussion: 2 |
| `INSTALMENT_FILTER` | 1 | instalment amounts ("4 x $38.75") are not price options | default |
| `COUNT_NEEDS_WORD` | 1 | a bare "1" (cart badge) is a review count only when its element names reviews | default |
| `CODE_STRICT` | 1 | a product code has a digit or is an upper-case token | default |
| `PRICE_CUR_EXT` | 0 | product pages: currencies as printed ("146,20 EUR", "￥46,200", "1,467,000원") become price options | product |
| `BRAND_RANK` | 0 | product pages: a brand named in the title ranks up; text with amounts, links or many words ranks down | product |
| `BRAND_OPTS` | 0 | product pages: brand options from the page's brand places. `1` the first variant; `2` the live page only; `3` = `2` plus title words; `4` = `3` plus the shop's name | product: 3 |
| `BRAND_READ_OVER`, `BRAND_READ_PREFIX`, `BRAND_READ_RESPACE`, `BRAND_READ_THIN`, `BRAND_READ_WIN` | 4.0, 0, 0, 0.5, 3.0 | how much evidence the brand reader needs (`ai/brand_read.py`) | none |
| `MARKUP_OPTS` | 0 | product pages: the page's own value becomes one of the model's options (`2`: marked whether it is printed); the model must be trained with it | product: 2 |
| `STOCK_EVIDENCE` | 0 | the availability question sees the buy button and stock words first (`2`: that evidence leads) | product: 2 |
| `LIVE_OPTS` | empty | product option marks read from the live page, `+`-separated: `review0`, `codes`, `oldprice`, `datacodes`, `oldmain`, `brandsrc`, `ratescope`, `shopname`, `shopdata`, `oldmain2` | product: every one but `oldmain2` |
| `READER_PLUS` | empty | extra options the models were trained with: vehicle mileage, job location, salary and company, hotel street-line address. `1` = the three page types, or a list of them; other types untouched | job, vehicle, hotel: 1 |
| `DATE_READER` | empty | extra date options (`<time>`, date attributes, more month spellings, day ranges) for event, article and job. `1` = the three, or a list | event, article: 1 (job is served without it) |

### Real estate (real-estate pages only)

| Switch | Default | What it does | Used by |
|---|---|---|---|
| `RE_FINDERS` | off | bedrooms, bathrooms and area in the forms portals print ("2 Full Baths", "Square Feet: 1,021") | real estate |
| `RE_MARKUP_GUARD` | off | the markup reader's two slips: a breadcrumb as the address, a floor area under 10 | real estate |
| `RE_AGENT_GUARD` | off | the agency's node in the page data is never the listing's title or address | real estate |
| `RE_RENT` | 0 | monthly rent first among price options on rental pages | real estate |
| `RE_LANG` | off | the words for bedrooms, bathrooms and area in other languages | real estate |
| `RE_PRICE_STRICT` | off | price options must read as a price | real estate |
| `RE_FORMS` | off | a card flag on options and the portals' room and area forms | real estate |
| `RE_KIND` | off | the page's kind in the model's state, an area flag on area options | real estate |
| `RE_FORMS2`, `RE_FORMS3` | off | monthly prices first (`RE_FORMS3` needs `RE_FORMS2`) | real estate |
| `RE_FORMS4` | off | French bath words, Turkish "3+1" rooms, Japanese layouts and 10,000-yen units (needs `RE_FORMS3`) | real estate |
| `RE_NONE_KEEP` | empty | a required field keeps the model's "none" when its probability is at least this | real estate: 0.95 |
| `RE_BATH2`, `RE_BATH3`, `RE_BED2`, `RE_PRICE2`, `RE_CTX2`, `RE_CUR2`, `RE_ADDR_GUARD`, `RE_FILL_MIN` | off | more readers; the released model was trained without them | none |
| `RE_AREA3`, `RE_BATH4` | off | area before its square-feet label, acres and hectares, commercial floor tables; US "5.1 Bathrooms" as 5 (`ai/re_area3.py`, with `RE_FINDERS`); the released model was trained without them | none |

### After the model: the answer rules

| Switch | Default | What it does | Used by |
|---|---|---|---|
| `BOTH_READERS` | 0 | product pages: the page's data and the model's reading are both kept; agreeing values are sure, a disagreement goes to the field's more reliable reader | common: 1 (it acts on product pages only) |
| `PREFER_MARKUP` | `price,in_stock,review_count` | which reader wins a disagreement under `BOTH_READERS`, per field (`none`: the model always) | default |
| `REQUIRED_FILL` | 1 | a required field the model answered "none" gets the best real option | product: 1 (also the default) |
| `LAYA_OPTIONAL_MIN` | 0.3 | an optional field below this confidence is left empty | product: 0 |
| `LAYA_FIELD_MIN` | `sku=0.7` | per field: left empty below this confidence | product: `sku=0.05` |
| `LAYA_TAKE_MIN` | empty | per field: the best real option is taken over "none" at this probability | product: `rating=0.5,review_count=0.3` |
| `LAYA_DATA_STANDS` | empty | per field: under this confidence a model answer that differs from the page's data gives way to the data (with `MARKUP_OPTS`) | product: `price=0.7,in_stock=0.8,brand=0.6` |
| `LAYA_VERIFY_MIN` | 0.35 | the context check's floor (`parse(..., verify=True)`) | default |
| `LAYA_REMEMBER_AT` | 0.6 | the confidence at which a value's location is remembered for the site's URL pattern | default |
| `BRAND_CHECK` | 1 | brand rules: a shop-name pick is never sure; a "Brand:" line wins | product: 0 |
| `CODE_CLEAN` | 1 | product codes lose attached labels | default |
| `READ_FIXES` | 0 | rule sets that read the page again after the model: `1` (brand, review0, sku), `2` (+ price, codes, stock, brand2), or a list | product: `sku,currency,tidy` |

### Speed

| Switch | Default | What it does | Used by |
|---|---|---|---|
| `SPEED` | 0 | on a CPU, one encoder pass per question when a call would carry 10% or more padding; every field value identical on 1,000 pages checked; no effect on a GPU | none by default; safe for every model |

### List pages and reviews (`listing/`)

| Switch | Default | What it does | Used by |
|---|---|---|---|
| `LISTING_READER_V3` | off | entry title and price reader v3 (includes v2; do not also set `LISTING_READER_V2`) | list pages |
| `LISTING_READER_V4` | off | titles that hold the entry's price are replaced; cents joined to their whole (needs V3) | list pages |
| `LISTING_READER_V5` | off | prices only: page-marked and CSS-struck old prices, instalments and fees after every other price, currencies drawn as images or icons, Nordic "399:-" (needs V3; `listing/values_v5.py`) | list pages |
| `LISTING_ENTRIES_V2` | off | main-list cleanup: drops what is not an entry | list pages |
| `LISTING_READER_V2`, `LISTING_ADS_V3` | off | older readers and sponsored rules | none |
| `LISTING_REVIEWS` | off | the reviews reader (`serve_reviews()` returns None without it) | reviews |
| `LISTING_REVIEWS_V3` | off | reader v3: star forms, score labels, label words never an author | reviews |
| `LISTING_REVIEWS_MODELS` | `listing/reviews_models/` | the folder of `reviews_v0.json` and `card_v1.json` | reviews (`serve.py` sets the pack's folder) |
| `LISTING_REVIEWS_V4`, `LISTING_REVIEWS_V5`, `LISTING_REVIEWS_FINDER`, `LISTING_REVIEWS_FINDER_EXPAND`, `LISTING_REVIEWS_FINDER_MODE`, `LISTING_REVIEWS_FINDER_THR` | off, off, empty, off, `union`, 0.5 | more readers to try: rating forms, US dates, a trained finder for review cards | none |

### Training rows and benchmarks (not read when serving)

| Switch | Default | What it does |
|---|---|---|
| `DROP_NONE_MISS` | 1 | rows leave out questions whose label is on the page but not among the options (`2`: optional fields too) |
| `ABSENT_NONE` | empty | fields asked with the answer "none" where the page's data lacks them, comma list (pass it as its own variable, never inside another comma list) |
| `EXACT_FIRST`, `ROW_KINDS`, `ROW_MARKS` | off | row-builder details (`ai/make_train.py`) |
| `PRODUCT_EXTRA_LABELS` | 1 | extra product labels in row builds and bench (`bench/common.py`); kept in the product line for bench scripts |
| `BENCH_MARKUP` | off | `bench/run.py` and `decision_bench/record.py` parse pages with their markup (as served) |

Research paths of `listing/` (`LISTING_OUT`, `LISTING_RUN`, `LISTING_EVAL`, `LISTING_SHOTS`, `LISTING_SAVE_ROOT`,
`LISTING_BROWSER_SLOTS`, `FACTORY_ROOT`, `FACTORY_API_APPROVED`, `MAXPAGE`, `DETAIL_PAGES`, `EVAL2_IN`, `EVAL2_OUT`,
`C_FIELDS`, `C_K`, `C_LABELS`, `C_ROWS`, `VALIDITY_*`, `LL_FP`, `LL_SMOKE`): set them to your own folders before running the
training scripts of the list model.

### Services and tools

| Switch | Where | What |
|---|---|---|
| `SCRAPE_AI_MODELS` | `scripts/serve.py`, `scripts/addons.py` | the folder the model packs install into; no default |
| `SCRAPE_AI_RUN` | `training/` | the folder of training and evaluation data (rows, labels, gates) it reads and writes; set your own |
| `SCRAPE_AI_FINAL`, `SCRAPE_AI_CARDS` | `scripts/addons.py build` | where the final weights and the cards are, to rebuild the model packs |
| `SDOAI_*` | `minimal/core/config.py` | the HTTP service: device, models folder, page types per process, tokens, port (`minimal/README.md`) |
| `AP_*` | `minimal/core/settings.py`, `autoparser/core/settings.py` | the autoparser's thresholds (`AP_N_LEARN`, `AP_WRITER_BUDGET_USD`, ...) |
| `PG_*` | `playground/` | the playground's models root, memory and disk guards (`playground/API.md`) |
| `SCRAPE_DO_TOKEN`, `WRITER_API_KEY`, `RUNPOD_API_KEY` | `.env` | fetching, parser builds (the writer key only if its server needs one), renting GPUs; read by scripts, never printed |
| `WRITER_BASE_URL`, `WRITER_PRICE_IN`, `WRITER_PRICE_OUT` | `.env` or the environment | parser builds: the writer model's OpenAI-compatible server (default `http://127.0.0.1:11434/v1`, a local server such as Ollama, vLLM or LM Studio) and its prices for the spend cap ($ per million tokens, default 0) |
| `BUDGET_USD` | `runpod/pod.mjs` | the spend cap of its ledger (`runpod/ledger.json`, never committed) |

### Keys, templates and the router (tier 2, `minimal/core/`)

A key is host + page type + URL pattern + template (`host|type|pattern`, then `|t2`, `|t3` ...). Settings are `AP_<NAME>`
or `POST /v1/settings`; the defaults were set on two real mixed sites (kleinanzeigen.de cars and flats, eBay items and
eBay Motors cars) and synthetic sahibinden-shaped pages (`minimal/tests/test_templates.py`).

| Switch | Default | What |
|---|---|---|
| `TEMPLATES` | true | false: one key per host + type + pattern, and `page_type` must be given |
| `TEMPLATE_MIN` | 0.80 | under this similarity a page is never the same template |
| `TEMPLATE_STRICT` | 0.97 | a key's guard threshold until its own pages (from its 6th) give it a range; also the ceiling |
| `TEMPLATE_SLACK` | 0.02 | guard threshold = the second-lowest of the key's own scores (the lowest under 6) minus this |
| `TYPE_MARGIN` | 0.05 | how much closer another type's key must be to count as clear evidence without the router |
| `URL_MIN` | 3 | pages before a key's URL words (in 60% of its URLs) count |
| `ROUTER` | auto | auto: the router answers when the resolution needs it and `ROUTER_MODEL` is set; off: never |
| `ROUTER_MIN` | 0.80 | router score that overrules the caller's page type (`page_type_mismatch`) |
| `ROUTER_CONFIRM` | 3 | a key's first pages whose type the router confirms; after that it is trusted |
| `MAX_TEMPLATES` | 6 | template keys per host + type + pattern |
| `SPLIT_MIN` | 1 | failed checks outside the parser's own pages before a split (instead of a repair) |

To change how pages are told apart: the features are in `signature.features()` (regex passes; keep every pattern
starting with a literal, or the speed goes), URL words in `templates.url_words()`, the decisions in
`templates._auto()` and `templates._given()`. Which pages a key learns from is `service._sure()`: only pages that fit
the key, that the router confirmed, or (no router answer) that the caller typed and that are close enough. Keep that
rule: a page learned by mistake widens the key's range and pulls more pages of the other structure in.

## 3. Add a field to a page type

Most fields need no change to the engine: describe them in a file, as in [Make it yours](../make-it-yours.md). `ai/own_fields.py`
hangs them into the engine at the start (`OWN_FIELDS`). Go on here when a field needs its own reader or rules.

1. `ai/fields.py`: add `F("<name>", "<kind>", "<question>")` to `FIELDS["<page type>"]` (`required=True` when every
   page of the type has it, `optional=True` for a field many pages lack).
2. A new kind needs a value parser in `ai/candidates.py` (`PARSERS`), the markup paths that carry it (the structured
   reader's table, next to `"replies": ["commentCount", ...]`), and its words in `ai/cand_modes.py` (`KEYWORDS`).
   The discussion model's `replies` and `poster` kinds are a complete small example. Don't reuse the kind `code`: its
   labels are read SKU first, whatever the field is called.
3. The model has to learn the question: build rows with it (`ai/make_train.py` reads `FIELDS`) and retrain
   ([retraining.md](retraining.md)). A field a model was not trained on gets weak answers.
4. Tests and the sync: sections 6 and 7.

## 4. Add a reader (more options from the page)

A reader adds options the model can pick; it never overrules the model's answer, and it reads only the live page
(nothing built from training or corpus data is read at serving time).

1. A new module in `ai/` with `enabled()` reading its switch (copy `ai/r2_readers.py` or `ai/date_reader.py`: `1`
   for all its page types, or a list; an unknown name is an error).
2. One hook in `ai/engine.py`, imported only when the switch is set (see the `READER_PLUS` and `DATE_READER` blocks),
   scoped to its page types.
3. Prove "off = unchanged": options and `parse()` outputs byte-identical with the switch off on stored pages of every
   page type (`autoparser/tests/test_r2_readers.py` shows the pattern).
4. Measure with the switch on, on the model's own test pages, then on a fresh set ([retraining.md](retraining.md#4-measure)).
   A reader the model was trained without can still help (the date reader did, with no retraining); one that changes
   how options look needs a retrain.
5. Add the switch to the model's `env` in `models/serving.json` once it passes, and to the table above.

## 5. Add a page type

1. `ai/fields.py`: its fields.
2. Readers for its kinds (section 3), a harvest of pages, labels, rows and a model ([retraining.md](retraining.md)).
3. The router: add the class to `ROUTER_CLASSES` in `ai/engine.py` and retrain the router with pages of the new type.
4. `models/serving.json`: a new entry (kind `fields`, page type, folder `<page type>/<arm>`, env, card, pack); a pack
   entry follows from it in `scripts/addons.py`.
5. `minimal/` serves any page type in its manifest (`python scripts/serve.py manifest`); add a smoke page under
   `minimal/smoke/<page type>.json` if the service should test it at load.

## 6. Keep minimal/ in step

`minimal/engine/` mirrors 24 engine files of `ai/` (no data files); `minimal/listing/` holds verbatim, patched and
trimmed copies of `listing/` (`minimal/tools/listing_sync.py`). After any change in `ai/` or `listing/`:

```
python scripts/sync_minimal.py             # compare only; exit 1 when a copy is out of date
python scripts/sync_minimal.py --write --tests
```

Expected: `engine  24 of 24 files the same`, `every copy is up to date`, `minimal/engine imports with every switch on`.
A new engine file the service imports goes into `ENGINE` in `scripts/sync_minimal.py`.

## 7. Tests

Run all three before calling a change done (no network, no GPU; `CUDA_VISIBLE_DEVICES=-1` keeps the GPU out):

| Suite | Command | Expected |
|---|---|---|
| minimal | `cd minimal && python -m unittest discover -s tests` | `Ran 235 tests` ... `OK` |
| autoparser (also covers `ai/` readers and the router) | `cd autoparser && python -m unittest discover -s tests` | `Ran 232 tests` ... `OK` |
| training | `python -m unittest discover -s training/tests` | `Ran 24 tests` ... `OK (skipped=1)` |
| the packs and the serving configuration | `python scripts/addons.py check` and `python scripts/serve.py check` | every model pack `installed`, every model `ok` |

On Windows, keep `TEMP` and `TMP` on the checkout's drive: with them on another drive 7 autoparser tests error
(`path is on mount 'C:', start on mount 'E:'`, a relative path in `autoparser/core/visual.py`). The playground has its
own tests (`python -m pytest playground/tests -q`, needs `pytest`; `playground/README.md`).
