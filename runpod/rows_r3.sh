#!/bin/bash
# Round-3 Laya rows on the llm pod, span model (fine-tuned epoch 1) on its GPU. Real-traffic tasks count twice:
# they are the distribution the product serves, and round 2 never saw them.
set -e
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
[ -s /workspace/tasks_r3_wdc.jsonl ] || scp -q -o StrictHostKeyChecking=no -P $PORT "$DATA:/workspace/tasks_r3_wdc.jsonl" /workspace/tasks_r3_wdc.jsonl
echo COPIED $(du -h /workspace/tasks_r3_wdc.jsonl | cut -f1)
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
SPANS_MODEL=/workspace/ckpt/gliner-r1-e1 python -u ai/make_train.py \
  --tasks /workspace/tasks_r3_wdc.jsonl,/workspace/tasks_r3_crux.jsonl,/workspace/tasks_r3_crux.jsonl \
  --exclude-tasks /workspace/tasks_1500_v2.jsonl,/workspace/tasks_crux_test.jsonl \
  --exclude-only /workspace/tasks_crux_dev_full.jsonl \
  --out /workspace/train_r3 --workers 8
echo ROWS-R3-DONE
