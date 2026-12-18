# Retraining a model: data, labels, rows, a rented GPU, measurement, card, pack

**The loop:** harvest pages of sites no test set uses, label them (the page's own data, written rules, an open
vision or text model), build rows with the same option builder the service uses, fine-tune on a rented GPU under a
spend cap, read the candidate through the engine on its own held-out pages, then on a fresh set drawn and
pre-registered before it existed, read once, judged blind. A candidate that passes gets a card, an entry in
`models/serving.json` and a pack. Gains go into the trained model: readers may only offer more options from the live
page.

| Step | Tools in this repo | Section |
|---|---|---|
| Data and labels | Scrape.do fetches, `bench/common.py` (labels from the page's own data), `decision_bench/relabel_*.py` | [1](#1-data-and-labels) |
| Rows | `ai/make_train.py`, `decision_bench/record.py`, `export.py`, `subset.py` | [2](#2-rows) |
| Training on RunPod | `runpod/pod.mjs`, `decision_bench/pod_bake.py`, `decision_bench/bake_laya.py`, `decision_bench/pod/` | [3](#3-training-on-runpod) |
| Measurement | `decision_bench/read_model.sh`, `report.py`, `bench/score_gold.py`, `competitor-test/gate_*.py` | [4](#4-measure) |
| Card, serving entry, pack | `models/serving.json`, `scripts/addons.py build` | [5](#5-card-serving-entry-pack) |

The step-by-step command table of a round is in [decision_bench/README.md](../decision_bench/README.md). The
quarterly loop of November (export from the live store, gate, shadow, canary, promote) is in
[training/README.md](../training/README.md); it targets the October product and real-estate models and the same
models contract `minimal/` uses.

## 0. What you can do with this repo alone

The repo and the model packs carry the code, the recipe and the served models, not the training data. So:

| You can | You need first |
|---|---|
| read every recipe, card (`CARD.md` in each pack) and rule; run the tools' `--help`; build rows and score answers on your own labelled pages | nothing more |
| fine-tune one of the served models on your own pages (`bake_laya.py --base dir:<installed model folder>`) | labelled pages of your sites and a GPU |
| train on our December data | the training data, which is not published (section 7: what it holds and its size) |
| rent GPUs with `runpod/pod.mjs` | your own `RUNPOD_API_KEY` (the environment or `.env`) and a spend cap in `BUDGET_USD` |
| read a fresh set against a provider | the provider's key, judges (two or more blind model runs) and a new set of sites; the answer keys of our sets stay with us |

The round folders the cards name (`training/2026-12-*`, gate folders) are not published: they stay with the training
data on the machine that trained the models.

## 1. Data and labels

| Source | Use | Notes |
|---|---|---|
| Pages of sites that no test set holds | training | fetched through Scrape.do from Web Data Commons candidates (pages that declare schema.org data); whole sites go to one split; every earlier held-out site stays out |
| The page's own structured data (JSON-LD, microdata, meta), visible values only | labels | free to use; markup hidden from the model's input when the row is built |
| Written rules (code in `decision_bench/relabel_*.py`, a round's `_tools/`) | labels | written before the scores they are judged on |
| An open model reading the page or its screenshot (Qwen3.5-27B, Apache-2.0) | labels | allowed; its value becomes a label only where one of the row's options holds it; rules fixed before scoring |
| Labels written by an AI model or agent (answer keys, judges' decisions) | **evaluation only** | never a training label |
| Labels from AI-written parsers (outputs of per-site parsers) | only from a model whose licence allows training on its outputs | the December rounds did not use them |

**No masking:** since 16 Dec 2026 training rows keep the page text as it is (names, phones and e-mails included).
People's names, phones and e-mails still stay out of everything a person reads: reports, cards, docs, logs.

**Never train or tune on held-out sets:** the gates' sites, the comparison sites, the sealed and lockbox sets,
`training/gates.json`'s sets. A round's row build takes a holdout list (one domain per line) and drops those hosts.

## 2. Rows

A row is one question exactly as the service asks it: the page state, the field's question and its options, plus
the label (`ai/make_train.py`, "the exact question format the engine asks at runtime").

- **Train on what serving sees:** rows are built with the model's serving switches on (the option settings
  `SPANS=0 CAND_MODE=elements CAND_K=10` or 20, and every reader the model is served with: `READER_PLUS`, `OPT_FMT=2
  OPTION_FLAGS=1`, the `RE_*` readers). A switch that changes how options look needs a model trained with it.
- **Row switches** (`ai/make_train.py`): `DROP_NONE_MISS=2` leaves out questions whose label is on the page but not
  among the options; `ABSENT_NONE=<fields>` asks those fields with the answer "none" where the page's data lacks them
  (pass it as its own variable: inside another comma-separated list its second item is lost).
- **Recorded questions** for evaluation: `decision_bench/record.py` with the serving line in the environment records
  every question on a page set; `export.py` makes answer-free rows (safe to upload); `subset.py` picks a fixed share
  by page address. Answer keys stay on the machine that holds them.

## 3. Training on RunPod

| Piece | What |
|---|---|
| `runpod/pod.mjs` | rent, push, run, pull, down; a hard spend cap per ledger (`BUDGET_USD`, `runpod/ledger*.json`); planned hours count in full the moment a pod starts; every pod deletes itself after its booked hours |
| `RUNPOD_API_KEY` | in the environment or `.env`; never printed |
| `decision_bench/pod_bake.py up / status / collect / down` | one job folder named `job-bake` (`setup.sh`, a run script, `bake_laya.py`, training rows, answer-free eval rows) on one rented GPU |
| `decision_bench/bake_laya.py` | one training arm inside Laya's trainer: `--base hf:jhu-clsp/mmBERT-base@<rev>` (a new decision head), `laya:multilingual`, or `dir:<a local checkpoint>` to continue one; `--keep` keeps the weights |
| `decision_bench/round/watch_and_collect.sh`, `collect_model.sh` | bring kept weights home: checksum on the pod, copy, compare, then release the pod |

**Never upload:** `.env` files, keys, answer keys or labels of an evaluation set, or the repo's serving code (`ai/`,
`autoparser/`, `minimal/`). Pods run Laya 0.4.14 (`decision_bench/pod/setup.sh`); the service's laya 0.3.28 loads
those checkpoints (the router gave the pod's choice on 791 of 793 fresh pages; every field model was served with it in the speed benchmark of 17 Dec).

**The December recipe** (every card): plain mmBERT-base at revision `c5955035435e2bf121cde7f3c8863ef52ff35d82` with a
new 2-layer decision head; 8 passes (article 12); micro-batch 8 x grad-accum 2; 1,024 tokens per row, 512 for the
options; encoder learning rate 2.5e-5, head 1e-4; soft cross-entropy; seeds 1 to 3, the pick by a rule written
before measuring. The product model continues a checkpoint instead (one pass at a sixth of the rates, 32 x 2). One
arm costs a few dollars on one H100 or H200 (the cards give each arm's time).

Pull the weights home and check their sha256 before a pod ends: a pod that deletes itself takes un-pulled weights
with it.

## 4. Measure

| Stage | Set | Rule |
|---|---|---|
| Pick among arms | the model's own held-out pages (sites never in its training rows) | a pick rule written before the arms finish (decisions right on questions with options, values right by the comparison's rules) |
| The verdict | a **fresh set**: sites drawn by a written rule, its `PREREG.md` written before any candidate it judges exists | read **once**; no change after the read is judged on it again |
| Truth | values where our answer and the provider's agree count as right; every value where they differ goes to two or more blind AI judges (they see the page, not who answered) | the main line leaves out values the judges split on; the second line counts them wrong |
| Provider | Scrapfly, one call per page, every call and its credits logged, no retry loops | the same pages, the same judges |
| The gate rule | pre-registered per model: for product, overall share right minus Scrapfly's with a 90% interval from resampling shops, and per field within 2 points; for the other types, as served and model alone each at least the served model's, one strictly higher | a candidate that does not pass is not served, whatever its working-set gains, unless the owner chooses it (the product's pr-v21b1 since 18 Dec: 1.0 behind on its gate, 1.0 above the model before it) |

`decision_bench/read_model.sh` (or `round/read_line.sh`) reads a candidate through the engine with its serving
line; `decision_bench/report.py` gives decisions right per arm with a 90% interval; `bench/score_gold.py` scores
values against an answer key; `competitor-test/gate_set.py`, `gate_quota.py`, `gate_run.py`, `gate_batches.py` and
`gate_score.py` draw, fetch, pack for the judges and score a gate. A fresh set the providers answered is spent once
it is read: the next candidate needs the next set.

## 5. Card, serving entry, pack

1. **Card** (one Markdown file): the weights and their `SHA256SUMS`, the serving line with every switch, the recipe
   and seed, every number with its denominator, the known gaps. The twelve cards of 17-18 Dec ship in the packs as `CARD.md`.
2. **`models/serving.json`:** the model's `arm`, `folder` (`<page type>/<arm>`), `env`, `model_sha256`, `source`
   (where the build reads it), `source_files` and `scores`.
3. **Pack:** `python scripts/addons.py build --out <folder> --only extractai-model-<id> --final <folder holding the
   weights> --cards <folder holding the cards>`. The build checks every file against the source's `SHA256SUMS` and
   `models/serving.json`, scans for secrets, refuses a zip of 2 GB or more (a release asset's limit) and writes the
   pack's sha256 to `addons/manifest.json`.
4. **Install and check** as any user would ([USE.md](USE.md)), then parse a page with the new pack.

## 6. Where each model's data and recipe are today

From the cards. The round folders stay on the machine that trained the models (under its `SCRAPE_AI_RUN`); they are
not in the repo or in the model packs.

| Model | Rows and recipe | Pages | Labels |
|---|---|---|---|
| product (pr-v21b1) | `training/2026-12-product-v21/` (`train_v21b.jsonl`, `PREREG.md`), built from round v19's rows `training/2026-12-product-v19/` (`train_all_v19o.jsonl`) | the product rounds' training pages (118,335 pages of round v13) | page data, rule O19 (old price as Qwen3.5-27B reads it off the screenshot), R21 and B22 rules |
| real estate (l2b-mk3-s1) | `training/2026-12-realestate-r1/` (rows8, Qwen relabels r8v, round notes); arms on the spill disk | the round's portal harvests | page data, Qwen3.5-27B page kinds and fields |
| article, job, vehicle, hotel, event | `training/2026-12-types-r2/` (sub-rounds `plus`, `plus3`, `plus5`; event and article builds; `p6`, `p7`) | `type_seeds_full/` and the 15 Dec harvest | page data; Qwen3.5-27B for the weak fields (venue, price, location, salary, company, dates) |
| business, discussion | `training/2026-12-types-b/` (`business7z2f`, `discussion3nf`, `_tools/b_vlm_map.py`, `round6/NOTES.md`) | the business harvest (10,000 pages), 4,932 discussion pages | page data; Qwen3.5-27B screenshot labels for rating and review count |
| router (q-mixC-2p-s4) | `training/2026-12-router/` (69,134 rows, `h7/PREREG.md`) | pages of every harvest | rule labels and Qwen3.5-27B labels (mixC) |
| reviews | `training/2026-12-lists-r1/` (`b/`, `c7/`, `c8/`, `r2/` to `r5/`) | 1,097 training pages of 389 sites | each page's own review markup found in its visible text |
| list pages | `listing/` research code, `training/listing/`, the list model's run folder `listing-out/` | 2,200 labelled pages of 85 sites, 1,464 weakly labelled | spec expansion and the label factory (`training/listing/README.md`) |

## 7. Training data

The training data is not published.
