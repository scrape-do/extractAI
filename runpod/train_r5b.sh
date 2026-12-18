#!/bin/bash
# H100 round 5b: from round 4b, one epoch over every row we have: round 3's, the second crawl's and the third crawl's
# real-traffic rows (new pages counted twice, like the others). At 125 questions/s it ends with round 5a on the data pod.
set -e
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
SCP="scp -q -o StrictHostKeyChecking=no -P $PORT"
SSH="ssh -o StrictHostKeyChecking=no -p $PORT $DATA"
until grep -q TRAIN-R4B-DONE /workspace/train_r4b.log; do
  grep -q Traceback /workspace/train_r4b.log && { echo "R4B FAILED"; exit 1; }
  sleep 60
done
until $SSH 'test -s /workspace/train_r5_crux4.jsonl'; do sleep 60; done
$SCP "$DATA:/workspace/train_r5_crux4.jsonl" /workspace/train/
cat /workspace/train/all.jsonl /workspace/train/train_r5_crux4.jsonl > /workspace/train/all_r5.jsonl
echo "round-5b rows: $(wc -l < /workspace/train/all_r5.jsonl)"
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
python -u runpod/finetune_laya.py --train /workspace/train/all_r5.jsonl --test /workspace/train/test.jsonl \
  --base /workspace/ckpt/laya-ml-r4b --out /workspace/ckpt/laya-ml-r5b --epochs 1 --micro-batch 32 --grad-accum 2
$SCP -r /workspace/ckpt/laya-ml-r5b "$DATA:/workspace/ckpt/"
$SSH 'touch /workspace/ckpt/laya-ml-r5b/.complete'
echo TRAIN-R5B-DONE
