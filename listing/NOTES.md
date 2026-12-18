# Listing phase 1: where every number comes from

Output root for new files: `<LISTING_OUT>` (OUT). Eval pages and gold: the run folder (RUN, `LISTING_RUN`).

| Number | Value | Script | Output file |
|---|---|---|---|
| Eval set: pages, domains, verticals, languages, items, sponsored | 90, 88, 9, 11, 3,346, 299 on 30 pages | `gold_all.py` | `RUN\gold\_summary.json` |
| Unusable fetched pages | 5 (careerbuilder, fotocasa, jobindex, mediamarkt, remoteok) | `gold_all.py` | same |
| Blind gold check (an AI judge, 22 stratified pages) | 19 ok, 1 minor (fixed), 2 flagged sponsored-list merges | `check_pack.py` + agent | `RUN\check\blind_check.json` |
| Scorer sanity: gold scored against itself | 1.000 on every metric | `score.py GOLD` | `OUT\scores\GOLD.json` |
| Approach table (A0, A, A-learn, D, C-zs, C, B, E1, E2-zyte) | see report | `run.py <X>` then `score.py ...` | `OUT\scores\<X>.json` (summary + per-page rows) |
| D availability (embedded list used) | counted from predictions | `run.py D` | `OUT\preds\D\*.json` field `d_used` |
| Candidate recall (gold main list among candidate groups, IoU >= 0.8) | top-1 0.811, any 0.844 | `cand_recall.py` | `OUT\scores\cand_recall.json` |
| Weak labels | 428 pages, 321 domains, 8,357 items | `train_labels.py` | `OUT\labels\_stats.json`, `OUT\labels\*.json` |
| Ranker | 397 training pages; train top-1 0.874 vs heuristic order 0.814 | `rank.py train` | `OUT\models\ranker.json` |
| C rows and dev accuracy | train 357 main + 337 field rows; dev 71 + 64 (domain-disjoint, sha256 split) | `c_train.py rows/dev` | `OUT\rows\c_stats.json`, `OUT\scores\c_dev_*.json` |

Method notes:
- The eval gold was written as XPath list specs by AI subagents and checked on screenshots and the DOM; it is eval
  only. Training labels come only from page markup, embedded JSON and the sites' own endpoints (Shopify products.json,
  WooCommerce Store API, RSS/Atom feeds).
- Changes made after looking at eval results, disclosed: (1) D's list choice got a DOM confirmation step (menus and
  footer link arrays in inline JSON were being chosen); (2) two code bugs fixed (unstable `id()` keys on lxml proxies in
  the alignment; a module name clash between `listing/fields.py` and `ai/fields.py`, renamed `lfields.py`; A's
  numbers were re-run and identical; an "ads" object on a JSON record was read as a sponsored flag, now only an
  explicit true counts: D+Alearn unchanged). No thresholds were tuned on eval pages.
- The md5 domain split could not be used for the dev split: the task corpora were already selected by md5 buckets.
- Latency numbers in the score tables are from runs on a shared, busy PC; the latency section uses a dedicated rerun.

## Final numbers (11 Nov 2026, 05:10)

Approach table: `table.py` over `OUT\scores\<X>.json` (90 eval pages):

| Approach | Boundary exact | Item P / R / F1 | Page exact (items) | Page exact (items+types) | Type acc | Sponsored P / R | Core field F1 | All field F1 |
|---|---|---|---|---|---|---|---|---|
| A0 | 0.54 | 0.71 / 0.68 / 0.70 | 0.49 | 0.38 | 0.96 | 0.00 / 0.00 | 0.64 | 0.54 |
| A | 0.60 | 0.75 / 0.90 / 0.82 | 0.52 | 0.48 | 0.97 | 0.29 / 0.49 | 0.84 | 0.79 |
| A-learn | 0.62 | 0.91 / 0.90 / 0.91 | 0.54 | 0.50 | 0.99 | 0.29 / 0.43 | 0.84 | 0.78 |
| D | 0.63 | 0.77 / 0.90 / 0.83 | 0.52 | 0.50 | 0.96 | 0.27 / 0.49 | 0.84 | 0.79 |
| D+Alearn | 0.66 | 0.94 / 0.91 / 0.93 | 0.53 | 0.51 | 0.96 | 0.27 / 0.49 | 0.84 | 0.79 |
| C-zs | 0.36 | 0.42 / 0.53 / 0.47 | 0.32 | 0.31 | 0.99 | 0.27 / 0.38 | 0.14 | 0.15 |
| C | 0.56 | 0.73 / 0.83 / 0.78 | 0.48 | 0.44 | 0.97 | 0.29 / 0.49 | 0.70 | 0.60 |
| B | 0.10 | 0.51 / 0.59 / 0.55 | 0.04 | 0.03 | 0.96 | 0.00 / 0.00 | 0.84 | 0.79 |
| E1 | 0.86 | 0.99 / 0.93 / 0.96 | 0.78 | 0.74 | 0.99 | 0.95 / 0.74 | 0.94 | 0.93 |
| E2-zyte | 0.13 | 0.51 / 0.50 / 0.50 | 0.12 | 0.10 | 0.97 | 0.00 / 0.00 | 0.75 | 0.64 |

| Other number | Value | File |
|---|---|---|
| Failure categories (D+Alearn): exact / types only / wrong list / extra / missing / both | 46 / 2 / 7 / 19 / 11 / 5 | `OUT\scores\errors.json` (`errors.py`) |
| Same for E1 (agent parser written on another page of the site) | 67 / 3 / 1 / 5 / 8 / 1, empty 5 | same |
| Gold sponsored entries by in-card evidence: label / ad URL / ad markup / none | 118 / 30 / 29 / 122 | `OUT\scores\sponsored.json` |
| Sponsored recall by evidence, D+Alearn | label 113/118, URL 30/30, markup 4/29, none 0/122 | same |
| Sponsored recall by evidence, E1 | label 79/118, URL 27/30, markup 23/29, none 93/122 | same |
| Predicted sponsored items that are not gold entries (D+Alearn / E1) | 328 / 11 | same |
| D availability (embedded list used, D+Alearn) | 39 of 90 pages (real estate 11/13, jobs 5/11, marketplace 6/13, shop 9/24, news 5/17, SERP 1/6, directory 0/3) | `OUT\preds\D+Alearn\*.json` `d_used` |
| Weak-label quality on eval pages (markup labeller) | labels on 40/90 pages; there item F1 0.909, boundary 0.675, page exact 0.65 | `label_quality.py`, `OUT\scores\wl_covered.json` |
| C dev accuracy (untuned r5b -> fine-tuned) | main list 0.11 -> 0.70, field slot 0.05 -> 0.83 (71 / 156 dev questions) | `OUT\scores\c_dev_*.json` |
| B training | 349 pages (dev domains excluded; 357 rows for C come from the same split), 2 epochs, 992 s on the RTX 3060, peak 4.4 GB VRAM | `OUT\b_train.log` |
| Latency, 15 pages, p50 / p95 ms | A-learn CPU 400/1334; D+Alearn CPU 744/3157; E1 CPU 41/88; C CPU 2113/3094, GPU 586/1790; B GPU 1298/2496, CPU 80-113 s (2 pages, run stopped); Zyte API 16100/39400 | `OUT\scores\latency.json` |

## Blind-review follow-ups (11 Nov 2026)

Inputs and scorer gaps, disclosed:
- **Entity hint.** Every approach receives the page's entity (product, listing, job, article, serp) from its seed, like a
  client naming the page type. It decides which extra fields are read; it is not used for list choice except as a
  phrase in C's state. A client that does not send it would need the page-type router.
- **Boundary metric** checks only the first and the last main-list item; the middle is covered by item P/R/F1 and
  page exact.
- **Fields** are scored only where the gold spec annotates that field for the page's main list; a field the gold did
  not annotate is not penalised. Fields are scored only on matched items.
