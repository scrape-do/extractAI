#!/usr/bin/env bash
# US real-estate listing specialist (24-25 Oct 2026), on the pod. Needs /workspace/re/urls_re.jsonl (harvest_re.sh)
# and /workspace/.sdo_token. Every stage checks its output.
#   1 pick US listing detail pages (<= 3 per site)     2 crawl through Scrape.do (credit cap)
#   3 label (own markup + agreeing parsers, visible values only)    4 split by site: 10% test, 10% dev, 80% train
#   5 rows (element method)   6 train from untuned multilingual Laya   7 score new model vs October generalist (type given)
set -o pipefail
cd /workspace/scrape-ai && . ../venv-laya/bin/activate
R=/workspace/re; W=/workspace; L=$W/logs; mkdir -p $L $W/rows $W/ckpt
step() { echo "== $(date -u +%H:%M) $*"; }
need() { [ -s "$1" ] || { echo "MISSING $1 - stopping"; exit 1; }; }
export SPANS=0 LABEL_WORKERS=${LABEL_WORKERS:-48} CAND_MODE=elements
MAX_CREDITS=${MAX_CREDITS:-40000}

step "1 pick US listing pages"
python - <<'PY'
import json, random, collections
rows = [json.loads(l) for l in open("/workspace/re/urls_re.jsonl")]
keep = [r for r in rows if r["us"] and r["type"] != "Accommodation" and r["entities"] <= 2]
by = collections.defaultdict(list)
for r in keep: by[r["host"]].append(r)
rnd = random.Random(25); out = []
for h, ps in by.items():
    rnd.shuffle(ps); out += ps[:3]
rnd.shuffle(out)
with open("/workspace/re/fetch_urls.jsonl", "w") as f:
    for r in out: f.write(json.dumps(r) + "\n")
print("US listing pages", len(keep), "hosts", len(by), "-> to fetch", len(out))
PY
need $R/fetch_urls.jsonl

step "2 crawl (cap $MAX_CREDITS credits)"
SCRAPE_DO_TOKEN=$(cat /workspace/.sdo_token) python -u corpus_tools/fetch_bulk.py --urls $R/fetch_urls.jsonl --out $R/corpus \
  --concurrency 40 --max-credits $MAX_CREDITS > $L/re_fetch.log 2>&1
need $R/corpus/manifest.jsonl; tail -1 $L/re_fetch.log

step "3 label"
python -u ai/make_train.py --corpus $R/corpus --only-type real_estate_listing --dump-tasks $R/tasks_raw.jsonl --workers 48 > $L/re_label.log 2>&1
need $R/tasks_raw.jsonl
python -u - <<'PY'
import json, sys, hashlib, collections
sys.path.insert(0, "bench"); sys.path.insert(0, "ai")
import common
from urllib.parse import urlparse
from segments import segment
out = {k: open(f"/workspace/re/{k}.jsonl", "w", encoding="utf-8") for k in ("test", "dev", "train_tasks")}
n = kept = 0; fields = collections.Counter(); split = collections.Counter(); seg = collections.Counter()
for l in open("/workspace/re/tasks_raw.jsonl", encoding="utf-8"):
    t = json.loads(l); n += 1
    common.clean_truth(t, visible_only=True)
    if not t["truth"]: continue
    kept += 1; fields.update(t["truth"].keys())
    h = (urlparse(t["url"]).hostname or "").removeprefix("www.")
    b = int(hashlib.md5(h.encode()).hexdigest(), 16) % 10
    k = "test" if b == 0 else "dev" if b == 1 else "train_tasks"
    split[k] += 1; seg[segment(t["hidden"], t["url"])["platform"]] += 1
    out[k].write(json.dumps(t, ensure_ascii=False) + "\n")
print(f"pages {n}, kept with labels {kept}, split {dict(split)}")
print("fields", dict(fields)); print("platforms", dict(seg.most_common(12)))
PY
need $R/train_tasks.jsonl; need $R/test.jsonl

step "5 rows (elements)"
python -u ai/make_train.py --tasks $R/train_tasks.jsonl --only-type real_estate_listing --kinds pick \
  --exclude-tasks $R/test.jsonl --exclude-only $R/dev.jsonl --out $W/rows/re-elements --workers 32 > $L/re_rows.log 2>&1
need $W/rows/re-elements/train.jsonl; tail -6 $L/re_rows.log

step "6 train"
python -u runpod/finetune_laya.py --train $W/rows/re-elements/train.jsonl --test $W/rows/re-elements/test.jsonl \
  --base multilingual --out $W/ckpt/re-elements --epochs 3 > $L/re_train.log 2>&1
need $W/ckpt/re-elements/report.json; grep -E "^(before|after)" $L/re_train.log

step "7 score (type given): new specialist vs October generalist"
for s in dev test; do
  LAYA_MODEL_DIR=$W/ckpt/re-elements FORCE_TYPE=real_estate_listing python -u bench/run.py --backend laya --tasks $R/$s.jsonl --tag "re-new-$s" > $L/re-new-$s.log 2>&1
  need bench/results/laya-laya-re-new-$s.jsonl
  LAYA_MODEL_DIR=$W/laya-ml-r5b CAND_MODE=finders FORCE_TYPE=real_estate_listing python -u bench/run.py --backend laya --tasks $R/$s.jsonl --tag "re-oct-$s" > $L/re-oct-$s.log 2>&1
  need bench/results/laya-laya-re-oct-$s.jsonl
  echo "new $s $(grep -E '"(field_acc|latency_ms_p50|latency_ms_p95)"' $L/re-new-$s.log | tr -d '\n ')"
  echo "oct $s $(grep -E '"(field_acc|latency_ms_p50|latency_ms_p95)"' $L/re-oct-$s.log | tr -d '\n ')"
done
step "RE-PIPELINE-OK"
