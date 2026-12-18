#!/bin/bash
# Round-4 rows on the llm pod: wait for the second real-traffic crawl on the data pod, label it, build its rows with the
# span model on this GPU (pages counted twice, as in round 3), ship them to the data pod.
# Its hosts are disjoint from the first crawl, so the held-out files only need --exclude-only (no test rows rebuilt).
set -e
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
SSH="ssh -o StrictHostKeyChecking=no -p $PORT $DATA"
until $SSH 'grep -q CRAWL3-DONE /workspace/crawl3.log'; do sleep 60; done
# the benchmarks queued on this pod measure latency: no labelling or span-model work until they are done
until grep -qE 'R2NEW-DONE' /workspace/llm_queue_r3.log; do sleep 60; done
$SSH 'tar -C /workspace -cf - bigcorpus3' | tar -C /workspace -xf -
echo COPIED $(wc -l < /workspace/bigcorpus3/manifest.jsonl) pages
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
HELD=/workspace/tasks_1500_v2.jsonl,/workspace/tasks_crux_test.jsonl,/workspace/tasks_crux_dev_full.jsonl
LABEL_WORKERS=12 CUDA_VISIBLE_DEVICES= SPANS=0 python -u ai/make_train.py --corpus /workspace/bigcorpus3 \
  --exclude-only "$HELD" --dump-tasks /workspace/tasks_r4_crux3.jsonl --out /workspace/train_r4
echo LABELLED
SPANS_MODEL=/workspace/ckpt/gliner-r1-e1 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True python -u ai/make_train.py \
  --tasks /workspace/tasks_r4_crux3.jsonl,/workspace/tasks_r4_crux3.jsonl --exclude-only "$HELD" --out /workspace/train_r4 --workers 10
scp -q -o StrictHostKeyChecking=no -P $PORT /workspace/train_r4/train.jsonl "$DATA:/workspace/train_r4_crux3.part"
$SSH 'mv /workspace/train_r4_crux3.part /workspace/train_r4_crux3.jsonl'  # appears complete or not at all
echo R4-ROWS-SHIPPED $(wc -l < /workspace/train_r4/train.jsonl) rows
