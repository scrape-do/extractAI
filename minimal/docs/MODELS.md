> Copied unchanged from extractAI `docs/MODELS.md` at commit 0699557 (blob 5f6207315124), so this folder is self-contained. Paths it names (reports/, runpod/, bench/, ai/, autoparser/, PRODUCT-RESULTS.md, docs/TRAINING.md) are in the extractAI repo, not here.

# Models: which ones, for which pages, and why

One fine-tuned Laya model per **page type**, never one model for everything and never one model per site.
E-commerce and real estate are separate verticals with separate models, data, training scripts, gates and add-on
packs. Per-site parsers (written by the parser-builder agent, checked by Laya) do the last mile on each site.

Status: 28 Oct 2026. Numbers: `PRODUCT-RESULTS.md`, `reports/AI parsing competitors.md`, `specs/ai-parsing-spec.md`.

## In production in the demo today

| | E-commerce | Real estate |
|---|---|---|
| Model | **prod-v5** | **re-elements** |
| Page type key | `ecommerce_product` | `real_estate_listing` |
| Base | Laya multilingual (mmBERT-base, 322M params, 0.64 GB) | same size; fine-tuned from the October generalist (inferred: 77% right before training vs 30% for an untuned start; open question) |
| Trained on | 110,514 questions from product pages (markup labels), 3 epochs | 7,837 questions from listing pages, 3 epochs |
| Fields | title, price, currency, original_price, in_stock, rating, review_count, brand, sku, image, description, breadcrumbs | title, price, currency, bedrooms, bathrooms, area, address, description, image |
| Accuracy, Laya alone, new sites (first 10 pages) | 81% (20 new shops, 28 Oct) | 85% (28 Oct); 98% on the demo sites |
| Accuracy with the site's parser (steady state) | 94% on sites with a parser (87% counting 2 failed builds) | 95% |
| Sealed set (25 unseen shops) | 79.5% alone, **89.5%** with the markup reader (both readers) | no sealed set yet |
| Weak fields | original_price, rating, review_count (invented when absent), brand, sku | sold vs list price; area units |
| Weights | not published (October models) | not published (October models) |
| Training scripts | `runpod/prod_v5.sh` (v6-v8: experiments that did not beat v5) | `runpod/re_pipeline.sh`, `runpod/harvest_re.sh` |

Fallback: `laya-ml-r5b` (the October generalist, 19 page types) serves any page type without a specialist. It is in the
shared pack and is not used when both specialists are on disk.

Not models: **per-site parsers** (declarative specs run by `autoparser/core/parser_runtime.py`, ~7-25 ms per page on
CPU), built once per site and URL pattern, re-checked by Laya every K-th request (K 25 to 200).

## The family we would build: 12 models

| # | Model | Covers | Status | Vertical |
|---|---|---|---|---|
| 1 | Product | shops, marketplaces, every language | **live (prod-v5)** | e-commerce |
| 2 | Real-estate listing | sale and rent listings | **live (re-elements)** | real estate |
| 3 | List pages | category pages, search results, listing grids, job boards | new; needed by both verticals (e-commerce categories, real-estate search pages) | shared |
| 4 | Article | news, blogs, docs | new | |
| 5 | Job posting | single job ads | new | |
| 6 | Vehicle ad | cars, bikes, boats | new | |
| 7 | Hotel / stay | hotels, holiday rentals | new | |
| 8 | Business / place | directories, map pages, company profiles | new | |
| 9 | Reviews | review pages and blocks | new | |
| 10 | Event | tickets, venues | new | |
| 11 | Discussion | forums, Q&A, social posts | new | |
| 12 | Page-type router | sends a page to 1-11 or "other" when the client does not name the type | new (the r5b generalist does this today at ~80%) | shared |

The 12 cover every type competitors sell, plus real estate. Market reference: Zyte 12 data types on 4 model families and no
real estate; Scrapfly 19 types; Diffbot ~20 page types.

## Why this shape

| Choice | Evidence |
|---|---|
| One model per page type, not one for all | naming the type gave +5.3 points (69.2% to 74.5%) on real-traffic product pages before any training; on mis-typed pages the generalist got 33.5% of fields right vs 77.4% when typed right |
| E-commerce and real estate separate | dissimilar domains score better as separate models (RegMean: 51.0 separate vs 47.8 multi-task); same Laya scored 86% on products and 98% on listings in one run |
| No split inside a vertical (no "fashion" vs "electronics" model) | related domains do better sharing one model (RegMean NER: multi-task 90.4 vs 88.6 separate); one product model serves every language and shop |
| Full fine-tune, not LoRA | a specialist is 0.64-0.84 GB; ~10 fit on one 24 GB GPU; LoRA saves little and drifts across rounds |
| Small decision model, not an LLM, per page | Laya picks among candidates, never writes text; our best generative model got 55% vs Laya's 74.5% on real traffic and was ~3x slower |
| Per-site parsers on top | after ~10 pages a site gets a parser: 94-95% accuracy, ~25 ms per page on CPU, Laya runs only on 1 in K requests |

When to split a type: only when its accuracy stalls and the errors cluster in one sub-family (measured by field and by
URL pattern, not by guess).

## What sets accuracy

Training data per type, not the number of models. The plateau of rounds 3-5b was the generalist; the specialists moved
because of data. The next product gains are known (`docs/TRAINING.md`): pages without ratings or discounts (so the model
learns "none"), hard negatives (shop-wide ratings, related products' prices, shop name as brand) and a candidate ranker
(the right value is among today's candidates only 83-89% of the time, 99.7% of the time among all short elements).
