#!/bin/bash
# llm pod: once the round-4 rows are shipped, fetch round-3 epoch 1 from the data pod and benchmark it on both v4 test
# sets and the v4 dev set (the dev run is where the confidence threshold for the 95% precision call is chosen).
set -u
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
SSH="ssh -o StrictHostKeyChecking=no -p $PORT $DATA"
until grep -q R4-ROWS-SHIPPED /workspace/r4_rows.log; do sleep 60; done
until $SSH 'grep -q EPOCH1-DONE /workspace/train_r3.log'; do sleep 60; done
scp -q -r -o StrictHostKeyChecking=no -P $PORT "$DATA:/workspace/ckpt/laya-ml-r3-e1" /workspace/ckpt/
scp -q -o StrictHostKeyChecking=no -P $PORT "$DATA:/workspace/tasks_crux_dev_v4.jsonl" /workspace/
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
for T in /workspace/tasks_1500_v4.jsonl:r3e1-v4 /workspace/tasks_crux_test_v4.jsonl:r3e1-crux-v4 /workspace/tasks_crux_dev_v4.jsonl:r3e1-dev-v4; do
  echo "== laya r3 epoch 1: ${T%%:*}"
  LAYA_MODEL_DIR=/workspace/ckpt/laya-ml-r3-e1 SPANS_MODEL=/workspace/ckpt/gliner-r1-e1 python bench/run.py --backend laya \
    --tasks "${T%%:*}" --tag "${T#*:}" 2>&1 | grep -E '"(site_type_acc|field_acc|latency_ms_p50|latency_ms_p95|errors)"' | tr -d '\n '; echo
done
echo R3E1-BENCH-DONE
