"""Round v11, second read: the page-data table (LAYA_DATA_STANDS) measured exactly on the design sets.

The table lets the page's own data stand where the model's differing answer is less sure than a threshold. Two engine
runs of the candidate, both readers, design sets only:
  zero/     the model's own answers (table off)
  table09/  the table at 0.9 for price, in stock and brand: every answer the table replaced carries the model's
            confidence in its source tag ("structured-stands:0.63")
For a threshold t the table replaces exactly the answers with a confidence under t, so every grid value (0.5 to 0.9)
and "off" follow from these two runs without another run. Printed per field: how many answers each threshold replaces,
how many of them turn a wrong value into a right one (gain) or a right one into a wrong one (loss), and the net.

  python fit_table.py <candidate, e.g. v11-s2>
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
V10 = {"price": 0.7, "in_stock": 0.7, "brand": 0.8}
rows = collections.defaultdict(list)   # field -> (confidence, right with the page's data, right with the model's answer)
for s in ("fresh2", "fresh3", "fresh4", "fresh6"):
    gold = {}
    for line in open(f"{R}/{s}/gold_{s}.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if (r.get("gold") or {}).get("page_ok"):
            gold[r["url"]] = r["gold"]
    hi = {json.loads(l)["url"]: json.loads(l) for l in open(f"{V}/table09/{name}/preds/{s}-m1.jsonl", encoding="utf-8")}
    zero = {json.loads(l)["url"]: json.loads(l) for l in open(f"{V}/zero/{name}/preds/{s}-m1.jsonl", encoding="utf-8")}
    for u, g in gold.items():
        a, z = hi.get(u), zero.get(u)
        if not a or not z:
            continue
        for f in V10:
            tag = str((a["pred"].get("source") or {}).get(f) or "")
            if not tag.startswith("structured-stands"):
                continue
            want = gold_value(g, f)
            if want is None:
                continue   # a screenshot cannot say which of the two is right
            cf = float(CONF.search(tag).group(1))
            ra = bool(match(f, (a["pred"].get("fields") or {}).get(f), want, g))
            rz = bool(match(f, (z["pred"].get("fields") or {}).get(f), want, g))
            rows[f].append((cf, ra, rz))
out = {}
for f in V10:
    print(f"\n{f}: answers the table would replace, by threshold (v10 line: {V10[f]})")
    print(f"  {'threshold':<10}{'replaced':>9}{'gain':>6}{'loss':>6}{'net':>6}")
    best = None
    for t in (0.5, 0.6, 0.7, 0.8, 0.9):
        sel = [x for x in rows[f] if x[0] < t]
        gain = sum(1 for c, a, z in sel if a and not z)
        loss = sum(1 for c, a, z in sel if z and not a)
        mark = "  <- v10 line" if t == V10[f] else ""
        print(f"  {t:<10}{len(sel):>9}{gain:>6}{loss:>6}{gain - loss:>+6}{mark}")
        out.setdefault(f, {})[str(t)] = {"replaced": len(sel), "gain": gain, "loss": loss}
        if best is None or gain - loss > best[1]:
            best = (t, gain - loss)
    print(f"  off: net +0; best grid value {best[0]} (net {best[1]:+d}); the v10 value nets "
          f"{out[f][str(V10[f])]['gain'] - out[f][str(V10[f])]['loss']:+d}")
json.dump(out, open(f"{V}/fit_table_{name}.json", "w", encoding="utf-8"), indent=1)
