#!/usr/bin/env bash
# run_v13.sh <seed> [train file]: one full training of the product model candidate of round v13. The recipe of rounds
# v11 and v12 unchanged (plain mmBERT-base with a new decision head, 1,024 tokens with 512 for the options in training
# and in answering, all rows, three passes). Labels: those of round v12 (decision_bench/relabel_reviews.py, rules
# badge and data) with two more rules of the same script for the rating and the review count: repeat (a figure that
# sits on several of a shop's product pages is the shop's) and counter (a 0 on a cart or wishlist counter is no review
# count). Same seed as its v12 twin, so the two differ in those 1,188 labels only. The weights are kept.
set -o pipefail
SEED=${1:?seed}; TRAIN=${2:-train_all_pd_rv2.jsonl}
J=/workspace/job-bake
cd $J && . /workspace/venv/bin/activate
mkdir -p out logs
export HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
name=v13-s$SEED
echo "$(date -u +%H:%M:%S) start $name"
if python -u bake_laya.py --arm $name --base hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82 \
    --train $J/$TRAIN --eval $J/eval_rows.jsonl --out $J/out --epochs 3 --micro-batch 8 --grad-accum 8 \
    --max-len 1024 --head-max-len 512 --eval-max-len 1024 --set gradient_checkpointing=0 --seed $SEED --keep > logs/$name.log 2>&1; then
  echo "$(date -u +%H:%M:%S) $(tail -n 1 logs/$name.log)"
else
  echo "$(date -u +%H:%M:%S) ARM-FAILED $name: $(tail -c 700 logs/$name.log | tr '\r' '\n' | tail -n 4 | tr '\n' ' ')"
fi
echo "$(date -u +%H:%M:%S) ALL-ARMS-DONE"
