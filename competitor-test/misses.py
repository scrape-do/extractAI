"""Every wrong/missed/invented value of one source against the settled truth: python misses.py <source> [page_type]"""
import sys

import analyze
import normalize as N
import schemas


def main():
    src = sys.argv[1]
    only = sys.argv[2] if len(sys.argv) > 2 else None
    table = analyze.build()
    tr = analyze.truths(table)
    for uid, t in table.items():
        pt = t["item"]["page_type"]
        if only and not pt.startswith(only):
            continue
        r = t["row"].get(src)
        if not r or not r["ok"]:
            continue
        for f in schemas.SCORED[pt]:
            tv, rule, _ = tr[analyze.key(uid, f)]
            v = r["norm"].get(f)
            if tv == analyze.ABSENT:
                if v is not None:
                    print(f"INVENTED {uid:<18} {f:<14} {analyze.fmt(v)}")
                continue
            if v is None:
                if analyze.ABSENT not in tv:
                    print(f"MISSED   {uid:<18} {f:<14} truth={analyze.fmt(tv)} raw={analyze.fmt((r.get('raw') or {}).get(f))}")
                continue
            alts = r["norm"].get("_sku_alts")
            if not any((N.same(f, x, v, alts) if f == "sku" else N.same(f, x, v)) for x in tv if x != analyze.ABSENT):
                print(f"WRONG    {uid:<18} {f:<14} got={analyze.fmt(v)} truth={analyze.fmt(tv)} [{rule}]")


if __name__ == "__main__":
    main()
