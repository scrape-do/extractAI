"""Labels of the rating and the review count from the screenshot labeller's second look at the reviews.

  python decision_bench/relabel_look.py --rows-in train_all_pd_rv2.jsonl --rows-out train_all_look.jsonl \
      --answers <second_look>/answers --pages <second_look>/pages_list.jsonl [--mode shop] [--report relabel_look.json]

The second look (runpod/vlm_labeller with the instructions of <round>/second_look/INSTRUCTIONS.md) asked the open
vision model about reviews only and got two groups per page: the main product's own rating and review count, and,
apart, any figure about the shop. This script moves the row labels to that answer. Rules, per question, only where
the page has an answer with page_ok true (every other label stays as it is):

  product figure given     an option carries that value -> teach it (the page's own data first, then the option
                           already taught, then the first that matches). No option carries it -> a taught printed
                           figure with another value gives way to "none"; a taught page-data value stays.
  product figure is null   a taught printed figure is not the product's -> the page's own data when exactly one
                           option carries it and it is not the shop's figure, otherwise "none". A taught page-data
                           value stays unless it equals the shop's figure (then "none"). A zero the page states
                           ("no reviews yet", "Reviews (0)") stays.
  review count 0           the page says the product has no reviews -> a stated-zero option when one exists;
                           a taught figure above zero gives way to "none".

A value equal to the shop's figure and different from the product's is never taught. No option is added or removed,
nothing else in a row changes.

--mode shop (the default, and the only form used for training so far): the look is a shop detector and nothing
else. A taught figure gives way only where the look reports that very figure as the shop's (the same number to two
decimals) and does not give it as the product's too: to the page's own data when exactly one option carries it and it
is not the shop's figure, otherwise to "none". No other label moves: no figure is added, no zero is touched.
Why: on the design pages (15 Dec 2026) the look withheld 7 of 39 real ratings, so "null" is no proof that a taught
figure is wrong, while its "this is the shop's figure" was right on 21 of 22 pages. And a preview on the training
rows showed its product figures undoing the repeat rule: on a shop that prints one figure on every product page the
look, seeing one page, takes it for the product's. --mode full is the form described above; it failed its design
check and is kept for the record. Labels come from an open model (Qwen3.5-27B, Apache-2.0) and from these rules only.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import relabel_reviews as RR  # noqa: E402

KEYS = {"rating": ("product_rating", "shop_rating"), "review_count": ("product_review_count", "shop_review_count")}


def same(f, x, y):
    return x is not None and y is not None and abs(float(x) - float(y)) <= RR.TOL[f]


def stated_zero(text):
    """A 0 the page states about its reviews: the engine's "no reviews" option, or a zero in a text that names reviews."""
    ctx = RR.context_of(text)
    return RR.number(RR.value_of(text)) == 0 and ("the page says: no reviews" in ctx or bool(RR.REVIEW.search(ctx)))


