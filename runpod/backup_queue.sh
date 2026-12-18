#!/bin/bash
# Local: after the first backup batch, pull the Gemma baselines, then each new round as soon as the data pod has it,
# then re-check every folder byte for byte against the pod ("already complete" = verified). Log: $BACKUP_DEST/backup.log.
# Needs POD_HOST, POD_PORT and BACKUP_DEST (and RUNPOD_SSH_KEY when not the default), as backup_models2.sh.
set -u
cd "$(dirname "$0")/.."
: "${POD_HOST:?set POD_HOST to the data pod, root@<address>}" "${POD_PORT:?set POD_PORT to the data pod ssh port}"
LOG=${BACKUP_DEST:?set BACKUP_DEST to the local folder for the checkpoints}/backup.log
SSH="ssh -i ${RUNPOD_SSH_KEY:-$HOME/.ssh/runpod_ed25519} -p $POD_PORT -o StrictHostKeyChecking=no $POD_HOST"
until grep -q BACKUP-BATCH-DONE "$LOG"; do sleep 60; done
bash runpod/backup_models2.sh gemma-e2b-lora20k gemma-e2b-lora >> "$LOG" 2>&1
for M in "laya-ml-r4:grep -q TRAIN-R4-DONE /workspace/train_r4.log" "laya-ml-r4b:test -f /workspace/ckpt/laya-ml-r4b/.complete" \
         "laya-ml-r5a:test -f /workspace/ckpt/laya-ml-r5a/.complete" "laya-ml-r5b:test -f /workspace/ckpt/laya-ml-r5b/.complete"; do
  DIR=${M%%:*}; READY=${M#*:}
  for i in $(seq 1 480); do MSYS_NO_PATHCONV=1 $SSH "$READY" 2>/dev/null && break; sleep 30; done
  bash runpod/backup_models2.sh "$DIR" >> "$LOG" 2>&1
done
echo "== verification pass" >> "$LOG"
bash runpod/backup_models2.sh laya-ml-r1 laya-ml-r2-e1 laya-ml-r2 laya-ml-r3-e1 gliner-r1/checkpoint-epoch-1 \
  gemma-e2b-lora20k gemma-e2b-lora laya-ml-r4 laya-ml-r4b laya-ml-r5a laya-ml-r5b >> "$LOG" 2>&1
echo BACKUPS-ALL-DONE >> "$LOG"
