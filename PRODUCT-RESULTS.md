# Product specialist: results log

## Where it stands (18 Dec 2026)

The served product model is **pr-v21b1** since 18 Dec (pack `extractai-model-product`; serving line in
[docs/MODELS.md](docs/MODELS.md#serving-lines)); before it, pr-v19w-c. Fresh gates: 60 new shops each, 180 pages, read
once, values where the answers differ judged by two blind AI judges; Scrapfly called once per page.

| Gate | Model | Ours as served | Scrapfly | Ours minus Scrapfly (90% interval, shops resampled) |
|---|---|---:|---:|---|
| G (17 Dec) | pr-v21b1 (served since 18 Dec) | 93.9 | 94.9 | -0.97 (-3.00 to +1.04) |
| G (17 Dec) | pr-v19w-c (served until 18 Dec) | 92.9 | 94.9 | -2.0 |
| F (17 Dec) | pr-v19w-c | 91.6 | 92.0 | -0.40 (-3.20 to +2.44) |
| E (17 Dec) | pr-v19w-c | 92.0 | 94.8 | -2.72 (-5.09 to -0.34) |

- Where the gap is: brand (gate G: 80.6 vs 92.2), review count (84.6 vs 92.3) and old price (82.0 vs 86.7). Rating
  is level (95.5 vs 95.3; the model before it 74.4).
- The new model's gain comes from its labels (a page's printed rating is the answer; the shop's own name as brand
  where the page's data names only the shop) and three option marks (`LIVE_OPTS` `ratescope+shopname+shopdata`).
  It does not pass gate G's rule; it is the served model since 18 Dec.
- The rounds of 27 Nov to 17 Dec (v10 to v21: labels read off screenshots by an open vision model, mmBERT-base as the
  base, the serving-line study, fresh gates B to G) are in the product card (`CARD.md` in the pack).

Everything below is the October history of this model.


**Goal (24 Oct 2026):** a separate Laya model that runs only when the customer picks "product page". Trained
only on product pages, any language, any shop; not built on the October generalist. Must hold up on tough pages (old
markup, hashed selectors, any framework), report success per segment, and serve ~1M pages/day on about one GPU, free,
with low latency.

## Data (24 Oct)
- Crawl: 30,802 product URLs (Web Data Commons, 2 per shop, test/dev shops excluded) → 17,784 pages from 10,374 shops.
- Labels (own markup + agreeing parsers, visible values only): **12,699 pages**. Title 12.1k, brand 9.7k, price 8.7k,
  SKU 3.3k, rating 491, review count 476.
- Mix: custom 3.6k, WooCommerce 3.2k, Shopify 2.9k, Wix 1.9k, 11 more platforms; English 55%, then de, fr, es, nl, ru,
  pl, it, pt, ja, cs, fa, tr, uk...; hashed/utility/legacy selectors only ~4%.

## Which input method? (recall: is the right value among Laya's options)
| Method | Dev product pages, top 20 | CPU per page |
|---|---|---|
| A. Our finders | 83.4% | 0.12 s |
| **B. Every page element** | **90.3%** | 0.11 s (after fix) |
| C. Markdown lines | 53.4% | 0.23 s |
Markdown dropped: it loses half the values before training.

## A vs B, trained from untuned multilingual Laya on the same 12,699 pages (1 round, 3 epochs)
Fields right, headline key, type given (October = 5-round generalist, type given):
| Set | October | A | **B** |
|---|---|---|---|
| Dev (375) | 74.7% | 69.8% | **74.4%** |
| Real-traffic test (347) | 74.5% | 73.4% | **75.0%** |
| Marked-up test (355) | 84.1% | 81.0% | **84.5%** |
| p50 / p95, 4090, real-traffic | | 0.14 / 0.33 s | 0.29 / 0.74 s |

## Stress test (dev, fields right)
| | Original | Classes scrambled | No attributes |
|---|---|---|---|
| October | 72.8% | 67.2% | 66.5% |
| A | 69.8% | 65.6% | 64.9% |
| **B** | **74.4%** | **71.6%** | **71.3%** |

## Follow-ups on B (strict key, 24 Oct)
| Experiment | Result | Takeaway |
|---|---|---|
| Learning curve, real-traffic test | 25% 70.8% · 50% 71.0% · 100% 73.0% | more pages still pay off |
| Tough-page augmentation (+1/3 scrambled, +1/3 bare copies) | test 73.0% (=), scrambled 68.2% (vs 68.6%), bare 66.7% (vs 68.3%) | does not help: robustness has to come from the ranking stage |
| Option cap K=10 vs 20 | dev 71.3% vs 71.7%, test 74.2% vs 73.0% | 10 options are enough |
| Throughput, one RTX 4090 | 1 worker 2.3 · 2 workers 4.3 · 4 workers 8.3 pages/s (8.5 GB) | linear: ~6 workers = 1M pages/day on one GPU |
| Latency source | engine without Laya p50 303 ms / p95 1,063 ms = the whole latency | CPU, not GPU |
| Speed fix: digit pre-check + per-text cache in the price/rating/count parsers | same candidates (recall identical), CPU p50 92 ms / p95 320 ms | 3.3x faster, same output |

## v5: every product field trained (24 Oct evening)
Goal: every product field (brand, SKU, currency, price, original price and the rest). Same method as B, plus: labels for currency,
availability, image, description, struck-through old price; required fields never get a "none" lesson; yes/no rows for
availability; 25,121 pages (round 1 + round 2 crawl). From untuned multilingual Laya, 3 epochs, 1h50 on one 4090.
Arm "B + pages" = B's code and labels with the round-2 pages added (does more data alone help?).

Fields right, same scorer for every run (`bench/compare_fields.py`, title alternatives allowed):
| Set | October | B | B + pages | **v5** |
|---|---|---|---|---|
| All fields, held-out demo shops (742 pages, 4,185 labels) | | 74.6% | | **77.7%** |
| Real-traffic test (347) | 74.5% | 76.3% | 73.3% | **77.0%** |
| Dev (375) | 74.7% | 74.1% | 72.5% | **76.9%** |
| Marked-up test (355) | 84.1% | 84.5% | 84.0% | **85.8%** |
| Dev, classes scrambled | | 71.6% | 70.4% | **74.6%** |
| Dev, no attributes | | 71.3% | 70.2% | **74.1%** |
| Fields filled (real-traffic test) | 48% | 55% | 52% | **83%** |
| p50 / p95, one worker, 4090 | | 0.13 / 0.30 s | 0.14 / 0.26 s | 0.12 / 0.23 s |

Per field, held-out demo shops (B with required-field fill on → v5):
| Field | B | v5 |
|---|---|---|
| title | 99.9% | 99.4% |
| price | 63.3% | 68.6% |
| original price | 0% | 74.3% (35 labels) |
| currency | 97.4% | 97.6% |
| in stock | 72.9% | 74.5% |
| brand | 76.4% | 81.7% |
| SKU | 71.1% | 72.7% |
| image | 42.7% | 48.1% |
| description | 63.0% | 65.3% |

Takeaways: the gain comes from the new labels and questions, not the extra pages (B + pages is worse than B).
Segments (`bench/results/segments-product-B-v5.json`): v5 ahead on custom, Shopify, Woo, Next.js, utility selectors and
most languages; behind on PrestaShop (-2.8), hashed selectors (-6.3, 21 pages), ro/it/vi (small samples).
Weak spots left: image 48%, price 69%, brand on the real-traffic test 54.5% (filling every page costs precision there).

## Night of 24-25 Oct: screenshot answer key, both readers, fixes
Problem: many SKUs missing, many wrong prices, too little checking of the output; the goal is far fewer mistakes.

**Screenshot answer key** (`bench/gold_label.py`): an AI model reads each page's screenshot (rendered from the stored HTML,
`ai/page_shot.py`) + visible text and writes what the page shows, never the markup. Sets in the run
folder's gold/: demo 299 pages (25 held-out shops), fresh 145 (145 never-seen shops), real-traffic test 134,
training sample 192. Scorer: `bench/score_gold.py`.

What it showed:
| Finding | Number |
|---|---|
| Our markup-built answer key is incomplete, rarely wrong | demo: right 66%, wrong 3%, empty 31% (price missing on 44% of pages that show one) |
| Training labels: same pattern | right 78%, wrong 4%, empty 18%; brand wrong 16% (product name, "Home", @handle) |
| The demo hides markup from Laya (USE_MARKUP false) | SKU often lives only in the markup; markup on: price 69% -> 87% |
| Page-reading bugs | superscript cents ("215<sup>00</sup>" read 21500), instalments ("4 x $38.75") taken as price, bare "$" = USD on .ar/.au shops, product ids taken as old price, cart badge "1" as review count |

**Both readers** (`BOTH_READERS=1`, ai/engine.py `reconcile`): Laya reads the visible page AND the markup is read; when they
agree the value is "sure", when they disagree the field's more reliable reader wins (price, in stock, review count: markup;
title, brand, SKU, rating: Laya) and the confidence is capped. Plus the fixes above, SKU left empty under 0.7 confidence
(`LAYA_FIELD_MIN`), shop-name brands never "sure" and replaced by a "Brand:/Merk:" line when the page has one.

