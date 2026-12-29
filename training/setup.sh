#!/usr/bin/env bash
# Makes a computer with an NVIDIA card (Ubuntu) ready for training/train_own.py: Python, PyTorch and Laya in the folder .venv of
# this clone, in the versions extractAI's own models were trained with. Nothing outside the clone changes, except uv when it is missing.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v nvidia-smi >/dev/null || { echo "No NVIDIA card found here. Rent a machine with one, 8 GB are enough."; exit 1; }
export PATH="$HOME/.local/bin:$PATH" UV_HTTP_TIMEOUT=300
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
[ -d .venv ] || uv venv -q .venv --python 3.11
again() { for i in 1 2 3; do "$@" && return 0; echo "The download failed, trying again."; sleep 10; done; return 1; }
again uv pip install -q --python .venv/bin/python "torch==2.14.1" --index-url https://download.pytorch.org/whl/cu126
again uv pip install -q --python .venv/bin/python "laya[serve]==0.4.14" "transformers==5.24.1" "lxml==6.1.3" "lxml_html_clean==0.4.5"
.venv/bin/python -c "import laya.train, torch; assert torch.cuda.is_available(), 'PyTorch does not see the card: update its driver'; print('Ready:', torch.cuda.get_device_name(0))"
