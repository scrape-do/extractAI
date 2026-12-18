#!/usr/bin/env bash
# Rented machine only. Everything for one labelling machine, started once and left running:
#   installs (vLLM, Playwright), the renderer (starts at once, it needs no model), the model server, the label client.
# Progress: /workspace/vt/run.log (one line per stage), render.log, serve.log, label.log; status.sh prints a summary.
#   nohup bash /workspace/vt/run_all.sh <render workers> > /workspace/vt/run_all.out 2>&1 &
set -u
W=${1:-20}
C=${2:-24}   # requests the label client keeps open at once (24 = as measured on the design sets; answers do not depend on it)
cd /workspace/vt
log() { echo "$(date '+%H:%M:%S') $*" >> /workspace/vt/run.log; }
log "start, $W render workers"
command -v uv >/dev/null || pip install -q uv
(bash setup_vlm.sh > setup_vlm.log 2>&1; log "vllm setup exit $?") &
(bash setup_render.sh > setup_render.log 2>&1; log "render setup exit $?") &
wait
grep -q "^SETUP-OK" setup_vlm.log || { log "RUN-FAILED: vllm setup: $(tail -n 2 setup_vlm.log | tr '\n' ' ' | cut -c1-300)"; exit 1; }
grep -q "^RENDER-SETUP-OK" setup_render.log || { log "RUN-FAILED: render setup: $(tail -n 3 setup_render.log | tr '\n' ' ' | cut -c1-300)"; exit 1; }
( . /workspace/venv-render/bin/activate; setsid nohup python -u render_pages.py --root /workspace/vt --workers $W > render.log 2>&1 < /dev/null & )
log "renderer started"
bash serve.sh Qwen/Qwen3.5-27B 32 > serve.log 2>&1
grep -q "SERVE-OK" serve.log || { log "RUN-FAILED: model server: $(tail -n 1 serve.log | cut -c1-400)"; exit 1; }
log "model server ready"
( . /workspace/venv-vlm/bin/activate; setsid nohup python -u label_pages.py --root /workspace/vt --model Qwen/Qwen3.5-27B --concurrency $C > label.log 2>&1 < /dev/null & )
log "RUN-STARTED: label client running"
