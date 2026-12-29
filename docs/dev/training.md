# Training guide: train a model further, or a new page type

> You only want to add a field, or fit the product model to your own shops? [Make it yours](../make-it-yours.md) does that with one
> file or one command. This guide is for everything beyond it.

extractAI's models are [Laya](https://github.com/NandhaKishorM/laya) decision models. Laya documents its own trainer
and its base method. This guide does not repeat them: it covers what extractAI adds on top, for web pages. That is
where the pages come from, how they get labels, how rows are built, which sets stay held out, the settings we used,
the scripts that rent a GPU, how a new model is measured, and how it becomes a pack.

```
pages ──► labels ──► rows ──► training on a rented GPU ──► its own held-out pages ──► a fresh set, read once
(harvest)  (page data,   (the question     (Laya's trainer,     (pick the best run       (against the old
           rules, a      format the        our settings)        by a rule written         model or a service,
           vision model) service asks)                          before)                   blind judges)
                                                                              ──► card, serving entry, pack
```

## Contents

0. [What Laya documents](#0-what-laya-documents)
1. [What you can do with this repo](#1-what-you-can-do-with-this-repo)
2. [Harvest pages](#2-harvest-pages)
3. [Label them](#3-label-them)
4. [Build rows](#4-build-rows)
5. [Keep the held-out sets out](#5-keep-the-held-out-sets-out)
6. [Train: the settings we used](#6-train-the-settings-we-used)
7. [Rent a GPU without overspending](#7-rent-a-gpu-without-overspending)
8. [Measure](#8-measure)
9. [Card, serving entry, pack](#9-card-serving-entry-pack)

## 0. What Laya documents

Read these first. Everything below builds on them.

| Topic | Laya's own docs |
|---|---|
| What a decision model is: `choice`, `score` and `noul` questions, options, calibrated probabilities | [README: Decision Primitives](https://github.com/NandhaKishorM/laya#decision-primitives) |
| Fine-tuning end to end with Laya's RLCD objective (build data, train, calibrate, evaluate, export) | [Kaggle notebook](https://github.com/NandhaKishorM/laya/blob/main/notebooks/laya_finetune_typed_decisions_2xT4_kaggle.ipynb), [Apple Silicon script](https://github.com/NandhaKishorM/laya/blob/main/notebooks/laya_finetune_typed_decisions_mps.py), [README: Fine-Tuning](https://github.com/NandhaKishorM/laya#fine-tuning) |
| The trainer API (`laya.train.finetune`, `TrainConfig`, the losses) and the rest of the API | [API reference](https://nandhakishorm.github.io/laya/reference/) |
| A worked specialisation (a browser agent's decision head) | [finetune_browser_agent.md](https://github.com/NandhaKishorM/laya/blob/main/docs/finetune_browser_agent.md) |
| Evaluation harness, benchmarks and limits | [README: Evaluation harness](https://github.com/NandhaKishorM/laya#evaluation-harness), [BENCHMARKS.md](https://github.com/NandhaKishorM/laya/blob/main/BENCHMARKS.md) |

**How extractAI uses Laya.** The engine turns a page into one question per field ("which of these is the price?").
The options are pieces of the page itself, and the model picks one, or none. Training uses Laya's own trainer
(`laya.train.finetune`) through one script, [`decision_bench/bake_laya.py`](../../decision_bench/bake_laya.py). The
differences from Laya's notebook are the data (web pages, not typed decisions), the row format (the exact questions
the engine asks) and the objective (soft cross-entropy, `--loss soft-ce`, instead of Laya's default RLCD).

## 1. What you can do with this repo

The repo and the model packs carry the code, the settings and the served models. They do not carry the training
data, which is the text of other people's pages.

| You can | You need first |
|---|---|
| Read every setting and rule, run every tool's `--help`, build rows and score answers on your own labelled pages | nothing more |
| Fit the product model to your own shops, with a field of your own: [`training/train_own.py`](../make-it-yours.md#train-it-on-your-pages) | a table of your pages with the right values, and a GPU |
| Fine-tune any served model on rows you built yourself: `bake_laya.py --base dir:<installed model folder>` | labelled pages of your sites and a GPU |
| Train a new page type | pages of that type, labels, and a field list in `ai/fields.py` ([modify.md](modify.md#5-add-a-page-type)) |
| Rent GPUs with `runpod/pod.mjs` | your own `RUNPOD_API_KEY` and a spending limit in `BUDGET_USD` |
| Compare your model with another model or a paid service | its key, two blind judges, and a new set of sites |

## 2. Harvest pages

A model learns from pages of many sites. The harvest tools find candidate pages, fetch them and keep the ones that
are really of the page type.

| Tool | What it does |
|---|---|
| [`corpus_tools/type_seeds.py`](../../corpus_tools/type_seeds.py) | Eight page types (article, job, vehicle, hotel, business, review page, event, discussion): candidate URLs from Web Data Commons (pages that declare schema.org data), detail pages only, capped per site; then fetches each through Scrape.do (plain, then rendered or harder fetches only when needed) and keeps a page only when it passes the type's check |
| [`corpus_tools/product_seeds.py`](../../corpus_tools/product_seeds.py) | The same for product pages, plus `holdouts`: the domains of every held-out set, so a harvest never fetches them |
| Real estate, list pages, the router | Their pages came from harvests of their own: [what each model was trained on](retraining.md#6-what-each-model-was-trained-on) and [listing/README.md](../../listing/README.md) |
| `corpus_tools/harvest_wdc.py`, `harvest_crux.py`, `fetch_bulk.py` | The parts: Web Data Commons streams, popular sites per country, bulk fetching |

Rules that keep a harvest useful:
- **Many sites, few pages each.** Pages per host are capped, so no site teaches the model its own layout.
- **Whole sites go to one split.** A site is in training or in a test set, never both.
- **Every call is logged** (`ledger.jsonl`: URL, fetch level, status, credits), and a run resumes where it stopped.

Your own pages work too: any folder of HTML files with their URLs.

## 3. Label them

A label is the right answer to one field of one page. Where it comes from decides what it may be used for.

| Source | Use | Tool |
|---|---|---|
| The page's own structured data (JSON-LD, microdata, meta tags), values the page also shows | training | [`bench/common.py`](../../bench/common.py). The markup is hidden from the model's input when the row is built, so the model learns to read the visible page |
| Written rules | training | [`decision_bench/relabel_*.py`](../../decision_bench). Written before the scores they are judged on |
| A vision model reading the page's screenshot | training | [`runpod/vlm_labeller/`](../../runpod/vlm_labeller/HOWTO.txt). Its value becomes a label only where one of the row's options holds it |
| AI-written parsers, one per site | training | [`listing/factory.py`](../../listing/README.md) for list pages. Use a writer model whose license allows training on its outputs |
| Answer keys and judges' decisions | **evaluation only** | never a training label |

**Train on visible values.** A value the page's markup carries but the page does not show is no label: the model
reads the visible page, and a label it cannot see teaches it to guess.

## 4. Build rows

A row is one question exactly as the service asks it: the page, the field's question, its options, and the label.

- [`ai/make_train.py`](../../ai/make_train.py) builds rows from labelled pages, in the engine's own question format.
  `--exclude-tasks` keeps the hosts of a test set out; `--only-type` makes rows for one page type.
- **Build rows with the model's serving switches on.** The switches that shape the options (how many options a
  field gets, which readers add options, how options are written) must be the same in training and in serving. A
  switch that changes how options look needs a model trained with it. Each model's switches: `models/serving.json`.
- Row switches: `DROP_NONE_MISS=2` leaves out questions whose label is on the page but not among the options;
  `ABSENT_NONE=<fields>` teaches "none" for those fields where the page's data lacks them.
- To compare models on the same questions: [`decision_bench/record.py`](../../decision_bench/record.py) records every
  question the engine asks on a page set, `export.py` writes them as answer-free rows (safe to send to a rented GPU),
  and `subset.py` picks a fixed share of rows by page address.

## 5. Keep the held-out sets out

A score means something only on pages the model never saw. These rules are what make the numbers of the twelve models hold.

1. **Never train or tune on a set you will test on.** A row build takes the test set (`--exclude-tasks`) and drops its
   hosts.
2. **Split by site, not by page.** Sites that share a platform template stay in one split.
3. **Write the rules down first.** Start with a short file: the rows and the starting weights, the settings and seeds, the
   sets that will be read, the rule that picks among runs and the rule a new model must pass. Write it before the runs
   finish.
4. **A fresh set is read once.** It is drawn by a written rule before the candidate it judges exists. After the read
   it is spent: the next candidate needs the next set.
5. **One seed cannot rank two trainings closer than about half a point.** Train two or three seeds when a decision
   depends on a small gap.

## 6. Train: the settings we used

[`decision_bench/bake_laya.py`](../../decision_bench/bake_laya.py) trains one run inside Laya's trainer, answers an
eval file through the same `laya` call the engine makes, and writes `answers.jsonl` and `report.json`.

```bash
python decision_bench/bake_laya.py --arm my-run --base "hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82" \
  --train rows.jsonl --eval eval_rows.jsonl --out runs/ --epochs 8 --micro-batch 8 --grad-accum 2 \
  --encoder-lr 2.5e-5 --head-lr 1e-4 --max-len 1024 --head-max-len 512 --seed 1 --keep
```

| Setting | The released models | Note |
|---|---|---|
| Starting weights | plain mmBERT-base (the revision above) with a new decision head | a multilingual encoder; `--base dir:<model folder>` continues one of ours instead |
| Passes over the rows | 8 for most field models (article 12, real estate 6); the router 2 | |
| Rows per update | 16 (8 x 2) | micro-batch x gradient accumulation |
| Learning rates | encoder 2.5e-5, head 1e-4 | |
| Tokens per row | 1,024, of which 512 for the options | |
| Loss | soft cross-entropy (`soft-ce`) | Laya's own default is `rlcd` |
| Seeds | one to four per setting, the pick by a rule written before measuring | |
| Continuing a model | the product model continued a checkpoint: one pass at a sixth of the rates, 32 x 2 rows per update | |

The reviews model is not a Laya model (a small ranker with rules), and the list-page model has its own training
([listing/README.md](../../listing/README.md)).

**Laya versions.** The models were trained with Laya 0.4.14 on the rented machines (`decision_bench/pod/setup.sh`
pins it), and the service runs laya 0.3.28 (`requirements.txt`), which loads them. Install laya 0.4.14 in the training
environment, not in the service's venv.

## 7. Rent a GPU without overspending

| Piece | What it does |
|---|---|
| [`runpod/pod.mjs`](../../runpod/pod.mjs) | Rent, push, run, pull, delete. A hard spending limit per ledger (`BUDGET_USD`, `runpod/ledger*.json`): the planned hours count in full the moment a machine starts, and every machine deletes itself after its booked hours |
| [`decision_bench/pod_bake.py`](../../decision_bench/pod_bake.py) `up`, `status`, `collect`, `down` | Runs one job folder (named `job-bake`: `setup.sh`, a run script, `bake_laya.py`, the rows) on one rented GPU, brings the answers back, deletes the machine |
| `decision_bench/round/watch_and_collect.sh`, `collect_model.sh` | Brings kept weights home: checksums on the machine, copy, compare, then release. Run it right after `up`: a machine that deletes itself takes weights nobody pulled with it |
| `RUNPOD_API_KEY` | in the environment or `.env`; never printed |

**Never upload** `.env` files, keys, the answer keys or labels of an evaluation set, or the serving code. A rented
machine gets training rows and answer-free questions, nothing else. On a machine whose GPU other jobs share, start
every local GPU job through `python listing/guard.py gpu-run <label> -- <command>`.

## 8. Measure

| Stage | Set | Rule |
|---|---|---|
| Pick among your runs | pages of sites that are not in the rows | the rule that picks is written before the runs finish |
| Judge the new model | a **fresh set**: 40 to 60 new sites, drawn by a written rule before the model existed | read **once** |
| What is right | values where both sides agree count as right; every value where they differ goes to two blind judges, who see the page but not who answered | values the judges split on stay out of the main number and count as wrong in a second one |

| Tool | For |
|---|---|
| `scripts/serve.py parse <model> <pages> --weights <folder>` | reading pages with a new model, exactly as the service would. `--alone` hides the page's own data |
| [`decision_bench/record.py`](../../decision_bench/record.py), [`report.py`](../../decision_bench/report.py) | the same questions for every run: decisions right, with a 90% interval from resampling whole sites |
| [`bench/gold_pack.py`](../../bench/gold_pack.py), [`gold_label.py`](../../bench/gold_label.py) | an answer key from screenshots |
| [`bench/score_gold.py`](../../bench/score_gold.py) | values against an answer key |

A new model takes over when it passes the rule you wrote down. All eight rules, and the commands:
[retraining.md](retraining.md#4-measure).

## 9. Card, serving entry, pack

1. **Card** (one Markdown file): the weights and their `SHA256SUMS`, the serving line with every switch, the settings
   and the seed, every number with what it was measured on. It ships in the pack as `CARD.md`.
2. **`models/serving.json`:** the model's `arm`, `folder` (`<page type>/<arm>`), `env`, `model_sha256`, `source` and
   `scores` ([reference](reference.md#4-config-files)).
3. **Pack:** `python scripts/addons.py build --out <folder> --only extractai-model-<id> --final <weights folder>
   --cards <cards folder> --dry-run`, then again without `--dry-run`. The build checks every file against the
   source's `SHA256SUMS` and `models/serving.json`, scans every file for keys and stops on a hit, refuses a zip of
   2 GB or more, and writes the pack's sha256 into `addons/manifest.json`.
4. **Install and check it as a user would** ([the engine](engine.md)), then parse a page with it.

## Going deeper

| For | Read |
|---|---|
| What made the models good, with numbers | [training-method.md](training-method.md) |
| Every step with its command, and what each model was trained on | [retraining.md](retraining.md) |
| The tools of a round | [decision_bench/README.md](../../decision_bench/README.md) |
| Retraining from what a live service captured (export, gate, shadow, canary, promote, rollback) | [training/README.md](../../training/README.md) |
| The list-page model (its own labels and gate) | [listing/README.md](../../listing/README.md) |
| Every switch, and adding a field, a reader or a page type | [modify.md](modify.md) |
