"""Candidate recall exactly as the engine builds candidates (finders + span model), for a given span model.
  SPANS_MODEL=<path or hub id> python ai/recall_spans.py --tasks t.jsonl --limit 500
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from candidates import Page  # noqa: E402
from fields import FIELDS  # noqa: E402
from eval import same, visible  # noqa: E402
import engine  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--limit", type=int, default=500)
a = ap.parse_args()
tot = Counter()
per = defaultdict(Counter)
n = 0
for line in open(a.tasks, encoding="utf-8"):
    t = json.loads(line)
    if not t["truth"]:
        continue
    n += 1
    if n > a.limit:
        break
    page = Page(t["hidden"], t["url"])
    text = page.text(10**7)
    fields = FIELDS.get(t["site_type"], [])
    cache = {}
    for name, truth in t["truth"].items():
        f = next((x for x in fields if x["name"] == name), None)
        if not f or not f.get("question"):
            continue
        cands = engine.field_candidates(page, f, fields, cache)
        hit = any(same(c["value"], truth) for c in cands)
        tot["n"] += 1
        tot["hit"] += hit
        per[name]["n"] += 1
        per[name]["hit"] += hit
        if visible(truth, text):  # the v3 key scores only values a reader can see on the page
            tot["vn"] += 1
            tot["vhit"] += hit
print(f"model={os.environ.get('SPANS_MODEL', 'base')} pages={min(n, a.limit)} fields={tot['n']} RECALL={100 * tot['hit'] / max(tot['n'], 1):.1f}%"
      f"  visible-only: fields={tot['vn']} RECALL={100 * tot['vhit'] / max(tot['vn'], 1):.1f}%")
print("  " + "  ".join(f"{k} {v['hit']}/{v['n']}" for k, v in sorted(per.items(), key=lambda kv: -kv[1]["n"])))
