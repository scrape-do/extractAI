#!/bin/bash
# llm pod, after round 2's dev coverage run: re-run the Gemma-4 12B baseline (its first run's engine died at 32 parallel
# requests) at lower settings within a hard hour, then benchmark round-3 epoch 1 as soon as the data pod saves it.
set -u
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
SSH="ssh -o StrictHostKeyChecking=no -p $PORT $DATA"
until grep -q COVERAGE-DONE /workspace/r2new_dev.log; do sleep 30; done
cd /workspace/scrape-ai
CONC=12 MAXSEQS=16 LATN=150 timeout 3600 bash runpod/bench_tuned_llm.sh google/gemma-4-12B-it google/gemma-4-12B-it \
  "/workspace/tasks_1500_v4.jsonl:v4" 0.53
pkill -f 'vllm serve google/gemma-4-12B-it' 2>/dev/null; sleep 5  # in case the hour ran out mid-pass
echo GEMMA12B-DONE
until $SSH 'grep -q EPOCH1-DONE /workspace/train_r3.log'; do sleep 60; done
scp -q -r -o StrictHostKeyChecking=no -P $PORT "$DATA:/workspace/ckpt/laya-ml-r3-e1" /workspace/ckpt/
. ../venv-laya/bin/activate
for T in /workspace/tasks_1500_v4.jsonl:r3e1-v4 /workspace/tasks_crux_test_v4.jsonl:r3e1-crux-v4 /workspace/tasks_crux_dev_v4.jsonl:r3e1-dev-v4; do
  echo "== laya r3 epoch 1: ${T%%:*}"
  LAYA_MODEL_DIR=/workspace/ckpt/laya-ml-r3-e1 SPANS_MODEL=/workspace/ckpt/gliner-r1-e1 python bench/run.py --backend laya \
    --tasks "${T%%:*}" --tag "${T#*:}" 2>&1 | grep -E '"(site_type_acc|field_acc|latency_ms_p50|latency_ms_p95|errors)"' | tr -d '\n '; echo
done
TH=$(python bench/coverage.py --tasks /workspace/tasks_crux_dev_v4.jsonl bench/results/laya-laya-r3e1-dev-v4.jsonl | grep -oE 'threshold [0-9.]+' | head -1 | cut -d' ' -f2)
echo "threshold chosen on dev: ${TH:-none}"
python bench/coverage.py --tasks /workspace/tasks_1500_v4.jsonl ${TH:+--at $TH} bench/results/laya-laya-r3e1-v4.jsonl
python bench/coverage.py --tasks /workspace/tasks_crux_test_v4.jsonl ${TH:+--at $TH} bench/results/laya-laya-r3e1-crux-v4.jsonl
echo R3E1-BENCH-DONE
