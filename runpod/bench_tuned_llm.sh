#!/usr/bin/env bash
# Serve a merged fine-tuned model with vLLM and run the same two benchmark passes as the screening, on one or more
# test sets, then stop the server so the GPU is free for the next job.
#   bash runpod/bench_tuned_llm.sh /workspace/ckpt/gemma-e2b-lora gemma-e2b-lora [tasks.jsonl:tag,...] [gpu_price]
# Env: CONC (throughput concurrency, 32), MAXSEQS (vLLM batch, 64), LATN (latency-pass pages, 300): a 12B model at 32
# parallel requests killed its engine, so big models run at lower settings.
set -u
MODEL_DIR=$1; NAME=$2; SETS=${3:-bench/tasks/tasks_1500_v2.jsonl:v2}; PRICE=${4:-0.53}
CONC=${CONC:-32}; MAXSEQS=${MAXSEQS:-64}; LATN=${LATN:-300}
cd /workspace/scrape-ai
. /workspace/venv-llm/bin/activate
export VLLM_USE_FLASHINFER_SAMPLER=0 VLLM_ATTENTION_BACKEND=FLASH_ATTN
setsid nohup vllm serve "$MODEL_DIR" --served-model-name "$NAME" --max-model-len 8192 --max-num-seqs "$MAXSEQS" --enable-prefix-caching \
    --gpu-memory-utilization 0.90 --trust-remote-code --port 8000 > "/workspace/vllm-${NAME////_}.log" 2>&1 < /dev/null &
SERVER=$!  # a session leader (setsid): its process group is the server and its workers
stop_server() { kill -- -"$SERVER" 2>/dev/null || kill "$SERVER" 2>/dev/null; }
trap stop_server EXIT
for i in $(seq 1 90); do curl -s -m 2 localhost:8000/v1/models | grep -q '"id"' && break; sleep 10; done
curl -s -m 2 localhost:8000/v1/models | grep -q '"id"' || { echo "FAILED to start: $(tail -n 3 "/workspace/vllm-${NAME////_}.log")"; exit 1; }
echo "ready $(date +%H:%M)"
for ENTRY in ${SETS//,/ }; do
  TASKS=${ENTRY%%:*}; TAG=${ENTRY#*:}
  echo "== $TASKS ($TAG)"
  python bench/run.py --backend llm --model "$NAME" --tasks "$TASKS" --limit "$LATN" --concurrency 1 --gpu-price "$PRICE" --tag "latency-$TAG" 2>&1 | grep -E '"(site_type_acc|field_acc|latency_ms_p50|latency_ms_p95|errors)"' | tr -d '\n '; echo
  python bench/run.py --backend llm --model "$NAME" --tasks "$TASKS" --concurrency "$CONC" --gpu-price "$PRICE" --tag "$TAG" 2>&1 | grep -E '"(site_type_acc|field_acc|field_coverage|throughput_pages_s|usd_per_1k_pages|errors)"' | tr -d '\n '; echo
done
echo "done $(date +%H:%M)"
