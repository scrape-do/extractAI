# The 12 models: what each reads, how it is served, how it scores

State of 18 Dec 2026 (the product model switched to pr-v21b1 on 18 Dec; real estate and list pages after the last run of the night of 17 to 18 Dec; the others as of 17 Dec). One small model per page type, plus a router that names the page type when the caller does not.
Every model is a fine-tune of mmBERT-base (322M parameters) with a Laya decision head: it never writes text, it picks
each field's value among options read from the page (or "none"). The serving configuration of all 12 is
[`models/serving.json`](../models/serving.json); `python scripts/serve.py list` prints it with what is installed.

## The table

"As served" = the page's own structured data (JSON-LD, microdata, meta) first, the model where the page has none.
Scores are from each model's freshest held-out set: sites never used before, read once, values judged by blind AI
judges where the sources differ. The full card of each model is `CARD.md` in its installed folder.

| # | Model id | Page type | Served arm | Pack | Ours as served | Scrapfly | Standing |
|---|---|---|---|---|---:|---:|---|
| 1 | `product` | `ecommerce_product` | pr-v21b1 | `extractai-model-product` | 93.9 | 94.9 | 1.0 behind (gate G, 60 new shops) |
| 2 | `real-estate` | `real_estate_listing` | l2b-mk3-s1 | `extractai-model-real-estate` | 91.8 | 95.9 | 4.1 behind (gate 9, 10 new portals) |
| 3 | `list-pages` | `listing_page` | listing-r1 + readers v4, v5 | `extractai-model-list-pages` (a listing model folder) | 27 of 36 pages fully right; price 92.5, title 85.8 | 27 of 36; 83.5, 87.9 | level on whole pages, ahead on prices, behind on titles (set 6, 36 new pages) |
| 4 | `news_article` | `news_article` | art-drq-s1 | `extractai-model-news_article` | 117 of 119 | 117 of 119 | level (8th reading, 40 new sites) |
| 5 | `job_posting` | `job_posting` | job-k20-s2 | `extractai-model-job_posting` | 96.2 | 93.5 | 2.7 ahead (6th reading) |
| 6 | `vehicle_listing` | `vehicle_listing` | veh-p6-s1 | `extractai-model-vehicle_listing` | 93.3 | 87.7 | 5.6 ahead (2.1 behind if the 12 split judge answers count wrong) |
| 7 | `hotel_or_travel` | `hotel_or_travel` | hot-qwna-s2 | `extractai-model-hotel_or_travel` | 95.7 | 89.9 | 5.8 ahead (4th reading) |
| 8 | `business` | `local_business` | r6-b7vr-f2-s3 | `extractai-model-business` | 93.7 | 92.9 | 0.8 ahead (4th reading) |
| 9 | `reviews` | `reviews` | p7-reviews-v3 | `extractai-model-reviews` | 1,836 reviews found; author 100, rating 100, date 98.5 | 962; 87.5, 99.4, 88.6 | ahead on every field (R5, 60 new pages) |
| 10 | `event` | `event` | evt-mq7-s1r | `extractai-model-event` | 115 of 124 (92.7) | 122 of 124 (98.4) | 5.6 behind (7th reading) |
| 11 | `discussion` | `discussion` | f-d-s1 | `extractai-model-discussion` | 96.2 | 82.9 | 13.3 ahead (4th reading) |
| 12 | `router` | (picks one) | q-mixC-2p-s4 | `extractai-model-router` | 93.9 of 787 pages | no page types | target 98 (H7, 793 new sites) |

- **Product** switched on 18 Dec from pr-v19w-c (92.9 on gate G) to pr-v21b1: 93.9 against Scrapfly's 94.9 on the same
  set (1.0 behind; rating level, 95.5 against 95.3). Its line adds three `LIVE_OPTS` marks it was trained with
  (`ratescope`, `shopname`, `shopdata`); `models/serving.json` keeps pr-v19w-c as `previous`.
- **Real estate and list pages** were updated last (17-18 Dec): list pages added reader v5 (`LISTING_READER_V5=1`, prices
  only: set 6 prices 88.9 -> 92.5, entries and titles unchanged); real estate kept its serving line (a retrained line
  with five more reader switches scored 91.7 on gate 9, under the served 91.8). Both have model packs since 18 Dec; the
  list-pages model is the 12 Nov checkpoint, unchanged.
