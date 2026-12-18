"""A second truth for part B's product pages in which a shop-wide review figure is not the product's.

  python competitor-test/v10_shop_rule.py <decisions in> <decisions out> [min pages=6]

The settled truth of 28 Oct is what most providers returned. On one shop every provider returned the shop's review
strip ("4.9/5 from more than 1,503 opinions", the same on every product page), so the truth holds that figure as each
product's rating and review count. This script writes a decisions file (the format competitor-test/v10_score.py
takes) that adds, to the blind-judge decisions given, "absent" for every rating and review-count key whose single
truth value is identical on at least <min pages> product pages of one shop and cannot repeat by chance: a rating that
is no whole number (twelve products each rated 5.0 are plausible, twelve rated 4.9 with the same count are not), a
review count of 10 or more. A figure that never changes from product to product is the shop's. Nothing else is touched; the original decisions file stays as it is. Use both and report
both: which rule a benchmark follows is chosen before it is scored.
"""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze_bc as A  # noqa: E402

dec_in, dec_out = sys.argv[1], sys.argv[2]
k_min = int(sys.argv[3]) if len(sys.argv) > 3 else 6
table = A.build("b")
tr = A.truths("b", table)
dec = json.load(open(dec_in, encoding="utf-8"))
for k, v in dec.items():
    tr[k] = (A.ABSENT if v == A.ABSENT else v, "judge-v10", None)
groups = collections.defaultdict(list)
for u, t in table.items():
    if t["item"].get("page_type", "ecommerce_product") != "ecommerce_product":
        continue
    for f in ("rating", "review_count"):
        x = tr.get(f"{u}|{f}")
        if x is None or x[0] == A.ABSENT:
            continue
        vals = x[0] if isinstance(x[0], (list, tuple, set)) else [x[0]]
        vals = [v for v in vals if v != A.ABSENT]
        if len(vals) == 1:
            groups[(t["item"]["site"], f, vals[0])].append(u)
added = {}
for (site, f, v), us in sorted(groups.items()):
    by_chance = (f == "rating" and float(v) == int(float(v))) or (f == "review_count" and float(v) < 10)
    if len(us) >= k_min and by_chance:
        print(f"{site} {f}: the truth is {v} on {len(us)} product pages; left as it is (such a figure can repeat by chance)")
    if len(us) >= k_min and not by_chance:
        print(f"{site} {f}: the truth is {v} on {len(us)} product pages -> the shop's figure, 'absent' in the second truth")
        for u in us:
            added[f"{u}|{f}"] = A.ABSENT
out = dict(dec)
out.update(added)
json.dump(out, open(dec_out, "w", encoding="utf-8"), indent=0)
print(f"SHOP-RULE-OK {len(added)} keys set to absent; {len(dec)} judge decisions carried over -> {dec_out}")
