#!/bin/bash
# data pod: once round 4 is trained, benchmark it (single process, as every Laya round) on both v4 test sets and the
# v4 dev set; then the precision/coverage curves, with the threshold picked on dev reported on the tests.
set -u
until grep -q TRAIN-R4-DONE /workspace/train_r4.log; do
  grep -q Traceback /workspace/train_r4.log && { echo "ROUND 4 FAILED"; exit 1; }
  sleep 60
done
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
SPANS=/workspace/ckpt/gliner-r1/checkpoint-epoch-1
for T in /workspace/tasks_1500_v4.jsonl:r4-v4 /workspace/tasks_crux_test_v4.jsonl:r4-crux-v4 /workspace/tasks_crux_dev_v4.jsonl:r4-dev-v4; do
  echo "== laya r4: ${T%%:*}"
  LAYA_MODEL_DIR=/workspace/ckpt/laya-ml-r4 SPANS_MODEL=$SPANS python bench/run.py --backend laya \
    --tasks "${T%%:*}" --tag "${T#*:}" 2>&1 | grep -E '"(site_type_acc|field_acc|latency_ms_p50|latency_ms_p95|errors)"' | tr -d '\n '; echo
done
bash runpod/coverage_report.sh laya-laya-r4
echo R4-BENCH-DONE
