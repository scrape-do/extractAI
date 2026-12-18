#!/usr/bin/env bash
# Overnight round 2 for both specialists (24-25 Oct 2026). More data is the lever (learning curves still rising).
#   PRODUCT: ~10k NEW shops from 10 more Web Data Commons Product files -> crawl -> label -> retrain the element
#            method from untuned multilingual Laya on round 1 + round 2 pages -> score (K=10) on the same held-out sets.
#   REAL ESTATE: 2,500 more JSON-LD dump files -> new listing sites -> fresh sitemap URLs -> crawl -> label ->
#            retrain from the October model on round 1+2+3 pages -> score on the same held-out US sites.
set -o pipefail
cd /workspace/scrape-ai && . ../venv-laya/bin/activate
W=/workspace; E=$W/evalsets; R=$W/re; L=$W/logs; mkdir -p $L $W/prod2 $W/rows $W/ckpt
step() { echo "== $(date -u +%H:%M) $*"; }
need() { [ -s "$1" ] || { echo "MISSING $1 - stopping"; exit 1; }; }
count() { local n; n=$(wc -l < "$1" 2>/dev/null || echo 0); [ "$n" -ge "$2" ] || { echo "MISSING: $1 has $n lines, expected >= $2 - stopping"; exit 1; }; echo "$1: $n"; }
export SPANS=0 LABEL_WORKERS=48 CAND_MODE=elements CAND_K=10 SCRAPE_DO_TOKEN=$(cat /workspace/.sdo_token)

# ---------------- product ----------------
step "P1 harvest 10 more Product files"
python -u corpus_tools/harvest_wdc.py --classes Product:10 --extra-files 0 --per-host 3 --seed 99 --out $W/prod2/urls.jsonl > $L/p2_harvest.log 2>&1
count $W/prod2/urls.jsonl 5000
python - <<'PY'
import json, random, collections
from urllib.parse import urlparse
seen = set()
for p in ("/workspace/corpus/manifest.jsonl",):
    for l in open(p): seen.add(json.loads(l)["host"])
for p in ("product_dev", "product_test", "product_wdc"):
    for l in open(f"/workspace/evalsets/{p}.jsonl", encoding="utf-8"):
        seen.add((urlparse(json.loads(l)["url"]).hostname or "").removeprefix("www."))
by = collections.defaultdict(list)
for l in open("/workspace/prod2/urls.jsonl"):
    r = json.loads(l)
    if r["entities"] == 1 and r["host"] not in seen: by[r["host"]].append(r)
rnd = random.Random(99); out = []
for h, ps in by.items(): rnd.shuffle(ps); out += ps[:2]
rnd.shuffle(out)
with open("/workspace/prod2/fetch.jsonl", "w") as f:
    for r in out: f.write(json.dumps(r) + "\n")
print("new hosts", len(by), "urls", len(out), "(round-1 and held-out hosts excluded:", len(seen), ")")
PY
count $W/prod2/fetch.jsonl 3000

step "P2 crawl (cap 70k credits)"
python -u corpus_tools/fetch_bulk.py --urls $W/prod2/fetch.jsonl --out $W/prod2/corpus --concurrency 60 --max-credits 70000 > $L/p2_fetch.log 2>&1
need $W/prod2/corpus/manifest.jsonl; tail -1 $L/p2_fetch.log

step "P3 label"
python -u ai/make_train.py --corpus $W/prod2/corpus --only-type ecommerce_product --dump-tasks $W/prod2/tasks_raw.jsonl \
  --exclude-tasks $E/product_test.jsonl,$E/product_wdc.jsonl --exclude-only $E/product_dev.jsonl --workers 48 > $L/p2_label.log 2>&1
need $W/prod2/tasks_raw.jsonl
python -u - <<'PY'
import json, sys
sys.path.insert(0, "bench")
import common
n = kept = 0
with open("/workspace/prod2/tasks_all.jsonl", "w", encoding="utf-8") as out:
    for l in open("/workspace/prod2/tasks_raw.jsonl", encoding="utf-8"):
        t = json.loads(l); n += 1
        common.clean_truth(t, visible_only=True)
        if t["truth"]: out.write(json.dumps(t, ensure_ascii=False) + "\n"); kept += 1
    for l in open("/workspace/tasks_prod.jsonl", encoding="utf-8"):
        out.write(l)
