# listing: research for the list-page specialist (Laya model #3), phase 1

Goal of phase 1: compare approaches for reading search, category and listing pages (every list on the page, every entry,
its type and its fields) on one sealed eval set, and pick a winner. Training rounds come after review.
Code lives here (small files only). Pages, gold, predictions, checkpoints: the run folder `RUN`.
Every number in the report comes from a script below; `NOTES.md` names the output file of each.

**On another machine.** `RUN` and `<LISTING_OUT>\` (`OUT`) are the working
folders of the PC this was built on; none of their contents are in git. Set `LISTING_RUN` and `LISTING_OUT` to your own
folders (`common.py` reads them). Four older research scripts still carry those paths in the file and need an edit
before they run elsewhere: `approach_b.py`, `approach_c.py`, `c_train.py`, `eval4_tool.py`. The current model's code
(`ll_*.py`, the rule system, the label factory) goes through `common.py`. Result files the docs cite are copied into
`listing/results/`.

**Which copy is the master.** This folder. `training/listing/src/` (retraining) and `minimal/listing/` (serving) are
copies, refreshed with `training/listing/copy_src.py` and `minimal/tools/listing_sync.py`; both have a `--check`.

**Where the model stands** (sealed test, 120 fresh pages, 12 Nov 2026): rules alone 72 pages fully right, rules plus
Laya 73; ads flagged 76% real against 48%, ads caught 31% against 22%. The gains seen on dev did not carry over. Full
table: `results/2026-11-12-r1-sealed-test.md`. The phase-1 text below is the history of how it got there.

Run everything with the repo venv from the repo root: `.venv\Scripts\python.exe -I listing\<script>.py ...`
(set `PYTHONIOENCODING=utf-8` when printing page text in a console).

## Scripts

| Script | What it does |
|---|---|
| `common.py` | paths, secrets (never printed), spend ledger (`RUN\ledger.jsonl`), page store (gzipped HTML + meta), canonical DOM (`parse_doc`: lxml, `data-lid` = preorder index on every element) |
| `fetch.py` | Scrape.do fetch with escalation plain -> render (thin JS page) / super (block) -> super+render; logs credits per call; stops at the 8,000-credit cap |
| `seen_domains.py` | domains already in earlier extractAI corpora; the eval set avoids them |
| `dom.py` | signatures, outlines, value readers, multilingual sponsored cues (label words, ad URLs, ad attributes) |
| `norm.py` | field kinds, normalisation, comparison (one rule set for gold, predictions and scoring) |
| `spec.py` | list parser spec -> contract output (used for the gold and for approach E) |
| `groups.py` | candidate repeated groups (MDR/DEPTA-style sibling clusters + flattened grid rows) with features |
| `embedded.py` | lists the page carries as data (JSON-LD, microdata, inline JSON) and their alignment to DOM items |
| `render.py` | screenshot tiles of a stored page with items outlined (JS off, site CSS on) |
| `gold_tool.py` | propose / outline / find / xpath / apply: writing and checking the eval gold (`--sub learn_pages --specs ...` for approach E's parser writers) |
| `gold_all.py`, `check_pack.py` | re-materialise every gold spec and summarise the eval set; build the blind spot-check pack |
| `guard.py` | waits while commit headroom < 4 GB, C: < 1.5 GB free, the output folder > 1 GB, or `<system drive>\tmp\gpu.pause` exists |
| `lfields.py` | per-card fields: local rules per field, then template voting across the list's cards |
| `assemble.py` | chosen main group -> contract output (split grids merged, inline ads added, ad cues, other lists) |
| `run.py` | runs one approach on every usable eval page -> `OUT\preds\<name>\<pid>.json` with ms |
| `score.py`, `errors.py`, `cand_recall.py`, `sponsored_report.py` | metrics, failure categories, candidate recall, paid-vs-organic evidence |
| `approach_d.py`, `approach_c.py`, `approach_b.py`, `approach_e.py`, `rank.py` | approaches D, C, B, E1 and A's learned ranker |
| `train_seeds.py`, `train_labels.py`, `label_quality.py` | training URLs (side data endpoints + task corpora), weak labels from markup/side data, weak-label quality on the eval pages |
| `c_train.py` | C's Laya rows, domain-disjoint dev split, fine-tune, dev accuracy |
| `zyte_ref.py` | Zyte reference (eval only) |
| `bootstrap.py`, `reannot_compare.py`, `mix.py`, `latency.py`, `table.py` | review follow-ups: paired bootstrap, blind re-annotation agreement, label mix and quality, latency, approach table |
| `ads.py`, `assemble2.py`, `validity.py`, `p2.py` | phase 2 (no credits): disclosure matcher and decoded labels, entries-only assembly with block-labelled ad lists, card-validity model, the A-learn core with D as a field source |
| `p2_dev.py` | phase-2 before/after on the dev split and the learning pages (`python listing\p2_dev.py [approaches]`) |
| `boot_learn.py` | paired bootstrap on the learning pages (rows from `p2_dev.json`) |
| `eval2_plan.py` | eval growth seeds (filters `OUT\seeds\eval2_candidates.txt`; nothing is fetched) |

## One shared listing model (decision, 11 Nov 2026)

The owner decided on **one shared listing model for every vertical** (shops, marketplaces, real estate, jobs, news, SERPs,
classifieds, directories): listing pages are built with the same systems and processes whatever their content. This is
the deliberate exception to the repo rule "e-commerce and real estate stay apart". Agent names and phone numbers stay
out of every training label, export and report.

## The output contract (every approach returns this)

```json
{"page_id": "...", "url": "...", "entity": "product|listing|job|article|serp|generic",
 "lists": [{"role": "main|sponsored|recommendations|navigation|other", "container": {"lid": 0, "xpath": "..."},
            "confidence": 0.0,
            "items": [{"lid": 0, "position": 1, "type": "organic|sponsored|other", "type_conf": 0.0, "conf": 0.0,
                       "fields": {"title": "...", "url": "...", "price": "..."}, "field_conf": {"title": 0.0}}]}],
 "pagination": {"next_url": "...", "total_results": 0}, "ms": 0}
