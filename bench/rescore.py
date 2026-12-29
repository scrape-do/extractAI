"""Re-score saved per-page predictions against a (re)labelled tasks file, without re-running any model.
  python bench/rescore.py --tasks tasks_1500_v2.jsonl bench/results/*.jsonl
Latency/throughput are copied from the run's own summary; accuracy is recomputed.
"""
import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import same  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--title-alts", action="store_true", help="a title is also right when it is the page's h1 or <title> text")
ap.add_argument("results", nargs="+")
a = ap.parse_args()
ALTS = {}  # url -> the page's own headings, parsed once for every run


def title_ok(got, t):
    if t["url"] not in ALTS:
        from coverage import title_alternatives
        ALTS[t["url"]] = title_alternatives(t)
    return any(same(got, x) for x in ALTS[t["url"]])
truth = {}
for l in open(a.tasks, encoding="utf-8"):
    t = json.loads(l)
    truth[t["url"]] = t
rows = []
for pat in a.results:
    for path in glob.glob(pat):
        n = t_ok = f_tot = f_ok = 0
        for l in open(path, encoding="utf-8"):
            r = json.loads(l)
            t = truth.get(r["url"])
            if not t:
                continue
            p = r.get("pred") or {}
            n += 1
            t_ok += p.get("site_type") == t["site_type"]
            for k, v in t["truth"].items():
                f_tot += 1
                got = (p.get("fields") or {}).get(k)
                f_ok += got is not None and (same(got, v) or (a.title_alts and k == "title" and title_ok(got, t)))
        if n < 1000:
            continue  # only full test-set runs
        summ = path[:-1] if path.endswith(".jsonl") else path
        s = json.load(open(summ)) if os.path.exists(summ) else {}
        rows.append((f_ok / max(f_tot, 1), os.path.basename(path)[:-6], t_ok / n, n, s.get("latency_ms_p50"), s.get("latency_ms_p95"), s.get("throughput_pages_s"), s.get("concurrency")))
print(f"{'run':55} {'site type':>9} {'fields':>7} {'p50':>6} {'p95':>6} {'pg/s':>6} conc")
for fa, name, ta, n, p50, p95, tp, conc in sorted(rows, reverse=True):
    print(f"{name:55} {100 * ta:8.1f}% {100 * fa:6.1f}% {p50 or '-':>6} {p95 or '-':>6} {tp or '-':>6} {conc}")
