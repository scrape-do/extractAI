"""C2 tuning check: score the tuned extractors on the 10 dev URLs against the first run's settled truth (dev only).
python c2_dev_eval.py   (run without CT_DATA; reads data/ for truth and data/c2/results for the tuned outputs)"""
import json
import os

import analyze as A
import ctlib
import normalize as N
import schemas

PROVS = ["ours", "firecrawl_t", "scrapegraphai_t", "scrapingbee_t", "scrapfly_p", "zyte_t"]
FIRST = ["ours", "firecrawl", "scrapegraphai", "scrapingbee", "scrapfly", "zyte"]


def main():
    table = A.build()
    tr = A.truths(table)
    dev = [x.strip() for x in open(os.path.join(ctlib.DATA, "c2", "dev_uids.txt"), encoding="utf-8") if x.strip()]
    latest = {}
    for p in PROVS:
        path = os.path.join(ctlib.DATA, "c2", "results", p + ".jsonl")
        if os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                r = json.loads(line)
                latest[(p, r["uid"])] = r
    print(f"{'provider':<18}{'tuned (dev)':>14}{'first run (dev)':>18}  misses")
    for p, f0 in zip(PROVS, FIRST):
        c = j = c0 = j0 = 0
        miss = []
        for uid in dev:
            pt = table[uid]["item"]["page_type"]
            r = latest.get((p, uid))
            r0 = table[uid]["row"].get(f0)
            for f in schemas.SCORED[pt]:
                tv = tr[A.key(uid, f)][0]
                for rec, which in ((r, "t"), (r0, "0")):
                    if not rec:
                        continue
                    if which == "t":
                        if not rec.get("ok"):
                            continue
                        v = N.finish(rec.get("data") or {}, pt).get(f)
                    else:
                        if not rec["ok"]:
                            continue
                        v = rec["norm"].get(f)
                    if tv == A.ABSENT:
                        if v is None:
                            continue
                        ok = False
                    elif v is None:
                        if A.ABSENT in tv:
                            continue
                        ok = False
                    else:
                        ok = any(N.same(f, x, v) for x in tv if x != A.ABSENT)
                    if which == "t":
                        j += 1
                        c += ok
                        if not ok:
                            miss.append(f"{uid}.{f}={json.dumps(v, ensure_ascii=False)[:30]}")
                    else:
                        j0 += 1
                        c0 += ok
        print(f"{p:<18}{(f'{100*c/j:.0f}% of {j}' if j else '-'):>14}{(f'{100*c0/j0:.0f}% of {j0}' if j0 else '-'):>18}  "
              + "; ".join(miss[:8]))


if __name__ == "__main__":
    main()
