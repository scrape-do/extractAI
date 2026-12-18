#!/bin/bash
# llm pod, after the round-3 rows and the Gemma 20k LoRA: benchmark that LoRA on both v4 test sets (vLLM), then
# Laya round 2 with tonight's finders (same model, new candidates) to separate finder gains from training gains.
set -u
until grep -q 'merged model saved' /workspace/lora_e2b_20k.log && grep -q ROWS-R3-DONE /workspace/rows_r3.log; do
  grep -q Traceback /workspace/lora_e2b_20k.log && { echo "LORA FAILED"; break; }
  sleep 30
done
sleep 30  # the rows workers release the GPU
cd /workspace/scrape-ai
if grep -q 'merged model saved' /workspace/lora_e2b_20k.log; then
  bash runpod/bench_tuned_llm.sh /workspace/ckpt/gemma-e2b-lora20k gemma-e2b-lora20k \
    "/workspace/tasks_1500_v4.jsonl:v4,/workspace/tasks_crux_test_v4.jsonl:crux-v4" 0.53
  echo GEMMA20K-DONE
fi
. ../venv-laya/bin/activate
for T in /workspace/tasks_1500_v4.jsonl:r2new-v4 /workspace/tasks_crux_test_v4.jsonl:r2new-crux-v4; do
  echo "== laya r2, new finders: ${T%%:*}"
  LAYA_MODEL_DIR=/workspace/ckpt/laya-ml-r2 SPANS_MODEL=/workspace/ckpt/gliner-r1-e1 python bench/run.py --backend laya \
    --tasks "${T%%:*}" --tag "${T#*:}" 2>&1 | grep -E '"(site_type_acc|field_acc|latency_ms_p50|latency_ms_p95|errors)"' | tr -d '\n '; echo
done
echo R2NEW-DONE
