"""Side-by-side fields-right for several runs on one task set (same answer key, same rules as score_fields.py).
  python bench/compare_fields.py --tasks product_test.jsonl B=run_b.jsonl v5=run_v5.jsonl
Prints a markdown table: one row per labelled field, plus "all labelled fields" (micro average) and "filled".
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import same  # noqa: E402
from coverage import title_alternatives  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--type", default="ecommerce_product")
ap.add_argument("--fields", default="title,price,original_price,currency,in_stock,brand,sku,image,description,rating,review_count")
ap.add_argument("runs", nargs="+", help="label=path.jsonl")
a = ap.parse_args()
tasks = {t["url"]: t for t in map(json.loads, open(a.tasks, encoding="utf-8")) if t["site_type"] == a.type}
F = a.fields.split(",")


def score(path):
    rows = {r["url"]: r for r in map(json.loads, open(path, encoding="utf-8")) if r["url"] in tasks}
    lab, right, filled = collections.Counter(), collections.Counter(), collections.Counter()
    for url, t in tasks.items():
        f = ((rows.get(url) or {}).get("pred") or {}).get("fields") or {}
        for k in F:
            got = f.get(k)
            has = got not in (None, "", [])
            filled[k] += has
            if k in t["truth"]:
                lab[k] += 1
                right[k] += has and (same(got, t["truth"][k]) or (k == "title" and any(same(got, x) for x in title_alternatives(t))))
    return lab, right, filled, len(rows)


runs = [(s.split("=", 1)[0], score(s.split("=", 1)[1])) for s in a.runs]
lab = runs[0][1][0]
print(f"{os.path.basename(a.tasks)}: {len(tasks)} pages; " + ", ".join(f"{n} {r[3]} rows" for n, r in runs))
print("| Field (labelled) | " + " | ".join(n for n, _ in runs) + " |")
print("|---|" + "---|" * len(runs))
for k in F:
    if lab[k]:
        print(f"| {k} ({lab[k]}) | " + " | ".join(f"{100 * r[1][k] / lab[k]:.1f}%" for _, r in runs) + " |")
tot = sum(lab.values())
print(f"| **all labelled ({tot})** | " + " | ".join(f"**{100 * sum(r[1].values()) / tot:.1f}%**" for _, r in runs) + " |")
print("| filled, all fields | " + " | ".join(f"{100 * sum(r[2].values()) / (len(tasks) * len(F)):.0f}%" for _, r in runs) + " |")
