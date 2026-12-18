"""Per-field confidence thresholds for one page type: fit on one run (dev), apply unchanged to another (test).
For each field, the lowest threshold whose returned values reach the target precision on the fit set (most coverage);
fields with too few dev examples share one pooled threshold. Empirical, not a statistical guarantee.
  python bench/field_thresholds.py --type ecommerce_product --fit-tasks dev.jsonl --fit dev_rows.jsonl \
      --test-tasks test.jsonl --test test_rows.jsonl [--target 0.95] [--min-n 80] [--out thresholds.json]"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import same  # noqa: E402
from coverage import confidence, title_alternatives  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--type", required=True)
ap.add_argument("--fit-tasks", required=True)
ap.add_argument("--fit", required=True)
ap.add_argument("--test-tasks", required=True)
ap.add_argument("--test", required=True)
ap.add_argument("--target", type=float, default=0.95)
ap.add_argument("--min-n", type=int, default=80, help="fields with fewer fit examples share the pooled threshold")
ap.add_argument("--global-at", type=float, default=0.92)
ap.add_argument("--out", default="")
a = ap.parse_args()


def load(tasks_path, rows_path):
    tasks = {t["url"]: t for t in map(json.loads, open(tasks_path, encoding="utf-8")) if t["site_type"] == a.type}
    pts = {}  # field -> [(confidence or None, ok)]
    for r in map(json.loads, open(rows_path, encoding="utf-8")):
        t = tasks.get(r["url"])
        if not t:
            continue
        p = r.get("pred") or {}
        f, src = p.get("fields") or {}, p.get("source") or {}
        for k, v in t["truth"].items():
            got = f.get(k)
            if got in (None, ""):
                pts.setdefault(k, []).append((None, False))
                continue
            ok = same(got, v) or (k == "title" and any(same(got, x) for x in title_alternatives(t)))
            pts.setdefault(k, []).append((confidence(src.get(k)), ok))
    return pts


def at(points, th):
    ret = [ok for c, ok in points if c is not None and c >= th]
    return (sum(ret) / len(ret) if ret else 0.0), len(ret) / max(len(points), 1), len(ret)


def fit(points):
    best = None
    for i in range(0, 101):
        th = i / 100
        prec, cov, n = at(points, th)
        if n and prec >= a.target and (best is None or cov > best[1]):
            best = (th, cov)
    return best[0] if best else 1.01  # nothing reaches the target: withhold the field


fit_pts, test_pts = load(a.fit_tasks, a.fit), load(a.test_tasks, a.test)
small = [k for k, v in fit_pts.items() if len(v) < a.min_n]
pooled = fit([x for k in small for x in fit_pts[k]]) if small else None
th = {k: (pooled if k in small else fit(v)) for k, v in fit_pts.items()}
rows, all_g, all_f = [], [], []
for k in sorted(test_pts, key=lambda k: -len(test_pts[k])):
    pts = test_pts[k]
    t = th.get(k, pooled if pooled is not None else a.global_at)
    pg, cg, _ = at(pts, a.global_at)
    pf, cf, _ = at(pts, t)
    all_g += [(c, ok) for c, ok in pts]
    rows.append({"field": k, "n_fit": len(fit_pts.get(k, [])), "n_test": len(pts), "threshold": t, "pooled": k in small,
                 "global": {"precision": round(100 * pg, 1), "returned": round(100 * cg, 1)},
                 "per_field": {"precision": round(100 * pf, 1), "returned": round(100 * cf, 1)}})
    all_f += [(1.0 if (c is not None and c >= t) else None, ok) for c, ok in pts]
pg, cg, _ = at(all_g, a.global_at)
pf, cf, _ = at(all_f, 1.0)
print(f"{a.type}: thresholds fitted on {os.path.basename(a.fit)} for {100 * a.target:.0f}% precision, applied to {os.path.basename(a.test)}")
print(f"{'field':14}{'fit n':>6}{'test n':>7}{'thresh':>8}   global {a.global_at}: prec / returned   per-field: prec / returned")
for r in rows:
    print(f"{r['field']:14}{r['n_fit']:>6}{r['n_test']:>7}{r['threshold']:>8.2f}{'*' if r['pooled'] else ' '}  "
          f"{r['global']['precision']:>8.1f}% / {r['global']['returned']:>5.1f}%        {r['per_field']['precision']:>6.1f}% / {r['per_field']['returned']:>5.1f}%")
print(f"{'ALL':14}{'':>6}{len(all_g):>7}{'':>9}  {100 * pg:>8.1f}% / {100 * cg:>5.1f}%        {100 * pf:>6.1f}% / {100 * cf:>5.1f}%")
print("* pooled threshold (fewer than", a.min_n, "fit examples)")
if a.out:
    json.dump({"type": a.type, "target": a.target, "fit": os.path.basename(a.fit), "test": os.path.basename(a.test),
               "fields": rows, "all": {"global": [round(100 * pg, 1), round(100 * cg, 1)], "per_field": [round(100 * pf, 1), round(100 * cf, 1)]}},
              open(a.out, "w", encoding="utf-8"), indent=1)
