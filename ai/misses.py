"""Candidate misses, field by field: the true value next to what the finders offered instead.
  SPANS=off python ai/misses.py --tasks t.jsonl --fields address,rating,review_count,sku --limit 400 --show 8
"""
import argparse
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from candidates import Page  # noqa: E402
from fields import FIELDS  # noqa: E402
from eval import same, visible  # noqa: E402
import engine  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--fields", required=True)
ap.add_argument("--limit", type=int, default=400)
ap.add_argument("--show", type=int, default=8)
ap.add_argument("--where", action="store_true", help="also print the smallest element whose text holds the true value")
a = ap.parse_args()


def where(page, truth):
    from candidates import clean_ws
    from make_spans import surface_forms
    forms = [f for f in surface_forms(truth) if len(f) >= 2] if not isinstance(truth, str) or truth.replace(".", "").isdigit() else [truth]
    best = None
    for el in page.doc.iter():
        if not isinstance(el.tag, str) or el.tag in ("script", "style", "html", "body", "head", "title"):
            continue
        txt = clean_ws(el.text_content())
        if len(txt) <= 400 and any(f.lower() in txt.lower() for f in forms) and (best is None or len(txt) < len(best[1])):
            best = (el, txt)
    if not best:
        return "not found in any element"
    el, txt = best
    p = el.getparent()
    ptxt = clean_ws(p.text_content())[:140] if p is not None else ""
    return f"<{el.tag} class={(el.get('class') or '')[:50]!r} id={(el.get('id') or '')[:30]!r}> {txt[:100]!r}  || parent <{p.tag if p is not None else ''} class={((p.get('class') or '') if p is not None else '')[:40]!r}> {ptxt!r}"
want = a.fields.split(",")
stats, shown = Counter(), Counter()
n = 0
for line in open(a.tasks, encoding="utf-8"):
    t = json.loads(line)
    if not t["truth"]:
        continue
    n += 1
    if n > a.limit:
        break
    names = [k for k in t["truth"] if k in want]
    if not names:
        continue
    fields = FIELDS.get(t["site_type"], [])
    page = Page(t["hidden"], t["url"])
    cache = {}
    for name in names:
        f = next((x for x in fields if x["name"] == name), None)
        if not f or not f.get("question"):
            continue
        truth = t["truth"][name]
        cands = engine.field_candidates(page, f, fields, cache)
        hit = any(same(c["value"], truth) for c in cands)
        vis = visible(truth, page.text())
        stats[name, "n"] += 1
        stats[name, "hit"] += hit
        stats[name, "visible"] += vis
        stats[name, "no_cands"] += not cands
        if not hit and shown[name] < a.show:
            shown[name] += 1
            print(f"--- {name} [{t['site_type']}] visible={vis} {t['url'][:100]}")
            print(f"    truth ({type(truth).__name__}) = {json.dumps(truth, ensure_ascii=False)[:160]}")
            print(f"    cands = {json.dumps([c['value'] for c in cands[:6]], ensure_ascii=False)[:320]}")
            if a.where and vis:
                print(f"    where = {where(page, truth)}")
print()
for name in want:
    print(f"{name:14} n={stats[name, 'n']:4} hit={stats[name, 'hit']:4} visible={stats[name, 'visible']:4} no_cands={stats[name, 'no_cands']:4}")
