"""Candidate recall per CAND_MODE and option cap K: is the true value among the first K options Laya would see?
Span model off (CPU test). Visible labelled fields only.
  python ai/recall_modes.py --tasks tasks_crux_dev_v4.jsonl --type ecommerce_product --out res.json"""
import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from candidates import Page  # noqa: E402
from fields import FIELDS  # noqa: E402
from eval import same, visible  # noqa: E402
import cand_modes  # noqa: E402
import engine  # noqa: E402
import spans  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--type", default="ecommerce_product")
ap.add_argument("--limit", type=int, default=0)
ap.add_argument("--modes", default="finders,elements,markdown")
ap.add_argument("--ks", default="5,10,20,40")
ap.add_argument("--out", default="")
a = ap.parse_args()
spans.ENABLED = False
ks = [int(x) for x in a.ks.split(",")]
modes = a.modes.split(",")
hit = {m: {k: Counter() for k in ks} for m in modes}
ncand = defaultdict(list)
ms = defaultdict(float)
nf = Counter()
pages = 0
for line in open(a.tasks, encoding="utf-8"):
    t = json.loads(line)
    if t["site_type"] != a.type or not t["truth"]:
        continue
    pages += 1
    if a.limit and pages > a.limit:
        break
    page = Page(t["hidden"], t["url"])
    text = page.text(10**7)
    fields = FIELDS[a.type]
    for name, truth in t["truth"].items():
        f = next((x for x in fields if x["name"] == name), None)
        if not f or not f.get("question") or not visible(truth, text):
            continue
        nf[name] += 1
        for m in modes:
            cand_modes.MODE, cand_modes.K = m, max(ks)
            t0 = time.time()
            c = engine.field_candidates(page, f, fields, {})
            ms[m] += time.time() - t0
            ncand[m].append(len(c))
            pos = next((i for i, x in enumerate(c) if same(x["value"], truth)), None)
            for k in ks:
                hit[m][k][name] += pos is not None and pos < k
N = sum(nf.values())
res = {"pages": pages, "fields": N, "per_field_n": dict(nf), "modes": {}}
print(f"{os.path.basename(a.tasks)} {a.type}: {pages} pages, {N} visible labelled fields (span model off)")
print(f"{'mode':10}" + "".join(f"{'@' + str(k):>8}" for k in ks) + f"{'avg opts':>10}{'ms/page':>9}   per field @20")
for m in modes:
    r = {k: 100 * sum(hit[m][k].values()) / N for k in ks}
    pf = {name: round(100 * hit[m][20 if 20 in ks else ks[-1]][name] / nf[name], 1) for name in nf}
    res["modes"][m] = {"recall_at": {str(k): round(v, 1) for k, v in r.items()}, "avg_options": round(sum(ncand[m]) / len(ncand[m]), 1),
                       "ms_per_page": round(1000 * ms[m] / pages, 1), "per_field_at20": pf}
    print(f"{m:10}" + "".join(f"{r[k]:>7.1f}%" for k in ks) + f"{sum(ncand[m]) / len(ncand[m]):>10.1f}{1000 * ms[m] / pages:>9.0f}   "
          + ", ".join(f"{k} {v:.0f}%" for k, v in pf.items()))
if a.out:
    json.dump(res, open(a.out, "w", encoding="utf-8"), indent=1)