- **Order and role** are not scored: items are matched in order greedily, but a right item in the wrong position is
  not penalised, and a main-list item that an approach places in another list (or vice versa) counts only through the
  main-list match and the sponsored match.
- **Zyte** items are mapped to gold items by URL, then by title, and sorted by gold order (its own order is not
  scored); it fetched the live pages hours after our copy.

Frozen code for the re-run (sha256, first 16 hex, every `listing\*.py`; also `<LISTING_OUT>\code_hashes.json`, frozen 2026-11-11 05:27):

approach_b.py 16418a1e62d8d173 · approach_c.py fe6556d92b1aa87c · approach_d.py e1577460a1e42c86 · approach_e.py 36396efcda0f78cd ·
assemble.py 38c2e08e70db6d0c · bootstrap.py 9ba8fcf788407bc3 · c_train.py 9192da2369cfd579 · cand_recall.py 1cb8784624a98657 ·
check_pack.py b3cd1cfc4ef2512c · common.py d8de8da41768d4b4 · dom.py a49a6f3401d1de8f · embedded.py 9bd851c50125ffdb ·
errors.py 98b0009d18002e89 · fetch.py a836e4f959e0f10f · gold_all.py 17bf343d7fa69a03 · gold_tool.py f2f3578eee035e4a ·
groups.py ebe82a3fe8e3cc19 · guard.py 784213d20baebcf1 · label_quality.py f1980d8814e82f95 · latency.py fbd98d22d4b6cd3c ·
lfields.py 986b824cad7b3408 · mix.py 6b868f090f646d02 · norm.py 5ae0f186cbeb5b88 · rank.py e49b906550f5ff69 ·
reannot_compare.py 63adf17b463a7eb7 · render.py 4d9c0f227081171b · run.py 33352c4b7250a5c9 · score.py 1248b4991fc88612 ·
seen_domains.py 70a44dfc1e61243e · spec.py 401ac14b89e8908c · sponsored_report.py b06c3be4a7c9b98c · table.py c12c9950ef403d67 ·
train_labels.py ea60e969891d8fe7 · train_seeds.py 5a22af258ed128d3 · zyte_ref.py fefabc821143c3a6

### Follow-up results (frozen code; files under `<LISTING_OUT>\scores\`)