- **Model alone** (the page's structured data hidden) is lower on every type: the cards give both numbers. Where a page
  carries its own data, the service serves that data; the models carry the pages that do not.
- **Firecrawl** was not run on the fresh sets; on the earlier sets almost every model was ahead
  of it.

## What each model reads (fields)

| Model | Fields |
|---|---|
| `product` | title, price, original_price, currency, in_stock, rating, review_count, brand, sku, description, image, breadcrumbs |
| `real-estate` | title, price, currency, bedrooms, bathrooms, area, address, description, image |
| `news_article` | title, author, published, section, description, image |
| `job_posting` | title, company, location, salary, currency, remote, date_posted, description |
| `vehicle_listing` | title, price, currency, mileage, year, dealer, description, image |
| `hotel_or_travel` | title, price, currency, rating, review_count, address, description, image |
| `business` | title (the business's name), rating, review_count, address, phone, price_range, description |
| `event` | title, start_date, venue, price, currency, organizer, description |
| `discussion` | title, author, published, reply_count, description |
| `reviews` | one record per review: author, rating, date, text |
| `list-pages` | every list on the page, entry by entry (title, url, image, price, rating, ... per entity), ads marked |
| `router` | one class: the 11 page types above (`list_page` for list pages) or `none` |

Field lists come from `ai/fields.py`. Not every field is asked of every model: the cards list what each was trained
on (the vehicle model does not ask `dealer`).

## Serving lines

Every Laya field model shares these candidate settings (`common_env` in `models/serving.json`):
`SPANS=0 CAND_MODE=elements CAND_K=10 LAYA_MAX_LEN=1024 BOTH_READERS=1 PYTHONUTF8=1`. On top of them:

| Model | Its own switches | Weights handed to the engine as |
|---|---|---|
| `product` | `FORCE_TYPE=ecommerce_product PRODUCT_EXTRA_LABELS=1 REQUIRED_FILL=1 PRICE_CUR_EXT=1 BRAND_RANK=1 BRAND_OPTS=3 STOCK_EVIDENCE=2 MARKUP_OPTS=2 OPT_FMT=2 OPTION_FLAGS=1 LIVE_OPTS=review0+codes+oldprice+datacodes+oldmain+brandsrc+ratescope+shopname+shopdata BRAND_CHECK=0 READ_FIXES=sku,currency,tidy LAYA_FIELD_MIN=sku=0.05 LAYA_OPTIONAL_MIN=0 LAYA_TAKE_MIN=rating=0.5,review_count=0.3 LAYA_DATA_STANDS=price=0.7,in_stock=0.8,brand=0.6 BENCH_MARKUP=1` | `LAYA_MODEL_DIRS=ecommerce_product=<folder>` |
| `real-estate` | `FORCE_TYPE=real_estate_listing CAND_K=20 RE_FINDERS=1 RE_MARKUP_GUARD=1 RE_AGENT_GUARD=1 RE_RENT=1 RE_LANG=1 RE_PRICE_STRICT=1 RE_FORMS=1 RE_KIND=1 RE_FORMS2=1 RE_FORMS3=1 RE_FORMS4=1 RE_NONE_KEEP=0.95 BENCH_MARKUP=1` | `LAYA_MODEL_DIRS=real_estate_listing=<folder>` |
| `news_article` | `FORCE_TYPE=news_article DATE_READER=1` | `LAYA_MODEL_DIRS=news_article=<folder>` |
| `job_posting` | `FORCE_TYPE=job_posting READER_PLUS=1 CAND_K=20` | `LAYA_MODEL_DIRS=job_posting=<folder>` |
| `vehicle_listing` | `FORCE_TYPE=vehicle_listing READER_PLUS=1` | `LAYA_MODEL_DIRS=vehicle_listing=<folder>` |
| `hotel_or_travel` | `FORCE_TYPE=hotel_or_travel READER_PLUS=1` | `LAYA_MODEL_DIRS=hotel_or_travel=<folder>` |
| `business` | `FORCE_TYPE=local_business OPT_FMT=2 OPTION_FLAGS=1` | `LAYA_MODEL_DIRS=local_business=<folder>` |
| `event` | `FORCE_TYPE=event DATE_READER=1` | `LAYA_MODEL_DIRS=event=<folder>` |
| `discussion` | `FORCE_TYPE=discussion OPT_FMT=2 OPTION_FLAGS=1` | `LAYA_MODEL_DIRS=discussion=<folder>` |
| `reviews` | `LISTING_REVIEWS=1 LISTING_REVIEWS_V3=1` (no common settings, no Laya model) | `LISTING_REVIEWS_MODELS=<folder>` |
| `list-pages` | `LISTING_READER_V3=1 LISTING_ENTRIES_V2=1 LISTING_READER_V4=1 LISTING_READER_V5=1` (no common settings) | a listing model folder (minimal's `listing_page` type) |
| `router` | `ROUTER_STATE=cueL` (never without it) | `ROUTER_MODEL=<folder>` |

`python scripts/serve.py env <model>` prints a line with the folder filled in. Every switch is explained in
[MODIFY.md](MODIFY.md#2-every-environment-switch).

**One model per process.** The engine reads its switches once, when it is imported, and the models set different
values of the same switches (`CAND_K` 10 or 20, `OPT_FMT` 1 or 2, the product line's thresholds). Every number above
was measured with one model in its process. `READER_PLUS`, `DATE_READER` and the `RE_*` switches touch only their own
page types; the rest do not have to (details in MODIFY.md).

Two corrections to older notes in the cards:
- The vehicle, hotel and job cards first served their extra reader through `R2_READER_PLUS=1` plus a file in a
  training folder. That reader is now in the repo behind `READER_PLUS=1` (`ai/r2_readers.py`): the same options on
  1,000 of 1,000 page-fields per type (integration check, 16 Dec). Use `READER_PLUS=1`.
- The real-estate line sets no `CAND_K` on its card, so its rows and fresh-set reads used the engine default of 20
  options; `models/serving.json` writes `CAND_K=20` out, because the common settings would otherwise make it 10.

## How a page is read

```
page HTML ──► router (only when the caller names no page type) ──► page type
          ──► the page's own structured data: fields it carries are served from it
          ──► the model of that page type: options per field from the visible page, one pick per field (or none)
          ──► the answer: value, confidence and source per field
```

Over time a site gets a per-site parser (written by a language model from the site's first pages, checked against
the model and on screenshots); the parser then answers that site's pages in about 12 ms on one CPU core, and the
model re-checks it on every K-th request. That loop is the autoparser: [INTEGRATE.md](INTEGRATE.md#5-the-autoparser-per-site-parsers-with-re-checks).

## Why one model per page type

| Choice | Evidence |
|---|---|
| One model per page type, not one for all | naming the type gave +5.3 points on real-traffic product pages before any training; on mis-typed pages a generalist got 33.5% of fields right against 77.4% when typed right (October) |
| E-commerce and real estate kept apart | dissimilar domains scored better as separate models (RegMean: 51.0 separate vs 47.8 multi-task); the one exception is the list-page model, one for every vertical |
| A small decision model, not a text-writing LLM | Laya picks among the page's own values and never invents text; the best text model tried scored 55% against Laya's 74.5% on real traffic and was about 3x slower (October bake-off, [RESULTS.md](../RESULTS.md)) |
| Full fine-tune of one small model | 0.64 GB on disk and about 1.3 GB of GPU memory each (minimal/README.md, Sizing): several fit on one consumer GPU |

## Where the numbers come from

| Model | Freshest set | Judges |
|---|---|---|
| product | gate G: 60 new shops, 180 pages, Scrapfly called on every page | two blind AI judges on every differing value |
| real estate | gate 9: 10 new portals, 136 pages | two blind AI judges |
| article, job, event | 6th to 8th readings: 40 new sites each | two fresh blind AI judges per reading |
| vehicle, hotel, business, discussion | 4th reading: 40 new sites each | two blind AI judges |
| reviews | R5: 60 new pages, 1,836 shown reviews | the pages' own review markup as the truth |
| list pages | set 6: 36 new pages | gold by four blind AI writers |
| router | H7: 793 new sites | six blind AI judges (787 pages where they agree) |

The measuring rules (sets drawn before any candidate existed, read once, never trained on) are in
[RETRAIN.md](RETRAIN.md#4-measure).
