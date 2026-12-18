#!/usr/bin/env bash
# Product specialist, first controlled test (24 Oct 2026). Runs on the pod, detached; every stage logs and checks its output.
#   1 label the crawled product pages (answer key v4: own markup + agreeing parsers, visible values only), test/dev hosts out
#   2 segments (platform, framework, selector style, language) for every training page
#   3 training rows twice from the SAME pages: A = finders, B = every element (span model off in both)
#   4 train both arms from the untuned multilingual Laya with identical settings
#   5 score both arms (type given) on dev, real-traffic test, marked-up test, and the stress copies of dev
set -o pipefail
cd /workspace/scrape-ai && . ../venv-laya/bin/activate
E=/workspace/evalsets; W=/workspace; L=$W/logs; mkdir -p $L $W/rows $W/ckpt
step() { echo "== $(date -u +%H:%M) $*"; }
need() { [ -s "$1" ] || { echo "MISSING $1 - stopping"; exit 1; }; }
export SPANS=0 LABEL_WORKERS=${LABEL_WORKERS:-48}

step "1 label"
python -u ai/make_train.py --corpus $W/corpus --only-type ecommerce_product --dump-tasks $W/tasks_prod_raw.jsonl \
  --exclude-tasks $E/product_test.jsonl,$E/product_wdc.jsonl --exclude-only $E/product_dev.jsonl --workers 48 > $L/label.log 2>&1
need $W/tasks_prod_raw.jsonl
python -u - <<'PY' > $L/clean.log 2>&1
import json, sys
sys.path.insert(0, "bench")
import common
n = d = kept = 0
with open("/workspace/tasks_prod.jsonl", "w", encoding="utf-8") as out:
    for l in open("/workspace/tasks_prod_raw.jsonl", encoding="utf-8"):
        t = json.loads(l); n += 1
        d += common.clean_truth(t, visible_only=True)
        if t["truth"]:
            out.write(json.dumps(t, ensure_ascii=False) + "\n"); kept += 1
print(f"pages {n}, labels dropped (not visible / implausible) {d}, pages kept with at least one label {kept}")
PY
need $W/tasks_prod.jsonl; cat $L/clean.log

step "2 segments"
python -u - <<'PY' > $L/segments.log 2>&1
import json, sys, collections
sys.path.insert(0, "ai")
from segments import segment
c = {k: collections.Counter() for k in ("platform", "framework", "selectors", "lang", "size")}
fields = collections.Counter()
with open("/workspace/segments_train.jsonl", "w", encoding="utf-8") as out:
    for l in open("/workspace/tasks_prod.jsonl", encoding="utf-8"):
        t = json.loads(l); s = segment(t["hidden"], t["url"])
        out.write(json.dumps({"url": t["url"], **s}) + "\n")
        for k in c: c[k][s[k]] += 1
        fields.update(t["truth"].keys())
for k, v in c.items(): print(k, dict(v.most_common(15)))
print("fields", dict(fields))
PY
cat $L/segments.log

for arm in finders elements; do
  step "3 rows $arm"
  CAND_MODE=$arm python -u ai/make_train.py --tasks $W/tasks_prod.jsonl --only-type ecommerce_product --kinds pick \
    --exclude-tasks $E/product_test.jsonl,$E/product_wdc.jsonl --exclude-only $E/product_dev.jsonl \
    --out $W/rows/$arm --workers 32 > $L/rows-$arm.log 2>&1
  need $W/rows/$arm/train.jsonl; tail -8 $L/rows-$arm.log
done

for arm in finders elements; do
  step "4 train $arm"
  python -u runpod/finetune_laya.py --train $W/rows/$arm/train.jsonl --test $W/rows/$arm/test.jsonl --base multilingual \
    --out $W/ckpt/prod-$arm --epochs 3 > $L/train-$arm.log 2>&1
  need $W/ckpt/prod-$arm/report.json; grep -E "^(before|after)" $L/train-$arm.log
done

for arm in finders elements; do
  for s in dev test wdc dev_scrambled dev_bare; do
    step "5 score $arm $s"
    LAYA_MODEL_DIR=$W/ckpt/prod-$arm CAND_MODE=$arm FORCE_TYPE=ecommerce_product python -u bench/run.py --backend laya \
      --tasks $E/product_$s.jsonl --tag "prod-$arm-$s" > $L/score-$arm-$s.log 2>&1
    need bench/results/laya-laya-prod-$arm-$s.jsonl
    grep -E '"(field_acc|latency_ms_p50|latency_ms_p95|errors)"' $L/score-$arm-$s.log | tr -d '\n '; echo
  done
done
step "PIPELINE-OK"
