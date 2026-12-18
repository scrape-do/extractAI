#!/bin/bash
# Round-3 Laya training on the data pod's A40, continuing from round 2. One epoch per run (as round 2 did) so epoch 1
# can be benchmarked on the llm pod while epoch 2 trains. Pages whose old type label the corrected rule overturned
# (bench/type_diff.py) lose all their rows first: they would teach the wrong type.
set -e
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
python ai/filter_rows.py --rows /workspace/train_r3/train.jsonl \
  --drop /workspace/type_diff_wdc.jsonl,/workspace/type_diff_crux.jsonl --out /workspace/train_r3/train.clean.jsonl
python -u runpod/finetune_laya.py --train /workspace/train_r3/train.clean.jsonl --test /workspace/train_r3/test.jsonl \
  --base /workspace/ckpt/laya-ml-r2 --out /workspace/ckpt/laya-ml-r3-e1 --epochs 1
echo EPOCH1-DONE
python -u runpod/finetune_laya.py --train /workspace/train_r3/train.clean.jsonl --test /workspace/train_r3/test.jsonl \
  --base /workspace/ckpt/laya-ml-r3-e1 --out /workspace/ckpt/laya-ml-r3 --epochs 1
echo TRAIN-R3-DONE
