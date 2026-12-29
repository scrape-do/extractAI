#!/usr/bin/env bash
# serve.sh <hf model id> [max seqs]: stop any running vLLM, serve this model on port 8000, wait until it answers.
# No remote code is trusted (the model must be one vLLM supports natively). Log: /workspace/vllm-<model>.log
set -u
M=$1; SEQS=${2:-32}
cd /workspace
. venv-vlm/bin/activate
export HF_XET_HIGH_PERFORMANCE=1
# no kernel builds at start: the image's CUDA toolkit is older than the torch build, FlashInfer's ninja build fails
export VLLM_USE_FLASHINFER_SAMPLER=0
me=$$
for pid in $(pgrep -f "vllm serve"); do [ "$pid" = "$me" ] || kill $pid 2>/dev/null; done
sleep 4
LOG=/workspace/vllm-$(basename $M).log
setsid nohup vllm serve "$M" --port 8000 --max-model-len 32768 --max-num-seqs $SEQS --gpu-memory-utilization 0.92 \
  --gdn-prefill-backend triton --reasoning-parser qwen3 --limit-mm-per-prompt '{"image": 2, "video": 0}' > "$LOG" 2>&1 < /dev/null &
ok=0
for i in $(seq 1 180); do   # up to 30 min for download + load
  curl -s -m 3 localhost:8000/v1/models | grep -q '"id"' && { ok=1; break; }
  pgrep -f "vllm serve" > /dev/null || break
  sleep 10
done
if [ $ok = 1 ]; then echo "SERVE-OK $M after $((i * 10)) s"; nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader
else echo "SERVE-FAILED $M: $(tail -n 6 "$LOG" | tr '\n' ' ' | cut -c1-900)"; fi
