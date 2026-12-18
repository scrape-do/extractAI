#!/usr/bin/env bash
# Real-estate specialist, round 2 (24 Oct 2026). Round 1 lost most pages to expired 2024 listing URLs (404/410).
# Here: every site that used listing markup in 2024 (US and non-US, 6.4k) -> FRESH listing URLs from its sitemaps
# -> crawl -> label -> train two arms on the same rows -> score on round 1's held-out US test/dev sites.
#   arm "base":      untuned multilingual Laya (as the product specialist)
#   arm "from-oct":  the October generalist (round 5b) as the starting point (real-estate data is scarce)
set -o pipefail
cd /workspace/scrape-ai && . ../venv-laya/bin/activate
R=/workspace/re; W=/workspace; L=$W/logs; mkdir -p $L $W/rows $W/ckpt
step() { echo "== $(date -u +%H:%M) $*"; }
need() { [ -s "$1" ] || { echo "MISSING $1 - stopping"; exit 1; }; }
count() { local n; n=$(wc -l < "$1" 2>/dev/null || echo 0); [ "$n" -ge "$2" ] || { echo "MISSING: $1 has $n lines, expected >= $2 - stopping"; exit 1; }; echo "$1: $n"; }
export SPANS=0 LABEL_WORKERS=${LABEL_WORKERS:-48} CAND_MODE=elements CAND_K=10 SCRAPE_DO_TOKEN=$(cat /workspace/.sdo_token)
MAX_CREDITS=${MAX_CREDITS:-40000}

step "1 one known listing URL per site (held-out test/dev sites excluded)"
python - <<'PY'
import json, collections
from urllib.parse import urlparse
held = set()
for p in ("/workspace/re/test.jsonl", "/workspace/re/dev.jsonl"):
    for l in open(p, encoding="utf-8"):
        held.add((urlparse(json.loads(l)["url"]).hostname or "").removeprefix("www."))
best = {}
for l in open("/workspace/re/urls_re.jsonl"):
    r = json.loads(l)
    if r["type"] == "Accommodation" or r["entities"] > 2 or r["host"] in held:
        continue
    if r["host"] not in best or (r["us"] and not best[r["host"]]["us"]):
        best[r["host"]] = r
json.dump([{"host": h, "url": r["url"], "us": r["us"]} for h, r in best.items()], open("/workspace/re/sites2.json", "w"))
print("sites", len(best), "US", sum(r["us"] for r in best.values()), "held-out sites skipped", len(held))
PY
need $R/sites2.json

step "2 fresh listing URLs from sitemaps (direct HTTP first, Scrape.do when blocked)"
python -u corpus_tools/demo_urls.py --candidates $R/sites2.json --page-type real_estate_listing --want 4 --min 2 --sites 100000 \
  --threads 48 --out $R/fresh_urls.json > $L/re2_sitemaps.log 2>&1
need $R/fresh_urls.json; tail -1 $L/re2_sitemaps.log
python - <<'PY'
import json
d = json.load(open("/workspace/re/fresh_urls.json"))["real_estate_listing"]
with open("/workspace/re/fetch2.jsonl", "w") as f:
    for host, urls in d.items():
        for u in urls[1:]:  # the 2024 sample URL is usually gone; keep the fresh ones
            f.write(json.dumps({"url": u, "host": host}) + "\n")
print("sites with fresh URLs", len(d), "urls", sum(len(u) - 1 for u in d.values()))
PY
count $R/fetch2.jsonl 500

step "3 crawl (cap $MAX_CREDITS credits)"
python -u corpus_tools/fetch_bulk.py --urls $R/fetch2.jsonl --out $R/corpus2 --concurrency 40 --max-credits $MAX_CREDITS > $L/re2_fetch.log 2>&1
need $R/corpus2/manifest.jsonl; tail -1 $L/re2_fetch.log

step "4 label (train = new pages, plus round 1's train pages)"
python -u ai/make_train.py --corpus $R/corpus2 --only-type real_estate_listing --dump-tasks $R/tasks2_raw.jsonl \
  --exclude-tasks $R/test.jsonl --exclude-only $R/dev.jsonl --workers 48 > $L/re2_label.log 2>&1
need $R/tasks2_raw.jsonl
python -u - <<'PY'
import json, sys, collections
sys.path.insert(0, "bench")
import common
n = kept = 0; fields = collections.Counter()
with open("/workspace/re/train2_tasks.jsonl", "w", encoding="utf-8") as out:
    for p in ("/workspace/re/tasks2_raw.jsonl", "/workspace/re/train_tasks.jsonl"):
        for l in open(p, encoding="utf-8"):
            t = json.loads(l); n += 1
            common.clean_truth(t, visible_only=True)
            if t["truth"]:
                out.write(json.dumps(t, ensure_ascii=False) + "\n"); kept += 1; fields.update(t["truth"].keys())
print(f"pages {n}, kept {kept}; fields {dict(fields)}")
PY
count $R/train2_tasks.jsonl 1000

step "5 rows"
python -u ai/make_train.py --tasks $R/train2_tasks.jsonl --only-type real_estate_listing --kinds pick \
  --exclude-tasks $R/test.jsonl --exclude-only $R/dev.jsonl --out $W/rows/re2 --workers 32 > $L/re2_rows.log 2>&1
need $W/rows/re2/train.jsonl; tail -5 $L/re2_rows.log

for arm in base from-oct; do
  step "6 train $arm"
  base=multilingual; [ $arm = from-oct ] && base=$W/laya-ml-r5b
  python -u runpod/finetune_laya.py --train $W/rows/re2/train.jsonl --test $W/rows/re2/test.jsonl --base $base \
    --out $W/ckpt/re2-$arm --epochs 3 > $L/re2_train_$arm.log 2>&1
  need $W/ckpt/re2-$arm/report.json; grep -E "^(before|after)" $L/re2_train_$arm.log
done

step "7 score (type given) on round 1's held-out US sites"
for s in dev test; do
  for arm in base from-oct; do
    LAYA_MODEL_DIR=$W/ckpt/re2-$arm FORCE_TYPE=real_estate_listing python -u bench/run.py --backend laya --tasks $R/$s.jsonl --tag "re2-$arm-$s" > $L/re2-$arm-$s.log 2>&1
    need bench/results/laya-laya-re2-$arm-$s.jsonl
    echo "$arm $s $(grep -E '"(field_acc|latency_ms_p50|latency_ms_p95)"' $L/re2-$arm-$s.log | tr -d '\n ')"
  done
done
step "RE2-PIPELINE-OK"