Screenshot answer key, fields right / wrong (title, price, old price, currency, in stock, brand, SKU, rating, reviews):
| Set | v5 as in the demo | v5 + markup | **v5 + both readers + fixes** |
|---|---|---|---|
| Demo shops (299 pages) | 78.0% / 19.3% | 84.0% / 14.2% | **86.5% / 10.0%** |
| Fresh shops (145 pages, 145 shops) | 82.6% / 13.5% | | **88.1% / 8.7%** |

Confidence tiers (both readers): readers agree on 68-69% of values, right 97.3% (demo) / 98.6% (fresh); medium 79-81%;
low 56-74%. Final rules (SKU label cleaner, brand rules): fresh 88.8% / 8.3%, "sure" = 68% of values at 99.0%.

Training rounds, same screenshot suite (`bench/gold_suite.sh`), right / wrong:
| Model | What changed | Real traffic, Laya alone | Demo, both readers | Fresh, both readers |
|---|---|---|---|---|
| v5 | every product field | 74.2 / 18.9 | 88.1 / 8.3 | 88.8 / 8.3 |
| v6 | + reading fixes, junk brand labels out | 75.8 / 16.8 | 88.5 / 6.9 | 88.3 / 8.7 |
| v7 | v6 labels + option tags ([sale] [struck-through] [near title] [related products] [labelled code]) | 76.3 / 16.2 | 88.2 / 7.6 | 87.7 / 8.8 |
| v8 | v6 + option tags + label fixes (price labels +26%, old price +40%) | 76.2 / 16.9 | 88.7 / 7.5 | 88.7 / 8.5 |
All within ~1.5 points (noise at 750-1,700 values): more training on markup-built labels has plateaued. The gains tonight came
from reading (both readers + fixes). Next lever: better labels (labels from AI-written parsers: 258/259 right, flywheel/).

## Open
- Confidence: B answers 27.6% of fields at the old 0.92 threshold (96.7% precision); per-field thresholds 46.5% at
  97.2%; brand never reaches 95% → brand finder + calibration work. Redo the thresholds for v5.
- Image (48%) and price (69%) are the weakest required fields → candidate recall (image 73%, price 88%) first.