| Item | Result | File |
|---|---|---|
| A0 re-run (was stale) | boundary 0.611, item F1 0.759, page exact 0.544, exact typed 0.433 (old 0.544 / 0.696 / 0.489 / 0.378 predated the shared-module edits) | `A0.json` |
| Others re-run | A, A-learn, D, D+Alearn, E1, E2-zyte identical to the first report | `<X>.json`, `pass\cpu_chain.log` |
| Paired bootstrap, 10,000 page resamples, D+Alearn minus A-learn | boundary +0.033 [-0.034, +0.111] (pages won/lost 7/4); item F1 +0.019 [-0.025, +0.066]; page exact -0.011 [-0.078, +0.056]; exact typed +0.011 [-0.044, +0.067]; type acc -0.026 [-0.066, -0.000]; sponsored P -0.020 [-0.172, +0.011], R +0.057 [0.000, +0.190]; core field F1 +0.008 [-0.013, +0.031] | `bootstrap.json` |
| Candidate recall (re-run) | top-1 0.811, top-3 0.822, any 0.844 (IoU >= 0.8) | `cand_recall.json` |
| Sponsored P/R, all pages / without Ceneo | D+Alearn 0.270/0.492 -> 0.402/0.509; A-learn 0.290/0.435 -> 0.485/0.448; E1 0.953/0.743 -> 0.950/0.737 | `sponsored.json` (`p_r`, `per_page`) |
| Wrong "sponsored" items (D+Alearn, 397) by kind | part of a gold card 211 (Ceneo 119), other non-entry 85, gold organic card 69 (Cdiscount 47 from a "sponsor" attribute on every card, Reed 19 from JSON record flags), container of entries 21, empty ad slot 11 | `sponsored.json` |
| The 122 gold ads without an in-card cue (blind AI agent, own inspection) | drawn inside the card 58 (eBay SVG data-URI with homoglyphs 33, Flipkart SVG paths 15, Otto promo-flag image 10); block heading outside the card 54 (Amazon 11, Trendyol 14, Mercado 14, Chewy 6, others); real text inside the card 10 (Hemnet "Betald placering" 6, Kariyer "Sponsorlu İlan" 3, Otodom "Promowane" 1: words the detector lacks) | `<LISTING_OUT>\cue\cue_classes.json` |
| Gold anchoring (blind AI re-annotation of 20 stratified pages, no candidate proposals) | agreement with gold: boundary 0.95, item P/R/F1 0.999, page exact 0.90, types 1.00, sponsored P 1.00 R 0.95; differences: Corriere (one extra teaser), Hepsiemlak (a project card). A-learn vs gold / vs re-annotation: exact typed 0.60 / 0.65, item F1 0.965 / 0.965; D+Alearn 0.60 / 0.55 | `reannot.json`, `<LISTING_OUT>\reannot\` |
| Weak-label quality per vertical (markup labeller on eval pages; labelled/eval pages, page exact) | marketplace 7/13 0.86; shop category 5/10 0.80; shop search 7/14 0.43; real estate 11/13 0.55; jobs 4/11 0.50; news 2/17 0.50; classifieds 2/3, directory 1/3, SERP 1/6 all exact | `mix.json` |
| Training mix vs eval mix | labels: shop 338 (Shopify side data 71, Woo 4, task URLs 263), news 81, real estate/classifieds 8, jobs 1, SERP 0; eval: shop 24, marketplace 13, news 17, real estate 13, jobs 11, SERP 6, classifieds 3, directory 3. Platform: training Shopify 102, WordPress 48, WooCommerce 33, custom 205; eval custom 78 of 90 | `mix.json` |
| B longer run (dev = 71 domain-disjoint training pages, never eval) | dev item F1 by epoch 0.632 / 0.577 / 0.581, dev page exact 0.27 / 0.31 / 0.37; early stop at 3 (patience 2), best epoch 1; eval with it: item F1 0.471, exact typed 0.056, 25 pages with no item above 0.5 (the first 2-epoch run had 0.549 / 0.033). Item F1 is not climbing; B is unstable on these labels | `b_curve.json`, `pass\gpu_chain3.log`, `B.json` |
| C longer run (same dev split) | dev main-list accuracy 0.69 / 0.69 / 0.73 / 0.72 / 0.69, field-slot 0.82 / 0.87 / 0.86 / 0.87 / 0.83; early stop at 5, best epoch 3; eval item F1 0.788 (first run 0.775), exact typed 0.467 (0.444). Plateaued after 1-3 epochs | `c_curve.json`, `C.json` |
| Code amended after the freeze (C and B training only) | allocator cap 0.45 and frozen token embeddings in C (Windows backs GPU memory with commit: the unpatched runs held 9-11 GB and one segfaulted); hashes in `code_hashes.json` "amended" | `<LISTING_OUT>\code_hashes.json` |
| Latency (frozen re-run, 15 pages, p50 / p95 ms) | A-learn CPU 457/950; D+Alearn CPU 715/2402; E1 CPU 31/75; C CPU 2306/3268, GPU 734/1278; B GPU 1163/2485, CPU 80-113 s (2 pages, earlier run, same inference code); Zyte API 16100/39400 | `latency.json` |

Corrected approach table (frozen code, 90 eval pages, `table.py`):

| Approach | Boundary exact | Item P / R / F1 | Page exact (items) | Page exact (items+types) | Type acc | Sponsored P / R | Core field F1 | All field F1 |
|---|---|---|---|---|---|---|---|---|
| A0 | 0.61 | 0.77 / 0.75 / 0.76 | 0.54 | 0.43 | 0.96 | 0.00 / 0.00 | 0.65 | 0.54 |
| A | 0.60 | 0.75 / 0.90 / 0.82 | 0.52 | 0.48 | 0.97 | 0.29 / 0.49 | 0.84 | 0.79 |
| A-learn | 0.62 | 0.91 / 0.90 / 0.91 | 0.54 | 0.50 | 0.99 | 0.29 / 0.43 | 0.84 | 0.78 |
| D | 0.63 | 0.77 / 0.90 / 0.83 | 0.52 | 0.50 | 0.96 | 0.27 / 0.49 | 0.84 | 0.79 |
| D+Alearn | 0.66 | 0.94 / 0.91 / 0.93 | 0.53 | 0.51 | 0.96 | 0.27 / 0.49 | 0.84 | 0.79 |
| C-zs | 0.36 | 0.42 / 0.53 / 0.47 | 0.32 | 0.31 | 0.99 | 0.27 / 0.38 | 0.14 | 0.15 |
| C | 0.58 | 0.74 / 0.84 / 0.79 | 0.50 | 0.47 | 0.97 | 0.29 / 0.49 | 0.73 | 0.60 |
| B | 0.09 | 0.69 / 0.36 / 0.47 | 0.07 | 0.06 | 0.97 | 0.00 / 0.00 | 0.85 | 0.80 |
| E1 | 0.86 | 0.99 / 0.93 / 0.96 | 0.78 | 0.74 | 0.99 | 0.95 / 0.74 | 0.94 | 0.93 |
| E2-zyte | 0.13 | 0.51 / 0.50 / 0.50 | 0.12 | 0.10 | 0.97 | 0.00 / 0.00 | 0.75 | 0.64 |
| WL | 0.30 | 0.90 / 0.51 / 0.65 | 0.29 | 0.28 | 0.96 | 0.44 / 0.13 | 0.54 | 0.46 |

## Phase 2, without new fetches (11 Nov 2026)

Eval hygiene: the sponsored fixes were designed from failures on the 90 eval pages, so those pages are **seen** for
sponsored work. Rules and thresholds were developed on training pages, the dev split and the learning pages only.
Every eval row below is marked "seen, optimistic". The clean measure needs fresh eval pages (plan below).

What changed (code: `ads.py`, `assemble2.py`, `validity.py`, `p2.py`; dev runner `p2_dev.py`):
- **Base:** A-learn is the core (ranker retrained on the train split only, `models\ranker_train.json`, train top-1
  0.873 vs heuristic order 0.830); D only fills missing fields of cards it aligns to; types come from the DOM only.
- **Disclosure matcher:** phrases in the 11 eval languages plus ad-network words; homoglyph folding (Cyrillic/Greek
  look-alikes), bidi and zero-width removal, accents stripped; reversed text for words of 6+ letters (eBay hides the
  word reversed); words that also mean "a classified listing" (Anzeige, annonce, anuncio, annons, advertentie,
  inserzione, reklam) count only as a whole short label, never inside a longer text ("Anzeige aufgeben").
- **Decoded labels:** SVG `<text>/<title>`, `data:image/svg+xml` URIs in style/src (base64 or URL-encoded), ad-badge
  image names (promoflag, sponsor, anzeige ...).
- **List-normalised cues:** a cue on 80%+ of a list's cards is template, not evidence (eBay's hidden reversed span is on
  every card, Cdiscount's "sponsor" markup too); ad markup alone is no longer decisive ("ad-card" names every listing
  on classifieds sites).
- **Block labels:** a list is an ad block when its own label attribute, a short label right before its first card, or
  the nearest heading before it is a disclosure; it climbs only through thin wrappers (a display-ad label elsewhere in
  the column no longer turns a news list into ads).
- **Entries only:** a card needs a link (its own, inside, or the anchor around it) and something to read or see; cards
  that contain 2+ other cards are dropped; lists nested in a main card or wrapping main cards are not returned.
- **Not done:** a learned type model (the 428 training pages carry 1 explicit sponsored flag; any model would only copy
  the rules); Flipkart's path-only SVG (no development page shows its ads: needs a visual check, i.e. a rendered-label
  OCR or a per-site parser rule).

### Eval growth plan (prepared, nothing fetched)

- Target: 200 pages (110 new), every new domain and brand unseen (not in earlier corpora, not an eval brand, no
  training labels). `eval2_plan.py` filters the hand-written list `<LISTING_OUT>\seeds\eval2_candidates.txt`
  -> `eval2_candidates.jsonl`: 98 kept, 19 dropped (seen or brand overlap), see `seeds\eval2_plan.json`.
- Mix of the 98: shops 20, jobs 15, marketplaces 14, news 11, real estate 9, SERPs 8, vehicles 7, classifieds 6,
  directories 5, travel 3 (a new vertical); 17 languages (adds cs, ro, ru, el, id, ko); skewed to custom-platform sites
  (Shopify/WordPress-style shops left out on purpose).
- Expect about 75% usable (phase 1: 90 of 106): about 75 pages; about 50 more candidates are needed before fetching,
  weighted to jobs, real estate and SERPs.
- Gold: the same spec + screenshot process, at most 2 browsers, plus the blind re-annotation check on 20 of them.

### What is left (phase 2)
- A learned type (sponsored) model needs sponsored labels from data: marketplaces whose embedded JSON flags sponsored
  items (first label batch). Until then types are rules with a confidence.
- The validity model learned from 57 invalid cards and is not used; it needs the gap verticals' labels (promo tiles,
  banners and notices are rare on Shopify collection pages).
- Flipkart-style path-only SVG labels: rendered-label OCR or a per-site parser rule.
- Ad blocks the candidate generator splits or misses (Trendyol, Amazon carousels): block-level candidates around
  disclosure labels.
- The clean measure: fresh eval pages after the fetch decision.

### Before/after (dev and learning pages; eval rows seen, optimistic)

Same ranker on both sides of the comparison: A-learn-tr (phase-1 pipeline, ranker trained on the train split) vs
P2-rules (phase-2 pipeline, same ranker, no validity model). Files: `OUT\scores\p2_dev.json`, `p2_dev_table.md`,
`A-learn-tr.json`, `P2-rules.json`, `sponsored.json`, `p2_final.log`. The P2 rows (validity model on) come from the code
before the last ad-cue change; the model lowers learning-page results and is not used.

| Set | Approach | Pages | Main list first+last right | Item P / R / F1 | Page exact (items) | Page exact (items+types) | Sponsored P / R | Core field F1 |
|---|---|---|---|---|---|---|---|---|
| dev | A-learn-tr | 71 | 0.73 | 0.86 / 0.89 / 0.87 | 0.72 | 0.69 | n/a | n/a |
| dev | P2-rules | 71 | 0.75 | 0.86 / 0.89 / 0.87 | 0.73 | 0.69 | n/a | n/a |
| dev | P2 | 71 | 0.75 | 0.87 / 0.88 / 0.88 | 0.72 | 0.68 | n/a | n/a |
| learn | A-learn-tr | 89 | 0.60 | 0.91 / 0.87 / 0.89 | 0.51 | 0.47 | 0.30 / 0.30 | 0.84 |
| learn | P2-rules | 89 | 0.63 | 0.93 / 0.87 / 0.90 | 0.52 | 0.48 | 0.43 / 0.41 | 0.84 |
| learn | P2 | 89 | 0.58 | 0.94 / 0.86 / 0.90 | 0.49 | 0.46 | 0.36 / 0.24 | 0.84 |
| learn | A-learn | 89 | 0.62 | 0.92 / 0.92 / 0.92 | 0.52 | 0.48 | 0.32 / 0.43 | 0.84 |
| learn | D+Alearn | 89 | 0.69 | 0.94 / 0.93 / 0.93 | 0.54 | 0.51 | 0.32 / 0.43 | 0.84 |
| eval (seen, optimistic) | A-learn-tr | 90 | 0.62 | 0.91 / 0.88 / 0.90 | 0.54 | 0.50 | 0.29 / 0.43 | 0.84 |
| eval (seen, optimistic) | P2-rules | 90 | 0.63 | 0.91 / 0.87 / 0.89 | 0.54 | 0.51 | 0.51 / 0.49 | 0.85 |
| eval (seen, optimistic) | A-learn | 90 | 0.62 | 0.91 / 0.90 / 0.91 | 0.54 | 0.50 | 0.29 / 0.43 | 0.84 |
| eval (seen, optimistic) | D+Alearn | 90 | 0.66 | 0.94 / 0.91 / 0.93 | 0.53 | 0.51 | 0.27 / 0.49 | 0.84 |

- Dev labels have no types and no visible-text fields: only the segmentation columns count there.
- Learning-page references are the agent-written parser outputs (development use only, never training).
- Sponsored on the seen eval: P2-rules 0.51 / 0.49 (without Ceneo 0.53 / 0.49) vs A-learn-tr 0.29 / 0.43 (0.48 / 0.44).
  Wrong "sponsored" items 447 -> 286 pred with 129 -> 147 right: card fragments 200 -> 24, empty slots 11 -> 0,
  containers 20 -> 21, other non-entries 84 -> 89, organic cards 3 -> 5. Recall by evidence: label 95/118, ad URL
  24/30 (was 30/30), no in-card cue 20/122 (was 0/122), ad markup 8/29 (was 4/29).
- The ranker trained on all 428 labelled pages beats the train-split one on learning pages (item recall 0.92 vs 0.87):
  ship the all-pages ranker; the train-split one exists only to measure on dev.

### P2-rules-D (11 Nov 2026): D picks the list, phase-2 rules on top

P2-rules-D: the page's embedded list picks the main cards when the DOM confirms it (`approach_d.best_list`), plus
same-signature cards and inline cards with phase-2 ad cues in the same containers; otherwise A-learn with the
all-pages ranker. Entries, types (DOM only, never JSON flags), ad blocks and field fill follow the phase-2 rules.
P2-rules-all is P2-rules with the same all-pages ranker, so it isolates D's list choice. Files: `p2_dev.json`,
`p2d_table.md`, `P2-rules-D.json`, `bootstrap_learn.json`, `<LISTING_OUT>\p2d.log`. Dev rows of the
all-pages ranker are optimistic (it saw the dev pages).

| Set | Approach | Main list first+last right | Item F1 | Page exact (items) | Page exact (items+types) | Type acc | Sponsored P / R | Core field F1 |
|---|---|---|---|---|---|---|---|---|
| dev | D+Alearn | 0.73 | 0.893 | 0.69 | 0.68 | n/a | n/a | n/a |
| dev | P2-rules | 0.75 | 0.875 | 0.73 | 0.69 | n/a | n/a | n/a |
| dev | P2-rules-all | 0.75 | 0.874 | 0.73 | 0.69 | n/a | n/a | n/a |
| dev | P2-rules-D | 0.72 | 0.882 | 0.68 | 0.65 | n/a | n/a | n/a |
| learn | D+Alearn | 0.69 | 0.934 | 0.54 | 0.51 | 0.977 | 0.32 / 0.43 | 0.84 |
| learn | P2-rules | 0.63 | 0.897 | 0.52 | 0.48 | 0.995 | 0.43 / 0.41 | 0.84 |
| learn | P2-rules-all | 0.65 | 0.923 | 0.54 | 0.51 | 0.995 | 0.49 / 0.54 | 0.84 |
| learn | P2-rules-D | 0.72 | 0.934 | 0.55 | 0.54 | 0.995 | 0.34 / 0.54 | 0.84 |
| eval (seen, optimistic) | D+Alearn | 0.66 | 0.925 | 0.53 | 0.51 | 0.962 | 0.27 / 0.49 | 0.84 |
| eval (seen, optimistic) | P2-rules | 0.63 | 0.894 | 0.54 | 0.51 | 0.993 | 0.51 / 0.49 | 0.85 |
| eval (seen, optimistic) | P2-rules-all | 0.63 | 0.903 | 0.54 | 0.51 | 0.993 | 0.52 / 0.49 | 0.85 |
| eval (seen, optimistic) | P2-rules-D | 0.68 | 0.928 | 0.57 | 0.54 | 0.988 | 0.50 / 0.55 | 0.84 |

Paired bootstrap on the 89 learning pages (10,000 resamples, `boot_learn.py`):

| P2-rules-D minus | Main list first+last right | Item F1 | Page exact (items+types) | Type acc | Sponsored P | Sponsored R |
|---|---|---|---|---|---|---|
| P2-rules | +0.090 [+0.022, +0.157], pages 9 won / 1 lost | +0.036 [-0.000, +0.081] | +0.056 [-0.011, +0.124], 7 / 2 | +0.000 [0.000, +0.001] | -0.085 [-0.256, +0.082] | +0.128 [0.000, +0.324] |
| P2-rules-all (same ranker) | +0.067 [+0.011, +0.135], 7 / 1 | +0.010 [-0.017, +0.039] | +0.034 [-0.034, +0.101], 6 / 3 | +0.000 [-0.000, +0.000] | -0.145 [-0.296, -0.012] | 0.000 [0.000, 0.000] |

- Ship candidate: **P2-rules-D**. It leads on the learning pages (the boundary gain excludes 0 against both) and keeps
  type accuracy (0.995 = 0.995). The seen eval points the same way (0.68 vs 0.63 boundary, 0.54 vs 0.51 page exact).
- Its cost: sponsored precision on learning pages 0.34 vs 0.49 for the same ranker. Every extra wrong "sponsored" item
  comes from 4 pages where D picks the list (Mercado Libre MX 49, Hemnet 52, MediaWorld 12, Cdiscount 8): the other
  ad-block lists around a D-picked list. To fix before shipping.
- Dev split: P2-rules-D is lower (boundary 0.72 vs 0.75); those labels come from the same embedded data and side data,
  on mostly Shopify/WordPress pages, where the ranker already does well.

### Ad-label ownership fix (11 Nov 2026, 07:50)

Rule (`ads._owns`, `assemble2.other_lists`): an ad label counts only for the list block that owns it. A label inside
any card belongs to that card; a label counts for a block only when the smallest element holding both the label and the
block holds no card of the main list or of a list already accepted; a group made of the main list's own cards is not a
separate list. No site is named in the code.

| Set | Approach | Main list first+last right | Item F1 | Page exact (items+types) | Type acc | Sponsored P / R |
|---|---|---|---|---|---|---|
| dev | P2-rules | 0.75 | 0.875 | 0.69 | n/a | n/a |
| dev | P2-rules-all* | 0.75 | 0.874 | 0.69 | n/a | n/a |
| dev | P2-rules-D* | 0.72 | 0.882 | 0.65 | n/a | n/a |
| learn | P2-rules | 0.63 | 0.897 | 0.48 | 0.995 | 0.50 / 0.41 |
| learn | P2-rules-all | 0.65 | 0.923 | 0.51 | 0.995 | 0.57 / 0.54 |
| learn | **P2-rules-D** | **0.72** | **0.934** | **0.54** | 0.995 | 0.55 / 0.54 |
| eval (seen, optimistic) | D+Alearn | 0.66 | 0.925 | 0.51 | 0.962 | 0.27 / 0.49 |
| eval (seen, optimistic) | P2-rules | 0.63 | 0.894 | 0.51 | 0.993 | 0.61 / 0.49 |
| eval (seen, optimistic) | P2-rules-all | 0.63 | 0.903 | 0.51 | 0.993 | 0.61 / 0.50 |
| eval (seen, optimistic) | **P2-rules-D** | **0.68** | **0.928** | **0.54** | 0.988 | 0.61 / 0.55 |

\* the all-pages ranker saw the dev pages.

- Learning pages, paired bootstrap: P2-rules-D minus P2-rules-all, sponsored precision -0.018 [-0.062, 0.000] (before
  the fix -0.145 [-0.296, -0.012]); P2-rules-D minus P2-rules, boundary +0.090 [+0.022, +0.157] (9 pages won, 1 lost).
  File `bootstrap_learn.json`.
- No recall lost: on learning pages and the seen eval, no page lost a correct sponsored item for any variant; wrong
  sponsored items removed: P2-rules-D 154 (learn) and 58 (eval), none added (`owner_check.json`).
- Seen eval without Ceneo: P2-rules-D 0.62 / 0.56.
- Left on the four pages: Cdiscount's main list has 24 "Sponsorisé" cards against 16 in the reference (an inline
  typing question, not a neighbouring list).

## Full-blast run (11 Nov 2026, 07:50-12:00): one shared model, fresh eval

One shared listing model for every vertical (README).

- **Fresh eval (eval2), sealed 09:11** (`<LISTING_OUT>\eval2_seal.json`): 93 usable pages, 91 domains, 9
  verticals (shop 20, jobs 20, news 15, real estate 10, directory 7, marketplace 6, vehicles 5, classifieds 5, SERP 5),
  22 languages, 3,426 main items, 235 sponsored on 25 pages. Candidates filtered against earlier corpora, the phase-1
  eval brands and every training seed brand (`eval2_plan.py`). Gold by 6 blind subagents (spec + screenshot), blind
  AI-judge check of 20 pages: 15 ok, 5 minor (field values), 0 wrong (`check2\blind_check.json`). Scored on it twice
  only: a baseline after sealing, and the final run.
- **Labels at scale** (`labels2.py`, two-source rule: page data aligned to DOM cards AND a repeated-card group with
  IoU >= 0.8; types only when two signals agree): pages from Shopify/Woo side data, embedded JSON-LD/microdata/inline JSON,
  RSS feeds of news home pages (`expand.py feeds`), list pagination pages 2-30 (`expand.py pages`), custom-shop category
  pages found from home pages; plus detail-page labels (`detail_labels.py`, coordinator's method): sampled card links
  (first two, last two, two in the middle) all lead to detail pages of one schema.org type -> that group is the list.
- **Sponsored rules after the fresh-eval baseline** (developed on learning and dev pages only): visible cues only (text in
  hidden elements, aria-only labels and screen-reader text no longer count); a visible cue on every card of a list no
  longer counts as template (only markup on most cards does, or a visible cue most cards of the page's other lists also
  carry); paid-only markup on the block container is block evidence; a "card" that holds a list of 3+ entries of its own
  (an ad carousel widget in the grid) leaves the main list, and its inner list is typed by its block label.

- **Pre-registered before the final fresh-eval run (10:40):** ship candidate = **P2-D4-R** (ranker4 on 1,464 labelled pages, D picks the list when confirmed, phase-2 entry/type/ad-block rules), chosen on the learning pages (boundary 0.764, item F1 0.946, exact typed 0.573, sponsored P/R 0.60/0.67 vs P2-D3-R 0.753 / 0.934 / 0.573 / 0.61/0.68). The final run scores P2-D4-R and P2-D3-R once; earlier eval2 rows (A-learn, D+Alearn, P2-rules-D, P2-D2-R) are from the 09:20 baseline run.

### Final fresh-eval result (11 Nov 2026, 10:44; second and last look at eval2)

Note of 12 Nov: eval2 was a fresh set when this was written. It became the dev set on the evening of 11 Nov and later
settings were tuned on it, so later sections call it dev. The sealed test after that is eval3; the final result is
the last section of this file.

Paired bootstrap over the 93 pages, 10,000 resamples (`scores\bootstrap_eval2_final.json`, log next to it); sponsored
evidence in `scores_eval2\sponsored.json` (the baseline copy is `sponsored_baseline.json`). The pre-registered
candidate **P2-D4-R lost** to P2-D2-R on the main metrics, so the ship candidate is **P2-D2-R** (ranker2, the 09:20
rules = "P2-rules-D or better").

| Approach (eval2, 93 pages) | Boundary | Item F1 | Page exact | Exact typed | Type acc | Sponsored P / R | Core F1 | p50 ms |
|---|---|---|---|---|---|---|---|---|
| A-learn | 0.602 [0.49, 0.70] | 0.749 [0.61, 0.86] | 0.505 | 0.452 [0.34, 0.55] | 0.914 | 0.09 / 0.35 | 0.823 | 418 |
| D+Alearn (phase-1 winner) | 0.688 [0.59, 0.77] | 0.844 [0.75, 0.92] | 0.559 | 0.484 [0.38, 0.58] | 0.884 [0.79, 0.95] | 0.09 / 0.35 | 0.825 | 782 |
| P2-rules-D | 0.667 [0.57, 0.76] | 0.832 [0.73, 0.91] | 0.581 | 0.538 [0.43, 0.63] | 0.958 | 0.23 / 0.17 | 0.829 | 1032 |
| **P2-D2-R (ship candidate)** | 0.667 [0.57, 0.76] | 0.844 [0.75, 0.92] | 0.581 [0.47, 0.68] | 0.538 [0.43, 0.63] | 0.959 [0.89, 0.99] | 0.23 [0.09, 0.45] / 0.17 [0.08, 0.41] | 0.828 | 968 |
| P2-D4-R (pre-registered, V3 rules) | 0.634 [0.53, 0.73] | 0.837 [0.74, 0.91] | 0.559 | 0.473 [0.38, 0.57] | 0.921 [0.85, 0.97] | 0.27 [0.06, 0.53] / 0.53 [0.16, 0.80] | 0.829 | 840 |

Paired differences (95% interval; pages won/lost):

| Pair | Boundary | Item F1 | Exact typed | Type acc | Sponsored R |
|---|---|---|---|---|---|
| P2-D2-R vs D+Alearn | -0.021 [-0.05, 0.00] (0/2) | +0.001 [-0.02, +0.03] | **+0.054 [0.00, +0.11]** (6/1) | **+0.075 [+0.02, +0.15]** | -0.18 [-0.43, -0.01] |
| P2-D2-R vs A-learn | **+0.065 [0.00, +0.14]** | **+0.095 [+0.01, +0.19]** | **+0.086 [0.00, +0.17]** | +0.044 [0.00, +0.11] | -0.18 |
| P2-D4-R vs P2-D2-R | -0.032 [-0.08, 0.00] (0/3) | -0.007 [-0.02, 0.00] | **-0.065 [-0.13, -0.01]** (1/7) | -0.037 [-0.12, +0.04] | **+0.35 [0.00, +0.65]** |
| P2-D4-R vs P2-D3-R (ranker4 vs ranker3) | 0 | -0.001 | 0 | 0 | 0 |

- **Why P2-D4-R lost:** the V3 sponsored rules (developed 09:35-10:10 on learning/dev pages) find block-level ads
  (gold ads with no in-card cue: 5/160 -> 75/160) but flag 232 gold organic cards as sponsored (P2-D2-R: 42), and 3
  pages lost their boundary (which V3 rule did it is not isolated: that would take a third look). The learning-page gain (sponsored P/R 0.58/0.56 -> 0.61/0.68) did not
  transfer. The rules are kept behind `ads.V3`, **off by default** (`LISTING_ADS_V3=1` turns them on); a gold-free check
  re-ran P2-D2-R with them off on all 93 pages and matched the 09:20 predictions exactly (lists, items, types, fields:
  `preds_eval2\P2-D2-R-v3off`).
- **Rankers:** ranker2 (857 pages), ranker3 (1,259) and ranker4 (1,464) give the same eval2 result; D picks the list on
  most pages, and the ranker decides only where the page has no confirmed data.
- **Still wrong (P2-D2-R):** sponsored. 235 gold ads on 25 pages: precision 0.23, recall 0.17; one page holds 75 of the
  235, so the interval is wide. Misses are mostly ads with no in-card cue (block heading, drawn label: 155 of 160 missed);
  false positives are 42 organic cards, 59 non-entries, 36 parts inside a gold card. Boundary misses on 31 of 93 pages,
  exact-typed misses on 43. Type model and validity model not usable (0 dev sponsored cards, 2 dev invalid cards).
- **Labels:** 1,464 pages, 650 domains, 35,120 items, only 131 sponsored (`scores\labels2_summary.json`); by source
  detail 408, JSON-LD 681, side data 203, microdata 94, inline JSON 78. Under the 300-per-vertical target for jobs (120),
  news (108) and classifieds (42). C was not fine-tuned (fewer than 2,000 labelled pages).
- **eval2 is now seen** (two looks). The next sponsored round needs its own fresh ad-bearing eval pages.

## Model-family comparison (11 Nov 2026 evening; request: compare Laya only, the scorecard only, the scorecard plus a basic AI model, a basic AI model alone, and so on)

Method (`fam.py`; every family trained on the same 1,464 two-source labelled pages, the domain-disjoint dev split of 195
pages held out for every choice: epochs, blend weights; 1,269 train pages):
- **New sealed test set eval3** (sealed 20:36, before any training): 120 pages from 120 domains never used before (checked
  against 52,304 domains of every corpus, page folder, seed and label file), 10 verticals, 23 languages, 3,746 main
  entries, 265 ads on 26 pages. Gold by 7 blind writers (README rules), at most 2 browsers via a render lock. Blind check
  of 20 pages (8 with ads): 14 ok, 5 minor, 1 wrong (getyourguide: 16 empty placeholder slides in two recommendation
  lists; amended, the main list and ads unchanged; recorded in `eval3_seal.json`).
- Same candidate groups for every family (`groups.candidate_groups`); every picker only chooses the main group. Assembly is
  shared: "alone" = the chosen group through the phase-2 assembly (entries, ad/type rules), no page data; "pipeline" =
  D picks the list when the page's data is confirmed, else the chosen group, then data fill (what a customer gets).
  Ordering for D's check and the other lists: the chosen group first, the rest in heuristic order (isolates the picker).
- Text models choose among the top 10 candidate groups (C's question); `HEAD_LEN` 640 so ten descriptions fit.
- mmBERT-small: `jhu-clsp/mmBERT-small`, revision `refs/pr/1` = commit `ec79b774f9b3d4edcb5ffb1da27b6d2a368e6561`
  (safetensors conversion by Orion Weller, an mmBERT author; main only holds a pickle). MIT. sha256 of
  model.safetensors `ed558bc812bf9fc573fc62c3c94742148ede244743faf4927ab807c3e78cd7bd`, tokenizer.json sha256 and the
  small files' git hashes match the HF API (`SECURITY_CHECK.json` in the model's folder). Loaded from
  safetensors only, no remote code; the pickle was never downloaded. The file stores the tied token embeddings once,
  under `decoder.weight`; the encoder is built from its config and every tensor loaded by name (strict).

### Results on eval3 (sealed, 120 pages; `fam\table.md`, `fam\evaluate.json`, `scores_eval3\fam-*.json`, `scores\fam_boot_*.json`)

(This is the model-family comparison of 11 Nov, with the Laya of that evening. The retrained Laya of 12 Nov and its
sealed test are in the last section of this file.)

Laya does not beat the 27-weight scorecard. Laya only is last of the four base families (16th of 17 rows); every
combination that keeps the scorecard in charge ties it, because Laya then copies the scorecard's first choice (same pick
on all 120 pages). Columns: pipeline fully right with types, pipeline first+last, picker-alone first+last, entries F1,
type accuracy, ads P, ads R, dev pick accuracy, pipeline errors (wrong group / first-last / no candidate).

| Variant | Fully right | First+last | First+last alone | Entries F1 | Type acc | Ads P | Ads R | Dev pick | Errors |
|---|---|---|---|---|---|---|---|---|---|
| Scorecard only | **0.600** | **0.750** | 0.750 | 0.951 | 0.958 | 0.479 | 0.219 | 0.877 | 6 / 20 / 4 |
| Basic AI alone (measurements) | **0.600** | **0.750** | 0.750 | 0.953 | 0.958 | **0.553** | **0.294** | 0.887 | 6 / 20 / 4 |
| Basic AI alone (reads text) | 0.592 | 0.742 | **0.758** | 0.950 | 0.958 | 0.479 | 0.219 | 0.846 | 7 / 21 / 3 |
| Laya only | 0.567 | 0.708 | 0.708 | 0.926 | 0.957 | 0.475 | 0.219 | 0.862 | 12 / 20 / 3 |
| Scorecard + Laya: shortlist 3 | 0.575 | 0.725 | 0.708 | 0.940 | 0.958 | 0.475 | 0.219 | 0.846 | 9 / 20 / 4 |
| Scorecard + Laya: extra measurement | 0.583 | 0.733 | 0.750 | 0.944 | 0.958 | 0.475 | 0.219 | 0.877 | 8 / 20 / 4 |
| Scorecard + Laya: agreement gate | **0.600** | **0.750** | 0.750 | 0.951 | 0.958 | 0.479 | 0.219 | 0.877 | 6 / 20 / 4 |
| Scorecard + Basic AI (reads text): shortlist 3 | 0.592 | 0.742 | 0.742 | 0.946 | 0.958 | 0.479 | 0.219 | 0.882 | 7 / 20 / 4 |
| Scorecard + Basic AI (reads text): extra measurement | **0.600** | **0.750** | 0.750 | 0.951 | 0.958 | 0.479 | 0.219 | 0.877 | 6 / 20 / 4 |
| Scorecard + Basic AI (reads text): agreement gate | **0.600** | **0.750** | 0.750 | 0.951 | 0.958 | 0.479 | 0.219 | 0.877 | 6 / 20 / 4 |
| All three stacked | 0.583 | 0.733 | 0.750 | 0.948 | 0.958 | 0.475 | 0.219 | 0.877 | 8 / 21 / 3 |
| Scorecard → Laya (text prefix) | **0.600** | **0.750** | 0.750 | 0.951 | 0.958 | 0.479 | 0.219 | 0.877 | 6 / 20 / 4 |
| Scorecard → Laya (numbers) | **0.600** | **0.750** | 0.750 | 0.951 | 0.958 | 0.479 | 0.219 | 0.882 | 6 / 20 / 4 |
| Scorecard → Laya, per entry | 0.483 | 0.683 | 0.675 | 0.904 | 0.951 | 0.396 | 0.151 | - | 17 / 17 / 4 |
| Scorecard → Basic AI (reads text) (text prefix) | **0.600** | **0.750** | 0.750 | 0.951 | 0.958 | 0.479 | 0.219 | 0.877 | 6 / 20 / 4 |
| Scorecard → Basic AI (reads text) (numbers) | 0.592 | 0.742 | **0.758** | 0.952 | 0.958 | 0.479 | 0.219 | **0.908** | 7 / 21 / 3 |
| Shipped P2-D2-R (reference) | **0.600** | **0.750** | - | **0.953** | **0.958** | 0.479 | 0.219 | - | - |

- Bootstrap (pipeline, fully right with types, difference to the scorecard, 95%): Laya only -0.033 [-0.067, -0.008]
  (0 won / 4 lost); Scorecard + Laya shortlist -0.025 [-0.058, 0]; extra measurement -0.017 [-0.042, 0]; per entry
  -0.117 [-0.183, -0.058] (1 / 15); Basic AI (text) -0.008 [-0.025, 0]; Scorecard -> Laya (prefix, numbers) 0 [0, 0].
  Scorecard 0.600 [0.51, 0.69], first+last 0.750 [0.67, 0.83].
- Size and CPU / GPU pick time per page: scorecard 27 weights, <0.1 ms; MLP 5,953 weights, 1 ms; mmBERT-small 144M,
  297 / 20 ms; Laya 322M, 752 / 41 ms; Laya per entry (about 33 cards) 532 ms GPU. Shared pipeline about 1.0-1.3 s CPU.
- Gates: Scorecard + Laya answers 89% (first+last right on 77%), flags 11% (62% of those still right); Scorecard +
  Basic AI (text) answers 96%, flags 4% (40% right). Weak error signal.
- Blend weights fitted on dev: Laya 1 (ties 0 on dev; ties go to giving the model a say), small text 0, all three 0.5/0.25.
- What each family can fix (scorecard misses: 6 wrong group, 20 right list wrong first/last, 4 no candidate): group
  pickers only "wrong group"; Laya per entry could fix first/last and ads (pool holds every gold entry on 101 of 120
  pages) but, trained on 130 ad cards, cut 11 good lists short while fixing 3; as an edge editor every threshold made dev
  worse (167 -> 156-165 of 195), so dev chose "no edit". Only page data (D) fixes "no candidate matched".
- eval2 (seen): inside the pipeline all variants 0.538 / 0.667 except MLP and Scorecard -> small (numbers) 0.656
  first+last; picker alone Laya only 0.495 / 0.645 = scorecard.
- Checkpoints kept (best per family on dev): `RUN\models\fam-laya-scnum` (Laya, dev 0.887),
  `fam-small-scnum` (mmBERT-small, dev 0.908), `fam-laya-entry` (per entry). Others deleted; each retrains with one
  `fam.py text|fused|entry_train` command (5-25 min on the RTX 3060).


## Laya listing: the rules' views inside Laya's input (overnight mission, 11-12 Nov 2026)

Goal (11 Nov 22:20): make Laya much more accurate on list pages; Laya decides, with the scorecard's view in its
input. Labels from AI-written parsers are used for training since 11 Nov. Dev = eval2 gold (93 pages). eval3 stays sealed (one
scoring pass, by the coordinator); eval4 was not built; the label factory produced no labels.

- **Design** (`ll_feat.py`, `ll_data.py`, `ll_model.py`, `ll_run.py`, `ll_final.py`): one Laya checkpoint (r5b base) and
  two question types, each a plain "choose among options", several packed per sequence:
  - blocks: which candidate block is the main list, at which inner level of its cards, or "none of these"; plus a role
    per block (main results / ads / related items / other). Each block is written with the scorecard's rank, score and
    measurements, its share of cards the page's own data lists, heading, box, first/second/last card.
  - cards: windows of 8 cards with a neighbour each side; per card organic entry / sponsored entry / not an entry, plus
    which card is the list's first and last entry. A card line leads with the rules' views: template, in/out of the rule
    list, D/d when the page's own data lists it, size against the usual card, the ad rules' findings, and a
    measurements-only net's opinion (out-of-fold on training pages); then its box, own labels, text, rare attribute tokens.
- **Own sequence builder** (`ll_model.py`): laya.train cuts every option at 48 tokens; a block or a card needs about 100.
  The same cut applied to the family comparison of 11 Nov: Laya read truncated block descriptions there.
- **Card pool** (`ll_feat.make_pool`): cards in and around Laya's blocks (split grids, sibling templates, same-template
  cards in the region, inner levels). With the gold block every gold entry is in the pool on 96% of the eval1 and
  learning pages and 88% of the dev pages (the misses are news fronts and SERPs).
- **Decode** (`ll_run.decode`): Laya's card decisions; the ship pipeline's exact output is one point of the same settings
  space (`SHIPLIKE`), so dev shows how many pages Laya's edits win or lose against it. Settings are chosen on dev one at
  a time, and a setting is taken only when it wins a page.
- **Personal data**: phone numbers and e-mail addresses are masked (`ll_feat.mask_pii`) and agent / broker / recruiter /
  seller / contact blocks are left out of card and block digests, by the same code at training and at serving. The one
  RunPod trial upload (11 Nov 23:29, pod ll-b: built R0 sequences, no raw pages) predates the masking; that pod had no
  network volume and removed itself after 0.9 h, so its disk is gone, and nothing was pulled back from it.
- **RunPod**: two short RTX 4090 pods (ll-a, community, no public SSH port; ll-b, secure, ended by its own timer);
  everything else ran on a local RTX 3060.
- **R0** (11 Nov 23:06-23:27; 179 exact pages = eval1 gold + learning pages, 1,464 weak pages for the blocks question,
  best of 4 epochs): dev pages fully right 33/93 by its own decisions, ship 50/93. Where it fails: types (92 ads typed
  organic, 80 of them with a rule cue; 38 organic cards typed ad), 213 accepted cards of other templates outside the rule
  list, 221 extra cards that the ship list holds too. What works: its block choice (right on 93.6% of 78 pages) and the
  first/last veto: rule list + Laya's block + veto = 53/93 (settings chosen on the same pages).
  Decode ideas on its own decisions: other-template threshold 34/93 at best, first/last veto 34/93, both 35/93.

- **A/B on weak-page card labels** (06:11-06:45; both arms warm from R0 with the new input, 3 epochs, 179 exact pages): with
  them (r0b) 55/93 dev pages fully right by the dev-chosen decode, without (r0a) 53/93; own decisions 37 against 35. Kept
  by the pre-set rule on that 2-page margin, which is noise. At card level the arm with them was worse: entry accuracy
  0.845 against 0.891 (mostly one page with 183 extra cards) and ad recall 0.47 against 0.77. Coordinator's reading
  (07:00): the weak labels are the cards the site's own data lists, and that data leaves in-flow ads out, so they teach
  "not an entry" for cards that gold rule 2 keeps as sponsored entries. Decision: R1 and R2 train without them; R2b tests
  a masked form (only the group's cards as entries and cards in other containers as not entries; `--weak-mask 1`).
- **Rule views hidden in training** (coordinator, 06:15): Laya given the scorecard's rank copied it on 99.5% of pages on
  11 Nov, and the rules were designed on eval1 sites, where every expansion page comes from. From R1 on, 30% of the
  training sequences read every rule view as "?" (in/out of the rule list, the page-data flag, the ad rules' findings,
  the net's opinion, the scorecard's rank and score on blocks), per sequence. At inference the views are on. A model
  never trained that way (r0b) falls to 21/93 with the views hidden; R1 reaches 40/93.
- **R1** (07:00-07:36): 2,200 exact pages from 85 sites (2,021 spec-expansion pages + 179), no weak card labels, 6 expansion
  pages per site per epoch, 4 epochs (best 3), warm from r0b, the block's ad-rule finding written right after the
  scorecard's rank (the 96-token cut dropped it from half the block digests). Dev (eval2, 93 pages), fully right /
  first+last / entries F1 / type accuracy / ads P/R: ship 50 / 0.667 / 0.849 / 0.957 / 0.25/0.20; control net's own
  decisions 45 / 0.645 / 0.871 / 0.991 / 0.96/0.43; Laya's own decisions 43 / 0.699 / 0.887 / 0.989 / 0.80/0.52; rule
  views hidden 40 / 0.656 / 0.851 / 0.964 / 0.67/0.17; ship list edited by Laya with the rules' types 55 / 0.753 / 0.880 /
  0.953 / 0.29/0.20. Laya's edits to the rule list in that decode: 138 cards added right, 21 wrong; 96 dropped right, 9
  wrong; 16 pages edited, 5 won, 0 lost. By its own decisions: 242/146 added, 176/29 dropped, 106/16 types changed; 48
  pages edited, 7 won, 14 lost. The control net as editor wins no page (50).
- **Types**: Laya's types are better per card (0.989 against 0.957) but lose pages: on the 60 pages with the right
  entries, the rules alone have every type right on 7, Laya alone on 1. One wrong type loses a page; the ad rules are
  all-or-nothing per template, per-card decisions are not.
- **Decode after R1** (`ll_sel.py`): `decode2` sets the types again: the ad probability is p(ad) / p(entry) from Laya's own
  numbers, and cards of one template with the same ad cues on a page get one type when nine in ten of the others agree,
  unless Laya is surer than `tcons` of the odd one out. Settings in stages on dev: the list first (a setting taken only
  when it wins a page fully right, with the rules' types), then types and sponsored blocks from a small grid: among the
  options within 2 pages of the most pages fully right, the best ads F1. R1 with it: **54/93 fully right, entries right
  on 60, first+last 0.753, type accuracy 0.993, ads P/R 0.97/0.50** (the rules' types on the same list: 55/93 with ads
  0.29/0.20). The control net under the same selection: 49/93, ads 0.97/0.43. `ll_final.py` registers and applies this.

- **Page confidence, the "no mistakes" mode** (`ll_gate.py`, 12 Nov 08:00; coordinator's six signals, no label read by any of
  them). Measured on dev for R1's final list (93 pages, 54 fully right, 70 first+last right); holds on / fully right when
  it holds / first+last right when it holds:
  1 Laya's own reading equals the rules' list and types 43 / 84% / 95%; 2 two readings agree (rule views hidden against
  shown, entries and types) 49 / 67% / 82%, the hidden reading gives the final list 52 / 79% / 92%; 3 the page's own data
  matches the list one to one 18 / 89% / 100% (data present and not matching: 18 pages, 44% right); 4 a stated count fits
  9 / 89% / 100% (a count that does not fit: 4 pages, 1 right); 5 margins: least sure card 52 / 73%, least sure type
  75 / 61%, block choice 84 / 62% (weak: on the wrong pages Laya is as sure as on the right ones), first/last choice
  69 / 65% / 86%; 6 one template 62 / 63% / 76%.
  No single signal passes 90%. The pages that are wrong although Laya and the rules agree (7 of 43) are shared blind
  spots: extra cards of the list's template from a recommendation box (duunitori.fi, 7 cards), sponsored cards with no
  ad sign (morele.net), one extra card that the measurements net alone rejects (imovirtual, yahoo.co.jp, secretcv).
- **The gate = seven yes/no checks, counted; no weights.** (1) the reading with the rule views hidden gives the final
  list, (2) the final types are the rules' types, (3) the measurements net agrees on every card, (4) no card of the
  list's usual template is left out, (5) no final card is sponsored or carries an ad cue, (6) the page's own data and
  stated counts do not contradict the list, (7) every final card sits in the list's usual box. Dev pages fully right by
  number of checks that hold (R1): 7: 19/20, 6: 19/21, 5: 12/23, 4: 3/13, 3 or fewer: 1/16.
  **sure** (all 7): answers 22% of pages, 95% of those fully right (19/20; 95% interval 76-99%), first+last 100%.
  **likely** (6 or more): answers 44%, 93% fully right (38/41; interval 81-98%), first+last 98%.
  **wide** (5 or more): answers 69%, 78% fully right, first+last 86%.
  The cut is the only fitted number (the widest cut whose answered dev pages are 90% right); chosen again without each
  page in turn it is 6 in 93 of 93 folds, so the leave-one-out figures equal the ones above. Caveat, said plainly: the
  seven checks were picked on these same 93 pages, three of them (4, 5, 7) after reading the wrong pages, so dev flatters
  the gate; a search over all conjunctions of signals looked better in-sample and fell to 85-88% under leave-one-out,
  which is why the gate counts fixed checks instead. A 95% point with real coverage is not supported by 93 pages: two
  dev pages pass every check and are wrong (duunitori.fi until check 7, morele.net still).
  What was tried and dropped: a 10-feature logistic gate (32% of pages at 80%), text or headings between cards as a
  separator signal (4 of 89 gaps sit at a list boundary), a second checkpoint's reading (74% alone).
- **Decode space is used up**: all 720 joint settings of the five list thresholds give at most 56/93 on R1's dev inference
  (greedy, one setting at a time: 55). What is left is the model and the pool, not the thresholds. Of R1's 39 wrong dev
  pages about 16 are multi-section pages (news fronts, search engines) where gold's list is not in the pool, 6 are
  type-only errors, the rest single extra or missing cards.
- **Duplicate chain, 12 Nov 06:49-08:06** (my mistake): `chain3.sh` was stopped through the task tool at 06:54, but its
  bash process survived and ran next to `chain3b.sh`. Both rebuilt the expansion records at 07:37 (that is where the
  "file in use" errors came from; all 2,021 records exist) and both started a round named r2 at 07:55:04, on one GPU
  and into the same log, card and checkpoint folder. Found at 08:05 from two interleaved progress lines in `r2.log`;
  the stale four processes were killed by PID at 08:06, before either run had finished an epoch, so no checkpoint or
  dev inference was written by the stale run. Left over: `r2.log` has both runs' lines until 08:06; R2's first 11
  minutes ran at half speed; `r2.fnet.pt` was written by both (same pages, same seeds, same printed numbers; checked
  against the surviving run's dev inference after R2). Rule from now on: after stopping a chain, list the processes
  and kill what is left by PID before starting its replacement. `ll_data._save` now retries a locked replace.
- **Rehearsal of the final step on dev** (`OUT\ll\e2e.sh <round>`, never on test pages): `ll_final.py prereg` and `run`
  into `OUT\ll\e2e_<round>\` with `--sets eval2`, then `score.py` on the written files.

## Sealed test of Laya-listing r1 (12 Nov 2026, 13:45): the final result

Copies in the repo: `listing/results/2026-11-12-r1-sealed-test.md` (this section) and
`listing/results/2026-11-12-r1-prereg.md` (the candidate, its settings and its gate, written at 13:33 before any test
page was read). The model: Laya fine-tuned on 2,200 exact pages from 85 sites (eval1 gold, learning pages and 2,021
spec-expansion pages), used to correct the rule system's list where it is sure (`ll_sel.py`), with a page confidence
from seven label-free checks (`ll_gate.py`).

Scored once by the coordinator at 13:45, after `PREREG.md` (13:33). Predictions: `final_preds\<variant>\eval3\`,
score rows: `scores_eval3\final-<variant>.json` (`LISTING_EVAL=eval3 python listing\score.py final-...`).

| Variant | Pages fully right (entries and types) | First and last entry right | Entries P / R / F1 | Type accuracy | Ads P / R |
|---|---|---|---|---|---|
| Rules alone (`ship-p2d2r`) | 72 of 120 (60.0%) | 75.0% | 0.952 / 0.954 / 0.953 | 95.8% | 0.48 / 0.22 |
| **Rules + Laya (`laya-listing`, the candidate)** | 73 of 120 (60.8%) | 75.0% | 0.950 / 0.970 / 0.960 | 96.9% | 0.76 / 0.31 |
| Control: measurements-only net, no text (`features-net`) | 74 of 120 (61.7%) | 75.0% | 0.948 / 0.954 / 0.951 | 96.5% | 0.94 / 0.24 |
| Scorecard only | 72 of 120 | 75.0% | 0.951 / 0.951 / 0.951 | 95.8% | 0.48 / 0.22 |
| Laya of 11 Nov (block choice only) | 72 of 120 | 75.0% | 0.951 / 0.951 / 0.951 | 95.8% | 0.48 / 0.22 |

- Rules + Laya against rules alone, pages fully right: +0.008, 95% interval -0.033 to +0.050 (paired bootstrap, 10,000
  resamples). Pages won 4 (sites A to D), lost 3 (sites E to G).
  First and last entry: won 3, lost 3.
- On the 26 pages that have ads: fully right 6 (rules), 8 (rules + Laya), 7 (control).
- **The dev gains did not carry over.** On dev (93 pages, settings chosen there) the candidate had 54 against 50 pages
  and 75% against 67% on first and last entry. On the sealed pages only the ad numbers and entry recall moved.

## Confidence gate (`laya-listing-gated`)

| Level | Pages | Fully right | First and last right | Entries exact |
|---|---|---|---|---|
| sure (7 of 7 checks) | 41 | 35 (85%) | 98% | 93% |
| likely (6 of 7) | 28 | 23 (82%) | 86% | 82% |
| flagged (under 6) | 51 | 15 (29%) | 51% | 35% |
| sure or likely | 69 (57% of pages) | 58 (84%) | 93% | |

- Dev had said 93% fully right for "sure or likely"; the sealed figure is 84%. The pre-registration warned that the dev
  figures flatter the gate.
- The six "sure" pages that are wrong: four have every entry right and an ad label wrong or are one entry off
  (sites H to L), one misses the last three entries (site M).
- The rules alone are also fully right on 58 of those 69 pages: the gate tells good pages from bad ones, it does not
  make them better.
