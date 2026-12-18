"""eval4 (sealed test set, 11-12 Nov 2026): from the sourced candidate pages to the pages that get gold.

  python listing/eval4_plan.py select [--round 1]   OUT/seeds/eval4_src_*.jsonl -> OUT/eval4_work/selected.json
  python listing/eval4_plan.py batches --size 10    selected pages without a spec -> OUT/eval4_work/gold_batch_<n>.txt

Selection is by site type and by what the sourcing agent saw on the page (ad disclosure, hard structure, language);
no model output is read. One page per brand; every brand must pass brand_split.eval4_allowed.
Round 1 targets (pages that get gold; about 15% more than the final set needs, for unusable pages):
  every non-news page where a sourcing agent saw an ad disclosure (or was unsure), 22 news index pages (sponsored
  teasers and several modules first), then pages without ads up to the per-vertical target, hard structures and
  less-used languages first.
"""
import argparse
import collections
import glob
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import brand_split  # noqa: E402

WORK = os.path.join(C.OUT, "eval4_work")
SPECS = os.path.join(C.OUT, "gold4", "specs")
TARGET = {"shop": 22, "marketplace": 12, "classifieds": 13, "jobs": 15, "real_estate": 13, "vehicles": 13, "travel": 12,
          "directory": 13, "serp": 12, "news": 22}
SAME_PLATFORM = [("priceritemarketplace", "smartandfinal", "gourmetgarage"), ("kn-online", "maz-online")]   # keep the first
ADS = ("inflow", "block", "both")


def pool():
    recs = []
    for f in sorted(glob.glob(os.path.join(C.OUT, "seeds", "eval4_src_*.jsonl"))):
        for line in open(f, encoding="utf-8"):
            if line.strip():
                try:
                    recs.append(json.loads(line))
                except ValueError:
                    pass
    by = collections.defaultdict(list)
    for r in recs:
        if not brand_split.eval4_allowed(r["url"]):
            continue
        if not os.path.exists(C.page_path(r["page_id"], "eval4_cand")):
            continue
        by[C.brand_of(r["url"])].append(r)
    out = []
    for b, v in by.items():
        v.sort(key=lambda r: (r.get("ads") not in ADS, str(r.get("src")), r.get("ts") or ""))
        out.append(v[0])
    drop = {b for grp in SAME_PLATFORM for b in grp[1:]}
    return [r for r in out if C.brand_of(r["url"]) not in drop]


def select(a):
    rnd = random.Random(20261111)
    P = pool()
    prev = C.jload(os.path.join(WORK, "selected.json"), [])
    have = {r["page_id"] for r in prev}
    have_b = {C.brand_of(r["url"]) for r in prev}
    sel = list(prev)
    lang_n = collections.Counter(r["lang"] for r in sel)
    count = collections.Counter(r["vertical"] for r in sel)

    def take(r, why):
        if r["page_id"] in have or C.brand_of(r["url"]) in have_b:
            return
        have.add(r["page_id"])
        have_b.add(C.brand_of(r["url"]))
        sel.append({**r, "why": why, "round": a.round})
        lang_n[r["lang"]] += 1
        count[r["vertical"]] += 1

    P.sort(key=lambda r: r["page_id"])
    rnd.shuffle(P)
    for r in P:                                                     # 1. every non-news ad page
        if r["vertical"] != "news" and r.get("ads") in ADS + ("unsure",):
            take(r, "ad page")
    if a.round > 1:                                                 # later rounds only add ad pages
        C.jdump(sel, os.path.join(WORK, "selected.json"))
        return report(sel)
    news = [r for r in P if r["vertical"] == "news"]                # 2. news: sponsored teasers in the river first
    news.sort(key=lambda r: (r.get("ads") != "inflow" and r.get("ads") != "both", r.get("ads") != "block",
                             -len(r.get("hard") or []), lang_n[r["lang"]]))
    for r in news:
        if count["news"] >= TARGET["news"]:
            break
        if sum(1 for s in sel if s["vertical"] == "news" and s["lang"] == r["lang"]) >= 3:
            continue
        take(r, "news index")
    for v, t in TARGET.items():                                     # 3. top up each vertical without ads
        if v == "news":
            continue
        rest = [r for r in P if r["vertical"] == v and r["page_id"] not in have and r.get("cms") in ("custom", "other", None)]
        while count[v] < t and rest:
            rest.sort(key=lambda r: (-len(r.get("hard") or []), lang_n[r["lang"]], r["page_id"]))
            take(rest.pop(0), "vertical top-up")
    C.jdump(sel, os.path.join(WORK, "selected.json"))
    report(sel)


def report(sel):
    c = collections.Counter(r["vertical"] for r in sel)
    ca = collections.Counter(r["vertical"] for r in sel if r.get("ads") in ADS)
    print("selected", len(sel), "| ad pages (sourcing saw a disclosure)", sum(ca.values()), "of which not news",
          sum(v for k, v in ca.items() if k != "news"))
    for v in sorted(c):
        print(f"  {v:12s} {c[v]:3d}  ads {ca[v]}")
    print("languages", len({r["lang"] for r in sel}), collections.Counter(r["lang"] for r in sel).most_common(10))


def batches(a):
    sel = C.jload(os.path.join(WORK, "selected.json"), [])
    done = {f[:-5] for f in os.listdir(SPECS)} if os.path.isdir(SPECS) else set()
    given = set()
    for f in glob.glob(os.path.join(WORK, "gold_batch_*.txt")):
        given |= set(open(f, encoding="utf-8").read().split())
    todo = [r for r in sel if r["page_id"] not in done and r["page_id"] not in given]
    # ad pages and news first (they decide whether the set meets its targets), mixed verticals inside a batch
    todo.sort(key=lambda r: (r.get("ads") not in ADS, r["vertical"] == "news"))
    n0 = len(glob.glob(os.path.join(WORK, "gold_batch_*.txt")))
    k = max(1, -(-len(todo) // a.size))
    for i in range(k):
        part = todo[i::k] if a.interleave else todo[i * a.size:(i + 1) * a.size]
        fp = os.path.join(WORK, f"gold_batch_{n0 + i + 1:02d}.txt")
        open(fp, "w", encoding="utf-8").write("\n".join(r["page_id"] for r in part) + "\n")
        print(fp, len(part), collections.Counter(r["vertical"] for r in part).most_common(4))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["select", "batches", "report"])
    ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--size", type=int, default=10)
    ap.add_argument("--interleave", action="store_true")
    a = ap.parse_args()
    if a.cmd == "select":
        select(a)
    elif a.cmd == "batches":
        batches(a)
    else:
        report(C.jload(os.path.join(WORK, "selected.json"), []))
