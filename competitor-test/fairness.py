"""Fairness check of the first run (116 URLs): the same scores with our advantages removed, one variant at a time.

python fairness.py  -> data/fairness.json + a printed table
Variants (accuracy over all fields of both page types, and product / real estate separately):
  as_reported      the first run's scoring
  no_ours_truth    drop field values whose accepted truth no source but our parser supports
  no_def_fields    drop brand, sku, in_stock, original_price (definitions we chose)
  both             the two above together
  ours_seen / ours_unseen   our parser on test pages its build did / did not see (spec validated_requests + stack)
The failed-sites variant (ours with the 5 sites that got no parser, at Laya's level) comes from data/c3 (part C3).
"""
import json
import os
import sqlite3

import analyze as A
import ctlib
import normalize as N
import schemas

DEF_FIELDS = {"brand", "sku", "in_stock", "original_price"}


def seen_urls():
    db = os.path.join(ctlib.AUTOPARSER, "data", "autoparser.db").replace("\\", "/")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = {}
    for key, spec in con.execute("select key, spec from parsers where active=1"):
        sp = json.loads(spec)
        ids = [i for i in (sp.get("validated_requests") or []) if isinstance(i, int)]
        urls = set()
        for i in ids:
            r = con.execute("select url from requests where id=?", (i,)).fetchone()
            if r:
                urls.add(r[0])
        # pages the builder agent was given: agent_turns/<host>__<type>/job*/samples/index.json (10 per job);
        # validated_requests (the whole stack the spec was checked on) are reported separately
        out[key] = {"validated": urls, "builder": set()}
        host, pt = key.split("|")[0], key.split("|")[1]
        d = os.path.join(ctlib.AUTOPARSER, "data", "agent_turns", f"{host}__{pt}")
        if os.path.isdir(d):
            for job in os.listdir(d):
                ix = os.path.join(d, job, "samples", "index.json")
                if os.path.exists(ix):
                    for pg in (ctlib.load_json(ix, {}) or {}).get("pages", []):
                        out[key]["builder"].add(pg.get("url"))
    return out


def correct(f, tv, v, alts):
    if tv == A.ABSENT:
        return None if v is None else False
    if v is None:
        return None if A.ABSENT in tv else False
    return any((N.same(f, x, v, alts) if f == "sku" else N.same(f, x, v)) for x in tv if x != A.ABSENT)


def main():
    table = A.build()
    tr = A.truths(table)
    seen = seen_urls()
    res = {}
    rests_on_ours = set()
    for uid, t in table.items():
        for f in schemas.SCORED[t["item"]["page_type"]]:
            tv = tr[A.key(uid, f)][0]
            if tv in (None, A.ABSENT):
                continue
            sup = []
            for s in A.VOTERS:
                r = t["row"].get(s)
                if r and r["ok"] and r["norm"] and correct(f, tv, r["norm"].get(f), r["norm"].get("_sku_alts")):
                    sup.append(s)
            if sup == ["ours"]:
                rests_on_ours.add(A.key(uid, f))
    variants = {
        "as_reported": lambda uid, f: True,
        "no_ours_truth": lambda uid, f: A.key(uid, f) not in rests_on_ours,
        "no_def_fields": lambda uid, f: f not in DEF_FIELDS,
        "both": lambda uid, f: f not in DEF_FIELDS and A.key(uid, f) not in rests_on_ours,
    }
    for vname, keep in variants.items():
        res[vname] = {}
        for p in A.SOURCES:
            agg = {"all": [0, 0], "ecommerce_product": [0, 0], "real_estate_listing": [0, 0]}
            for uid, t in table.items():
                r = t["row"].get(p)
                if not r or not r["ok"]:
                    continue
                pt = t["item"]["page_type"]
                for f in schemas.SCORED[pt]:
                    if not keep(uid, f):
                        continue
                    tv = tr[A.key(uid, f)][0]
                    c = correct(f, tv, r["norm"].get(f), r["norm"].get("_sku_alts"))
                    if c is None:
                        continue
                    for k in ("all", pt):
                        agg[k][1] += 1
                        agg[k][0] += int(c)
            res[vname][p] = {k: (round(100 * a / b, 1) if b else None, b) for k, (a, b) in agg.items()}
    # in-sample split for our parser
    split = {"seen": [0, 0, 0], "unseen": [0, 0, 0]}  # correct, judged, pages
    for uid, t in table.items():
        r = t["row"].get("ours")
        if not r or not r["ok"]:
            continue
        s = "seen" if t["item"]["url"] in seen.get(t["item"]["key"], {}).get("builder", set()) else "unseen"
        split[s][2] += 1
        for f in schemas.SCORED[t["item"]["page_type"]]:
            c = correct(f, tr[A.key(uid, f)][0], r["norm"].get(f), r["norm"].get("_sku_alts"))
            if c is None:
                continue
            split[s][1] += 1
            split[s][0] += int(c)
    res["ours_split"] = {k: {"acc": round(100 * a / b, 1) if b else None, "judged": b, "pages": n}
                         for k, (a, b, n) in split.items()}
    res["rests_on_ours"] = sorted(rests_on_ours)
    res["judged_truth_values"] = sum(1 for k, v in tr.items() if v[0] not in (None, A.ABSENT))
    ctlib.save_json(os.path.join(ctlib.DATA, "fairness.json"), res)
    print("truth values resting on ours alone:", len(rests_on_ours), "of", res["judged_truth_values"], sorted(rests_on_ours))
    print("ours seen/unseen:", res["ours_split"])
    hdr = f"{'source':<14}" + "".join(f"{v:>16}" for v in variants)
    print(hdr)
    for p in A.SOURCES:
        print(f"{p:<14}" + "".join(f"{str(res[v][p]['all'][0]):>16}" for v in variants))
    print("\nproduct / real estate:")
    for p in A.SOURCES:
        print(f"{p:<14}" + "".join(f"{str(res[v][p]['ecommerce_product'][0]) + '/' + str(res[v][p]['real_estate_listing'][0]):>16}"
                                  for v in variants))


if __name__ == "__main__":
    main()
