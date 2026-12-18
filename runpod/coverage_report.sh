#!/bin/bash
# Precision at coverage for one model's three runs (dev, WDC test, real-traffic test), on the strict v4 key and with title
# alternatives (the page's h1/<title> also right for "title"). The threshold is always chosen on dev, then applied to the
# tests.   bash runpod/coverage_report.sh <run-prefix>      e.g. laya-laya-r3e1  (expects -dev-v4, -v4, -crux-v4)
set -u
R=$1
cd /workspace/scrape-ai
. ../venv-laya/bin/activate
for MODE in strict title-alts; do
  FLAG=""; [ "$MODE" = title-alts ] && FLAG="--title-alts"
  TH=$(python bench/coverage.py $FLAG --tasks /workspace/tasks_crux_dev_v4.jsonl "bench/results/$R-dev-v4.jsonl" 2>/dev/null | grep -oE 'threshold [0-9.]+' | head -1 | cut -d' ' -f2)
  echo "== $R, $MODE key: threshold chosen on dev = ${TH:-none (95% not reached on dev)}"
  for S in "tasks_1500_v4:v4" "tasks_crux_test_v4:crux-v4"; do
    python bench/coverage.py $FLAG ${TH:+--at $TH} --tasks "/workspace/${S%%:*}.jsonl" "bench/results/$R-${S#*:}.jsonl" 2>/dev/null \
      | grep -E "jsonl|^ +0.00 |^ +${TH:-x} " | sed "s/^/   /"
  done
done
echo COVERAGE-REPORT-DONE
