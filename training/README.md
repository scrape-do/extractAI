# Retraining Laya every quarter

**Answer:** every 3 months, export what the live service saw, label it (page markup and site backends today,
verified parsers once `ai_written_labels` is granted), split by domain, fine-tune on RunPod from the live checkpoint under a
spend cap, gate against the live model on frozen sets, then shadow, canary, promote, with rollback kept ready. A new
page-type model takes 3-5 weeks.
**The listing model** (search, category and listing pages: the main list, every entry, which entries are ads) has its
own chapter: **[listing/README.md](listing/README.md)**. Its labels are exact list labels (spec expansion, the label
factory), its training runs locally in about 40 minutes on an RTX 3060, and its gate is a fresh sealed set where the
candidate must beat the live model by more than the noise. Its code is copied verbatim into `listing/src/`.

| Model | Page type | Chapter | Gate file |
|---|---|---|---|
| prod-v5 (Laya, product fields) | `ecommerce_product` | this README | `gates.json` |
| re-elements (Laya, listing-detail fields) | `real_estate_listing` | this README | `gates.json` |
| r1 (Laya-listing, list pages) | `listing_page` | [listing/README.md](listing/README.md) | `listing/gates.json` |

Readers: engineers and agents. This folder is part of the extractAI repo, not a standalone hand-over. The scripts
import the repo's `ai/`, `bench/`, `runpod/` and `autoparser/` code. Every path in this README is relative to the
repo root (`specs/failure-capture.md`, `docs/MODELS.md` and so on). Every script has `--help` and `--dry-run`.

## Prerequisites

Run everything from the extractAI repo root with its `.venv` Python (`.venv\Scripts\python.exe` on Windows,
`.venv/bin/python` elsewhere; AGENTS.md steps 1-4). The tests (`python -m unittest discover -s training/tests`, 21,
offline) pass only in that venv: other Pythons lack `tldextract`, `laya` and `trafilatura`.

| Need | For step | Where it comes from |
|---|---|---|
| extractAI checkout + `.venv` (Python 3.13, `requirements.txt`) | all | AGENTS.md steps 1-2 |
| `SCRAPE_AI_RUN` in `.env` | all | AGENTS.md step 3 |
| The October product data: `models/prod-v5`, `data/product_*.jsonl`, `gold/`, `lockbox/`, `bench/results/` (stored predictions), `autoparser/data/failures/` | 2 exclusions, 3 base, 4 gate | not published: your own model, rows and sets in the same layout under `SCRAPE_AI_RUN` |
| The October real-estate data: `models/re-elements`, `data/re_*.jsonl`, `gold/gold_re_*` | the same, for real estate | the same |
| A service store (`autoparser/data/autoparser.db`, replay cache) | 1 export | your live store |
| Node.js 22.13 or newer, plus `ssh`, `scp`, `tar` on PATH | 3 train (`runpod/pod.mjs`) | package.json `engines` |
| `RUNPOD_API_KEY` in the environment or `.env`, plus an SSH key pair whose `.pub` the launcher puts on each pod | 3 train | never printed by any script |
| A running `minimal/` API, plus `SDOAI_ADMIN_TOKEN` if it sets one | 6-9 switch | `minimal/` |

**One-command check:** `.venv\Scripts\python.exe training\check_env.py [--page-type real_estate_listing]`. It prints
OK or MISSING per item, with the pack or fix, and exits 0 when steps 1-5 can run. No pack ships
`data/tasks_crux_*` or `data/tasks_1500_v4.jsonl`; `build_dataset.py` treats them as optional. Every other eval file is
required: `build_dataset.py` refuses to run without them, so their hosts cannot leak into training.

## The loop

```
live traffic -> store (requests, outputs, checks, page HTML) -> export_store.py -> build_dataset.py
   (labels -> dedupe -> split by domain and template -> PII mask -> ai/make_train.py rows)
-> launch_runpod.py (runpod/ + finetune_laya.py, 3 seeds, spend cap) -> eval_gate.py (sealed, regression, new quarter)
-> package_model.py package -> shadow 10% -> canary -> promote -> (rollback)
```

