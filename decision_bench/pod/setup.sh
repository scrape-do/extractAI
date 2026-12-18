#!/usr/bin/env bash
# Rented machine for the base-model comparison: the same torch build as the training pods, Laya as the final model was
# trained with it (0.4.14), and a transformers release that is at least two weeks old and knows every arm's model type.
set -euo pipefail
cd /workspace
command -v uv >/dev/null || pip install -q uv
export HF_XET_HIGH_PERFORMANCE=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300
[ -d venv ] || uv venv -q venv --python 3.11
. venv/bin/activate
for i in 1 2 3 4; do uv pip install -q --reinstall-package torch "torch==2.14.1" --index-url https://download.pytorch.org/whl/cu126 && break
  echo "torch download failed (try $i)"; sleep 15; [ $i = 4 ] && exit 1; done
for i in 1 2 3 4; do uv pip install -q "laya[serve]==0.4.14" "transformers==5.24.1" huggingface_hub && break
  echo "package download failed (try $i)"; sleep 15; [ $i = 4 ] && exit 1; done
python -c "import torch, laya, transformers, importlib.metadata as m; print('laya', m.version('laya'), 'transformers', transformers.__version__, 'torch', torch.__version__, 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0))"
uv pip freeze > /workspace/job-bake/freeze.txt
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
echo SETUP-OK
