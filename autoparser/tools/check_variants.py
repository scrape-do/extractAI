"""Re-score every stored check under other overlap rules, to compare how often each rule degrades / repairs.

  python tools/check_variants.py
Reads comparisons + Laya outputs from data/autoparser.db. Prints, per variant: checks >= 0.95 (good), < 0.80 (degrade),
< 0.50 (repair at once). Variants: OVERLAP_MIN_CONF x what a field counts as when Laya has no value.
"""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import overlap  # noqa: E402

db = sqlite3.connect(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "autoparser.db"))
rows = []
for rid, pf in db.execute("select request_id, per_field from comparisons"):
    conf = json.loads(db.execute("select confidence from outputs where request_id=? and source='laya'", (rid,)).fetchone()[0])
    rows.append((json.loads(pf), conf))
print(f"{len(rows)} stored checks")
print(f"{'min_conf':>8} {'laya empty':>11} {'good>=.95':>10} {'<.80':>6} {'<.50':>6}")
for min_conf in (0.0, 0.5, 0.8):
    for empty in ("counts", "skipped"):
        good = low = brk = 0
        for pf, conf in rows:
            agreed = union = 0
            for n, x in pf.items():
                a, b, c = x.get("parser"), x.get("laya"), conf.get(n)
                if overlap._empty(b):
                    if empty == "skipped" or overlap._empty(a):
                        continue
                elif c is not None and c < min_conf:
                    continue
                union += 1
                agreed += (not overlap._empty(a)) and (not overlap._empty(b)) and overlap.same(a, b)
            ov = agreed / union if union else 1.0
            good += ov >= 0.95
            low += ov < 0.80
            brk += ov < 0.50
        print(f"{min_conf:>8} {empty:>11} {good:>10} {low:>6} {brk:>6}")
