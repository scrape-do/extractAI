#!/usr/bin/env bash
# Product specialist, follow-up experiments on the winning candidate method (ARM=finders|elements), 24-25 Oct 2026.
#   2 learning curve: 25% / 50% of the training pages (100% is the arm from prod_pipeline.sh)
#   3 tough-page augmentation: original rows + rows from class-scrambled and attribute-stripped copies of the training pages
#   4 option cap: CAND_K 10 vs 20 at inference (elements only)
#   5 throughput: 1 / 2 / 4 model workers on this GPU
# Every stage checks its own output; scores use the same held-out product sets as prod_pipeline.sh.
set -o pipefail
ARM=${ARM:?set ARM=finders or ARM=elements}
cd /workspace/scrape-ai && . ../venv-laya/bin/activate
E=/workspace/evalsets; W=/workspace; L=$W/logs; mkdir -p $L
step() { echo "== $(date -u +%H:%M) $*"; }
need() { [ -s "$1" ] || { echo "MISSING $1 - stopping"; exit 1; }; }
export SPANS=0 FORCE_TYPE=ecommerce_product CAND_MODE=$ARM
score() {  # $1 model dir, $2 tag prefix, $3.. sets
  local m=$1 tag=$2; shift 2
  for s in "$@"; do
    LAYA_MODEL_DIR=$m python -u bench/run.py --backend laya --tasks $E/product_$s.jsonl --tag "$tag-$s" > $L/score-$tag-$s.log 2>&1
    need bench/results/laya-laya-$tag-$s.jsonl
    echo "$tag $s $(grep -E '"(field_acc|latency_ms_p50|latency_ms_p95|errors)"' $L/score-$tag-$s.log | tr -d '\n ')"
  done
}
train() {  # $1 rows file, $2 out
  python -u runpod/finetune_laya.py --train $1 --test $W/rows/$ARM/test.jsonl --base multilingual --out $2 --epochs 3 > $L/train-$(basename $2).log 2>&1
  need $2/report.json
}

step "2 learning curve ($ARM)"
for pct in 25 50; do
  python - "$W/rows/$ARM/train.jsonl" "$W/rows/$ARM/train_$pct.jsonl" "$pct" <<'PY'
import random, sys
src, out, pct = sys.argv[1], sys.argv[2], int(sys.argv[3])
rows = open(src, encoding="utf-8").readlines(); random.Random(7).shuffle(rows)
open(out, "w", encoding="utf-8").writelines(rows[: len(rows) * pct // 100]); print(out, len(rows) * pct // 100)
PY
  train $W/rows/$ARM/train_$pct.jsonl $W/ckpt/prod-$ARM-p$pct
  score $W/ckpt/prod-$ARM-p$pct prod-$ARM-p$pct dev test
done

step "3 tough-page augmentation ($ARM)"
for mode in scrambled bare; do
  python -u bench/perturb.py --tasks $W/tasks_prod.jsonl --mode $mode --out $W/tasks_prod_$mode.jsonl
  need $W/tasks_prod_$mode.jsonl
  python -u ai/make_train.py --tasks $W/tasks_prod_$mode.jsonl --only-type ecommerce_product --kinds pick \
    --exclude-tasks $E/product_test.jsonl,$E/product_wdc.jsonl --exclude-only $E/product_dev.jsonl \
    --out $W/rows/$ARM-$mode --workers 32 > $L/rows-$ARM-$mode.log 2>&1
  need $W/rows/$ARM-$mode/train.jsonl
done
python - "$W/rows/$ARM/train.jsonl" "$W/rows/$ARM-scrambled/train.jsonl" "$W/rows/$ARM-bare/train.jsonl" "$W/rows/$ARM/train_aug.jsonl" <<'PY'
import random, sys
orig, scr, bare, out = sys.argv[1:5]
rnd = random.Random(7)
o = open(orig, encoding="utf-8").readlines(); s = open(scr, encoding="utf-8").readlines(); b = open(bare, encoding="utf-8").readlines()
rnd.shuffle(s); rnd.shuffle(b)
rows = o + s[: len(o) // 3] + b[: len(o) // 3]; rnd.shuffle(rows)
open(out, "w", encoding="utf-8").writelines(rows); print(out, len(o), "+", len(o) // 3, "scrambled +", len(o) // 3, "bare =", len(rows))
PY
need $W/rows/$ARM/train_aug.jsonl
train $W/rows/$ARM/train_aug.jsonl $W/ckpt/prod-$ARM-aug
score $W/ckpt/prod-$ARM-aug prod-$ARM-aug dev test wdc dev_scrambled dev_bare

if [ "$ARM" = elements ]; then
  step "4 option cap K=10"
  CAND_K=10 score $W/ckpt/prod-$ARM prod-$ARM-k10 dev test
fi

step "5 throughput ($ARM, 1/2/4 workers)"
for w in 1 2 4; do
  LAYA_MODEL_DIR=$W/ckpt/prod-$ARM python -u bench/run.py --backend laya --tasks $E/product_dev.jsonl --workers $w --tag "thru-$ARM-w$w" > $L/thru-$ARM-w$w.log 2>&1
  need bench/results/laya-laya-thru-$ARM-w$w.jsonl
  echo "workers $w $(grep -E '"(latency_ms_p50|latency_ms_p95|throughput_pages_s|gpu_peak_mib|errors)"' $L/thru-$ARM-w$w.log | tr -d '\n ')"
done
step "PIPELINE2-OK"
