#!/usr/bin/env bash
# fit_runs.sh <round folder> <model name>: the two engine runs the threshold fit needs, design sets only, then the two
# fit tables (fit_dial.py, fit_table.py; method of round v11, section 5 of its report).
#   zero/<name>     every dial threshold at zero and the page-data table off, both modes
#   table09/<name>  the line of 27 Nov with the page-data table at 0.9 for price, stock and brand, as served
# FIT_MODES=1 runs the zero line as served only (half the time); the line is fitted on that mode.
# Nothing here reads a competitor page or a gate page. One GPU job at a time (the guard in read_model.sh).
V=${1:?round folder}; name=${2:?model name}
cd "$(dirname "$0")/../.." || exit 1
COMMON="PRICE_CUR_EXT=1 BRAND_RANK=1 BRAND_OPTS=3 STOCK_EVIDENCE=2 MARKUP_OPTS=2 OPT_FMT=2 OPTION_FLAGS=1 LIVE_OPTS=${LIVE:-review0+codes+oldprice} BRAND_CHECK=0 READ_FIXES=sku,currency,tidy"
mkdir -p $V/logs
LINE_OVERRIDE="$COMMON LAYA_FIELD_MIN=sku=0 LAYA_OPTIONAL_MIN=0 LAYA_TAKE_MIN=original_price=0,rating=0,review_count=0" SETS="fresh2 fresh3 fresh4 fresh6" MODES="$(echo ${FIT_MODES:-1,0} | tr ',' ' ')" \
  bash decision_bench/read_model.sh $name $V/models/$name/ckpt $V/zero 1024 > $V/logs/zero-$name.log 2>&1 || { echo "FIT-RUN-FAILED zero $name"; exit 1; }
LINE_OVERRIDE="$COMMON LAYA_FIELD_MIN=sku=0.05 LAYA_OPTIONAL_MIN=0 LAYA_TAKE_MIN=original_price=0.05,rating=0.05,review_count=0.1 LAYA_DATA_STANDS=price=0.9,in_stock=0.9,brand=0.9" SETS="fresh2 fresh3 fresh4 fresh6" MODES="1" \
  bash decision_bench/read_model.sh $name $V/models/$name/ckpt $V/table09 1024 > $V/logs/table09-$name.log 2>&1 || { echo "FIT-RUN-FAILED table09 $name"; exit 1; }
PY=.venv/Scripts/python.exe; [ -x $PY ] || PY=.venv/bin/python
ROUND=$V FIT_MODES=${FIT_MODES:-1,0} PYTHONUTF8=1 $PY -X utf8 decision_bench/round/fit_dial.py $name > $V/fit_dial_$name.txt 2>&1
ROUND=$V PYTHONUTF8=1 $PY -X utf8 decision_bench/round/fit_table.py $name > $V/fit_table_$name.txt 2>&1
echo "FIT-RUNS-DONE $name: $V/fit_dial_$name.txt $V/fit_table_$name.txt"