| File | What it does |
|---|---|
| `export_store.py` | Reads the store read-only. Writes one record per request: Laya's answer, the parser's answer, the live check, an HTML pointer. Also writes the screenshot-verified parser specs |
| `build_dataset.py` | Labels pages, merges the label sources, dedupes, excludes eval hosts, splits by domain and template, masks real-estate PII, then calls `ai/make_train.py`. Adds extra copies of hard pages and replays 5% of last round's rows. Writes `data_card.json` |
| `launch_runpod.py` | Checks the rows with the trainer's own reader (`laya.train.dry_run`) and estimates GPU hours. Refuses above `--max-usd`. Otherwise runs `runpod/pod.mjs` (or `vpod.mjs`): up, push, `setup.sh`, train each seed, pull, down |
| `finetune_seed.py` | Runs `runpod/finetune_laya.py` unchanged, plus a seed |
| `eval_gate.py` | Scores the candidate and the live model with `bench/score_gold.py` and puts a paired bootstrap interval on each delta. Prints PROMOTE, DO NOT PROMOTE or NO CHANGE |
| `package_model.py` | `package`, `shadow`, `promote`, `rollback` and `verify`, against the models contract of `minimal/` |
| `gates.json`, `policy.json` | Promotion thresholds and eval sets per page type. The data decisions the loop reads (labels from AI-written parsers, PII masking, retention) |
| `check_env.py` | The one-command prerequisite check (see Prerequisites) |
| `tests/` | `python -m unittest discover -s training/tests` (21 tests, offline, repo `.venv` only; the listing CPU smoke test runs only when its data variables are set, see `listing/README.md`) |
| `listing/` | the listing model's chapter, gates, gate script, smoke test and verbatim code copy (`listing/README.md`) |

## Where labels come from

| Rank | Source | Trust | Cost | Allowed today |
|---|---|---|---|---|
| 1 | Page markup (JSON-LD, meta, microdata, plus agreeing open-source parsers), visible values only | high: rarely wrong, misses values | CPU, about 0.5 s a page | yes |
| 2 | Site backends as referees (Shopify, WooCommerce, USM JSON) | high: the site's own data | the endpoint cache; 1 request a page live | yes |
| 3 | Parser outputs confirmed by screenshot checks | 258 of 259 right (D9) | none on sites that already have a parser; a label-only build otherwise | **no** until `policy.json` grants `ai_written_labels` |
| 4 | Disagreement and failure pages: Laya's served answer differs from the label, or a live check failed | the rows that teach the most | free with sources 1-3 | yes, labelled by 1-2 |

When sources disagree, the value most sources agree on wins. A tie drops the field. On the demo slice (below),
markup and the referee clashed on 6 fields.

**The constraint.** If you train on labels from AI-written parsers, use a model whose licence allows training on its
outputs. `policy.json` (`ai_written_labels`) says
`granted: false`. Without it, `build_dataset.py` refuses parser labels, but it still counts what they would add.

| Demo slice (product: the 248 unique pages of demo shops outside every eval set) | Without authorization (markup + referee) | With authorization (+ verified parsers) |
|---|---|---|
| Pages with any label | 184 | 248 |
| SKU / brand / price labels | 63 / 178 / 179 | 235 / 247 / 242 |
| Rating / review count labels | 38 / 29 | 139 / 136 |
| Sites without markup | not trainable | trainable |
| Hard rows | Laya's served answer wrong on 81 of 786 labelled values (10.3%) | plus every parser-vs-Laya disagreement |

The record shows that markup-only training plateaued: v5 to v8 stayed within about 1.5 points (spec D9).

**Privacy.** Pages fetched for customers may carry personal data, and contracts may limit their use. They are not
training data here: `build_dataset.py` refuses any store unless `--origin internal` says that you chose its pages. Real-estate pages are
always masked before training. On 103 listing pages the masker removed 935 phones, 166 e-mails and 444 agent-name spans.
It lost 1 of 283 labels and missed 1 US-format phone. Export URLs keep only page-picking query parameters.

## What to capture from day one

| Data | Captured today | Gap | Add |
|---|---|---|---|
| Laya and parser answers, confidences, live checks | yes (`outputs`, `comparisons`) | | |
| Page HTML | only failure sites (product, demo) and the replay cache (record mode). `STORE_HTML` is off, and `minimal/` drops both | **no HTML means no training row** | content-addressed `html/<sha1>.html.gz`. Keep 100% of Laya-routed, check, disagreement and failure pages, plus 2-5% of parser-routed pages |
| Which model answered | in `minimal/`'s response only | cannot compare models on traffic | `requests.model_id`, `model_sha256` |
| Customer (tenant) | no | needed for the privacy decision and deletion on request | `requests.tenant` |
| Referee values per page | per build only | | store the endpoint values with the page |
| Retention | none (spec G20) | | 12 months for the training store, deletion on request. 90 days for raw requests (suggested) |

