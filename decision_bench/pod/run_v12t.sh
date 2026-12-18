#!/usr/bin/env bash
# run_v12t.sh: the label test before round v12. Two arms on a quarter of the rows, each the twin of the 14 Dec arm
# mmbert-wide-pd (plain mmBERT-base, new decision head, 1,024 tokens with 512 for the options, page-data labels, two
# passes, seed 1, the same quarter of the rows, the same rented GPU class and packages). Only the labels of the rating
# and the review count differ (decision_bench/relabel_reviews.py):
#   mmbert-wide-pd-rv     both rules: a shop-wide review badge is not the product's figure; the page's own data wins a conflict
#   mmbert-wide-pd-badge  the badge rule alone
# The weights are not kept: the answers to the recorded questions are the result.
set -o pipefail
J=/workspace/job-bake
cd $J && . /workspace/venv/bin/activate
mkdir -p out logs
export HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
arm() {   # arm <name> <train file>
  name=$1; train=$2
  [ -s out/$name/report.json ] && { echo "have $name"; return 0; }
  echo "$(date -u +%H:%M:%S) start $name"
  if python -u bake_laya.py --arm $name --train $J/$train --eval $J/eval_rows.jsonl --out $J/out \
      --base hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82 --set gradient_checkpointing=0 \
      --micro-batch 8 --grad-accum 8 --max-len 1024 --head-max-len 512 --eval-max-len 1024 > logs/$name.log 2>&1; then
    echo "$(date -u +%H:%M:%S) $(tail -n 1 logs/$name.log)"
  else
    echo "$(date -u +%H:%M:%S) ARM-FAILED $name: $(tail -c 700 logs/$name.log | tr '\r' '\n' | tail -n 4 | tr '\n' ' ')"
  fi
}
arm mmbert-wide-pd-rv train_25_pd_rv.jsonl
arm mmbert-wide-pd-badge train_25_pd_badge.jsonl
echo "$(date -u +%H:%M:%S) ALL-ARMS-DONE"
