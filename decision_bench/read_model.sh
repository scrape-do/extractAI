#!/usr/bin/env bash
# read_model.sh <name> <model dir> <out dir> [max_len]: one product model through the engine on the four design sets
# and on the competitor pages, both modes. Per set and mode: the question trace (decision_bench/record.py) and the
# final values in the bench format (decision_bench/trace_to_preds.py). One GPU job at a time through the guard; every
# run has its own log. Serving line: the v10 final line; [max_len] sets LAYA_MAX_LEN for a model trained with a wider
# budget (1024). Design sets and the competitor pages only: fresh5 and fresh7 had their one read on 27 Nov.
#   bash decision_bench/read_model.sh v11-s1 $SCRAPE_AI_RUN/.../v11-s1/ckpt $SCRAPE_AI_RUN/training/2026-12-product-v11/read 1024
# LINE_OVERRIDE="<switches>" replaces the serving line (a run with every threshold at zero, or a refitted line).
set -o pipefail
name=${1:?name}; M=${2:?model dir}; OUT=${3:?out dir}; MAXLEN=${4:-512}
R=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/training/2026-11-product-v10
cd "$(dirname "$0")/.." || exit 1   # the repo root of the checkout this script sits in
PY=.venv/Scripts/python.exe
[ -s "$M/model.safetensors" ] || { echo "READ-FAILED $name: no model in $M"; exit 1; }
BASE="SPANS=0 CAND_MODE=elements CAND_K=10 PRODUCT_EXTRA_LABELS=1 REQUIRED_FILL=1 PYTHONUTF8=1 FORCE_TYPE=ecommerce_product"
LINE="PRICE_CUR_EXT=1 BRAND_RANK=1 BRAND_OPTS=3 STOCK_EVIDENCE=2 MARKUP_OPTS=2 OPT_FMT=2 OPTION_FLAGS=1 LIVE_OPTS=review0+codes+oldprice BRAND_CHECK=0 READ_FIXES=sku,currency,tidy LAYA_FIELD_MIN=sku=0.05 LAYA_OPTIONAL_MIN=0 LAYA_TAKE_MIN=original_price=0.05,rating=0.05,review_count=0.1 LAYA_DATA_STANDS=price=0.7,in_stock=0.7,brand=0.8"
[ -n "$LINE_OVERRIDE" ] && LINE="$LINE_OVERRIDE"
mkdir -p $OUT/$name/traces $OUT/$name/preds $OUT/$name/logs
one() {  # one <set> <tasks file> <markup 0|1>
  s=$1; tasks=$2; mk=$3; tag=$s-m$mk
  [ -s $OUT/$name/preds/$tag.jsonl ] && { echo "have $name $tag"; return 0; }
  env $BASE $LINE LAYA_MAX_LEN=$MAXLEN LAYA_MODEL_DIR=$M BENCH_MARKUP=$mk BOTH_READERS=$mk \
    $PY listing/guard.py gpu-run read-$name-$tag -- $PY -X utf8 decision_bench/record.py --tasks $tasks --out $OUT/$name/traces/$tag.jsonl \
    > $OUT/$name/logs/$tag.log 2>&1 || { echo "READ-FAILED $name $tag: $(tail -c 500 $OUT/$name/logs/$tag.log)"; exit 1; }
  $PY decision_bench/trace_to_preds.py --trace $OUT/$name/traces/$tag.jsonl --tasks $tasks --out $OUT/$name/preds/$tag.jsonl | tail -n 1
}
# MODES="1": only the mode customers get (the model plus the page's own data). SETS="fresh2 fresh3 fresh4 fresh6":
# the design sets alone (a run that fits thresholds must not see the competitor pages).
for mk in ${MODES:-1 0}; do
  for s in ${SETS:-fresh2 fresh3 fresh4 fresh6 ctb}; do
    if [ $s = ctb ]; then one ctb $SCRAPE_AI_RUN/competitor-test/v10/tasks_b_product.jsonl $mk; else one $s $R/$s/${s}_raw.jsonl $mk; fi
  done
done
echo "READ-DONE $name"