**Storage.** Measured: 55 KB a page gzipped (2,836 replay-cache pages) to 79 KB (1,329 failure-store pages).
That is 55-79 GB per 1M pages stored. With the sample above, about 3-6% of requests are kept: Laya serves 0.5-4% of
requests once parsers are live. That is 1.7-4.7 GB per 1M requests.

## The quarterly process

`R=$SCRAPE_AI_RUN/training/2027Q1-ecommerce_product`. Start with `training/check_env.py`, then run every step with
`--dry-run` first. Steps 1-2 spend nothing, so run them for real before step 3's dry-run: it needs `$R/rows/`.
Customer traffic is **blocked**: step 2 runs with `--origin internal` on stores driven by pages you chose (the demo,
your own crawls); `--origin customer` refuses.

| # | Step | Command | Done when |
|---|---|---|---|
| 1 | Export | `python training/export_store.py --db <store> --since 2026-10-01 --until 2027-01-01 --page-type ecommerce_product --out $R/export` | `EXPORT-OK`. `export_report.json` html_coverage of 0.9 or more on laya and check routes |
| 2 | Label, dedupe, split, rows | `python training/build_dataset.py --export $R/export --page-type ecommerce_product --out $R --origin internal --prior-rounds <last R> --replay <last R>/rows/train.base.jsonl` | `DATASET-OK`. The split leak check passes (it asserts). `rows_failed_pages` is 0. The test split holds 25+ domains |
| 3 | Train | `python training/launch_runpod.py --round $R --page-type ecommerce_product --model-id prod-v5-2027q1 --base <live model dir> --max-usd 10` | `ROUND-TRAIN-OK`. Pick the seed with the best dev line (`after` above `before`) |
| 4 | Gate | `python training/eval_gate.py --page-type ecommerce_product --round $R --live-name prod-v5 --live-model <live dir> --cand-name prod-v5-2027q1 --cand-model $R/ckpt/prod-v5-2027q1-s<best>` | `DECISION: PROMOTE` (exit 0). `$R/gate_<id>.json` is written |
| 5 | Package | `python training/package_model.py package --models-root <api>/models --page-type ecommerce_product --model-id prod-v5-2027q1 --model-dir $R/ckpt/... --gate-report ... --data-card $R/data_card.json --parent prod-v5` | `verify` prints OK |
| 6-9 | Shadow, canary, promote, rollback | see "Switching" below | |

Steps 2-4 enforce these split rules. No domain sits in two splits. Domains that share a platform template (a Shopify
theme, a WordPress theme, an IDX vendor) stay in one split. A template holding more than 20% of pages is split by domain
instead, and the data card lists it. Sealed, eval and earlier holdout hosts never reach train. Each domain is capped at
200 pages, spread across URL sections.

**Which base.** Continue from the live checkpoint for a quarterly refresh: same fields, same candidate generator, the
new quarter plus 5% replay (25% when a new language or region enters). Use the untuned base (`--base multilingual`) for
a new page type, after any change to `CAND_MODE`, `CAND_K` or option flags, and about every 4th round to reset drift.
Evidence: re-elements started at 80% on its test questions and ended at 93%, which points to the October generalist
as its base (MODELS.md marks this as inferred). v5-v8 started from the untuned base. Continue mode halves Laya's learning rates (1.25e-5 encoder, 5e-5 head). That setting is untested.

**Gates** (`gates.json`, product). Target sets are `fresh` (145 never-seen shops) and the quarter's held-out domains.
Each must gain at least +1.0 point, with the low end of the 90% interval above 0. The frozen sets are `sealed`, `demo`
and `real_traffic`. None may drop more than 1.0 point, and no field with 20+ values may drop more than 3 points.
Latency p50 may grow at most 1.25x. Real estate has no sealed set yet: build one before its first promotion.

## Investment

M = measured, E = estimate.

**(a) Quarterly refresh of an existing specialist** (per 10k new labelled pages)

| Item | Amount | Basis |
|---|---|---|
| GPU on RunPod | about 3 h | M: v5 trained 110,514 questions x 3 epochs in 1 h 50 on one 4090. E: 4.4 questions a page, 3 seeds, 0.75 h overhead |
| Labels | markup and referee on the CPU, about 0.5 s a page | M: 248 pages labelled in 124 s on one PC |
| Engineer or agent time | 1-2 engineer days. Agents can run steps 1-5 | E |
| Calendar | 1-2 weeks: 1 day of data and training, 7 days of shadow, 1-3 days of canary | E |

**(b) Brand-new page-type model** (for example, list pages)

