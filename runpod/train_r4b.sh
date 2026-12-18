#!/bin/bash
# H100: round 4b = from round 2, two epochs over ALL rows (round 3's 166k + the second crawl's 54k real-traffic rows)
# under one learning-rate schedule. The other curriculum next to round 4 (round-3 epoch 1 + one epoch of half replay);
# the dev split picks the better one. Ships the checkpoint to the data pod (the hub) with a .complete marker.
set -e
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
SCP="scp -q -o StrictHostKeyChecking=no -P $PORT"
until grep -q 'SETUP-EXIT=0' /workspace/setup.log 2>/dev/null; do
  grep -qE 'SETUP-EXIT=[1-9]' /workspace/setup.log 2>/dev/null && { echo "SETUP FAILED"; exit 1; }
  sleep 20
done
mkdir -p /workspace/train /workspace/ckpt
$SCP "$DATA:/workspace/train_r3/train.clean.jsonl" "$DATA:/workspace/train_r4_crux3.jsonl" "$DATA:/workspace/train_r3/test.jsonl" /workspace/train/
$SCP -r "$DATA:/workspace/ckpt/laya-ml-r2" /workspace/ckpt/
cat /workspace/train/train.clean.jsonl /workspace/train/train_r4_crux3.jsonl > /workspace/train/all.jsonl
echo "round-4b rows: $(wc -l < /workspace/train/all.jsonl)"
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
python -u runpod/finetune_laya.py --train /workspace/train/all.jsonl --test /workspace/train/test.jsonl \
  --base /workspace/ckpt/laya-ml-r2 --out /workspace/ckpt/laya-ml-r4b --epochs 2 --micro-batch 32 --grad-accum 2
$SCP -r /workspace/ckpt/laya-ml-r4b "$DATA:/workspace/ckpt/"
ssh -o StrictHostKeyChecking=no -p $PORT "$DATA" 'touch /workspace/ckpt/laya-ml-r4b/.complete'
echo TRAIN-R4B-DONE
