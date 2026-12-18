> **Historical (28 Oct 2026 proposal).** The method as proposed before the December rounds. How models are trained,
> measured and packed today: [RETRAIN.md](RETRAIN.md). What still holds from this page: split by domain, keep the
> "none" cases, train on what serving sees, three seeds, a frozen regression suite. What changed: twelve models
> instead of two, labels from an open vision model next to page markup, no masking of training rows (16 Dec), and
> fresh sets read once against Scrapfly with blind judges as the gate.

# Training method: specialists per vertical, diversity kept at every step

Proposal. Two separate tracks, e-commerce and real estate; each has its own data, model, gate
and pack. The rule that runs through both: **inside a domain, pages differ by page type, template and category, and
that variety must survive both training and parser building.** A model or parser that only saw one category of a
site learns that category, not the site.

## 1. Where variety is lost today (measured or read from the code)

| Step | What happens now | Risk |
|---|---|---|
| URLs for a new site (`autoparser/core/custom.py`) | the largest sitemap URL shape that looks like the page type; random pages from it | one sitemap section can be one category |
| Learning samples (`N_LEARN` 10) | the first 10 pages that arrive for a key | the first pages a client sends are often one category |
| Builder's HTML samples (`WRITER_HTML_SAMPLES` 5) | `samples[:5]`, the first five | parser written from one category's layout |
| Builder's screenshots (`VISUAL_PAGES` 3) | already diverse: `visual.pick_pages` (richest page, then the farthest by Jaccard) | fine |
| Validation | every sample on the stack (up to 40) | only as diverse as the stack |
| Training rows | split by domain; per-host caps only in eval labelling (`bench/gold_label.py --per-host`) and flywheel picks (6 per host) | no cap per template or category; one big shop can dominate a field |
| Key (`KEY_MODE` pattern) | host + page type + URL pattern | good: different templates on one host get their own key and parser |

## 2. Rules for training (both verticals)

| Rule | How |
|---|---|
| Split by domain, never by page | train / dev / calibration / test disjoint by registrable domain; shared platform templates (one Shopify theme on many shops) stay inside one split |
| Stratify inside a domain | sample across URL pattern x category (breadcrumb root, or the sitemap section) x language; cap pages per domain and per template family |
| Keep the "none" cases | pages without rating, discount, SKU or brand at their natural rate or above: 44 of 108 product errors were invented values |
| Hard negatives | top wrong candidates kept in later epochs (shop-wide ratings, related products' prices, shop name as brand, instalment prices); any "negative" equal to the gold value is a positive |
| Train on what serving sees | rows from the same candidate generator and the same K as serving (`ai/make_train.py` contract, spec 5.6) |
| Replay | each round trains from the latest checkpoint on new pages + 5% replay of earlier data (25% when a new language or region enters) |
| Frozen regression suite | every earlier dev/test split, the sealed set and the competitor B cold pages; a round is accepted only if targets improve and no frozen set drops beyond its interval |
| Three seeds | Laya take-off depends on the seed (9 of 15 identical runs left the plateau) |
| Per-field thresholds | fitted on the calibration split in the serving dtype; returned only above them ("only confident values") |

## 3. Rules for parser building (autoparser)

| Rule | Change |
|---|---|
| Diverse HTML samples for the builder | pick the 5 HTML samples with `visual.pick_pages` (as screenshots already do), not the first 5 |
| Diverse learning stack | for a new site, take URLs from several sitemap sections / categories (round-robin), not one shape |
| Category spread in validation | an accepted parser must pass pages from at least 2 categories when the site has them |
| New template = new key or repair | a check whose overlap drops on a new URL pattern or category triggers a repair with that page in the samples (the K ladder does this today, without the category signal) |
| Variants and sub-pages | product variants (`?variant=`), sold vs active listings, rent vs sale: kept as distinct sample groups so the parser handles each |

## 4. E-commerce track: next round (prod-v6 candidate)

| | |
|---|---|
| Goal | first-10-pages accuracy on new shops from 81% to 90%+ (Scrapfly 92% on the same pages) |
| Data | "none" pages (no rating / no discount), the 19 failure-capture sites, new WDC shops stratified by currency, TLD and platform (5,000 domains x 6 pages, ~57.5k credits, estimate) |
| Method | hard-negative mining + candidate ranker over every short element (recall 83-89% today vs 99.7% ceiling) |
| Gate | frozen 116-page competitor set, B cold pages, sealed set; must beat 86% on new shops with no regression |
| Labels | page markup (free to use). If you train on labels from AI-written parsers, use a model whose licence allows training on its outputs |

## 5. Real-estate track: next round (re-elements R3 candidate)

| | |
|---|---|
| Goal | first-10-pages accuracy from 85% to 95% on new portals; more than one platform (23 of 25 test sites shared one) |
| Data | US agency, brokerage and IDX sites first (~28k marked-up listing domains, estimate); cap pages per IDX vendor footprint |
| Open decision | sold listing price: list price, sold price, or both fields (recommended: both, price = list) |
| Privacy | listing pages carry agent names and phones: training rows keep them as the page has them (no masking, since 16 Dec 2026); never in reports or releases |
| Gate | a real-estate sealed set (to build: 25 unseen portals, several platforms) |

## 6. Terms (standard names)

hard negative mining; two-stage candidate generation + reranking (recall@k); abstention / selective prediction (risk-
coverage curve); weak supervision (markup labels); release gate / acceptance criteria; data flywheel (failure capture);
train-test leakage (seen vs unseen sites); cold start (a new site's first pages).
