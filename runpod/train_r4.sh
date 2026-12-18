#!/bin/bash
# Round 4 on the data pod: once round-3 epoch 1 is saved and the second crawl's rows have arrived, stop round 3's
# automatic second epoch and train one epoch from round-3 epoch 1 instead, on all the new real-traffic rows (already
# counted twice) plus a random half of round 3's rows as replay (so epoch 1's knowledge is kept). ~2.8 h, not 4.5.
set -e
until [ -s /workspace/train_r4_crux3.jsonl ] && grep -q EPOCH1-DONE /workspace/train_r3.log; do sleep 60; done
P=$(pgrep -f '/workspace/train_r3.sh' | head -1 || true)
if [ -n "$P" ]; then
  kill -- -"$(ps -o pgid= -p "$P" | tr -d ' ')" 2>/dev/null || true  # train_r3.sh and its epoch-2 python, one group
  sleep 10
fi
echo "round-3 epoch 2 stopped; round 4 replaces it"
mkdir -p /workspace/train_r4
python3 - <<'EOF'
import random
rows = open("/workspace/train_r3/train.clean.jsonl", encoding="utf-8").readlines()
random.Random(4).shuffle(rows)
keep = rows[: len(rows) // 2]
new = open("/workspace/train_r4_crux3.jsonl", encoding="utf-8").readlines()
with open("/workspace/train_r4/train.jsonl", "w", encoding="utf-8") as f:
    f.writelines(keep + new)
print(f"round-4 rows: {len(keep)} replayed from round 3 + {len(new)} new real-traffic = {len(keep) + len(new)}")
EOF
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
python -u runpod/finetune_laya.py --train /workspace/train_r4/train.jsonl --test /workspace/train_r3/test.jsonl \
  --base /workspace/ckpt/laya-ml-r3-e1 --out /workspace/ckpt/laya-ml-r4 --epochs 1
echo TRAIN-R4-DONE
