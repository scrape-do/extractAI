#!/bin/bash
# On the llm pod: wait for the round-3 rows, ship them (and the real-traffic type changes) to the data pod,
# then start round-3 training there (runpod/train_r3.sh, already copied to the data pod's /workspace).
set -e
until grep -q ROWS-R3-DONE /workspace/rows_r3.log; do sleep 20; done
DATA="${POD_HOST:?set POD_HOST to the data pod, root@<address>}"
PORT="${POD_PORT:?set POD_PORT to the data pod ssh port}"
scp -q -o StrictHostKeyChecking=no -P $PORT /workspace/train_r3/train.jsonl /workspace/train_r3/test.jsonl \
  /workspace/train_r3/stats.json "$DATA:/workspace/train_r3/"
scp -q -o StrictHostKeyChecking=no -P $PORT /workspace/type_diff_crux.jsonl "$DATA:/workspace/"
echo SHIPPED $(wc -l < /workspace/train_r3/train.jsonl) rows
ssh -o StrictHostKeyChecking=no -p $PORT "$DATA" \
  'chmod +x /workspace/train_r3.sh && (setsid nohup /workspace/train_r3.sh > /workspace/train_r3.log 2>&1 &) && echo TRAINING-STARTED'
echo HANDOFF-DONE
