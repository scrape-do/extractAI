#!/usr/bin/env bash
# Product v8 (25 Oct 2026): v7 (v6 reading fixes + option tags + SKU options next to code labels) + corrected labels: prices
# written 14,95 / 1.299,00 / 1 290 count as visible, the same photo at another size/CDN path matches. Second pod ("lab").
#   1 relabel round-1 and round-2 shops with all fields (currency, availability, image, description, original price)
#   2 rows: new questions (image, description, availability yes/no), no "none" lessons for required fields
#   3 train from untuned multilingual Laya   4 score: all-fields held-out set + the three old product test sets
set -o pipefail
cd /workspace/scrape-ai-v8 && . ../venv-laya/bin/activate
W=/workspace; E=$W/evalsets; V=$W/v8; L=$W/logs; mkdir -p $V $L $W/rows $W/ckpt
step() { echo "== $(date -u +%H:%M) $*"; }
need() { [ -s "$1" ] || { echo "MISSING $1 - stopping"; exit 1; }; }
count() { local n; n=$(wc -l < "$1" 2>/dev/null || echo 0); [ "$n" -ge "$2" ] || { echo "MISSING: $1 has $n lines, expected >= $2 - stopping"; exit 1; }; echo "$1: $n"; }
export SPANS=0 LABEL_WORKERS=40 CAND_MODE=elements CAND_K=10 PRODUCT_EXTRA_LABELS=1 DROP_NONE_MISS=1 REQUIRED_FILL=1 OPTION_FLAGS=1 CODE_STRICT=1
X="--exclude-tasks $E/product_test.jsonl,$E/product_wdc.jsonl,$E/product_demo_v5.jsonl --exclude-only $E/product_dev.jsonl"

label() {  # $1 corpus dir, $2 out
  python -u ai/make_train.py --corpus $1 --only-type ecommerce_product --dump-tasks $2.raw $X --workers 40 > $L/v8_label_$(basename $2).log 2>&1
  need $2.raw
  python -u - "$2.raw" "$2" <<'PY'
import json, sys, collections
sys.path.insert(0, "bench")
import common
src, dst = sys.argv[1], sys.argv[2]
n = kept = 0; f = collections.Counter()
with open(dst, "w", encoding="utf-8") as out:
    for l in open(src, encoding="utf-8"):
        t = json.loads(l); n += 1
        common.clean_truth(t, visible_only=True)
        if t["truth"]: out.write(json.dumps(t, ensure_ascii=False) + "\n"); kept += 1; f.update(t["truth"].keys())
print(dst, "pages", n, "kept", kept, dict(f.most_common()))
PY
}

step "1a relabel round 1 (all fields)"
label $W/corpus $V/tasks_r1.jsonl
count $V/tasks_r1.jsonl 10000

step "1b relabel round 2 (all fields)"
label $W/prod2/corpus $V/tasks_r2.jsonl
count $V/tasks_r2.jsonl 5000
cat $V/tasks_r1.jsonl $V/tasks_r2.jsonl > $V/tasks_all.jsonl

step "2 rows (all fields)"
ROW_KINDS=pick python -u ai/make_train.py --tasks $V/tasks_all.jsonl --only-type ecommerce_product --kinds pick $X \
  --out $W/rows/prod-v8 --workers 32 > $L/v8_rows.log 2>&1
need $W/rows/prod-v8/train.jsonl; tail -5 $L/v8_rows.log

step "3 train"
python -u runpod/finetune_laya.py --train $W/rows/prod-v8/train.jsonl --test $W/rows/prod-v8/test.jsonl --base multilingual \
  --out $W/ckpt/prod-v8 --epochs 3 > $L/v8_train.log 2>&1
need $W/ckpt/prod-v8/report.json; grep -E "^(before|after)" $L/v8_train.log

step "4 score (type given, required fill on)"
for s in demo_v5 test dev wdc dev_scrambled dev_bare; do
  LAYA_MODEL_DIR=$W/ckpt/prod-v8 FORCE_TYPE=ecommerce_product python -u bench/run.py --backend laya --tasks $E/product_$s.jsonl --tag "v8-$s" > $L/v8-score-$s.log 2>&1
  need bench/results/laya-laya-v8-$s.jsonl
  echo "v8 $s $(grep -E '"(field_acc|latency_ms_p50|latency_ms_p95)"' $L/v8-score-$s.log | tr -d '\n ')"
done
step "PROD-V8-OK"
