"""Balanced sample of the harvested URLs: per-type quotas, rare types taken in full, max N per host.
  python corpus_tools/sample_urls.py --urls urls.jsonl --out sample.jsonl
"""
import argparse
import json
import random
from collections import defaultdict

QUOTA = {  # schema.org type -> max URLs
    "Product": 25000, "JobPosting": 12000, "Recipe": 10000, "LocalBusiness": 8000, "Event": 8000, "ItemList": 8000,
    "NewsArticle": 6000, "Restaurant": 5000, "Book": 5000, "Movie": 5000, "Article": 3000, "BlogPosting": 2000,
}  # anything not listed (Car, Vehicle, Course, Hotel, real estate, apps, games...) is taken in full

ap = argparse.ArgumentParser()
ap.add_argument("--urls", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--per-host", type=int, default=3)
a = ap.parse_args()
rnd = random.Random(11)
by_type = defaultdict(list)
for line in open(a.urls, encoding="utf-8"):
    r = json.loads(line)
    by_type[r["type"]].append(r)
out, per_host = [], defaultdict(int)
for t, rows in by_type.items():
    rnd.shuffle(rows)
    q, n = QUOTA.get(t, 10 ** 9), 0
    for r in rows:
        if n >= q or per_host[r["host"]] >= a.per_host:
            continue
        per_host[r["host"]] += 1
        out.append(r)
        n += 1
rnd.shuffle(out)
with open(a.out, "w", encoding="utf-8") as f:
    for r in out:
        f.write(json.dumps(r) + "\n")
counts = defaultdict(int)
for r in out:
    counts[r["type"]] += 1
print(len(out), "urls from", len(per_host), "hosts")
print(json.dumps(dict(sorted(counts.items(), key=lambda kv: -kv[1]))))
