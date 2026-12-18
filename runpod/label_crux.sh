#!/bin/bash
# Round-3 labelling of the real-traffic crawl on the llm pod (the data pod labels the WDC corpus at the same time).
# Copies the crawl, the held-out task files and the current code from the data pod, then dumps labelled training tasks.
set -e
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
ssh -o StrictHostKeyChecking=no -p $PORT "$DATA" \
  'tar -C /workspace -cf - bigcorpus2 tasks_crux_dev_full.jsonl tasks_crux_test.jsonl scrape-ai/ai scrape-ai/bench/common.py scrape-ai/bench/relabel.py scrape-ai/bench/run.py' \
  | tar -C /workspace -xf -
echo COPIED
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
LABEL_WORKERS=12 CUDA_VISIBLE_DEVICES= SPANS=0 python -u ai/make_train.py --corpus /workspace/bigcorpus2 \
  --exclude-tasks /workspace/tasks_1500_v2.jsonl,/workspace/tasks_crux_test.jsonl \
  --exclude-only /workspace/tasks_crux_dev_full.jsonl \
  --dump-tasks /workspace/tasks_r3_crux.jsonl --out /workspace/train_r3
echo LABEL-CRUX-DONE
