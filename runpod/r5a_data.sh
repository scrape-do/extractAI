#!/bin/bash
# Data pod, round 5a. When the third crawl lands: label it (CPU, while round 4 still trains). When round 4 is saved:
# build the new pages' rows on this GPU (span model epoch 1, pages counted twice), publish them for the H100
# (train_r5_crux4.jsonl, renamed into place so it appears complete or not at all), then train round 5a from round 4 on
# the new rows plus a random replay sample of all earlier rows, sized to end with the other machines (~100k rows).
set -e
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
HELD=/workspace/tasks_1500_v2.jsonl,/workspace/tasks_crux_test.jsonl,/workspace/tasks_crux_dev_full.jsonl
until grep -q CRAWL4-DONE /workspace/crawl4.log; do sleep 60; done
LABEL_WORKERS=6 CUDA_VISIBLE_DEVICES= SPANS=0 python -u ai/make_train.py --corpus /workspace/bigcorpus4 \
  --exclude-only "$HELD" --dump-tasks /workspace/tasks_r5_crux4.jsonl --out /workspace/train_r5
echo LABELLED
until grep -q TRAIN-R4-DONE /workspace/train_r4.log; do sleep 30; done
SPANS_MODEL=/workspace/ckpt/gliner-r1/checkpoint-epoch-1 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True python -u ai/make_train.py \
  --tasks /workspace/tasks_r5_crux4.jsonl,/workspace/tasks_r5_crux4.jsonl --exclude-only "$HELD" --out /workspace/train_r5 --workers 8
cp /workspace/train_r5/train.jsonl /workspace/train_r5_crux4.part && mv /workspace/train_r5_crux4.part /workspace/train_r5_crux4.jsonl
echo "R5-ROWS-READY $(wc -l < /workspace/train_r5_crux4.jsonl) rows"
python3 - <<'EOF'
import random
new = open("/workspace/train_r5_crux4.jsonl", encoding="utf-8").readlines()
old = open("/workspace/train_r3/train.clean.jsonl", encoding="utf-8").readlines() + open("/workspace/train_r4_crux3.jsonl", encoding="utf-8").readlines()
random.Random(5).shuffle(old)
keep = old[: max(0, 100000 - len(new))]
with open("/workspace/train_r5/train_r5a.jsonl", "w", encoding="utf-8") as f:
    f.writelines(keep + new)
print(f"round-5a rows: {len(new)} new real-traffic + {len(keep)} replayed = {len(new) + len(keep)}")
EOF
python -u runpod/finetune_laya.py --train /workspace/train_r5/train_r5a.jsonl --test /workspace/train_r3/test.jsonl \
  --base /workspace/ckpt/laya-ml-r4 --out /workspace/ckpt/laya-ml-r5a --epochs 1
touch /workspace/ckpt/laya-ml-r5a/.complete
echo TRAIN-R5A-DONE
