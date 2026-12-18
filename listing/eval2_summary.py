"""Fresh eval set summary (no re-materialising): usable pages, domains, verticals, languages, items, sponsored.

  LISTING_EVAL=eval2 python listing/eval2_summary.py  ->  OUT/eval2_summary.json
"""
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def main():
    rows = []
    for f in sorted(os.listdir(C.GOLD)):
        if not f.endswith(".json"):
            continue
        g = C.jload(os.path.join(C.GOLD, f))
        spec = C.jload(os.path.join(C.GOLD_SPECS, f), {})
        meta = C.jload(os.path.join(os.path.dirname(C.page_path(f[:-5], C.EVAL_SUB)), f), {})
        main = [L for L in g.get("lists", []) if L["role"] == "main"]
        n = len(main[0]["items"]) if main else 0
        sp = sum(1 for L in g.get("lists", []) for it in L["items"] if it["type"] == "sponsored")
        rows.append({"pid": f[:-5], "usable": not spec.get("unusable") and n > 0, "vertical": meta.get("vertical"),
                     "lang": meta.get("lang"), "entity": g.get("entity"), "domain": C.reg_domain(g["url"]), "main": n,
                     "sponsored": sp})
    use = [r for r in rows if r["usable"]]
    out = {"pages": len(use), "domains": len({r["domain"] for r in use}), "verticals": dict(Counter(r["vertical"] for r in use)),
           "langs": dict(Counter(r["lang"] for r in use)), "main_items": sum(r["main"] for r in use),
           "sponsored_items": sum(r["sponsored"] for r in use), "pages_with_sponsored": sum(1 for r in use if r["sponsored"]),
           "unusable": [r["pid"] for r in rows if not r["usable"]], "rows": rows}
    C.jdump(out, C.SUMMARY)
    for k in ("pages", "domains", "verticals", "langs", "main_items", "sponsored_items", "pages_with_sponsored"):
        print(k, out[k])


if __name__ == "__main__":
    main()
