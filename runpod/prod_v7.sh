#!/usr/bin/env bash
# Product v7 (25 Oct 2026): the "layers of information" test. Same labels as v6 (its tasks_all.jsonl), but every
# option Laya chooses from carries position tags ([struck-through] [sale] [near title] [related products] [labelled code])
# and SKU options take the value printed next to a code label. Runs after v6's training (one GPU), from its own code copy.
set -o pipefail
cd /workspace/scrape-ai-v7 && . ../venv-laya/bin/activate
W=/workspace; E=$W/evalsets; V=$W/v6; L=$W/logs; mkdir -p $L $W/rows $W/ckpt
step() { echo "== $(date -u +%H:%M) $*"; }
need() { [ -s "$1" ] || { echo "MISSING $1 - stopping"; exit 1; }; }
export SPANS=0 CAND_MODE=elements CAND_K=10 PRODUCT_EXTRA_LABELS=1 DROP_NONE_MISS=1 REQUIRED_FILL=1 OPTION_FLAGS=1 CODE_STRICT=1
X="--exclude-tasks $E/product_test.jsonl,$E/product_wdc.jsonl,$E/product_demo_v5.jsonl --exclude-only $E/product_dev.jsonl"

step "0 wait for v6's labels"
for i in $(seq 1 120); do grep -q "== .* 2 rows" $L/prod_v6.log && break; sleep 60; done
need $V/tasks_all.jsonl

step "1 rows with option tags"
ROW_KINDS=pick python -u ai/make_train.py --tasks $V/tasks_all.jsonl --only-type ecommerce_product --kinds pick $X \
  --out $W/rows/prod-v7 --workers 32 > $L/v7_rows.log 2>&1
need $W/rows/prod-v7/train.jsonl; tail -3 $L/v7_rows.log
grep -c "\[near title\]" $W/rows/prod-v7/train.jsonl | sed 's/^/rows with [near title]: /'

step "2 wait for v6's training to finish (one GPU)"
for i in $(seq 1 240); do [ -s $W/ckpt/prod-v6/report.json ] && break; grep -q MISSING $L/prod_v6.log && break; sleep 60; done
need $W/ckpt/prod-v6/report.json

step "3 train"
python -u runpod/finetune_laya.py --train $W/rows/prod-v7/train.jsonl --test $W/rows/prod-v7/test.jsonl --base multilingual \
  --out $W/ckpt/prod-v7 --epochs 3 > $L/v7_train.log 2>&1
need $W/ckpt/prod-v7/report.json; grep -E "^(before|after)" $L/v7_train.log

step "4 score (type given, tags on)"
for s in demo_v5 test dev wdc dev_scrambled dev_bare; do
  LAYA_MODEL_DIR=$W/ckpt/prod-v7 FORCE_TYPE=ecommerce_product python -u bench/run.py --backend laya --tasks $E/product_$s.jsonl --tag "v7-$s" > $L/v7-score-$s.log 2>&1
  need bench/results/laya-laya-v7-$s.jsonl
  echo "v7 $s $(grep -E '"(field_acc|latency_ms_p50|latency_ms_p95)"' $L/v7-score-$s.log | tr -d '\n ')"
done
step "PROD-V7-OK"
