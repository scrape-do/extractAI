"""Candidate recall on the corpus (no model needed): is the true value among the candidates at all?
Truth = the page's own structured data (JSON-LD / meta / itemprop).   python ai/recall.py [--misses FIELD]"""
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from candidates import Page, structured, dom_candidates  # noqa: E402
from fields import FIELDS  # noqa: E402
from eval import EXPECTED, same, visible  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
show = sys.argv[sys.argv.index("--misses") + 1] if "--misses" in sys.argv else None
man = [m for m in json.load(open(os.path.join(ROOT, "corpus", "manifest.json"), encoding="utf-8")) if m["ok"]]
by = defaultdict(lambda: [0, 0, 0, 0])
hidden = defaultdict(int)
for m in man:
    raw = open(os.path.join(ROOT, "corpus", m["industry"], m["host"], m["file"]), encoding="utf-8", errors="replace").read()
    p = Page(raw, m["url"])
    for f in FIELDS.get(EXPECTED.get((m["industry"], m["kind"])), []):
        if not f.get("question") or f["kind"] in ("bool", "items", "currency"):
            continue
        truth, loc = structured(p, f)
        if truth is None:
            continue
        if not visible(truth, p.text(200000)):
            hidden[f["name"]] += 1
            continue
        c = dom_candidates(p, f)
        hit = any(same(x["value"], truth) for x in c)
        r = by[f["name"]]
        r[0] += 1; r[1] += hit; r[2] += bool(c) and same(c[0]["value"], truth); r[3] += len(c)
        if show == f["name"] and not hit:
            print(f"MISS {m['host']:24} truth={str(truth)[:60]!r} ({loc}) cands={[str(x['value'])[:30] for x in c[:6]]}")
print(f"{'field':15}{'n':>4}{'recall':>8}{'first':>8}{'avgC':>6}")
T = [0, 0, 0]
for k, (n, rc, fi, nc) in sorted(by.items(), key=lambda kv: -kv[1][0]):
    print(f"{k:15}{n:>4}{100 * rc // n:>7}%{100 * fi // n:>7}%{nc / n:>6.1f}")
    T[0] += n; T[1] += rc; T[2] += fi
print("not visible on page (excluded):", dict(hidden))
print(f"{'ALL':15}{T[0]:>4}{100 * T[1] // T[0]:>7}%{100 * T[2] // T[0]:>7}%")
