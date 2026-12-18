#!/usr/bin/env bash
# run_full.sh <arm name> <seed> <train file>: one full training with the recipe of rounds v11 to v14 (plain mmBERT-base
# with a new decision head, 1,024 tokens with 512 for the options in training and in answering, all rows, three
# passes), answering the job folder's eval_rows.jsonl. The weights are kept. What a round changes is its train file
# (and, for a round that changes the questions, the eval rows staged beside it); the round's PREREG.md says what.
set -o pipefail
name=${1:?arm name}; SEED=${2:?seed}; TRAIN=${3:?train file}
J=/workspace/job-bake
cd $J && . /workspace/venv/bin/activate
mkdir -p out logs
export HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
echo "$(date -u +%H:%M:%S) start $name"
if python -u bake_laya.py --arm $name --base hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82 \
    --train $J/$TRAIN --eval $J/eval_rows.jsonl --out $J/out --epochs 3 --micro-batch 8 --grad-accum 8 \
    --max-len 1024 --head-max-len 512 --eval-max-len 1024 --set gradient_checkpointing=0 --seed $SEED --keep > logs/$name.log 2>&1; then
  echo "$(date -u +%H:%M:%S) $(tail -n 1 logs/$name.log)"
else
  echo "$(date -u +%H:%M:%S) ARM-FAILED $name: $(tail -c 700 logs/$name.log | tr '\r' '\n' | tail -n 4 | tr '\n' ' ')"
fi
echo "$(date -u +%H:%M:%S) ALL-ARMS-DONE"
