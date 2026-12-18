> **Historical (6 Oct 2026).** This page describes the first Node + Laya prototype (`server.mjs`, `lib/`, `public/`,
> `test/`), kept for reference. Its settings and commands are not the current ones: the service is `minimal/`, the
> models and their serving lines are in [MODELS.md](MODELS.md), and how to run them is in [USE.md](USE.md).

# extractAI engine v0 (historical)

Scrape.do fetches the HTML; **Laya** (Convai's open-source decision model, the self-hosted
alternative to TypeSafe Jev) turns it into JSON. Runs on this PC's GPU: no per-call AI cost.

## Run

```
npm start               # http://127.0.0.1:8765 (also starts the Laya service on :8766)
```

Dashboard: Scrape.do token, URL, Super proxy, Render JS, AI layer, a typed question
(yes/no, pick one of your options, or score on your scale).

Setup on a new machine: `python -m venv .venv`, then
`.venv/Scripts/python -m pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cu130`
(match the CUDA build to the driver), then `pip install "laya[serve]" lxml`.

## How a page is parsed

Laya does not write text. It answers typed questions (choice / score / yes-no) in ~50 ms on the GPU.
So the parser finds the possible values and Laya decides between them:

1. **Site type.** Laya picks from 19 types (product, listing, job, article, property, recipe...).
   The type decides the fields (`ai/fields.py`).
2. **Structured data first.** JSON-LD, meta tags and itemprop give exact values when the site
   publishes them (most shops, news, recipes, jobs).
3. **Candidates.** Otherwise `ai/candidates.py` collects every plausible value from the visible page
   (price-like numbers, ratings, class names like `author`/`brand`, label:value pairs, `<time>`...).
4. **Laya picks** the right candidate per field (one batched call) and answers yes/no fields.
5. **Site memory.** Where each value was found (`ld:Product:offers.price`, `meta:og:title`, an XPath)
   is saved per URL pattern (`etsy.com/listing/*/*`). The next page of that site reads the same
   spots directly; Laya is only asked about what memory cannot answer. Only picks with confidence
   >= 0.6 are memorised.

Everything is stored in SQLite (`data/scrape-ai.db`): `schemas` = learned sites, `extractions` = results.

## Accuracy

```
node test/build-corpus.mjs          # real HTML from ~30 sites / 17 industries via Scrape.do -> corpus/
.venv/Scripts/python ai/recall.py   # are the right values among the candidates? (no model)
.venv/Scripts/python ai/eval.py     # site-type accuracy + Laya pick accuracy vs a first-candidate baseline
```

Ground truth is each site's own structured data, hidden from the picker during the test.
The same (page, candidates, right answer) triples are the fine-tuning set for Laya.

## Settings (environment)

| Var | Default |
|---|---|
| `LAYA_CHECKPOINT` | `english` (`multilingual` for non-English sites) |
| `LAYA_REMEMBER_AT` | `0.6` (min confidence to memorise a pick) |
| `LAYA_OPTIONAL_MIN` | `0.3` (min confidence to fill an optional field like old price) |
| `SCRAPE_AI_LAYA_PORT` / `PORT` | `8766` / `8765` |
