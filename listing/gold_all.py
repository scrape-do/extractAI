"""Re-materialise every gold spec (no screenshots) and print the eval-set table: pages, domains, verticals, languages.
  python listing/gold_all.py  ->  RUN/gold/<pid>.json for every spec, RUN/gold/_summary.json
"""
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
from gold_tool import materialise, SPECS  # noqa: E402


def main():
    rows = []
    for f in sorted(os.listdir(SPECS)):
        pid = f[:-5]
        g = materialise(pid)
        C.jdump(g, os.path.join(C.GOLD, pid + ".json"))
        main = [L for L in g["lists"] if L["role"] == "main"]
        n_main = len(main[0]["items"]) if main else 0
        spons = sum(1 for L in g["lists"] for it in L["items"] if it["type"] == "sponsored")
        rows.append({"pid": pid, "usable": not g["unusable"] and n_main > 0, "vertical": g["vertical"], "lang": g["lang"],
                     "entity": g["entity"], "domain": C.reg_domain(g["url"]), "main": n_main, "sponsored": spons,
                     "lists": len(g["lists"])})
    use = [r for r in rows if r["usable"]]
    summ = {"pages": len(use), "domains": len({r["domain"] for r in use}), "verticals": Counter(r["vertical"] for r in use),
            "langs": Counter(r["lang"] for r in use), "entities": Counter(r["entity"] for r in use),
            "main_items": sum(r["main"] for r in use), "sponsored_items": sum(r["sponsored"] for r in use),
            "pages_with_sponsored": sum(1 for r in use if r["sponsored"]), "unusable": [r["pid"] for r in rows if not r["usable"]],
            "rows": rows}
    C.jdump(summ, os.path.join(C.GOLD, "_summary.json"))
    for k in ("pages", "domains", "verticals", "langs", "entities", "main_items", "sponsored_items", "pages_with_sponsored", "unusable"):
        print(k, summ[k])


if __name__ == "__main__":
    main()