print(f"round 2 pages {n}, kept {kept}; + round 1 pages")
PY
count $W/prod2/tasks_all.jsonl 15000

step "P4 rows + train (element method, untuned multilingual base)"
python -u ai/make_train.py --tasks $W/prod2/tasks_all.jsonl --only-type ecommerce_product --kinds pick \
  --exclude-tasks $E/product_test.jsonl,$E/product_wdc.jsonl --exclude-only $E/product_dev.jsonl \
  --out $W/rows/prod2-elements --workers 32 > $L/p2_rows.log 2>&1
need $W/rows/prod2-elements/train.jsonl; tail -4 $L/p2_rows.log
python -u runpod/finetune_laya.py --train $W/rows/prod2-elements/train.jsonl --test $W/rows/prod2-elements/test.jsonl \
  --base multilingual --out $W/ckpt/prod2-elements --epochs 3 > $L/p2_train.log 2>&1
need $W/ckpt/prod2-elements/report.json; grep -E "^(before|after)" $L/p2_train.log

step "P5 score"
for s in dev test wdc dev_scrambled dev_bare; do
  LAYA_MODEL_DIR=$W/ckpt/prod2-elements FORCE_TYPE=ecommerce_product python -u bench/run.py --backend laya --tasks $E/product_$s.jsonl --tag "prod2-$s" > $L/p2-score-$s.log 2>&1
  need bench/results/laya-laya-prod2-$s.jsonl
  echo "prod2 $s $(grep -E '"(field_acc|latency_ms_p50|latency_ms_p95)"' $L/p2-score-$s.log | tr -d '\n ')"
done
step "PRODUCT-ROUND2-OK"

