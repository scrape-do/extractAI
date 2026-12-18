# Benchmarks and training on RunPod: how to

How the repo's RunPod tooling runs a model bake-off or a training round: measure accuracy, latency (p50 and p95),
throughput and GPU memory for every model on the same pages.

`runpod/pod.mjs` starts, uses and removes pods. Every pod removes itself after the hours it was booked for, and
`watchdog` stops pods that overrun. The scripts assume RunPod's default volume path `/workspace` on the pod and read
the pod's ssh target from `POD_HOST` (`root@<address>`) and `POD_PORT`.

## Models a bake-off can screen

| Tier | Model | Why |
|---|---|---|
| encoder | Laya (english + multilingual), fine-tuned | current engine, ~50 ms, decisions only |
| encoder | `fastino/gliner2.5-multi-v1` | span extraction + classification, <50 ms, multilingual |
| small LLM | `Qwen/Qwen3.5-2B` | fastest generative candidate |
| small LLM | `Qwen/Qwen3.5-4B`, `numind/NuExtract3` | same base; NuExtract3 is extraction-trained |
| small LLM | `LiquidAI/LFM2-1.2B-Extract`, `inference-net/Schematron-3B`, `numind/NuExtract-2.0-2B` | extraction specialists (check licenses) |
| ceiling | `Qwen/Qwen3.5-9B` | accuracy ceiling + teacher for unlabeled pages |

## Commands (from the repo root, Git Bash)

```
node runpod/pod.mjs gpus                         # live prices / stock
node runpod/pod.mjs watchdog &                   # keep running in a second terminal

# 1. a data pod: corpus + Laya
node runpod/pod.mjs up <data-pod> --gpu a6000 --hours <hours>
node runpod/pod.mjs push <data-pod> .            # code (no venv/data) -> /workspace/scrape-ai
node runpod/pod.mjs run <data-pod> "bash /workspace/scrape-ai/runpod/setup.sh laya"
node runpod/pod.mjs run <data-pod> "cd /workspace/scrape-ai && . ../venv-laya/bin/activate && nohup python corpus_tools/harvest_wdc.py --out urls.jsonl --per-host 6 > harvest.log 2>&1 &"
node runpod/pod.mjs run <data-pod> "cd /workspace/scrape-ai && . ../venv-laya/bin/activate && SCRAPE_DO_TOKEN=... nohup python corpus_tools/fetch_bulk.py --urls urls.jsonl --out bigcorpus --concurrency 40 --max-credits <credits> > fetch.log 2>&1 &"
node runpod/pod.mjs run <data-pod> "cd /workspace/scrape-ai && . ../venv-laya/bin/activate && python bench/run.py --backend laya --corpus bigcorpus --limit 5000 --gpu-price <dollars per hour>"
node runpod/pod.mjs run <data-pod> "cd /workspace/scrape-ai && . ../venv-laya/bin/activate && python ai/make_train.py --corpus bigcorpus --out data/train && python runpod/finetune_laya.py --train data/train/train.jsonl --test data/train/test.jsonl --base multilingual --out ckpt/laya-ml-ft"
node runpod/pod.mjs run <data-pod> "cd /workspace/scrape-ai && . ../venv-laya/bin/activate && LAYA_MODEL_DIR=ckpt/laya-ml-ft python bench/run.py --backend laya --corpus bigcorpus --limit 5000 --tag ft"

# 2. an llm pod: one model at a time behind vLLM
node runpod/pod.mjs up <llm-pod> --gpu a6000 --hours <hours>
node runpod/pod.mjs run <llm-pod> "bash /workspace/scrape-ai/runpod/setup.sh llm"
node runpod/pod.mjs run <llm-pod> "cd /workspace && . venv-llm/bin/activate && nohup vllm serve Qwen/Qwen3.5-4B --max-model-len 8192 --max-num-seqs 64 --enable-prefix-caching --port 8000 > vllm.log 2>&1 &"
node runpod/pod.mjs run <llm-pod> "cd /workspace/scrape-ai && . ../venv-llm/bin/activate && python bench/run.py --backend llm --model Qwen/Qwen3.5-4B --corpus bigcorpus --limit 2000 --concurrency 1 --tag latency && python bench/run.py --backend llm --model Qwen/Qwen3.5-4B --corpus bigcorpus --limit 2000 --concurrency 32 --gpu-price <dollars per hour>"

node runpod/pod.mjs pull <data-pod> /workspace/scrape-ai/bench/results bench/   # results home
node runpod/pod.mjs down --all
```

## Rules

- The corpus is built once on the data pod and copied to the others (`pull` then `push`), never re-fetched.
- Results land in `bench/results/*.json` (summary) + `.jsonl` (per page) and are pulled home after every phase:
  community pods lose their disk when they stop.
- The Scrape.do token goes to the data pod only as an environment variable for `fetch_bulk.py`; rotate it afterwards.

## How accuracy is reported

- **Headline: precision at coverage.** Of the field values Laya returns, how many are right, and what share of the
  labelled fields it returns at all. The 95% target is a precision target: "95% of returned values are correct, while
  returning X% of fields". Laya abstains below a confidence threshold, and a missing value beats a wrong one.
- **The threshold is chosen on the dev split**: the lowest one with at least 95% precision there. The test sets then
  report precision and coverage at that same threshold, so they are never used to tune it.
- **Alongside:** plain field accuracy (all labelled fields, a miss counts as wrong) and site-type accuracy, on both
  test sets (WDC and real traffic).
- **Answer key:** labels are the site's own structured data plus agreeing open-source parsers, kept only when the
  value is visible on the page with the structured data hidden, and plausible for its field. Page types come from the
  declared schema.org type, corrected for related-item lists (the declared item named by the page's own heading is the
  page). LLMs carry no confidences, so they give one point: everything they returned.
- **Headline key with title alternatives.** A title is right when it matches the markup's headline *or* the page's own
  visible heading (h1) or `<title>` text: on the real-traffic dev split, 46 of 47 confident "title errors" were the
  page's own heading against an SEO-edited markup headline. Same rule for every model; the **strict** key (markup
  headline only) is always reported next to it.
- Tools: `bench/rescore.py` (accuracy table), `bench/coverage.py` (precision/coverage per threshold, `--at` for one),
  both with `--title-alts`; `runpod/coverage_report.sh <run-prefix>` prints both keys with the dev-chosen threshold.

## Pod facts

- **CPU is capped by a cgroup quota, not by `nproc`.** A pod can report 96 cores and run on 8.5 vCPU
  (`cat /sys/fs/cgroup/cpu.max` = `850000 100000`). Size worker pools to the quota: labelling reads `LABEL_WORKERS`
  (bench/common.py), `make_train.py --workers` sets the row workers.
- **Big labelling jobs split across pods.** `make_train.py --dump-tasks` labels a corpus and writes the tasks;
  `--tasks a.jsonl,b.jsonl` builds the rows later (with the finders of that moment and the span model on a free GPU).
  `runpod/label_crux.sh` is the llm-pod half (it copies the corpus from the data pod first).
- **Extending a pod's life** takes two edits: `plannedHours` in `runpod/ledger.json` (the local watchdog) and the
  in-pod timer: `bash /workspace/extend_selfdestruct.sh <total-hours> <pod-id>` (copy `runpod/extend_selfdestruct.sh`
  first). It kills the `(sleep; runpodctl remove pod)` subshell before its sleep, so the removal never fires early.
- **Held-out splits are split by host**; finder and threshold tuning use the dev split only.
