# decision_bench: measure and train a decision model on recorded questions

The engine turns a page into questions with options ("which of these is the price?") and a decision model picks.
This folder records those questions once, lets any model answer the same ones, scores every pick against an answer
key, and trains candidates on a rented GPU. It works for any page type: it needs recorded questions and a key.

Built for the base-model comparison of 14 Dec 2026 (its report stays with the training data) and used
for every round since (`2026-12-product-v11`, `2026-12-product-v12`, which also holds round v13).

## One round, step by step

Run from the repo root with the venv's Python. Every GPU job on this PC goes through `listing/guard.py gpu-run`.

| # | Step | Command | You get |
|---|---|---|---|
| 1 | Record the questions | serving line in the environment, then `python decision_bench/record.py --tasks <tasks.jsonl> --out <trace.jsonl>` | per page: every question, its options, the full value behind each option, the model's answers, the final values |
| 2 | Export them without answers | `python decision_bench/export.py --traces a.jsonl,b.jsonl --out eval_rows.jsonl` | rows any model can answer; safe to upload |
| 3 | Pick the training rows | `python decision_bench/subset.py --rows <files> --share 0.25 --out train_25.jsonl --drop-hosts eval_hosts.txt` | the same rows for every arm; no shop of an evaluation set |
| 4 | Change a label policy, if the round is about one | `relabel_pagedata.py`, `relabel_reviews.py` | the same rows with other labels and a count of what changed |
| 5 | Train and answer on a rented GPU | `python decision_bench/pod_bake.py up --pod <name> --job <.../job-bake> --script "<run script>" --gpu 4090 --hours 2 --cloud secure`, then `status`, `collect --out <folder>` | per arm `answers.jsonl` and `report.json`; the machine is deleted |
| 5b | A full training whose weights are kept | right after `up`, in the background: `bash decision_bench/round/watch_and_collect.sh <round folder> <pod> <results name>` | the model in `<round>/models/<pod>/ckpt` with checksums equal to the machine's, the results in `<round>/results/<name>`, the machine released; nobody has to be awake when it ends |
| 6 | Score at question level | `python decision_bench/report.py --round <round folder> --against <arm> [--extra <other round>] [--only a,b]` | decisions right per arm, the difference to the reference with a 90% interval (whole shops resampled), per-field tables |
| 7 | Read a kept model through the engine | `bash decision_bench/round/read_line.sh <round folder> <model name>` (the candidate's serving line; `TAKE` and `TABLE` change its two refitted thresholds), or `read_model.sh` directly | traces and final values per set and mode, for `bench/score_gold.py` and `competitor-test/v10_score.py` |
| 8 | Open what is filled in | `python decision_bench/fillins_what.py <round>/read/<model>` | design pages as served: every rating and review count returned where the screenshot shows none, split into the page's own data, zeros the page states, and made-up values (the count a round's rule should use) |

The job folder of step 5 must be named `job-bake` and hold `setup.sh`, the run script, `bake_laya.py` (or
`bake_lm.py`), the training rows and `eval_rows.jsonl`. Examples of run scripts: `pod/run_arms.sh`, `pod/run_v11.sh`,
`pod/run_v12t.sh`, `pod/run_v12.sh`, `pod/run_v13.sh`.

## The scripts

| Script | What it does |
|---|---|
| `record.py` | wraps the engine's one question function; changes nothing in the engine |
| `export.py` | traces to answer-free rows with stable ids (`<trace>:<page>:<call>`) |
| `score.py` | one pick against a key: right pick when offered, "none" kept when the key is empty, plus how often the right value was offered at all (the ceiling for any model that picks) |
| `report.py` | the table of a round from every arm's answers |
| `bake_laya.py` | one arm inside Laya's trainer: any encoder (`hf:`), a published checkpoint (`laya:`, `hub:`) or a local one (`dir:`); trains, answers, writes the report; `--keep` keeps the weights |
| `bake_lm.py` | one arm with a small language model as chooser (scores the option letters, generates nothing) |
| `pod_bake.py`, `pod/` | rent, check the GPU, upload, set up, start, collect, delete; every call goes through `runpod/pod.mjs` and its cap |
| `subset.py` | a fixed share of rows by a hash of the page address |
| `relabel_pagedata.py` | "none" gives way to the page's own data (product code, rating, review count) |
| `relabel_reviews.py` | the labels of the rating and the review count, four rules: `badge` (a shop-wide review badge is not the product's figure), `data` (the page's own data wins a conflict), `repeat` (a figure on several of a shop's product pages is the shop's), `counter` (a 0 on a cart or wishlist counter is no review count). Rules only, training rows only |
| `round/watch_and_collect.sh`, `round/collect_model.sh` | a full training's end: checksums on the machine, copy, compare, then `collect` and the machine's release; stops without deleting anything when a check fails |
| `round/read_line.sh` | `read_model.sh` with the candidate's serving line for a model of a round folder |
| `fillins_what.py` | what the model picked where it returns a rating or review count the screenshot does not show |
| `full_read.py` | a question-level table by field: right picks, kept blanks, made-up values |
| `ensemble.py` | what several arms would answer together (probabilities averaged; nothing is trained) |
| `answer_laya.py` | answers exported rows on this PC with whichever `laya` is importable: checks that a rented machine and the serving stack agree |
| `read_model.sh` | a model through the engine on the four design sets and the competitor pages, both modes; `MODES`, `SETS` and `LINE_OVERRIDE` narrow or change the run |
| `trace_to_preds.py` | a trace's final values in the bench's result format |
| `time_calls.py` | time per call on this machine, for same-machine comparisons only |

## Rules

- **Answer keys never leave this PC.** A rented machine gets training rows and answer-free questions, nothing else.
  Keys written with an AI model are for scoring only and are never trained on.
- **Kept weights: pull them before `collect`.** `collect` deletes checkpoint folders on the machine, brings back the
  answers and logs, and deletes the machine. Take the checksum on the machine first and compare after the copy;
  `round/collect_model.sh` does exactly this.
- **One seed cannot rank two full trainings closer than about half a point** on the design sets. A label fix is read
  on the block of pages it aims at, named in `PREREG.md` before the run, next to the totals.
- **Every round starts with a `PREREG.md`**: what is trained, what is read, what decides, stamped before the run.
- **Design sets decide** (fresh2, fresh3, fresh4, fresh6: screenshot keys). The competitor shops are a working set
  since 9 Dec 2026. fresh5 and fresh7 had their one read. The sealed gate sets are the owner's call.
- **A model trained with the wide budget is read with `LAYA_MAX_LEN=1024`** (fourth argument of `read_model.sh`).
- **Two scorers, one truth.** `score.py` asks the competitor truth's own normaliser what counts as empty (a review
  count of 0 does). Keep it that way when a key is added.
- **Timings compare only on one machine.** Rented hosts of the same GPU model differed by 1.9x.

## What a run takes (measured 14 Dec 2026)

| Run | Time |
|---|---|
| One arm on a quarter of the product rows, two passes, RTX 4090 | 37 min training, 2 min answering |
| All product rows, three passes, 1,024-token budget, RTX 4090 | 3.7 h |
| Machine setup before the first arm | 5 to 10 min |
| Engine read of one model, ten runs (five sets, two modes), on an RTX 3060 | 10 to 15 min |
| Upload of a full job folder (90 MB packed) to a rented machine | 1 to 10 min, by where the machine stands | included |
| Question-level table for 20 arms | 3 min, no GPU | none |
