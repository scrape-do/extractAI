#!/usr/bin/env bash
# Rented machine for the Laya update test (15 Dec 2026): as decision_bench/pod/setup.sh, with Laya 0.6.0 in place of
# 0.4.14. The two wheels that are new (laya 0.6.0 and vegaml 0.20.8, which Laya needs since 0.5.7) are downloaded
# first and checked against the sha256 the package registry lists for them; nothing is installed if a check fails.
set -euo pipefail
cd /workspace
command -v uv >/dev/null || pip install -q uv
export HF_XET_HIGH_PERFORMANCE=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300
mkdir -p wheels   # the image's own pip fetches the two wheels (a uv venv has no pip); they are checked before any install
for i in 1 2 3 4; do pip download -q --no-deps -d wheels "laya==0.6.0" "vegaml==0.20.8" && break
  echo "wheel download failed (try $i)"; sleep 15; [ $i = 4 ] && exit 1; done
[ -d venv ] || uv venv -q venv --python 3.11
. venv/bin/activate
for i in 1 2 3 4; do uv pip install -q --reinstall-package torch "torch==2.14.1" --index-url https://download.pytorch.org/whl/cu126 && break
  echo "torch download failed (try $i)"; sleep 15; [ $i = 4 ] && exit 1; done
echo "0ecfd1cd273f2bb7945d806f8a66c48623ca68270d433b07f0677b83697d480c  wheels/laya-0.6.0-py3-none-any.whl" | sha256sum -c - || { echo "CHECKSUM-FAILED laya"; exit 1; }
echo "05a7a04886a4aaf98955091fe0e005cfa506ba74f37596a5704045f2f2ab3c30  wheels/vegaml-0.20.8-py3-none-any.whl" | sha256sum -c - || { echo "CHECKSUM-FAILED vegaml"; exit 1; }
for i in 1 2 3 4; do uv pip install -q "wheels/laya-0.6.0-py3-none-any.whl[serve]" wheels/vegaml-0.20.8-py3-none-any.whl "transformers==5.24.1" huggingface_hub && break
  echo "package download failed (try $i)"; sleep 15; [ $i = 4 ] && exit 1; done
python -c "import torch, laya, transformers, importlib.metadata as m; print('laya', m.version('laya'), 'vegaml', m.version('vegaml'), 'transformers', transformers.__version__, 'torch', torch.__version__, 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0))"
uv pip freeze > /workspace/job-bake/freeze.txt
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
echo SETUP-OK
