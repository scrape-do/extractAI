"""Blind spot-check pack for the eval gold: a stratified sample of pages, with the gold as text next to the plain tiles.
  python listing/check_pack.py --n 22 --seed 7  ->  RUN/check/sample.json, RUN/check/<pid>_gold.txt
"""
import argparse
import glob
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def gold_text(g):
    out = [f"page {g['page_id']}  url {g['url']}  entity {g['entity']}"]
    for L in g["lists"]:
        out.append(f"\n== list role={L['role']} items={len(L['items'])}")
        for it in L["items"]:
            f = it["fields"]
            out.append(f"#{it['position']:3d} {it['type']:9s} | {str(f.get('title', ''))[:70]} | price={f.get('price', '')} | "
                       f"badge={str(f.get('badge', ''))[:30]}")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=22)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    summ = C.jload(os.path.join(C.GOLD, "_summary.json"))
    use = [r for r in summ["rows"] if r["usable"]]
    rnd = random.Random(a.seed)
    by_v = {}
    for r in use:
        by_v.setdefault(r["vertical"], []).append(r)
    pick = []
    while len(pick) < a.n and any(by_v.values()):
        for v in sorted(by_v):
            if by_v[v] and len(pick) < a.n:
                pick.append(by_v[v].pop(rnd.randrange(len(by_v[v]))))
    os.makedirs(os.path.join(C.OUT, "check"), exist_ok=True)
    sample = []
    for r in pick:
        g = C.jload(os.path.join(C.GOLD, r["pid"] + ".json"))
        tp = os.path.join(C.OUT, "check", r["pid"] + "_gold.txt")
        open(tp, "w", encoding="utf-8").write(gold_text(g))
        tiles = sorted(glob.glob(os.path.join(C.SHOTS, r["pid"] + "_page_*.jpg")))
        sample.append({"pid": r["pid"], "vertical": r["vertical"], "tiles": tiles, "gold_txt": tp})
    C.jdump(sample, os.path.join(C.OUT, "check", "sample.json"))
    for s in sample:
        print(s["pid"], s["vertical"], len(s["tiles"]), "tiles")


if __name__ == "__main__":
    main()
