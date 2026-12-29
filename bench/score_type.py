"""Score run.py-style rows on one page type (headline key: title alternatives count), with precision at a threshold.
  python bench/score_type.py --tasks tasks.jsonl --type ecommerce_product --at 0.92 results1.jsonl [results2.jsonl ...]"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import same  # noqa: E402
from coverage import confidence, title_alternatives  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--type", required=True)
ap.add_argument("--at", type=float, default=0.92)
ap.add_argument("results", nargs="+")
a = ap.parse_args()
tasks = {t["url"]: t for t in map(json.loads, open(a.tasks, encoding="utf-8")) if t["site_type"] == a.type}
alts = {}
for path in a.results:
    rows = [r for r in map(json.loads, open(path, encoding="utf-8")) if r["url"] in tasks]
    per, pts, ms, typed = collections.defaultdict(lambda: [0, 0]), [], [], 0
    for r in rows:
        t, p = tasks[r["url"]], r.get("pred") or {}
        f, src = p.get("fields") or {}, p.get("source") or {}
        typed += p.get("site_type") == a.type
        if "ms" in p:
            ms.append(p["ms"])
        for k, v in t["truth"].items():
            got = f.get(k)
            ok = got not in (None, "") and same(got, v)
            if not ok and k == "title" and got not in (None, ""):
                if r["url"] not in alts:
                    alts[r["url"]] = title_alternatives(t)
                ok = any(same(got, x) for x in alts[r["url"]])
            per[k][0] += ok
            per[k][1] += 1
            pts.append((confidence(src.get(k)) if got not in (None, "") else None, ok))
    n = len(pts)
    ret = [ok for c, ok in pts if c is not None and c >= a.at]
    ms.sort()
    lat = f" | p50 {ms[len(ms) // 2]} ms, p95 {ms[int(len(ms) * .95)]} ms" if ms else ""
    print(f"{os.path.basename(path)}: {len(rows)} pages, {n} fields | type as {a.type} {typed}/{len(rows)} | fields right "
          f"{100 * sum(ok for _, ok in pts) / n:.1f}% | at {a.at}: precision {100 * sum(ret) / max(len(ret), 1):.1f}%, "
          f"returned {100 * len(ret) / n:.1f}%{lat}")
    print("   " + ", ".join(f"{k} {100 * x / y:.0f}%" for k, (x, y) in sorted(per.items(), key=lambda z: -z[1][1])))
