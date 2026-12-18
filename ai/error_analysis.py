"""Why is a field wrong? For a Laya results jsonl + its tasks:
  correct | type_miss (wrong site type, field never asked) | no_candidate (truth not among candidates)
  | wrong_pick (truth was a candidate, another one was chosen) | empty (nothing returned although a candidate existed)
  python ai/error_analysis.py --results bench/results/laya-laya-ft-r1.jsonl --tasks tasks_1500.jsonl
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from candidates import Page, dom_candidates  # noqa: E402
from fields import FIELDS  # noqa: E402
from eval import same  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--results", required=True)
ap.add_argument("--tasks", required=True)
a = ap.parse_args()
tasks = {json.loads(l)["url"]: json.loads(l) for l in open(a.tasks, encoding="utf-8")}
cause = Counter()
per_field = defaultdict(Counter)
per_type = defaultdict(Counter)
span_caches = {}
for line in open(a.results, encoding="utf-8"):
    r = json.loads(line)
    t = tasks.get(r["url"])
    if not t:
        continue
    pred = r["pred"] or {}
    got_type = pred.get("site_type")
    page = None
    for name, truth in t["truth"].items():
        got = (pred.get("fields") or {}).get(name)
        if got is not None and same(got, truth):
            c = "correct"
        elif got_type != t["site_type"] and name not in {f["name"] for f in FIELDS.get(got_type, [])}:
            c = "type_miss"
        else:
            page = page or Page(t["hidden"], t["url"])
            f = next((f for f in FIELDS.get(t["site_type"], []) if f["name"] == name), None)
            import engine  # same candidate set as the engine at runtime (finders + spans)
            cache = span_caches.setdefault(r["url"], {})
            cands = engine.field_candidates(page, f, FIELDS.get(t["site_type"], []), cache) if f else []
            if not any(same(x["value"], truth) for x in cands):
                c = "no_candidate"
            elif got is None:
                c = "empty"
            else:
                c = "wrong_pick"
        cause[c] += 1
        per_field[name][c] += 1
        per_type[t["site_type"]][c] += 1
n = sum(cause.values())
print(f"{n} judged fields: " + ", ".join(f"{k} {v} ({100 * v / n:.1f}%)" for k, v in cause.most_common()))
print("\nby field (top 15):")
for name, c in sorted(per_field.items(), key=lambda kv: -sum(kv[1].values()))[:15]:
    tot = sum(c.values())
    print(f"  {name:14} n={tot:4}  " + "  ".join(f"{k}={100 * v / tot:.0f}%" for k, v in c.most_common()))
print("\nby site type:")
for st, c in sorted(per_type.items(), key=lambda kv: -sum(kv[1].values())):
    tot = sum(c.values())
    print(f"  {st:20} n={tot:4}  " + "  ".join(f"{k}={100 * v / tot:.0f}%" for k, v in c.most_common()))
