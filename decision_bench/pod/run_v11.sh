#!/usr/bin/env bash
# run_v11.sh <seed>: one full training of the product model candidate of round v11, the recipe the 14 Dec comparison
# found (<run folder>/training/2026-12-bakeoff/REPORT.md): plain mmBERT-base with a new decision head, 1,024 tokens
# with 512 for the options in training and in answering, the labels of round v10 with the page-data policy
# (decision_bench/relabel_pagedata.py), all rows, three passes as the v10 final model. The weights are kept.
set -o pipefail
SEED=${1:?seed}
J=/workspace/job-bake
cd $J && . /workspace/venv/bin/activate
mkdir -p out logs
export HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
name=v11-s$SEED
echo "$(date -u +%H:%M:%S) start $name"
if python -u bake_laya.py --arm $name --base hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82 \
    --train $J/train_all_pd.jsonl --eval $J/eval_rows.jsonl --out $J/out --epochs 3 --micro-batch 8 --grad-accum 8 \
    --max-len 1024 --head-max-len 512 --eval-max-len 1024 --set gradient_checkpointing=0 --seed $SEED --keep > logs/$name.log 2>&1; then
  echo "$(date -u +%H:%M:%S) $(tail -n 1 logs/$name.log)"
else
  echo "$(date -u +%H:%M:%S) ARM-FAILED $name: $(tail -c 700 logs/$name.log | tr '\r' '\n' | tail -n 4 | tr '\n' ' ')"
fi
echo "$(date -u +%H:%M:%S) ALL-ARMS-DONE"
