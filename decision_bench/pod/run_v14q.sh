#!/usr/bin/env bash
# run_v14q.sh: the early read for round v14. Two arms on the same quarter of the rows as the 14 Dec pilots (plain
# mmBERT-base, new decision head, 1,024 tokens with 512 for the options, two passes, seed 1, Laya 0.4.14):
#   q-rv2    the labels of round v13 (the four rules)
#   q-look   the same rows with the labeller's second look at the reviews (decision_bench/relabel_look.py)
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
arm ${1:?arm name} ${2:?train file}
echo "$(date -u +%H:%M:%S) ALL-ARMS-DONE"
