"""Design sets, as served: what the model picked where a rating / review count is filled in on a page whose screenshot
shows none. Reads the engine's question traces.   python fillins_what.py <read folder of a model> [n examples]
Kinds: the option says the page has no reviews / names reviews / sits on a cart-type counter / other."""
import collections
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # the checkout this script sits in
R = os.path.join(os.environ.get("SCRAPE_AI_RUN") or os.path.join(REPO, "data", "run"), "training", "2026-11-product-v10")   # SCRAPE_AI_RUN, else <repo>/data/run
sys.path.insert(0, os.path.join(REPO, "training"))
import lib  # noqa: E402
lib.add_paths()
sys.path.insert(0, os.path.join(REPO, "bench"))
sys.path.insert(0, os.path.join(REPO, "decision_bench"))
from score_gold import gold_value  # noqa: E402
import relabel_reviews as RR  # noqa: E402

SETS = ["fresh2", "fresh3", "fresh4", "fresh6"]
folder = sys.argv[1]
n_ex = int(sys.argv[2]) if len(sys.argv) > 2 else 6
gold = {}
for s in SETS:
    for l in open(f"{R}/{s}/gold_{s}.jsonl", encoding="utf-8"):
        r = json.loads(l)
        if (r.get("gold") or {}).get("page_ok"):
            gold[(s, r["url"])] = r["gold"]
c = collections.Counter()
ex = collections.defaultdict(list)
shape_shown = False
for s in SETS:
    for l in open(f"{folder}/traces/{s}-m1.jsonl", encoding="utf-8"):
        r = json.loads(l)
        g = gold.get((s, r["url"]))
        if not g:
            continue
        for f in ("rating", "review_count"):
            if gold_value(g, f) is not None:
                continue
            got = (r.get("data") or {}).get(f)
            if got in (None, "", []):
                continue
            src = str((r.get("source") or {}).get(f) or "?")
            picked = None
            for call in r.get("calls") or []:
                if f in (call.get("questions") or {}):
                    ans = (call.get("answers") or {}).get(f)
                    if not shape_shown:
                        print("answer shape:", json.dumps(ans, ensure_ascii=False)[:300])
                        shape_shown = True
                    crit = call["questions"][f].get("criteria") or {}
                    key = ans.get("choice") if isinstance(ans, dict) else ans
                    if isinstance(ans, dict) and key in (None, "none"):
                        # a take: the best real option by probability
                        probs = ans.get("probabilities") or {}
                        real = {k: v for k, v in probs.items() if k != "none"}
                        key = max(real, key=real.get) if real else key
                    picked = str(crit.get(key, ""))
            try:
                zero = float(got) == 0
            except (TypeError, ValueError):
                zero = False
            ctx = RR.context_of(picked) if picked else ""
            if not src.startswith("laya"):
                kind = "not the model: " + src.split(":")[0]
            elif "[page data" in (picked or ""):
                kind = "the page's own data"
            elif "the page says: no reviews" in ctx:
                kind = "the page says: no reviews"
            elif RR.COUNTER.search(ctx) and not RR.REVIEW.search(ctx):
                kind = "a cart-type counter, no review word"
            elif RR.REVIEW.search(ctx):
                kind = "names reviews"
            else:
                kind = "other"
            k = (f, "zero" if zero else "figure", kind)
            c[k] += 1
            if len(ex[k]) < n_ex:
                ex[k].append(f"{got!r} <- {(picked or '?')[:150]!r}")
for k in sorted(c):
    print(f"{k[0]:<14}{k[1]:<8}{k[2]:<40}{c[k]:>4}")
    for e in ex[k]:
        print(f"      {e}")

# The count PREREG.md fixes for round v13: made up = filled in on a page whose screenshot shows none, where the pick
# is neither the page's own data nor a zero the page states (says "no reviews", or a zero in a text that names reviews).
by_design = lambda k: k[2] == "the page's own data" or (k[1] == "zero" and k[2] in ("the page says: no reviews", "names reviews"))
made_up = {f: sum(v for k, v in c.items() if k[0] == f and not by_design(k)) for f in ("rating", "review_count")}
filled = {f: sum(v for k, v in c.items() if k[0] == f) for f in ("rating", "review_count")}
print(f"FILLED rating {filled['rating']} review_count {filled['review_count']} all {sum(filled.values())}")
print(f"MADE-UP rating {made_up['rating']} review_count {made_up['review_count']} all {sum(made_up.values())}")
