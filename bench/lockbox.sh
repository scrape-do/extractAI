#!/usr/bin/env bash
# Sealed test (25 Oct 2026, 25 websites Laya has never seen): 25 shops outside every training crawl,
# eval set, the demo, the fresh set and the explorer's shops. Nobody looks at its errors before the one scoring below,
# and no rule is tuned on it afterwards.  bash bench/lockbox.sh
set -o pipefail
cd "$(dirname "$0")/.."
B=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/lockbox; G=$SCRAPE_AI_RUN/gold; PY=.venv/Scripts/python.exe
export PYTHONUTF8=1
step() { echo "== $(date +%H:%M) $*"; }
step "1 fetch"
$PY -X utf8 corpus_tools/run_fetch.py --urls $B/fetch.jsonl --out $B/corpus --concurrency 12 --max-credits 1500 > $B/fetch.log 2>&1 || { echo "FETCH FAILED"; exit 1; }
tail -1 $B/fetch.log
step "2 tasks"
$PY -X utf8 bench/build_raw_eval.py --corpus $B/corpus --out $B/product_lockbox_raw.jsonl 2>&1 | tail -2
[ -s $B/product_lockbox_raw.jsonl ] || { echo "MISSING tasks"; exit 1; }
step "3 screenshot answer key (8 pages a shop)"
$PY -X utf8 bench/gold_label.py --tasks $B/product_lockbox_raw.jsonl --out $G/gold_lockbox.jsonl --per-host 8 --limit 200 --workers 5 --max-usd 8 > $B/gold.log 2>&1
tail -1 $B/gold.log
step "4 models: Laya alone (markup hidden) and both readers"
for v in v5 v6 v7 v8; do
  extra=""; [ $v = v7 ] || [ $v = v8 ] && extra="OPTION_FLAGS=1"
  for m in 0 1; do
    mode=hidden; [ $m = 1 ] && mode=both
    env SPANS=0 CAND_MODE=elements CAND_K=10 PRODUCT_EXTRA_LABELS=1 REQUIRED_FILL=1 FORCE_TYPE=ecommerce_product \
      LAYA_MODEL_DIR=$SCRAPE_AI_RUN/models/prod-$v BENCH_MARKUP=$m BOTH_READERS=$m $extra \
      $PY -X utf8 bench/run.py --backend laya --tasks $B/product_lockbox_raw.jsonl --tag "lb-$v-$mode" > $B/run-$v-$mode.log 2>&1 \
      || { echo "RUN FAILED $v $mode"; exit 1; }
  done
done
# v5 exactly as the demo ran it yesterday: no fixes, markup hidden
env SPANS=0 CAND_MODE=elements CAND_K=10 PRODUCT_EXTRA_LABELS=1 REQUIRED_FILL=1 FORCE_TYPE=ecommerce_product \
  LAYA_MODEL_DIR=$SCRAPE_AI_RUN/models/prod-v5 BENCH_MARKUP=0 BOTH_READERS=0 INSTALMENT_FILTER=0 COUNT_NEEDS_WORD=0 BRAND_CHECK=0 \
  CODE_STRICT=0 CODE_CLEAN=0 LAYA_FIELD_MIN=none=1 $PY -X utf8 bench/run.py --backend laya --tasks $B/product_lockbox_raw.jsonl --tag "lb-v5-asdemo" > $B/run-v5-asdemo.log 2>&1
step "5 score (once)"
R=bench/results
$PY -X utf8 bench/score_gold.py --gold $G/gold_lockbox.jsonl --tasks $B/product_lockbox_raw.jsonl key \
  v5-as-demo=$R/laya-laya-lb-v5-asdemo.jsonl \
  v5-hidden=$R/laya-laya-lb-v5-hidden.jsonl v6-hidden=$R/laya-laya-lb-v6-hidden.jsonl v7-hidden=$R/laya-laya-lb-v7-hidden.jsonl v8-hidden=$R/laya-laya-lb-v8-hidden.jsonl \
  v5-both=$R/laya-laya-lb-v5-both.jsonl v6-both=$R/laya-laya-lb-v6-both.jsonl v7-both=$R/laya-laya-lb-v7-both.jsonl v8-both=$R/laya-laya-lb-v8-both.jsonl \
  --out $B/score.json > $B/score.txt 2>&1
grep -E "pages|^## |\*\*all" $B/score.txt
step "LOCKBOX-OK"
