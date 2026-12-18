#!/usr/bin/env bash
# run_l060.sh: the Laya update test. One arm, the twin of the 14 Dec arm mmbert-wide-pd (plain mmBERT-base, new
# decision head, 1,024 tokens with 512 for the options, page-data labels, a quarter of the rows, two passes, seed 1),
# trained and answered with Laya 0.6.0 instead of 0.4.14. Nothing else differs. The weights are not kept.
set -o pipefail
J=/workspace/job-bake
cd $J && . /workspace/venv/bin/activate
mkdir -p out logs
export HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
name=mmbert-wide-pd-l060
echo "$(date -u +%H:%M:%S) start $name"
if python -u bake_laya.py --arm $name --train $J/train_25_pd.jsonl --eval $J/eval_rows.jsonl --out $J/out \
    --base hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82 --set gradient_checkpointing=0 \
    --micro-batch 8 --grad-accum 8 --max-len 1024 --head-max-len 512 --eval-max-len 1024 > logs/$name.log 2>&1; then
  echo "$(date -u +%H:%M:%S) $(tail -n 1 logs/$name.log)"
else
  echo "$(date -u +%H:%M:%S) ARM-FAILED $name: $(tail -c 900 logs/$name.log | tr '\r' '\n' | tail -n 6 | tr '\n' ' ')"
fi
echo "$(date -u +%H:%M:%S) ALL-ARMS-DONE"
