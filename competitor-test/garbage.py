"""Records a provider returned as a success that describe a different page: the title is wrong and at least 3 other
returned values are wrong or invented (a block page, a 404 or a home page read as the product). Prints per provider."""
import json
import os

import analyze
import ctlib
import normalize as N
import schemas


def main():
    table = analyze.build()
    tr = analyze.truths(table)
    out = {}
    for p in analyze.SOURCES:
        bad = []
        for uid, t in table.items():
            r = t["row"].get(p)
            if not r or not r["ok"]:
                continue
            pt = t["item"]["page_type"]
            nwrong, title_bad = 0, False
            for f in schemas.SCORED[pt]:
                tv, _, _ = tr[analyze.key(uid, f)]
                v = r["norm"].get(f)
                if v is None:
                    continue
                if tv == analyze.ABSENT:
                    ok = False
                else:
                    alts = r["norm"].get("_sku_alts")
                    ok = any((N.same(f, x, v, alts) if f == "sku" else N.same(f, x, v)) for x in tv if x != analyze.ABSENT)
                if not ok:
                    if f == "title":
                        title_bad = True
                    else:
                        nwrong += 1
            if title_bad and nwrong >= 3:
                bad.append(uid)
        out[p] = bad
        if bad:
            print(f"{p:<14} {len(bad):>3}  {', '.join(bad)}")
    ctlib.save_json(os.path.join(ctlib.DATA, "garbage.json"), out)


if __name__ == "__main__":
    main()