# ---------------- real estate ----------------
step "R1 stream 2,500 more dump files"
python3 - <<'PY'
import random
files = open("/workspace/re/jsonld.list").read().split()
random.Random(26).shuffle(files)
open("/workspace/re/files3.txt", "w").write("\n".join(files[2000:4500]) + "\n")
PY
( cd $R && xargs -P 8 -n 1 bash /workspace/scrape-ai/runpod/stream_re_one.sh < files3.txt ) 2> $L/re3_stream.err
done_n=$(ls $R/lines/*.done | wc -l); echo "streamed files in total: $done_n"
[ "$done_n" -ge 4000 ] || echo "WARNING: only $done_n files streamed (continuing with what there is)"
( cd $R && python3 - <<'PY'
import json, re, glob, collections
from urllib.parse import urlparse
TYPE = re.compile(r'schema\.org/(RealEstateListing|SingleFamilyResidence|House|Apartment|Residence|Accommodation)> <([^>]+)>\s+\.\s*$')
GRAPH = re.compile(r'<([^>]+)>\s+\.\s*$')
types, us = collections.defaultdict(collections.Counter), set()
for f in glob.glob("lines/*.txt"):
    for line in open(f, encoding="utf-8", errors="replace"):
        m = TYPE.search(line)
        if m: types[m.group(2)][m.group(1)] += 1
        elif ("priceCurrency" in line or "addressCountry" in line) and (g := GRAPH.search(line)): us.add(g.group(1))
with open("urls_re3.jsonl", "w") as out:
    for url, c in types.items():
        host = (urlparse(url).hostname or "").removeprefix("www.")
        out.write(json.dumps({"url": url, "host": host, "type": c.most_common(1)[0][0], "entities": sum(c.values()), "us": url in us or host.endswith(".us")}) + "\n")
print("pages", len(types))
PY
)
count $R/urls_re3.jsonl 31000
python - <<'PY'
import json
from urllib.parse import urlparse
done = set(json.load(open("/workspace/re/fresh_urls.json"))["real_estate_listing"])
held = set()
for p in ("/workspace/re/test.jsonl", "/workspace/re/dev.jsonl"):
    for l in open(p, encoding="utf-8"): held.add((urlparse(json.loads(l)["url"]).hostname or "").removeprefix("www."))
best = {}
for l in open("/workspace/re/urls_re3.jsonl"):
    r = json.loads(l)
    if r["type"] == "Accommodation" or r["entities"] > 2 or r["host"] in held or r["host"] in done: continue
    if r["host"] not in best or (r["us"] and not best[r["host"]]["us"]): best[r["host"]] = r
json.dump([{"host": h, "url": r["url"], "us": r["us"]} for h, r in best.items()], open("/workspace/re/sites3.json", "w"))
print("new sites", len(best))
PY
need $R/sites3.json

step "R2 fresh URLs + crawl"
python -u corpus_tools/demo_urls.py --candidates $R/sites3.json --page-type real_estate_listing --want 4 --min 2 --sites 100000 \
  --threads 48 --out $R/fresh_urls3.json > $L/re3_sitemaps.log 2>&1
need $R/fresh_urls3.json
python - <<'PY'
import json
d = json.load(open("/workspace/re/fresh_urls3.json"))["real_estate_listing"]
with open("/workspace/re/fetch3.jsonl", "w") as f:
    for host, urls in d.items():
        for u in urls[1:]: f.write(json.dumps({"url": u, "host": host}) + "\n")
print("sites", len(d))
PY
count $R/fetch3.jsonl 300
python -u corpus_tools/fetch_bulk.py --urls $R/fetch3.jsonl --out $R/corpus3 --concurrency 40 --max-credits 20000 > $L/re3_fetch.log 2>&1
need $R/corpus3/manifest.jsonl; tail -1 $L/re3_fetch.log

step "R3 label + train (from the October model) + score"
python -u ai/make_train.py --corpus $R/corpus3 --only-type real_estate_listing --dump-tasks $R/tasks3_raw.jsonl \
  --exclude-tasks $R/test.jsonl --exclude-only $R/dev.jsonl --workers 48 > $L/re3_label.log 2>&1
need $R/tasks3_raw.jsonl
python -u - <<'PY'
import json, sys
sys.path.insert(0, "bench")
import common
kept = 0
with open("/workspace/re/train3_tasks.jsonl", "w", encoding="utf-8") as out:
    for l in open("/workspace/re/tasks3_raw.jsonl", encoding="utf-8"):
        t = json.loads(l); common.clean_truth(t, visible_only=True)
        if t["truth"]: out.write(json.dumps(t, ensure_ascii=False) + "\n"); kept += 1
    for l in open("/workspace/re/train2_tasks.jsonl", encoding="utf-8"): out.write(l)
print("round 3 new pages kept", kept)
PY
count $R/train3_tasks.jsonl 3300
python -u ai/make_train.py --tasks $R/train3_tasks.jsonl --only-type real_estate_listing --kinds pick \
  --exclude-tasks $R/test.jsonl --exclude-only $R/dev.jsonl --out $W/rows/re3 --workers 32 > $L/re3_rows.log 2>&1
need $W/rows/re3/train.jsonl
python -u runpod/finetune_laya.py --train $W/rows/re3/train.jsonl --test $W/rows/re3/test.jsonl --base $W/laya-ml-r5b \
  --out $W/ckpt/re3-from-oct --epochs 3 > $L/re3_train.log 2>&1
need $W/ckpt/re3-from-oct/report.json; grep -E "^(before|after)" $L/re3_train.log
for s in dev test; do
  LAYA_MODEL_DIR=$W/ckpt/re3-from-oct FORCE_TYPE=real_estate_listing python -u bench/run.py --backend laya --tasks $R/$s.jsonl --tag "re3-$s" > $L/re3-$s.log 2>&1
  need bench/results/laya-laya-re3-$s.jsonl
  echo "re3 $s $(grep -E '"(field_acc|latency_ms_p50|latency_ms_p95)"' $L/re3-$s.log | tr -d '\n ')"
done
step "ROUND2-OVERNIGHT-OK"
