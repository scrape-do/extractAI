"""Tell the model which rating and review-count figures a shop prints on its other product pages too.

  python decision_bench/mark_repeats.py --rows-in rows.jsonl --rows-out rows_mk.jsonl [--report mark.json]

A pilot of 15 Dec 2026 for the shop review badges that no label rule reaches (a badge that names no service looks
like a product rating on one page; across a shop's pages it is the figure that never changes). In the questions for
the rating and the review count, an option gets the mark

    [same on the shop's other pages]

when its text, without marks, is offered for the same field on other page addresses of the same shop: on at least one
other page when it carries a figure that does not repeat by chance (a review count of 10 or more; for a rating, a
whole number of 10 or more printed with it), on at least two other pages otherwise. Options that are the page's own
data and zeros are never marked. Nothing else in a row changes and no label is read or written: this is input.

Groups: a file of training rows is one group. Evaluation rows (ids "<trace>:<page>:<call>") are grouped by trace, so
a page is compared only with the other pages of its own set and mode.

At serving time the same mark has to come from the pages of the site the service has already answered (its first
page gets none). That part is not built: this script only makes rows, to see on recorded questions whether the mark
is worth building.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import relabel_reviews as RR  # noqa: E402

MARK_TEXT = "[same on the shop's other pages]"
FIELDS = ("rating", "review_count")


def group_of(r):
    return str(r["id"]).split(":")[0] if "id" in r else ""


def options(r, f):
    q = (r.get("questions") or {}).get(f)
    if not q or q.get("type", "choice") != "choice":
        return
    for k, t in (q.get("criteria") or {}).items():
        t = str(t)
        if k == "none" or RR.MARK.search(t):
            continue
        v = RR.number(RR.value_of(t))
        if v is None or v == 0:
            continue
        strong = v >= 10 if f == "review_count" else RR.has_count(RR.context_of(t))
        yield k, t, strong


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rows-in", required=True)
    ap.add_argument("--rows-out", required=True)
    ap.add_argument("--report", default="")
    a = ap.parse_args()
    seen = collections.defaultdict(set)   # (group, field, host, text) -> page addresses
    with open(a.rows_in, encoding="utf-8") as fi:
        for line in fi:
            r = json.loads(line)
            g, host, url = group_of(r), RR.host_of(r), (r.get("state") or {}).get("url") or ""
            for f in FIELDS:
                for k, t, strong in options(r, f):
                    seen[(g, f, host, RR.text_key(t))].add(url)
    st = collections.Counter()
    ex = collections.defaultdict(list)
    with open(a.rows_in, encoding="utf-8") as fi, open(a.rows_out, "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            r = json.loads(line)
            g, host = group_of(r), RR.host_of(r)
            exp = r.get("expected") or {}
            for f in FIELDS:
                q = (r.get("questions") or {}).get(f)
                if not q:
                    continue
                st[(g, f, "questions")] += 1
                hit = False
                for k, t, strong in list(options(r, f)):
                    n = len(seen[(g, f, host, RR.text_key(t))])
                    if n >= 3 or (strong and n >= 2):
                        head, sep, ctx = t.partition(" | ")
                        q["criteria"][k] = f"{head} {MARK_TEXT}{sep}{ctx}"
                        st[(g, f, "options marked")] += 1
                        hit = True
                        if exp.get(f) == k:
                            st[(g, f, "... of them the taught answer")] += 1
                        if len(ex[f"{g}/{f}"]) < 12:
                            ex[f"{g}/{f}"].append({"host": host, "pages": n, "option": t[:160], "taught": exp.get(f) == k})
                st[(g, f, "questions with a marked option")] += hit
            fo.write(json.dumps(r, ensure_ascii=False) + "\n")
    for k in sorted(st):
        print(f"{k[0] or 'rows':<12}{k[1]:<14}{k[2]:<34}{st[k]:>7}")
    if a.report:
        json.dump({"counts": {" / ".join(k): v for k, v in sorted(st.items())}, "examples": ex}, open(a.report, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(f"MARK-OK -> {a.rows_out}")


if __name__ == "__main__":
    main()
