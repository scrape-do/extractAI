#!/usr/bin/env bash
# Screen generative models one at a time behind vLLM, same tasks + scoring as Laya.
#   bash runpod/screen_llms.sh [tasks.jsonl] [gpu_price]
# Per model: latency run (1 request at a time, first 300 tasks) + throughput/accuracy run (32 concurrent, all tasks).
# Results: bench/results/llm-<model>[-latency].json ; log: /workspace/screen.log
set -u
TASKS=${1:-bench/tasks/tasks_1500.jsonl}
PRICE=${2:-0.49}
MODELS=${MODELS:-"Qwen/Qwen3.5-2B Qwen/Qwen3.5-4B numind/NuExtract3 google/gemma-4-E2B-it google/gemma-4-E4B-it LiquidAI/LFM2-1.2B-Extract inference-net/Schematron-3B numind/NuExtract-2.0-2B mistralai/Ministral-3-3B-Instruct-2512 Qwen/Qwen3.5-9B google/gemma-4-12B-it"}
cd /workspace/scrape-ai
. /workspace/venv-llm/bin/activate
export HF_XET_HIGH_PERFORMANCE=1
# no JIT kernel builds: the image CUDA toolkit is older than the torch build (flashinfer ninja build fails)
export VLLM_USE_FLASHINFER_SAMPLER=0 VLLM_ATTENTION_BACKEND=FLASH_ATTN
for M in $MODELS; do
  echo "=== $M $(date +%H:%M)"
  pkill -f "[v]llm serve" ; sleep 3
  setsid nohup vllm serve "$M" --max-model-len 8192 --max-num-seqs 64 --enable-prefix-caching --gpu-memory-utilization 0.90 \
      --trust-remote-code --port 8000 > "/workspace/vllm-$(basename $M).log" 2>&1 &
  ok=0
  for i in $(seq 1 120); do   # up to 20 min for download + load
    curl -s -m 2 localhost:8000/v1/models | grep -q '"id"' && { ok=1; break; }
    pgrep -f "[v]llm serve" >/dev/null || break
    sleep 10
  done
  if [ $ok = 0 ]; then echo "    FAILED to start (see vllm-$(basename $M).log): $(tail -n 2 /workspace/vllm-$(basename $M).log | tr '\n' ' ' | cut -c1-300)"; continue; fi
  echo "    ready $(date +%H:%M)"
  python bench/run.py --backend llm --model "$M" --tasks "$TASKS" --limit 300 --concurrency 1 --gpu-price "$PRICE" --tag latency 2>&1 | grep -E '"(site_type_acc|field_acc|latency_ms_p50|latency_ms_p95|errors)"' | tr -d '\n '; echo
  python bench/run.py --backend llm --model "$M" --tasks "$TASKS" --concurrency 32 --gpu-price "$PRICE" 2>&1 | grep -E '"(site_type_acc|field_acc|field_coverage|throughput_pages_s|usd_per_1k_pages|gpu_peak_mib|errors)"' | tr -d '\n '; echo
  # free this model's download before the next one: 11 models x ~10 GB filled a 150 GB disk on 2026-10-07
  pkill -f "[v]llm serve"; sleep 3
  python -c "from huggingface_hub import scan_cache_dir as s; i=s(); h=[r.commit_hash for repo in i.repos if repo.repo_id=='$M' for r in repo.revisions]; h and i.delete_revisions(*h).execute()" 2>/dev/null
  echo "    cache freed: $(df -h / | tail -n 1 | awk '{print $4}') free"
done
pkill -f "[v]llm serve"
echo "=== done $(date +%H:%M)"
