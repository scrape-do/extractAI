"""Candidate recall: our finders vs GLiNER2 spans vs their union, on prepared tasks (structured data hidden).
  python ai/recall_union.py --tasks tasks_1500.jsonl --limit 500
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "bench"))
from candidates import Page, dom_candidates, PARSERS  # noqa: E402
from fields import FIELDS  # noqa: E402
from eval import same  # noqa: E402
from run import LABELS  # noqa: E402  (field -> natural-language label used for GLiNER2)

ap = argparse.ArgumentParser()
ap.add_argument("--tasks", required=True)
ap.add_argument("--limit", type=int, default=500)
ap.add_argument("--threshold", type=float, default=0.2)
a = ap.parse_args()

from gliner2 import AutoExtractor
model = AutoExtractor.from_pretrained("fastino/gliner2.5-multi-v1", map_location="cuda")


def spans(text, names):
    labels = [LABELS[n] for n in names if n in LABELS]
    if not labels:
        return {}
    try:
        res = model.extract_entities(text, labels, include_confidence=True, threshold=a.threshold)
    except TypeError:
        res = model.extract_entities(text, labels, include_confidence=True)
    ents = res.get("entities", res) if isinstance(res, dict) else {}
    out = {}
    for n in names:
        vals = ents.get(LABELS.get(n), []) if n in LABELS else []
        vs = []
        for v in (vals if isinstance(vals, list) else [vals]):
            t = v.get("text") if isinstance(v, dict) else v
            if t:
                vs.append(t)
        out[n] = vs
    return out


stats = defaultdict(Counter)
n_tasks = 0
for line in open(a.tasks, encoding="utf-8"):
    t = json.loads(line)
    if not t["truth"]:
        continue
    n_tasks += 1
    if n_tasks > a.limit:
        break
    page = Page(t["hidden"], t["url"])
    text = page.title_tag + "\n" + page.text(12000)
    fs = {f["name"]: f for f in FIELDS.get(t["site_type"], [])}
    sp = spans(text, list(t["truth"]))
    for name, truth in t["truth"].items():
        f = fs.get(name)
        ours = [c["value"] for c in dom_candidates(page, f)] if f else []
        raw = sp.get(name, [])
        parsed = []
        for v in raw:
            p = PARSERS[f["kind"]](v) if f and f["kind"] in PARSERS else None
            parsed.append(p.get("value") if isinstance(p, dict) else (p if p is not None else v))
        o = any(same(v, truth) for v in ours)
        g = any(same(v, truth) for v in parsed)
        s = stats[name]
        s["n"] += 1; s["ours"] += o; s["gliner"] += g; s["union"] += (o or g); s["gl_cands"] += len(parsed)
tot = Counter()
for s in stats.values():
    tot.update(s)
print(f"{n_tasks - 1} pages, {tot['n']} fields: ours {100 * tot['ours'] / tot['n']:.1f}%  gliner {100 * tot['gliner'] / tot['n']:.1f}%  "
      f"UNION {100 * tot['union'] / tot['n']:.1f}%  (gliner cands/field {tot['gl_cands'] / tot['n']:.1f})")
for name, s in sorted(stats.items(), key=lambda kv: -kv[1]["n"])[:14]:
    print(f"  {name:14} n={s['n']:4}  ours {100 * s['ours'] / s['n']:5.1f}%  gliner {100 * s['gliner'] / s['n']:5.1f}%  union {100 * s['union'] / s['n']:5.1f}%")
