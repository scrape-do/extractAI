#!/bin/bash
# Pull every fine-tuned checkpoint from the data pod (/workspace/ckpt/<round>) to a local folder, one folder per round,
# capped at ~2 MB/s so the home connection stays usable. Skips folders already complete (same byte count as the pod).
#   POD_HOST=root@<pod address> POD_PORT=<ssh port> BACKUP_DEST=<local folder> \
#     bash runpod/backup_models2.sh laya-ml-r1 laya-ml-r2-e1 laya-ml-r2 laya-ml-r3-e1 gliner-r1/checkpoint-epoch-1 ...
# The pod's address and ssh port: `node runpod/pod.mjs ssh <name>`. RUNPOD_SSH_KEY as in pod.mjs.
set -u
DEST=${BACKUP_DEST:?set BACKUP_DEST to the local folder for the checkpoints}
KEY=${RUNPOD_SSH_KEY:-$HOME/.ssh/runpod_ed25519}
DATA=${POD_HOST:?set POD_HOST to the data pod, root@<address>}
PORT=${POD_PORT:?set POD_PORT to the data pod ssh port}
mkdir -p "$DEST"
for NAME in "$@"; do
  SRC="/workspace/ckpt/$NAME"
  OUT="$DEST/$(echo "$NAME" | tr '/' '_')"
  # file bytes only, the same way on both sides (Linux and Windows count folder entries differently)
  # exact integers: awk's plain print turns sums above 2^31 into 1.02411e+10, which hides small differences
  REMOTE=$(MSYS_NO_PATHCONV=1 ssh -i $KEY -p $PORT -o StrictHostKeyChecking=no $DATA "find $SRC -type f -printf '%s\n' | awk '{s+=\$1} END {printf \"%.0f\", s}'" 2>/dev/null)
  LOCAL=$(find "$OUT" -type f -printf '%s\n' 2>/dev/null | awk '{s+=$1} END {printf "%.0f", s}')
  if [ -n "$REMOTE" ] && [ "$REMOTE" = "${LOCAL:-0}" ]; then echo "$(date +%H:%M) $NAME already complete"; continue; fi
  rm -rf "$OUT.part"; mkdir -p "$OUT.part"
  echo "$(date +%H:%M) $NAME: $REMOTE bytes"
  if (cd "$OUT.part" && MSYS_NO_PATHCONV=1 scp -r -q -l 16000 -i $KEY -P $PORT -o StrictHostKeyChecking=no "$DATA:$SRC/." .); then
    rm -rf "$OUT"; mv "$OUT.part" "$OUT"; echo "$(date +%H:%M) $NAME done ($(du -sh "$OUT" | cut -f1))"
  else
    echo "$(date +%H:%M) $NAME FAILED (partial left in $OUT.part)"
  fi
done
echo BACKUP-BATCH-DONE
