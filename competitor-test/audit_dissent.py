"""List every auto-settled (majority) item whose minority value appears in a page (ours, or the dissenter's own page),
for one field: python audit_dissent.py <field>. These are the cases where a second right answer is possible."""
import sys

import analyze
import evidence


def main():
    field = sys.argv[1]
    table = analyze.build()
    tr = analyze.truths(table)
    n = 0
    for k, (tv, rule, cl) in tr.items():
        uid, f = k.split("|")
        if f != field or rule != "majority" or not cl:
            continue
        for c in cl[1:]:
            ev = evidence.find(analyze.ours_html(uid), f, c[0])
            where = "ours" if evidence.found(ev) else None
            if not where:
                for s in c[1]:
                    ph = evidence.provider_html(s, uid)
                    if ph and evidence.found(evidence.find(ph, f, c[0])):
                        where = s + "'s page"
                        break
            if where:
                n += 1
                print(f"{k}: truth={analyze.fmt(tv)}  minority={analyze.fmt(c[0])} <- {','.join(c[1])}  [on {where}]")
    print(n, "cases")


if __name__ == "__main__":
    main()
