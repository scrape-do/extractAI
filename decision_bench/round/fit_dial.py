"""Round v11, second read: the dial between "leave it empty" and "answer", measured on the design sets.

The dial has two parts in ai/engine.py:
  LAYA_TAKE_MIN   old price, rating, review count: where the model's first choice is "none", its best real option is
                  taken anyway when that option's probability reaches the threshold (source tag "laya-take:<p>")
  LAYA_FIELD_MIN  product code: an answer under the threshold is dropped
Input: the engine run with every threshold at zero (zero/<candidate>), so each such answer is there with its
probability. Printed per field and probability band: how many of these answers are right, wrong, or sit on a page
whose screenshot shows no such value. A threshold t keeps exactly the bands from t upwards.

  python fit_dial.py <candidate, e.g. v11-s2>
"""
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "bench"))  # <repo>/bench
from score_gold import gold_value, match  # noqa: E402

RUN = os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "run")   # the run folder (SCRAPE_AI_RUN), else <repo>/data/run (git-ignored)
R = os.path.join(RUN, "training", "2026-11-product-v10")
import os
V = os.environ.get("ROUND", os.path.join(RUN, "training", "2026-12-product-v11"))   # the round folder that holds zero/<name> and table09/<name>
name = sys.argv[1]
CONF = re.compile(r":(\d(?:\.\d+)?)$")
BANDS = [(0, 0.05), (0.05, 0.1), (0.1, 0.2), (0.2, 0.3), (0.3, 0.5), (0.5, 1.01)]
V10 = {"original_price": 0.05, "rating": 0.05, "review_count": 0.1, "sku": 0.05}
out = {}
# FIT_MODES=1: the as-served mode alone (the line is fitted on it; the model-alone table is for the record)
for mk in os.environ.get("FIT_MODES", "1,0").split(","):
    st = collections.defaultdict(collections.Counter)
    for s in ("fresh2", "fresh3", "fresh4", "fresh6"):
        gold = {}
        for line in open(f"{R}/{s}/gold_{s}.jsonl", encoding="utf-8"):
            r = json.loads(line)
            if (r.get("gold") or {}).get("page_ok"):
                gold[r["url"]] = r["gold"]
        for line in open(f"{V}/zero/{name}/preds/{s}-m{mk}.jsonl", encoding="utf-8"):
            r = json.loads(line)
            g = gold.get(r["url"])
            if not g:
                continue
            fields, source = r["pred"].get("fields") or {}, r["pred"].get("source") or {}
            for f in V10:
                tag = str(source.get(f) or "")
                got = fields.get(f)
                m = CONF.search(tag)
                if not m or got in (None, "", []):
                    continue
                if not tag.startswith("laya-take" if f != "sku" else "laya"):
                    continue
                p = float(m.group(1))
                band = next(b for b in BANDS if b[0] <= p < b[1])
                want = gold_value(g, f)
                st[(f, band)]["none shown" if want is None else "right" if match(f, got, want, g) else "wrong"] += 1
    print(f"\n== {'both readers' if mk == '1' else 'model alone'}")
    for f in V10:
        print(f"  {f} (v10 line: {V10[f]})")
        for b in BANDS:
            c = st.get((f, b))
            if c:
                print(f"     p {b[0]:.2f} to {min(b[1], 1):.2f}: right {c['right']:>4}   wrong {c['wrong']:>4}   on a page that shows none {c['none shown']:>4}")
                out[f"m{mk}/{f}/{b[0]}"] = dict(c)
json.dump(out, open(f"{V}/fit_dial_{name}.json", "w", encoding="utf-8"), indent=1)
