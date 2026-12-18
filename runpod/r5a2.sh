#!/bin/bash
# Data pod, round 5a (second form). Round 4 (round-3 epoch 1 + one more epoch at Laya's default rates) did not beat
# round-3 epoch 1, so 5a now starts from the best checkpoint (round-3 epoch 1) with gentler rates (encoder 1e-5, head 5e-5)
# on both new crawls' real-traffic rows plus a small replay of round 3's rows (~110k rows, ends with round 5b).
set -e
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
python3 - <<'EOF'
import random
new = open("/workspace/train_r5_crux4.jsonl", encoding="utf-8").readlines() + open("/workspace/train_r4_crux3.jsonl", encoding="utf-8").readlines()
old = open("/workspace/train_r3/train.clean.jsonl", encoding="utf-8").readlines()
random.Random(52).shuffle(old)
keep = old[:10000]
with open("/workspace/train_r5/train_r5a.jsonl", "w", encoding="utf-8") as f:
    f.writelines(keep + new)
print(f"round-5a rows: {len(new)} real-traffic (crawls 2 and 3) + {len(keep)} replayed = {len(new) + len(keep)}")
EOF
rm -rf /workspace/ckpt/laya-ml-r5a
python -u runpod/finetune_laya.py --train /workspace/train_r5/train_r5a.jsonl --test /workspace/train_r3/test.jsonl \
  --base /workspace/ckpt/laya-ml-r3-e1 --out /workspace/ckpt/laya-ml-r5a --epochs 1 --encoder-lr 1e-5 --head-lr 5e-5
touch /workspace/ckpt/laya-ml-r5a/.complete
echo TRAIN-R5A-DONE