```

Fields: core = title, url, image, price, currency, rating, review_count, position, badge. Extras by entity:
product original_price, brand, availability; listing location, beds, baths, area, date; job company, location, salary,
date; article date, author, snippet, category; serp snippet, display_url. `lid` names the item's element in the stored
page (scoring), and is dropped in the served response.

## Eval gold: how it is written (rules for gold writers)

The eval set is sealed: these pages and domains never enter training. Gold is a list spec per page
(`RUN\gold\specs\<page_id>.json`, format in `spec.py`) materialised by `gold_tool.py apply` into `RUN\gold\<page_id>.json`
and checked on the outlined screenshot tiles. Eval gold may be written with an AI model; it is never used as training data.

1. **Usable page.** A block, consent, error or zero-result page gets `{"unusable": true, "notes": "why"}` and no lists.
2. **Main list** (`role: main`) = the page's primary results, every entry in page order from the first to the last
   result on this page. It includes sponsored entries placed inside the results flow (typed `sponsored`), and it
   continues across interruptions (a banner row, an ad row, a "load more" split): `item_xpath` selects all of them.
   Not in it: filters, facets, navigation, breadcrumbs, pagination, related searches, editorial or promo tiles that
   are not an entry (a "see all deals" tile, a "create job alert" card), recommendations and recently-viewed strips.
3. **Item element** = the card that holds everything of one entry and nothing of another: the `article`/`li`/`div`
   card itself; not an outer wrapper that also holds non-entry content; not an inner part. For a plain headline list,
   the smallest element holding the headline and its own metadata. If several sibling elements form one entry (a table
   with two rows per entry), use the first of them and say so in `notes`.
4. **Types.** `sponsored` = the entry carries an advertising disclosure (Sponsored, Ad, Ads, Promoted, Anzeige,
   Gesponsert, Reklam, Sponsorlu, Patrocinado, Promocionado, Sponsorisé, Sponsorizzato, Gesponsord, Sponsorowane, [PR],
   広告, 광고, 广告, ...) or ad-network markup (ad click URLs, `AdHolder`, `sp-sponsored-result`). `organic` = a regular
   entry. Paid boosts without an ad disclosure ("Featured", "Premium", "Top", "Highlighted") stay `organic` and the
   word goes in `badge`. Use `other` only for an entry of the main flow that is neither (rare; explain in `notes`).
5. **Other lists.** A separate ad block (search-engine top ads, a "Sponsored products" carousel) is its own list with
   `role: sponsored` and its items typed `sponsored`: always include it. Recommendation strips (`role:
   recommendations`) are included when present on the page with their items (title and url at least).
   Navigation and footer lists are not needed.
6. **Fields** = what the entry shows, read from its element: title (entry name/headline), url (the link to the entry's
   own detail page, `attr: href`), image (main image, `img` element: src/data-src is resolved), price (the current
   price text), original_price (struck / was price), currency (only when shown apart from the price; otherwise it is
   derived from the price text), rating, review_count, badge (every short badge label, `join: true`), plus the extras
   of the entity. Leave a field out when the card does not show it. Use `overrides` by lid only for exceptions.
7. **XPath style.** Structural XPath on the stored DOM (`contains(@class,'...')`, tag paths, attributes); never
   `@data-lid` in `item_xpath` or fields (use `overrides`/`add_items` for one-off fixes).
8. **Check.** After `apply`, look at the outlined tiles: first item, last item, every sponsored item, nothing extra,
   nothing missing; read the printed field samples. Record in the spec: `"checked": {"by": "...", "tiles": n,
   "issues": "..."}` and anything unsure in `notes`.

## How to re-run the comparison

Outputs go to `<LISTING_OUT>` (OUT); the eval pages and gold stay in RUN.

1. Eval gold summary: `gold_all.py` (re-materialises specs; writes RUN\gold).
2. Approaches without training: `run.py A0`, `run.py A`, `run.py D`, `run.py C --name C-zs --device cuda` (untuned r5b).
3. References: `run.py E1` (needs `OUT\e_specs`, written by agents on `OUT\learn_pages`), `zyte_ref.py fetch` then `preds`.
4. Training data: `train_seeds.py side`, `fetch.py --urls OUT\seeds\train_side.jsonl --sub train_pages`,
   `train_seeds.py pages`, `fetch.py --urls OUT\seeds\train_pages.jsonl --sub train_pages --max-level render`,
   `train_labels.py`.
5. Trained approaches: `rank.py train` + `run.py A-learn`; `run.py D --fallback A-learn --name D+Alearn`;
   `c_train.py rows/train/dev` + `run.py C --ckpt OUT\models\c-laya --device cuda`;
   `approach_b.py train` + `run.py B --device cuda`.
6. Scores: `score.py A0 A A-learn D D+Alearn C-zs C B E1 E2-zyte`, then `errors.py ...`, `cand_recall.py`,
   `sponsored_report.py ...`, `label_quality.py` + `score.py WL`.
7. Latency: `run.py <X> --device cpu|cuda --pages <the 15 pages in OUT\latency_pages.txt> --name <X>-cpu|gpu`.

## Full-blast run (11 Nov 2026): scale-up labels and the fresh eval

| Script | What it does |
|---|---|
| `eval2_plan.py`, `eval2_summary.py` | fresh eval candidates (filtered against corpora, eval and training brands) and the sealed set's summary |
| `seeds_scale.py`, `expand.py` | scale-up training seeds (custom-shop category pages, news home pages, job/real-estate/marketplace/classifieds lists); RSS feeds and pagination pages from fetched pages |
| `labels2.py` | labels with the two-source rule (page data aligned to DOM cards + an agreeing repeated-card group; types only when two signals agree) -> `OUT\labels2` |
| `detail_labels.py` | labels from detail pages: sampled card links of a group all resolve to one schema.org type (plan / probe / label) |
| `typemodel.py`, `owner_check.py`, `boot_learn.py` | type model (not used), the ad-label ownership check, paired bootstrap on learning pages |

**Demo** (`demo\server.py` + `demo\index.html`): `.venv\Scripts\python.exe -I listing\demo\server.py --port 8079`, then
http://127.0.0.1:8079/. Cached pages (fresh eval with gold diff, learning pages with the per-site parser side by side) or
a live URL through Scrape.do (render toggle); P2-D2-R or D+Alearn; overlays on a script-free preview. PID and log:
`<LISTING_OUT>\demo\`. `demo\check.py` is the headless check (screenshots to `<LISTING_OUT>\demo-shots\`).

Re-run on the fresh eval: set `LISTING_EVAL=eval2` (gold `RUN\gold2`, pages `eval2_pages`, preds
`OUT\preds_eval2`, scores `OUT\scores_eval2`), then `run.py P2-D2-R` (the ship candidate), `score.py ...`,
`bootstrap.py ... --out bootstrap_eval2_final.json`. The later sponsored rules (`ads.V3`) are off by default;
`LISTING_ADS_V3=1` turns them on (`P2-D3-R`, `P2-D4-R` of the final run). eval2 has been looked at twice and is now seen. Training: `labels2.py`, `detail_labels.py plan|probe|label`,
`rank.py train --labels <LISTING_OUT>/labels2 --out ranker<n>.json`.