def decide(f, crit, exp, product, shop, mode="shop"):
    """-> (new expected key or None for no change, why)"""
    real = {k: str(t) for k, t in crit.items() if k != "none"}
    val = {k: RR.number(RR.value_of(t)) for k, t in real.items()}
    pd = [k for k, t in real.items() if RR.MARK.search(t)]
    taught = real.get(exp)
    tv = val.get(exp)
    shops = lambda k: shop is not None and same(f, val[k], shop) and not same(f, val[k], product)  # noqa: E731
    if mode == "shop":
        exact = lambda x, y: x is not None and y is not None and abs(float(x) - float(y)) < (0.006 if f == "rating" else 0.5)  # noqa: E731
        if taught is None or stated_zero(taught) or shop is None or not exact(tv, shop) or exact(tv, product):
            return None, ""
        if RR.MARK.search(taught):
            return "none", "the page's own data holds the figure the look calls the shop's"
        if len(pd) == 1 and val[pd[0]] not in (None, 0) and not exact(val[pd[0]], shop):
            return pd[0], "the look calls the taught figure the shop's: the page's own data"
        return "none", "the look calls the taught figure the shop's"
    if product is not None and not (f == "review_count" and float(product) == 0):
        hit = [k for k in real if same(f, val[k], product)]
        if exp in hit:
            return None, ""
        if hit:
            best = [k for k in hit if k in pd] or hit
            return best[0], "the product's own figure is offered"
        if taught is not None and not RR.MARK.search(taught) and not stated_zero(taught) and (mode == "full" or shops(exp)):
            return "none", "the taught figure is not the product's (its own is not offered)"
        return None, ""
    if product is not None:   # review count 0: the page says the product has no reviews
        if taught is not None and (stated_zero(taught) or (tv == 0 and RR.MARK.search(taught))):
            return None, ""
        zeros = [k for k, t in real.items() if stated_zero(t)]
        says = [k for k in zeros if "the page says: no reviews" in real[k]]
        if zeros:
            return (says or zeros)[0], "the page says the product has no reviews"
        if taught is not None and tv != 0 and not RR.MARK.search(taught):
            return "none", "a figure is taught but the product has no reviews"
        return None, ""
    # the page shows no figure of the product's own
    if taught is None or stated_zero(taught):
        return None, ""
    if RR.MARK.search(taught):
        return ("none", "the page's own data holds the shop's figure") if shops(exp) else (None, "")
    if mode != "full" and not shops(exp):
        return None, ""   # the look saw no product figure, but did not call the taught one the shop's
    if len(pd) == 1 and not shops(pd[0]) and val[pd[0]] not in (None, 0):
        return pd[0], "a printed figure is not the product's: the page's own data"
    return "none", "a printed figure is not the product's"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rows-in", required=True)
    ap.add_argument("--rows-out", required=True)
    ap.add_argument("--answers", required=True, help="folder of NNNNNN.json answers of the second look")
    ap.add_argument("--pages", required=True, help="the page list of the labelling run: {n, url} per line")
    ap.add_argument("--report", default="")
    ap.add_argument("--mode", default="shop", choices=["shop", "full"])
    a = ap.parse_args()
    n_of = {}
    for line in open(a.pages, encoding="utf-8"):
        r = json.loads(line)
        n_of.setdefault(r["url"], r["n"])
    ans = {}
    for name in os.listdir(a.answers):
        if name[:6].isdigit() and name.endswith(".json"):
            try:
                ans[int(name[:6])] = json.load(open(os.path.join(a.answers, name), encoding="utf-8"))
            except ValueError:
                pass
    st = collections.Counter()
    changed = collections.Counter()
    examples = collections.defaultdict(list)
    with open(a.rows_in, encoding="utf-8") as fi, open(a.rows_out, "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            r = json.loads(line)
            url = (r.get("state") or {}).get("url") or ""
            A = ans.get(n_of.get(url))
            for f, (pk, sk) in KEYS.items():
                q = (r.get("questions") or {}).get(f)
                if not q or q.get("type") != "choice":
                    continue
                st[f"{f}: questions"] += 1
                if not A:
                    continue
                st[f"{f}: questions on a page with a second look"] += 1
                if not A.get("page_ok"):
                    st[f"{f}: ... the look says it is no product page (left as it is)"] += 1
                    continue
                exp = r["expected"].get(f)
                new, why = decide(f, q["criteria"], exp, A.get(pk), A.get(sk), a.mode)
                if new is None or new == exp:
                    st[f"{f}: ... label confirmed or left"] += 1
                    continue
                was = "none" if exp in (None, "none") else ("page data" if RR.MARK.search(str(q["criteria"].get(exp, ""))) else "a printed figure")
                to = "none" if new == "none" else ("page data" if RR.MARK.search(str(q["criteria"][new])) else "a printed figure")
                changed[(f, why, f"{was} -> {to}")] += 1
                if len(examples[f"{f} / {why}"]) < 40:
                    examples[f"{f} / {why}"].append({"url": url, "product": A.get(pk), "shop": A.get(sk), "notes": str(A.get("notes") or "")[:160],
                                                     "was": str(q["criteria"].get(exp, "none"))[:200], "now": str(q["criteria"].get(new, "none"))[:200]})
                r["expected"][f] = new
            fo.write(json.dumps(r, ensure_ascii=False) + "\n")
    out = {"rows_in": a.rows_in, "rows_out": a.rows_out, "mode": a.mode, "answers": len(ans), "counts": dict(st),
           "changed": {" / ".join(k): v for k, v in sorted(changed.items())}, "examples": examples}
    if a.report:
        json.dump(out, open(a.report, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    for k in sorted(st):
        print(f"{k:<78}{st[k]:>7}")
    for k, v in sorted(changed.items()):
        print(f"CHANGED {' / '.join(k):<110}{v:>6}")
    print(f"LOOK-OK mode {a.mode}: {sum(changed.values())} labels changed with {len(ans)} answers -> {a.rows_out}")


if __name__ == "__main__":
    main()
