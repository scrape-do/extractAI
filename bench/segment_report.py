"""Fields right per page segment (platform, framework, selector style, language, size) for one or more runs.
  python bench/segment_report.py --tasks a.jsonl,b.jsonl --type ecommerce_product \
      --run "October, type guessed=r1.jsonl,r2.jsonl" --run "October, type given=g1.jsonl,g2.jsonl" --out seg.json
A run's result files are matched to the tasks by URL. Headline key (a title also counts when it is the page's h1/<title>).
"""
import argparse
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "ai"))
from common import same  # noqa: E402
from coverage import title_alternatives  # noqa: E402
from segments import segment  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--type", default="ecommerce_product")
ap.add_argument("--run", action="append", required=True, help='"name=path1,path2"')
ap.add_argument("--min-pages", type=int, default=8, help="segments with fewer pages fold into 'other'")
ap.add_argument("--out", default="")
a = ap.parse_args()

tasks = {}
for p in a.tasks.split(","):
    for t in map(json.loads, open(p, encoding="utf-8")):
        if t["site_type"] == a.type:
            tasks[t["url"]] = t
seg = {u: segment(t["hidden"], u) for u, t in tasks.items()}
runs = {}
for spec in a.run:
    name, paths = spec.split("=", 1)
    preds = {}
    for p in paths.split(","):
        for r in map(json.loads, open(p, encoding="utf-8")):
            if r["url"] in tasks:
                preds[r["url"]] = (r.get("pred") or {}).get("fields") or {}
    runs[name] = preds
alts = {}


def right(url, name, field, value):
    got = runs[name].get(url, {}).get(field)
    if got in (None, ""):
        return False
    if same(got, value):
        return True
    if field == "title":
        if url not in alts:
            alts[url] = title_alternatives(tasks[url])
        return any(same(got, x) for x in alts[url])
    return False


dims = ["platform", "framework", "selectors", "lang", "size"]
res = {"pages": len(tasks), "runs": list(runs), "dims": {}}
for d in dims:
    counts = defaultdict(int)
    for u in tasks:
        counts[seg[u][d]] += 1
    keep = {k for k, v in counts.items() if v >= a.min_pages}
    rows = defaultdict(lambda: {"pages": 0, "fields": 0, **{n: 0 for n in runs}})
    for u, t in tasks.items():
        k = seg[u][d] if seg[u][d] in keep else "other"
        rows[k]["pages"] += 1
        for f, v in t["truth"].items():
            rows[k]["fields"] += 1
            for n in runs:
                rows[k][n] += right(u, n, f, v)
    out = []
    for k, r in sorted(rows.items(), key=lambda kv: -kv[1]["pages"]):
        out.append({"segment": k, "pages": r["pages"], "fields": r["fields"],
                    **{n: round(100 * r[n] / max(r["fields"], 1), 1) for n in runs}})
    res["dims"][d] = out
    print(f"\n{d:10} {'pages':>6} {'fields':>7} " + " ".join(f"{n[:22]:>22}" for n in runs))
    for r in out:
        print(f"{r['segment'][:18]:18} {r['pages']:>6} {r['fields']:>7} " + " ".join(f"{r[n]:>21.1f}%" for n in runs))
if a.out:
    json.dump({"segments": {u: s for u, s in seg.items()}, **res}, open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
