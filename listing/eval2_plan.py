"""Eval growth plan (no fetching): filter the candidate seed list for eval pages 91-200.

  python listing/eval2_plan.py  ->  OUT/seeds/eval2_candidates.jsonl and a summary
Input: OUT/seeds/eval2_candidates.txt ("vertical url lang" per line, written by hand, skewed to custom-platform sites
and to the verticals the first eval set is thin on). A candidate is dropped when its domain is in an earlier corpus,
its brand is in the current eval set, or its brand has training labels.
"""
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def main():
    seen = C.jload(os.path.join(C.RUN, "seeds", "seen_domains.json"), {})
    summ = C.jload(os.path.join(C.GOLD, "_summary.json"))
    evb = {C.brand_of(r["domain"]) for r in summ["rows"]}
    ld = os.path.join(C.OUT, "labels")
    labb = {C.brand_of(C.jload(os.path.join(ld, f))["url"]) for f in os.listdir(ld) if not f.startswith("_")}
    for sf in ("train2_pages.jsonl", "train2_round2.jsonl"):  # brands seeded for the scale-up training set
        labb |= {C.brand_of(r["url"]) for r in C.read_jsonl(os.path.join(C.OUT, "seeds", sf))}
    keep, drop = [], []
    for line in open(os.path.join(C.OUT, "seeds", os.environ.get("EVAL2_IN", "eval2_candidates.txt")), encoding="utf-8"):
        if not line.strip():
            continue
        v, u, lang = line.split()
        d, b = C.reg_domain(u), C.brand_of(u)
        why = [x for x, c in (("seen", d in seen), ("eval-brand", b in evb), ("train-brand", b in labb)) if c]
        (drop if why else keep).append({"url": u, "vertical": v, "lang": lang, "set": "eval2", "why": why})
    outname = os.environ.get("EVAL2_OUT", "eval2_candidates.jsonl")
    with open(os.path.join(C.OUT, "seeds", outname), "w", encoding="utf-8") as f:
        for k in keep:
            f.write(json.dumps({x: k[x] for x in ("url", "vertical", "lang", "set")}, ensure_ascii=False) + "\n")
    out = {"kept": len(keep), "dropped": [(d["url"].split("/")[2], d["why"]) for d in drop],
           "by_vertical": dict(Counter(k["vertical"] for k in keep)), "by_lang": dict(Counter(k["lang"] for k in keep))}
    C.jdump(out, os.path.join(C.OUT, "seeds", "eval2_plan.json"))
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
