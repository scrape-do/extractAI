"""Third sealed test set (eval3, 11 Nov 2026 evening): filter hand-written candidates to domains never used before.

  python listing/eval3_plan.py  ->  OUT/seeds/eval3_candidates.jsonl and OUT/seeds/eval3_plan.json
A candidate is dropped when its domain or brand appears anywhere earlier: the corpora list (seen_domains.json), every page
folder (phase-1 eval, learning pages, fresh eval, training pages, home pages), every seed file and every label file.
"""
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def used():
    doms = set(C.jload(os.path.join(C.RUN, "seeds", "seen_domains.json"), {}))
    urls = []
    for root in (C.OUT, C.RUN):
        for sub in ("pages", "learn_pages", "eval2_pages", "train_pages", "train2_pages", "train2_home"):
            d = os.path.join(root, sub)
            if not os.path.isdir(d):
                continue
            for f in os.listdir(d):
                if f.endswith(".json") and not f.startswith("_"):
                    m = C.jload(os.path.join(d, f), {})
                    if m.get("url"):
                        urls.append(m["url"])
        sd = os.path.join(root, "seeds")
        if os.path.isdir(sd):
            for f in os.listdir(sd):
                if f.startswith("eval3"):
                    continue
                p = os.path.join(sd, f)
                if f.endswith(".jsonl"):
                    urls += [r.get("url") for r in C.read_jsonl(p) if r.get("url")]
                elif f.endswith(".txt"):
                    for line in open(p, encoding="utf-8", errors="replace"):
                        urls += [w for w in line.split() if w.startswith("http")]
    for lab in ("labels", "labels2"):
        d = os.path.join(C.OUT, lab)
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".json") and not f.startswith("_"):
                    u = C.jload(os.path.join(d, f), {}).get("url")
                    if u:
                        urls.append(u)
    doms |= {C.reg_domain(u) for u in urls}
    brands = {C.brand_of(d) for d in doms}
    return doms, brands


def main():
    doms, brands = used()
    keep, drop, seen_b = [], [], set()
    for line in open(os.path.join(C.OUT, "seeds", "eval3_candidates.txt"), encoding="utf-8"):
        if not line.strip():
            continue
        v, u, lang = line.split()
        d, b = C.reg_domain(u), C.brand_of(u)
        why = [x for x, c in (("used-domain", d in doms), ("used-brand", b in brands), ("dup-brand", b in seen_b)) if c]
        seen_b.add(b)
        (drop if why else keep).append({"url": u, "vertical": v, "lang": lang, "set": "eval3", "why": why})
    with open(os.path.join(C.OUT, "seeds", "eval3_candidates.jsonl"), "w", encoding="utf-8") as f:
        for k in keep:
            f.write(json.dumps({x: k[x] for x in ("url", "vertical", "lang", "set")}, ensure_ascii=False) + "\n")
    out = {"used_domains": len(doms), "kept": len(keep), "dropped": [(d["url"].split("/")[2], d["why"]) for d in drop],
           "by_vertical": dict(Counter(k["vertical"] for k in keep))}
    C.jdump(out, os.path.join(C.OUT, "seeds", "eval3_plan.json"))
    print(json.dumps({k: out[k] for k in ("used_domains", "kept", "by_vertical")}), len(drop), "dropped")


if __name__ == "__main__":
    main()
