# Retraining, step by step

The checklist behind the [training guide](training.md): what to run, in which order, and what to keep.

| Step | Tools in this repo | Section |
|---|---|---|
| Pages and labels | `corpus_tools/`, `bench/common.py` (labels from the page's own data), `runpod/vlm_labeller/`, `decision_bench/relabel_*.py` | [1](#1-pages-and-labels) |
| Rows | `ai/make_train.py`, `decision_bench/subset.py` | [2](#2-rows) |
| Training | `decision_bench/bake_laya.py`; on a rented GPU `runpod/pod.mjs`, `decision_bench/pod_bake.py` | [3](#3-training) |
| Measuring | `scripts/serve.py parse --weights`, `decision_bench/record.py`, `score.py`, `report.py`, `bench/gold_pack.py`, `bench/score_gold.py` | [4](#4-measure) |
| Card, serving entry, pack | `models/serving.json`, `scripts/addons.py build` | [5](#5-card-serving-entry-pack) |

The commands of a whole round, one after another: [decision_bench/README.md](../../decision_bench/README.md). To retrain from what
a running service has seen: [training/README.md](../../training/README.md).

## 0. What you can do with this repo alone

The repo and the model packs carry the code, the settings and the models. The training data is not published.

| You can | You need |
|---|---|
| build rows and score answers on your own labelled pages | nothing more |
| add a field, or fit the product model to your shops with [one command](../make-it-yours.md#train-it-on-your-pages) | a table of your pages with the right values, and a GPU |
| train any of the models further (`bake_laya.py --base dir:<installed model folder>`) | labelled pages of your sites, and a GPU |
| rent GPUs with `runpod/pod.mjs` | your own `RUNPOD_API_KEY` (the environment or `.env`) and a spending limit in `BUDGET_USD` |
| compare your model with another model or a paid service | its key, two blind judges, and a set of new sites |

## 1. Pages and labels

| Source | Use | Notes |
|---|---|---|
| Your own pages, or pages of many sites from Web Data Commons and the list of the most visited sites | training | a whole site goes to one split; sites you will test on stay out |
| The page's own structured data (JSON-LD, microdata, meta), only values the page also shows | labels | free; it is hidden from the model's input when the row is built |
| Written rules (`decision_bench/relabel_*.py`) | labels | write the rule before you look at the scores it is judged on |
| A vision model reading the page's screenshot ([`runpod/vlm_labeller`](../../runpod/vlm_labeller/HOWTO.txt)) | labels | its value becomes a label only where one of the row's options holds it |
| AI-written parsers | labels | keep a page when two parsers written independently agree. Use a writer model whose license allows training on its outputs |
| Answer keys and judges' decisions | **testing only** | never a training label |

**Personal data.** Training rows keep the page text as it is. Decide before you start whether pages with people's names, phones
and e-mails may be in your set, and keep those out of reports, logs and test files.

## 2. Rows

A row is one question exactly as the service asks it: the page state, the field's question and its options, plus the label.
Build the rows inside the model's serving line, so that the options are the ones it will see later:

```bash
python scripts/serve.py run event -- python ai/make_train.py --corpus corpus/ --out rows/ \
  --only-type event --kinds pick --exclude-tasks test_tasks.jsonl
```

| Switch | What it does |
|---|---|
| `--exclude-tasks` | keeps every site of your test set out of the rows |
| `DROP_NONE_MISS=2` | leaves out questions whose label is on the page but not among the options |
| `ABSENT_NONE=<fields>` | asks these fields with the answer "none" where the page has no such value. Set it as its own variable |

`decision_bench/subset.py` picks a fixed share of rows by page address, so that two runs can be compared on the same rows.

## 3. Training

```bash
python decision_bench/bake_laya.py --arm my-run --base "hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82" \
  --train rows/train.jsonl --eval eval_rows.jsonl --out runs/ --epochs 8 --micro-batch 8 --grad-accum 2 \
  --encoder-lr 2.5e-5 --head-lr 1e-4 --max-len 1024 --head-max-len 512 --seed 1 --keep
```

`--base dir:<model folder>` continues a model you already have. For that, one pass at a sixth of the learning rates is enough.

On a rented GPU:

| Piece | What it does |
|---|---|
| `runpod/pod.mjs` | rents, pushes, runs, pulls, deletes. It keeps a ledger with a hard limit (`BUDGET_USD`), counts the booked hours in full when a machine starts, and every machine deletes itself after its booked hours |
| `decision_bench/pod_bake.py up`, `status`, `collect`, `down` | one job folder named `job-bake` on one rented GPU: `setup.sh`, a run script such as `pod/run_full.sh`, `bake_laya.py`, the rows, the eval questions without answers |
| `decision_bench/round/watch_and_collect.sh`, `collect_model.sh` | brings the weights home: checksum on the machine, copy, compare, then release the machine |

**Never upload** `.env` files, keys, or the answers of a test set. The machines train with Laya 0.4.14
(`decision_bench/pod/setup.sh`); the service runs laya 0.3.28, which loads those models.

## 4. Measure

Two readings, in this order.

### Pick among your runs

Use pages of sites that are not in the rows, and write down the rule that picks before the runs finish. To compare runs question
by question:

```bash
python scripts/serve.py run product -- python decision_bench/record.py --tasks tasks.jsonl --out round/traces/dev.jsonl
python decision_bench/export.py --traces round/traces/dev.jsonl --out eval_rows.jsonl      # the questions without the answers
python decision_bench/report.py --round round/ --gold gold_dev.jsonl                       # after the runs have answered them
```

`report.py` finds the answers of each run in `round/results/*/out/<run>/`, where `pod_bake.py collect --out round/results/<name>`
puts them. It prints the decisions right per run, the difference with a 90% interval, and a table per field. An answer key is made
from screenshots: `bench/gold_pack.py` renders the pages for whoever labels them, `bench/gold_label.py` lets a vision model do it.

### Judge it on new sites

This is how the numbers in [models.md](models.md) were made. It works the same for your own model, against an older version,
another model or a paid service.

1. **Draw new sites first.** 40 to 60 sites that no training row and no earlier test has, chosen by a written rule, before the
   candidate exists. For products we took three pages of each shop.
2. **Write the rules down.** Which pages, which model with which settings, what counts as right, and what the candidate has to
   reach to replace the old one.
3. **Same pages for everyone.** Store the HTML once and give every side the same address. Call a service once per page.
4. **Equal values count as right.** Nobody has to look at a value that both sides give.
5. **Two blind judges for the rest.** Every value that differs goes to two judges, AI or people. They see the page and the values,
   not who gave which.
6. **Two numbers when the judges split.** Leave those values out of the main number, and count them as wrong in a second one.
7. **Give an interval.** Resample whole sites a few thousand times and report the middle 90%. Pages of one site are alike, so
   resampling pages would promise too much. `decision_bench/score.py` has this as `paired()`.
8. **Read it once.** After that the set is used up. The next candidate gets the next set.

```bash
python scripts/serve.py parse event new-pages/ --weights runs/my-run/ckpt --out as-served.jsonl
python scripts/serve.py parse event new-pages/ --weights runs/my-run/ckpt --alone --out model-alone.jsonl   # the page's own data hidden
```

Look at both. "As served" is what your users get. "Alone" shows what the model does on pages without data of their own.

**When to switch.** A new model takes over when it passes the rule you wrote down. A good default: better overall, and no field
more than two points lower.

## 5. Card, serving entry, pack

1. **Card:** one Markdown file with the settings and the seed, the serving line with every switch, every number with what it was
   measured on.
2. **`models/serving.json`:** the model's `arm`, `folder` (`<page type>/<arm>`), `env`, `model_sha256`, `source` (where the build
   reads it), `source_files` and `scores` ([every field](reference.md#4-config-files)).
3. **Pack:** `python scripts/addons.py build --out <folder> --only extractai-model-<id> --final <folder with the weights> --cards
   <folder with the cards>`. The build checks every file against its `SHA256SUMS` and `models/serving.json`, scans for secrets,
   refuses a zip of 2 GB or more (the limit of a release file) and writes the pack's sha256 to `addons/manifest.json`.
4. **Install it and read a page with it,** as any user would ([the engine](engine.md)).

## 6. What each model was trained on

| Model | Pages | Labels |
|---|---|---|
| product | about 118,000 product pages | the page's own data; a vision model for the old price; written rules for rating and brand |
| real estate | listing pages of many portals | the page's own data; a vision model for the kind of page and its fields |
| article, job, vehicle, hotel, event | pages that declare schema.org data, one harvest per type | the page's own data; a vision model where that is thin: venue, price, location, salary, company, dates |
| business | about 10,000 pages | the page's own data; a vision model for rating and review count |
| discussion | about 5,000 pages | the page's own data |
| router | about 69,000 questions from the pages of all harvests | written rules and a vision model |
| reviews | about 1,100 pages of 389 sites | the page's own review markup, found in the visible text |
| list pages | 2,200 pages of 85 sites, and about 1,500 with only the main list marked | AI-written parsers that agree ([listing/README.md](../../listing/README.md)) |
