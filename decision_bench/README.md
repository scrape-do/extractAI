# decision_bench: train and compare on recorded questions

The engine turns a page into questions with options ("which of these is the price?") and a decision model picks. This
folder records those questions once, lets any model answer the same ones, scores every pick against an answer key, and
trains new models on a rented GPU. It works for any page type: it needs recorded questions and a key.

Labels, rows, settings and how to judge a result: [docs/dev/retraining.md](../docs/dev/retraining.md).

## One round, step by step

Run from the repository root with the Python of its `.venv`. `<round>` is a folder of your own.

| # | Step | Command |
|---|---|---|
| 1 | Record the questions | `python scripts/serve.py run <model> -- python decision_bench/record.py --tasks <tasks.jsonl> --out <round>/traces/<set>.jsonl` |
| 2 | Export them without answers (safe to upload) | `python decision_bench/export.py --traces a.jsonl,b.jsonl --out eval_rows.jsonl` |
| 3 | Pick the training rows: the same share for every run, no site of an evaluation set | `python decision_bench/subset.py --rows <files> --share 0.25 --out train_25.jsonl --drop-hosts eval_hosts.txt` |
| 4 | Change a label rule, if the round is about one | `relabel_pagedata.py`, `relabel_reviews.py` or `relabel_look.py` |
| 5 | Train on a rented GPU | `python decision_bench/pod_bake.py up --pod <name> --job <folder>/job-bake --script "run_full.sh <name> 1 <rows>.jsonl" --gpu 4090 --hours 5 --cloud secure` |
| 6 | Bring the model home and release the machine (start this in the background right after `up`) | `bash decision_bench/round/watch_and_collect.sh <round> <name> <name>` |
| 7 | Compare the runs question by question | `python decision_bench/report.py --round <round> --gold <keys> [--against <run>]` |
| 8 | Read pages with the new model | `python scripts/serve.py parse <model> <pages> --weights <round>/models/<name>/ckpt --out <file>` |

The job folder of step 5 must be named `job-bake` and hold `setup.sh` and `run_full.sh` (both in `pod/`), `bake_laya.py`, the
training rows and `eval_rows.jsonl`. Give the machine and the run the same name.

## The scripts

| Script | What it does |
|---|---|
| `record.py` | records every question, its options, the value behind each option and the model's answers; changes nothing in the engine |
| `export.py` | traces to rows without answers, with stable ids (`<trace>:<page>:<call>`) |
| `score.py` | one pick against a key: the right pick when it was offered, "none" when the key is empty, and how often the right value was offered at all |
| `report.py` | the table of a round: decisions right per run, the difference with a 90% interval (whole sites resampled), and a table per field |
| `bake_laya.py` | one training run inside Laya's trainer, from any encoder (`hf:`), a published checkpoint (`laya:`, `hub:`) or a local one (`dir:`); `--keep` keeps the weights |
| `bake_lm.py` | the same with a small language model as the chooser (it scores the option letters and generates nothing) |
| `pod_bake.py`, `pod/` | rent, upload, set up, start, collect, delete; every call goes through `runpod/pod.mjs` and its spending limit |
| `subset.py` | a fixed share of rows, picked by the page address |
| `mark_repeats.py` | marks options that repeat across the pages of a site |
| `relabel_pagedata.py` | "none" gives way to the page's own data (product code, rating, review count) |
| `relabel_reviews.py`, `relabel_look.py` | correct rating and review count labels that belong to the shop, not to the product |
| `round/watch_and_collect.sh`, `round/collect_model.sh` | the end of a training: checksums on the machine, copy, compare, then release it; stops without deleting anything when a check fails |
| `ensemble.py` | what several runs would answer together (their probabilities averaged) |
| `answer_laya.py` | answers exported rows on your computer: does a rented machine agree with the serving stack? |
| `trace_to_preds.py` | a trace's final values in the format of `bench/score_gold.py` |
| `time_calls.py` | time per call on this machine |

## Rules

- **Answer keys stay on your computer** and are never trained on. A rented machine gets training rows and questions without
  answers, nothing else.
- **Bring the weights home before `collect`.** `collect` deletes the machine. `round/collect_model.sh` compares the checksums first.
- **Write the rules down before the run:** what is trained, what is read, what decides.
- **One seed cannot rank two trainings closer than about half a point.** Train two or three seeds when a small gap matters.
- **Read a model as it was trained:** a model trained with 1,024 tokens is read with `LAYA_MAX_LEN=1024`.
- **Compare timings from one machine only.**
