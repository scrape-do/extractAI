"""Per-field fill rate and accuracy for one page type (24 Oct 2026 goal: every product page gets every field).
  filled      share of pages where the model returned a value
  right       share of labelled fields the model got right (empty counts as wrong)
  precision   right / filled, on labelled fields
  fill-ins    values returned by the required-field fallback (source laya-fill)
  python bench/score_fields.py --tasks product_demo_v5.jsonl run1.jsonl [run2.jsonl ...]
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
ap.add_argument("--fields", default="title,price,currency,in_stock,brand,sku,image,description,original_price,rating,review_count")
ap.add_argument("results", nargs="+")
a = ap.parse_args()
tasks = {t["url"]: t for t in map(json.loads, open(a.tasks, encoding="utf-8")) if t["site_type"] == a.type}
F = a.fields.split(",")
for path in a.results:
    rows = [r for r in map(json.loads, open(path, encoding="utf-8")) if r["url"] in tasks]
    filled, lab, right, lab_filled, fills = (collections.Counter() for _ in range(5))
    for r in rows:
        t, p = tasks[r["url"]], r.get("pred") or {}
        f, src = p.get("fields") or {}, p.get("source") or {}
        for k in F:
            got = f.get(k)
            has = got not in (None, "", [])
            filled[k] += has
            fills[k] += str(src.get(k, "")).startswith("laya-fill")
            if k in t["truth"]:
                lab[k] += 1
                lab_filled[k] += has
                ok = has and (same(got, t["truth"][k]) or (k == "title" and any(same(got, x) for x in title_alternatives(t))))
                right[k] += ok
    n = len(rows)
    print(f"\n{os.path.basename(path)}: {n} pages")
    print(f"{'field':15}{'filled':>8}{'labelled':>10}{'right':>8}{'precision':>11}{'fill-ins':>10}")
    for k in F:
        rr = f"{100 * right[k] / lab[k]:.1f}%" if lab[k] else "-"
        pr = f"{100 * right[k] / lab_filled[k]:.1f}%" if lab_filled[k] else "-"
        print(f"{k:15}{100 * filled[k] / max(n, 1):>7.0f}%{lab[k]:>10}{rr:>8}{pr:>11}{fills[k]:>10}")
