# The 12 models: what each reads, how it is served, how it scores

One small model per page type, plus a router that names the page type when the caller does not. Every model is a fine-tune of
mmBERT-base (322M parameters) with a Laya decision head: it never writes text, it picks each field's value among options read
from the page (or "none"). The serving configuration of all 12 is [`models/serving.json`](../../models/serving.json);
`python scripts/serve.py list` prints it with what is installed.

## The table

"As served" means: the page's own structured data (JSON-LD, microdata, meta) first, the model where the page has none. Every
score comes from sites the model had never seen, read once. The same pages went to a paid service for AI web scraping. Where
the two answers differed, two blind AI judges looked at the page and decided ([how we measure](retraining.md#4-measure)).

| # | Model id | Page type | Model name | extractAI as served | Paid service 1 | Tested on |
|---|---|---|---|---:|---:|---|
| 1 | `product` | `ecommerce_product` | pr-v21b1 | 93.9 | 94.9 | 60 shops, 180 pages |
| 2 | `real-estate` | `real_estate_listing` | l2b-mk3-s1 | 91.8 | 95.9 | 10 portals, 136 pages |
| 3 | `list-pages` | `listing_page` | listing-r1 | 27 of 36 pages completely right; prices 92.5, titles 85.8 | 27 of 36; 83.5, 87.9 | 36 pages |
| 4 | `news_article` | `news_article` | art-drq-s1 | 98.3 (117 of 119) | 98.3 (117 of 119) | 40 sites |
| 5 | `job_posting` | `job_posting` | job-k20-s2 | 96.2 | 93.5 | 40 sites |
| 6 | `vehicle_listing` | `vehicle_listing` | veh-p6-s1 | 93.3 | 87.7 | 40 sites |
| 7 | `hotel_or_travel` | `hotel_or_travel` | hot-qwna-s2 | 95.7 | 89.9 | 40 sites |
| 8 | `business` | `local_business` | r6-b7vr-f2-s3 | 93.7 | 92.9 | 40 sites |
| 9 | `reviews` | `reviews` | p7-reviews-v3 | 1,836 reviews found; author 100, rating 100, date 98.5 | 962 found; 87.5, 99.4, 88.6 | 60 pages with 1,836 reviews |
| 10 | `event` | `event` | evt-mq7-s1r | 92.7 (115 of 124) | 98.4 (122 of 124) | 40 sites |
| 11 | `discussion` | `discussion` | f-d-s1 | 96.2 | 82.9 | 40 sites |
| 12 | `router` | (picks one) | q-mixC-2p-s4 | 93.9% of 787 pages | | 793 sites |

- **The model name** is the folder name inside the model's pack. It identifies the exact weights.
- **Without the page's own data** the numbers are lower on every type ([Page types](../page-types.md#how-often-it-is-right) has
  them side by side). Where a page carries its own data, the service serves that data; the models carry the pages that do not.
- **Discussions** are counted on the fields each of the two returns.
- **Reviews** were checked against the pages' own review markup, so there the number with the markup hidden is the one to
  look at: 1,713 of 1,836 found, against 497.
- **The router** was checked by six blind AI judges on one page each of 793 new sites; the score is on the 787 pages where
  they agreed.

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

Field lists come from `ai/fields.py`. Not every field is asked of every model: the vehicle model does not ask `dealer`.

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
[modify.md](modify.md#2-every-environment-switch).

**One model per process.** The engine reads its switches once, when it is imported, and the models set different
values of the same switches (`CAND_K` 10 or 20, `OPT_FMT` 1 or 2, the product line's thresholds). Every number above
was measured with one model in its process. `READER_PLUS`, `DATE_READER` and the `RE_*` switches touch only their own
page types; the other switches act on every page the process reads ([every switch](modify.md#2-every-environment-switch)).

Two switches to know: `READER_PLUS=1` turns on the extra options the job, vehicle and hotel models were trained with
(`ai/r2_readers.py`), and real estate is served with 20 options per field, so its line sets `CAND_K=20` over the common 10.

## How a page is read

```
page HTML ──► router (only when the caller names no page type) ──► page type
          ──► the page's own structured data: fields it carries are served from it
          ──► the model of that page type: options per field from the visible page, one pick per field (or none)
          ──► the answer: value, confidence and source per field
```

For a site you read very often, a language model can write a parser from the model's own answers. The parser then answers that
site's pages in about 12 ms on one processor core, and the model checks it on every K-th request:
[parsers for single sites](site-parsers.md).

## Why one model per page type

| Choice | Evidence |
|---|---|
| One model per page type, not one for all | naming the type gave +5.3 points on product pages from real traffic before any training; with the wrong type a model for everything got 33.5% of the fields right, against 77.4% with the right one |
| Shops and home listings kept apart | they ask for different things, and each model can be trained, tested and replaced by itself. The one exception is the list-page model, which reads lists of every kind |
| A small model that picks, not a language model that writes | it can only return what the page shows, and it says how sure it is. On the same pages, the best of seven text-writing models with 1 to 9 billion parameters got 60.5% of the fields right, against 79.0% for one Laya model trained for all page types, and it took several times as long |
| Every layer of one small model trained | 0.64 GB on disk and about 1.3 GB of GPU memory each, so several fit on one consumer graphics card ([speed and memory](speed.md)) |

## Where the numbers come from

| Model | Test pages | Who decided |
|---|---|---|
| product | 60 new shops, 180 pages; the paid service was called on every page | two blind AI judges on every differing value |
| real estate | 10 new portals, 136 pages | two blind AI judges |
| article, job, event, vehicle, hotel, business, discussion | 40 new sites each | two blind AI judges |
| reviews | 60 new pages with 1,836 reviews shown | the pages' own review markup |
| list pages | 36 new pages | four blind AI writers wrote the answer key |
| router | 793 new sites | six blind AI judges |

The rules behind them (sites drawn before the model existed, read once, never trained on) are in
[retraining.md](retraining.md#4-measure).
