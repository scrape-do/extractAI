#!/usr/bin/env bash
# Every product model through the same runs, scored against the screenshot answer keys (25 Oct 2026).
#   bash bench/gold_suite.sh v6 $SCRAPE_AI_RUN/models/prod-v6 [extra env, e.g. OPTION_FLAGS=1]
# Runs: hidden (markup hidden, Laya alone) and both (both readers) on demo + fresh; hidden on the real-traffic test.
set -o pipefail
TAG=$1; MODEL=$2; shift 2
cd "$(dirname "$0")/.."
D=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/data; G=$SCRAPE_AI_RUN/gold; PY=.venv/Scripts/python.exe
export PYTHONUTF8=1 SPANS=0 CAND_MODE=elements CAND_K=10 PRODUCT_EXTRA_LABELS=1 REQUIRED_FILL=1 FORCE_TYPE=ecommerce_product LAYA_MODEL_DIR=$MODEL "$@"
run() {  # $1 name  $2 tasks  $3 markup 0/1
  BENCH_MARKUP=$3 BOTH_READERS=$3 $PY -X utf8 bench/run.py --backend laya --tasks $2 --tag "gs-$TAG-$1" > $G/gs-$TAG-$1.log 2>&1 \
    || { echo "RUN FAILED: $1 (see $G/gs-$TAG-$1.log)"; exit 1; }
  grep -q '"errors": 0' $G/gs-$TAG-$1.log || echo "WARNING: $1 had errors"
}
run demo-hidden $D/product_demo_v5_raw.jsonl 0
run demo-both $D/product_demo_v5_raw.jsonl 1
run fresh-hidden $D/product_fresh_raw.jsonl 0
run fresh-both $D/product_fresh_raw.jsonl 1
run test-hidden $D/product_test.jsonl 0
for s in demo fresh test; do
  T=$D/product_${s}_raw.jsonl; [ $s = demo ] && T=$D/product_demo_v5.jsonl; [ $s = test ] && T=$D/product_test.jsonl
  runs="hidden=bench/results/laya-laya-gs-$TAG-$s-hidden.jsonl"
  [ $s != test ] && runs="$runs both=bench/results/laya-laya-gs-$TAG-$s-both.jsonl"
  $PY -X utf8 bench/score_gold.py --gold $G/gold_$s.jsonl --tasks $T $runs --out $G/gs-$TAG-$s.json > $G/gs-$TAG-$s.txt 2>&1
  echo "$TAG $s: $(grep -E '^## |\*\*all' $G/gs-$TAG-$s.txt | tr '\n' ' ')"
done
echo "GOLD-SUITE-OK $TAG"
