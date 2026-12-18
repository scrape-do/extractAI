#!/usr/bin/env bash
# Rented machine only: vLLM for an open vision-language model (27 Nov 2026, labeller measurement on the design sets).
# Pinned: vllm 0.33.0 from PyPI (released 2 Nov 2026, no advisory in OSV on 27 Nov); it brings its own torch build.
set -euo pipefail
cd /workspace
command -v uv >/dev/null || pip install -q uv
export HF_XET_HIGH_PERFORMANCE=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300
[ -d venv-vlm ] || uv venv -q venv-vlm --python 3.11
. venv-vlm/bin/activate
for i in 1 2 3; do uv pip install -q "vllm==0.33.0" --torch-backend=auto && break; echo "vllm download failed (try $i)"; sleep 15; [ $i = 3 ] && exit 1; done
python -c "import vllm, torch; print('vllm', vllm.__version__, 'torch', torch.__version__, 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0))"
uv pip freeze > /workspace/vlm_freeze.txt
wc -l /workspace/vlm_freeze.txt
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
df -h /workspace | tail -1
echo SETUP-OK
