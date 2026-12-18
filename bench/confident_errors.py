"""The values a run returned with high confidence that the key calls wrong, grouped by field: what caps precision.
  python bench/confident_errors.py --tasks tasks_crux_dev_v4.jsonl --min 0.9 bench/results/laya-laya-r2new-dev-v4.jsonl
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import same  # noqa: E402
from coverage import confidence  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--min", type=float, default=0.9)
ap.add_argument("--show", type=int, default=6)
ap.add_argument("results")
a = ap.parse_args()
tasks = {t["url"]: t for t in (json.loads(l) for l in open(a.tasks, encoding="utf-8"))}
n_ret, wrong, ex = Counter(), Counter(), defaultdict(list)
for l in open(a.results, encoding="utf-8"):
    r = json.loads(l)
    t = tasks.get(r["url"])
    if not t:
        continue
    p = r.get("pred") or {}
    fields, source = p.get("fields") or {}, p.get("source") or {}
    for k, v in t["truth"].items():
        got = fields.get(k)
        c = confidence(source.get(k))
        if got in (None, "") or c is None or c < a.min:
            continue
        n_ret[k] += 1
        if not same(got, v):
            wrong[k] += 1
            ex[k].append((r["url"], v, got, source.get(k), p.get("site_type"), t["site_type"]))
print(f"returned with confidence >= {a.min}: {sum(n_ret.values())}, wrong {sum(wrong.values())} "
      f"({100 * sum(wrong.values()) / max(sum(n_ret.values()), 1):.1f}%)")
for k, w in wrong.most_common():
    print(f"\n{k}: {w} wrong of {n_ret[k]} returned")
    for url, v, got, src, pst, tst in ex[k][: a.show]:
        print(f"   {url[:80]}  [{tst}{' -> ' + pst if pst != tst else ''}]")
        print(f"      key={json.dumps(v, ensure_ascii=False)[:90]}  got={json.dumps(got, ensure_ascii=False)[:90]}  ({src})")
