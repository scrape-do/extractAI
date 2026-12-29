# Retraining from what a running service has seen

A running extractAI service sees the pages your models have to read. This folder turns them into the next model: export the
pages, label them, train, compare with the model you serve, and switch without a gap.

Something simpler? To fit the product model to a table of your own pages, use [one command](../docs/make-it-yours.md#train-it-on-your-pages).
To train a model from scratch or for a new page type, read the [training guide](../docs/dev/training.md). List pages have their
own steps: [listing/README.md](listing/README.md).

Run everything from the repository root with the Python of its `.venv`. Every script has `--help` and `--dry-run`.

## What you need

| Need | For step |
|---|---|
| This repository with its `.venv`, and `SCRAPE_AI_RUN` in `.env`: the folder of your training data | all |
| The store of your service (`autoparser.db`) with the pages' HTML (`STORE_HTML` on) | 1 |
| Your own test sets with their keys, at the paths in `gates.json` | 2, 4 |
| The folder of the model you serve | 3 to 5 |
| Node.js 22.13 or newer, `ssh`, `scp`, `tar`, a `RUNPOD_API_KEY` and a spending limit in `BUDGET_USD` | 3 |
| A running [`minimal/`](../minimal/README.md) service, and its `SDOAI_ADMIN_TOKEN` if it has one | 6 |

`python training/check_env.py --page-type ecommerce_product --live-model <folder>` prints OK or MISSING for each of them.

## The steps

`R=$SCRAPE_AI_RUN/training/my-round`. Try each step with `--dry-run` first.

| # | Step | Command | Done when |
|---|---|---|---|
| 1 | Export | `python training/export_store.py --db <autoparser.db> --since 2027-01-01 --until 2027-04-01 --page-type ecommerce_product --out $R/export` | `EXPORT-OK` |
| 2 | Label, split, build rows | `python training/build_dataset.py --export $R/export --page-type ecommerce_product --out $R --origin internal` | `DATASET-OK`, and the test split holds 25 or more websites |
| 3 | Train | `python training/launch_runpod.py --round $R --page-type ecommerce_product --model-id my-model --base <folder of the model you serve> --max-usd 10` | `ROUND-TRAIN-OK`. Take the seed with the best `after` line |
| 4 | Compare | `python training/eval_gate.py --page-type ecommerce_product --round $R --live-name live --live-model <folder> --cand-name my-model --cand-model $R/ckpt/my-model-s<best>` | `DECISION: PROMOTE`, written to `$R/gate_my-model.json` |
| 5 | Package | `python training/package_model.py package --models-root <service>/models --page-type ecommerce_product --model-id my-model --model-dir $R/ckpt/my-model-s<best> --gate-report $R/gate_my-model.json --data-card $R/data_card.json` | `package_model.py verify` prints OK |
| 6 | Switch | [below](#switch-without-a-gap) | |

From the second round on, step 2 also takes `--prior-rounds <last R> --replay <last R>/rows/train.base.jsonl`: earlier test
websites stay out of training, and a small share of the old rows is trained again.

**Which model to start from.** Continue the model you serve. That is the default, at half the learning rates. Start again with
`--base multilingual` for a new page type, or after a change to the switches that shape the options (`CAND_MODE`, `CAND_K`).

## Where the labels come from

| Source | Use |
|---|---|
| The page's own data (JSON-LD, microdata, meta), values the page also shows | always |
| The website's public JSON (Shopify, WooCommerce) | always |
| AI-written parsers whose values were confirmed on screenshots | only when `policy.json` grants `ai_written_labels`. Use a writer model whose license allows training on its outputs |

The value most sources agree on wins, and a tie drops the field. Pages where the served answer was wrong, or where a check failed,
teach the most: they get extra copies.

**Keep the HTML.** A page without its HTML cannot become a training row, and `STORE_HTML` is off by default. Expect 55 to 80 KB a
page.

**Personal data.** Pages fetched for customers may carry personal data. `build_dataset.py` runs only with `--origin internal`,
which says that you chose the pages. Agents' names, phones and e-mails on real-estate pages are masked before training.

## What the scripts enforce

- No website sits in two splits, and websites that share a platform template stay together.
- The websites of your test sets never reach training. A website gives at most 200 pages.
- A new model is promoted when it gains at least one point on the target sets, with the low end of the 90% interval above zero.
  No frozen set may drop by more than one point, no field by more than three, and the median time may grow by at most a quarter.
  The limits are in `gates.json`.

## Switch without a gap

The service loads the new model next to the old one, checks it, then swaps. If anything fails, the old model keeps serving
([the models contract](../minimal/README.md#models-contract)). `--url http://<service>:8080` reloads the service and checks the
result.

| Step | Command | Go on when |
|---|---|---|
| Shadow | `python training/package_model.py shadow --models-root <service>/models --page-type ecommerce_product --model-id my-model --sample 0.1 --url <url>` | after some days, the answers that differ are on the fields you wanted to improve |
| A small share of the traffic | run a second service process with the new model active, at 5 to 10% of the load | nothing below has happened |
| Promote | `python training/package_model.py promote --models-root <service>/models --page-type ecommerce_product --model-id my-model --gate-report $R/gate_my-model.json --url <url>` | it prints `OK` |
| Go back | `python training/package_model.py rollback --models-root <service>/models --page-type ecommerce_product --url <url>` | seconds: no file moves |

Go back when parsers and model agree three points less than the week before, parser repairs rise by half, required fields come
back empty more often, more than 0.5% of the requests fail, or the slowest 5% take a quarter longer.

`rollback` works once per promote; `rollback --to <id>` switches to any packaged model. To practice the switch without a gate
report, use `promote --force-no-gate "<reason>"`. A model id is never used twice, and no model folder is ever deleted.

## Files

| File | What it does |
|---|---|
| `check_env.py` | checks what this computer has and what is missing |
| `export_store.py`, `build_dataset.py`, `launch_runpod.py`, `eval_gate.py`, `package_model.py` | steps 1 to 6 |
| `finetune_seed.py` | `runpod/finetune_laya.py` with a seed |
| `gate_by_group.py`, `seed_score.py` | the comparison split by kind of website; a run's score with its noise |
| `teacher_labels.py`, `teacher_rows.py` | labels and rows read off the page by written rules, or from a vision model's answers |
| `brand_rerow.py`, `name_rows.py` | brand questions rebuilt for existing rows; brand questions from product names |
| `gates.json`, `policy.json` | the test sets and limits; the decisions about labels, personal data and retention |
| `train_own.py`, `setup.sh` | the one-command training of [Make it yours](../docs/make-it-yours.md#train-it-on-your-pages) |
| `listing/` | the list-page model |
| `tests/` | `python -m unittest discover -s training/tests` |