| Item | Amount | Basis |
|---|---|---|
| Pages | a crawl of about 5,000 domains x 6 pages, plus a sealed set | E |
| Labels | markup; screenshot answer keys for the dev, test and sealed sets: about 600 pages | E |
| Engineer or agent time | 2-3 engineer weeks: field catalogue (`ai/fields.py`), candidate finders and their recall, label rules, sealed set, gate entry, `fields.json` and `smoke.json` in the model folder | E |
| Calendar | 3-5 weeks | E |

## Switching with the live API

Contract (`minimal/core/models.py`, read 10 Nov 2026): `models/<page_type>/<model_id>/` plus `models/manifest.json`
(schema 1: `active`, `shadow`, `shadow_sample`, and `models{id: sha256, files, trained, base, eval, source}`).
`POST /v1/admin/reload` (Bearer `SDOAI_ADMIN_TOKEN`) loads the new model next to the old one, checks its sha256 and
runs a smoke parse, then swaps. On any failure the old model keeps serving. `GET /v1/models` shows what serves.

| Step | Command (`--url http://<api>:8080` reloads and verifies) | Watch | Move on when |
|---|---|---|---|
| Shadow | `package_model.py shadow --models-root <api>/models --page-type <pt> --model-id <new> --sample 0.1 --url ...` | `<AP_DATA_DIR>/shadow/<pt>.jsonl`: fields that differ, per field | 7 days. Differences sit on the fields the gate said improved |
| Canary | `minimal/` has no traffic split. Run a second API process (`SDOAI_PAGE_TYPES=<pt>`, a models folder whose manifest has the new model active) at 5-10% of the load balancer | below | 1-3 days without a trigger |
| Promote | `package_model.py promote --models-root <api>/models --page-type <pt> --model-id <new> --gate-report $R/gate_<new>.json --url ...` | `GET /v1/models`: active id and sha256 match the manifest | it prints `OK` |
| Rollback | `package_model.py rollback --models-root <api>/models --page-type <pt> --url ...` | the same check | seconds: no file moves |

**Rollback runs once per promote.** It restores the model the last promote replaced, then clears `previous`. A second
rollback is refused and says where things stand; to go forward again, promote that model with its gate report.
`rollback --to <id>` switches to any packaged model and is logged as a switch.

**Drill (no gate report).** To rehearse the switch, or to register the model that is live before this loop existed,
promote needs `--force-no-gate "<reason>"`. The manifest history keeps the reason. A drill on the live API:
package a copy under a new id, `promote --force-no-gate "switch drill" --url ...`, check `GET /v1/models`, then
`rollback --url ...`. On 10 Nov 2026 a reviewer ran this against a running `minimal/` server: the hard link added
0 MB, both swaps showed in `/v1/models`, and the restored manifest was byte-identical.

**Metrics and rollback triggers.** Roll back if any of these holds, measured against the week before: the mean
parser-vs-Laya check overlap (`comparisons.overlap`) drops more than 3 points; repair jobs rise more than 50%; new
sites graded as failure sites rise; required fields come back empty more often; `laya_failed` passes 0.5%; Laya
p95 latency grows more than 1.25x.

**Safety rules (enforced).**
- Promote refuses unless the gate says PROMOTE for this exact id. An override needs a written reason, which the
  manifest history keeps.
- The replaced model stays as `previous` for one rollback. Model folders are never deleted.
- A model id is never reused.
- The manifest is written atomically.
- `verify` re-hashes every file.

## Decisions the company has to make

| Decision | Options and what each changes | Default |
|---|---|---|
| Labels from AI-written parsers (`ai_written_labels`) | **A** use them: every site with a parser becomes labelled data, and SKU labels grow 3.7x on the demo slice. If you train on labels from AI-written parsers, use a model whose licence allows training on its outputs. **B** stay markup-only: the loop runs, but gains stay on fields markup covers | A, and run B meanwhile |
| Customer traffic as training data | **A** approve, with contract terms and deletion on request: traffic pages need no fetching. **B** own crawls only: about 30,000 pages per round per 5,000 domains. **C** per-customer opt-in | needs legal |
| Cadence | **quarterly**. **Monthly**: smaller rounds, faster fixes, 3x the review load. **Triggered**: when the failure-site rate rises | quarterly |
| Capture in `minimal/` | turn on the HTML sample, the model id and the tenant now, or have no data in 3 months | on |

**Status (10 Nov 2026).** The full chain ran locally on the demo store: export, labels, rows, the
trainer's dry-run, the gate, packaging, and a promote and rollback drill (also against a running `minimal/` server, by
a reviewer). Not run yet: a GPU training step (RAM limit on the shared PC), a pod launch, and a canary.
