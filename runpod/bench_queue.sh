#!/bin/bash
# RTX 4090 bench pod: every candidate on ONE kind of GPU, so latency is comparable across rounds. For each model in
# turn: wait until it is ready on the data pod (the hub), copy it, run dev + both v4 tests single-process, write the
# two-key precision/coverage report, ship results back to the data pod (bench/results_4090/).
#   ready checks: r2/r3e1 now; r4 when train_r4.log says TRAIN-R4-DONE; r4b/r5 when ckpt/<dir>/.complete exists
set -u
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
SSH="ssh -o StrictHostKeyChecking=no -p $PORT $DATA"
SCP="scp -q -o StrictHostKeyChecking=no -P $PORT"
until grep -q 'SETUP-EXIT=0' /workspace/setup.log 2>/dev/null; do
  grep -qE 'SETUP-EXIT=[1-9]' /workspace/setup.log 2>/dev/null && { echo "SETUP FAILED"; exit 1; }
  sleep 20
done
mkdir -p /workspace/ckpt
$SCP "$DATA:/workspace/tasks_1500_v4.jsonl" "$DATA:/workspace/tasks_crux_test_v4.jsonl" "$DATA:/workspace/tasks_crux_dev_v4.jsonl" /workspace/
$SCP -r "$DATA:/workspace/ckpt/gliner-r1/checkpoint-epoch-1" /workspace/ckpt/gliner-r1-e1
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
for M in "r2:laya-ml-r2:true" "r3e1:laya-ml-r3-e1:true" \
         "r4:laya-ml-r4:grep -q TRAIN-R4-DONE /workspace/train_r4.log" \
         "r4b:laya-ml-r4b:test -f /workspace/ckpt/laya-ml-r4b/.complete" \
         "r5:laya-ml-r5:test -f /workspace/ckpt/laya-ml-r5/.complete"; do
  TAG=${M%%:*}; REST=${M#*:}; DIR=${REST%%:*}; READY=${REST#*:}
  until $SSH "$READY"; do sleep 60; done
  $SCP -r "$DATA:/workspace/ckpt/$DIR" /workspace/ckpt/
  for T in /workspace/tasks_1500_v4.jsonl:v4 /workspace/tasks_crux_test_v4.jsonl:crux-v4 /workspace/tasks_crux_dev_v4.jsonl:dev-v4; do
    echo "== $TAG on 4090: ${T%%:*}"
    LAYA_MODEL_DIR=/workspace/ckpt/$DIR SPANS_MODEL=/workspace/ckpt/gliner-r1-e1 python bench/run.py --backend laya \
      --tasks "${T%%:*}" --tag "g4090-$TAG-${T#*:}" 2>&1 | grep -E '"(site_type_acc|field_acc|latency_ms_p50|latency_ms_p95|errors)"' | tr -d '\n '; echo
  done
  bash runpod/coverage_report.sh "laya-laya-g4090-$TAG"
  $SSH 'mkdir -p /workspace/scrape-ai/bench/results_4090'
  $SCP bench/results/laya-laya-g4090-$TAG-* "$DATA:/workspace/scrape-ai/bench/results_4090/"
  echo "BENCH-$TAG-DONE"
done
echo BENCH-QUEUE-DONE
