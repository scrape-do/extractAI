#!/usr/bin/env bash
# gate_read.sh <round folder> <model name>: the ONE read of the product gate (60 unseen shops, 180 pages) by a round's
# candidate, as served (the model plus the page's own data). The serving line is read_line.sh's, with its two fitted
# thresholds given by TAKE and TABLE; both must be set, so the line is fixed before the read:
#   TAKE=original_price=0.2,rating=0.5,review_count=0.1 TABLE=in_stock=0.9,brand=0.5 \
#     bash decision_bench/round/gate_read.sh $SCRAPE_AI_RUN/training/2026-12-product-v12 v13-s2
# Writes <gate>/ours/<name>/trace-m1.jsonl and preds-m1.jsonl (the file gate_score.py table --ours takes) and
# <gate>/ours/READ_BY.txt. A second call is refused while that file exists: the gate is read once by the candidate;
# another model is an extra and is started with EXTRA=1, which names it as one in READ_BY.txt.
# A dry run of the mechanics on other pages: GATE_DIR=<folder> GATE_TASKS=<tasks file> (nothing of the gate is read).
V=${1:?round folder}; name=${2:?model name}
G=${GATE_DIR:-${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/gate_product_2026-12}
TASKS=${GATE_TASKS:-$G/ours/tasks_gate.jsonl}
cd "$(dirname "$0")/../.." || exit 1
PY=.venv/Scripts/python.exe; [ -x $PY ] || PY=.venv/bin/python
M=$V/models/$name/ckpt
[ -s "$M/model.safetensors" ] || { echo "GATE-READ-FAILED $name: no model in $M"; exit 1; }
[ -s "$TASKS" ] || { echo "GATE-READ-FAILED $name: no tasks file $TASKS"; exit 1; }
: "${TAKE:?TAKE: the dial thresholds, e.g. original_price=0.2,rating=0.5,review_count=0.1}"
: "${TABLE:?TABLE: the page-data table, e.g. in_stock=0.9,brand=0.5}"
if [ -e "$G/ours/READ_BY.txt" ] && [ "${EXTRA:-0}" != 1 ]; then
  echo "GATE-READ-REFUSED: the gate has been read: $(head -n 1 "$G/ours/READ_BY.txt")"; exit 1
fi
BASE="SPANS=0 CAND_MODE=elements CAND_K=10 PRODUCT_EXTRA_LABELS=1 REQUIRED_FILL=1 PYTHONUTF8=1 FORCE_TYPE=ecommerce_product"
COMMON="PRICE_CUR_EXT=1 BRAND_RANK=1 BRAND_OPTS=3 STOCK_EVIDENCE=2 MARKUP_OPTS=2 OPT_FMT=2 OPTION_FLAGS=1 LIVE_OPTS=${LIVE:-review0+codes+oldprice} BRAND_CHECK=0 READ_FIXES=sku,currency,tidy LAYA_FIELD_MIN=sku=0.05 LAYA_OPTIONAL_MIN=0"
O=$G/ours/$name
[ -s "$O/preds-m1.jsonl" ] && { echo "GATE-READ-REFUSED: $O/preds-m1.jsonl exists"; exit 1; }
mkdir -p "$O"
kind=candidate; [ "${EXTRA:-0}" = 1 ] && kind=extra
echo "$name ($kind) | LAYA_TAKE_MIN=$TAKE LAYA_DATA_STANDS=$TABLE | max_len 1024 | $(date '+%F %T')" >> "$G/ours/READ_BY.txt"
echo "$COMMON LAYA_TAKE_MIN=$TAKE LAYA_DATA_STANDS=$TABLE" > "$O/line.txt"
env $BASE $COMMON LAYA_TAKE_MIN=$TAKE LAYA_DATA_STANDS=$TABLE LAYA_MAX_LEN=1024 LAYA_MODEL_DIR=$M BENCH_MARKUP=1 BOTH_READERS=1 \
  $PY listing/guard.py gpu-run gate-$name -- $PY -X utf8 decision_bench/record.py --tasks "$TASKS" --out "$O/trace-m1.jsonl" \
  > "$O/read.log" 2>&1 || { echo "GATE-READ-FAILED $name: $(tail -c 400 "$O/read.log" | tr '\n' ' ')"; exit 1; }
$PY decision_bench/trace_to_preds.py --trace "$O/trace-m1.jsonl" --tasks "$TASKS" --out "$O/preds-m1.jsonl" | tail -n 1
n=$(wc -l < "$O/preds-m1.jsonl"); t=$(wc -l < "$TASKS")
[ "$n" = "$t" ] || { echo "GATE-READ-FAILED $name: $n result lines for $t tasks"; exit 1; }
echo "GATE-READ-DONE $name: $n pages -> $O/preds-m1.jsonl"
