#!/usr/bin/env bash
# Pod setup. Usage on the pod:  bash /workspace/scrape-ai/runpod/setup.sh laya|llm
#   laya : Laya + GLiNER2 + corpus tools (venv /workspace/venv-laya)
#   llm  : vLLM for the generative models          (venv /workspace/venv-llm)
set -euo pipefail
MODE=${1:-laya}
cd /workspace
command -v uv >/dev/null || pip install -q uv
export HF_XET_HIGH_PERFORMANCE=1 UV_LINK_MODE=copy
if [ "$MODE" = laya ]; then
  [ -d venv-laya ] || uv venv -q venv-laya --python 3.11
  . venv-laya/bin/activate
  # torch build must match the pod driver (CUDA 12.8 on RunPod hosts today): 2.14.1+cu126 runs on it
  uv pip install -q --reinstall-package torch "torch==2.14.1" --index-url https://download.pytorch.org/whl/cu126
  uv pip install -q "laya[serve]" lxml aiohttp "gliner2[local]" protobuf sentencepiece huggingface_hub recipe-scrapers "trafilatura>=1.8" htmldate newspaper4k beautifulsoup4
  python -c "import torch,laya; print('laya', laya.__version__ if hasattr(laya,'__version__') else '', 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0))"
else
  [ -d venv-llm ] || uv venv -q venv-llm --python 3.11
  . venv-llm/bin/activate
  # vllm pins its own torch: install nothing else that pulls torch into this venv
  uv pip install -q vllm lxml aiohttp huggingface_hub --torch-backend=auto  # torch build chosen for the pod driver
  python -c "import vllm, torch; print('vllm', vllm.__version__, 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0))"
fi
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
