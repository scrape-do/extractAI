"""Score later models on part B's product pages against the truth of the 28 Oct run, beside that run's providers.

  python competitor-test/v10_score.py <tasks.jsonl> <out.json> name=<bench results jsonl> [name=...] [--decisions file]

The truth is analyze_bc's, unchanged: the new sources do not vote. A new value outside the settled truth is listed in
<out>.outside.json with whether a saved copy of the page shows it (the C2 rule of analyze_bc: such a value goes to a
blind judge, any other is wrong). --decisions takes the judge's file: {"<uid>|<field>": [accepted normalised values or
"__ABSENT__"]}, which replaces the truth of that key for every source. Without it the numbers are the strict ones.
Nothing is written into data/.
"""
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze_bc as A  # noqa: E402
import normalize as N  # noqa: E402
import schemas  # noqa: E402

PT = "ecommerce_product"
OCT = ["ours", "scrapfly", "firecrawl", "zyte", "zyte_http", "scrapegraphai", "scrapingbee"]


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs)) if xs else None


def p90(xs):
    xs = sorted(x for x in xs if x is not None)
    return round(xs[int(0.9 * (len(xs) - 1))]) if xs else None


def load_new(tasks_path, pairs):
    """-> (uids, table, truth, names): part B's table and settled truth, with the new sources added to each row."""
    tasks = [{k: v for k, v in json.loads(l).items() if k not in ("raw", "hidden")} for l in open(tasks_path, encoding="utf-8")]
    uids = [t["uid"] for t in tasks]
    table = A.build("b")
    tr = A.truths("b", table)
    new = []
    for name, path in pairs:
        preds = [json.loads(l) for l in open(path, encoding="utf-8")]
        if len(preds) != len(tasks) or any(p["url"] != t["url"] for p, t in zip(preds, tasks)):
            sys.exit(f"STOP: {path} does not line up with the tasks")
        for t, p in zip(tasks, preds):
            pr = p["pred"]
            ok = not pr.get("error")
            table[t["uid"]]["row"][name] = {"ok": ok, "norm": N.finish(pr.get("fields") or {}, PT) if ok else None,
                                            "raw": pr.get("fields") or {}, "rec": {"ms": pr.get("ms")}}
        new.append(name)
    return uids, table, tr, new


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dec_path = sys.argv[sys.argv.index("--decisions") + 1] if "--decisions" in sys.argv else None
    if dec_path:
        args = [a for a in args if a != dec_path]
    drop = set(sys.argv[sys.argv.index("--drop-sites") + 1].split(",")) if "--drop-sites" in sys.argv else set()
    args = [a for a in args if not (drop and a == ",".join(sorted(drop))) and a != (sys.argv[sys.argv.index("--drop-sites") + 1] if drop else None)]
    tasks_path, out_path, pairs = args[0], args[1], [a.split("=", 1) for a in args[2:]]
    uids, table, tr, new = load_new(tasks_path, pairs)
    uids = [u for u in uids if table[u]["item"]["site"] not in drop]  # --drop-sites a,b: every source loses these shops
    judged_keys = 0
    if dec_path:
        dec = json.load(open(dec_path, encoding="utf-8"))
        for k, v in dec.items():
            tr[k] = (A.ABSENT if v == A.ABSENT else v, "judge-v10", None)
            judged_keys += 1

    have = set(uids)
    phases = {"all": have, "cold": {u for u in have if table[u]["item"]["phase"] == "cold"},
              "held": {u for u in have if table[u]["item"]["phase"] == "held"}}
    nodef = [f for f in schemas.SCORED[PT] if f not in A.DEF_FIELDS]
    out = {"pages": len(uids), "judge_decisions_applied": judged_keys, "sources": {}}
    for src in OCT + new:
        e = {}
        for ph, us in phases.items():
            rows = [table[u]["row"][src] for u in us if src in table[u]["row"]]
            c, j, un = A.acc(table, tr, src, PT, us)
            c2, j2, _ = A.acc(table, tr, src, PT, us, nodef)
            ms = [r["rec"].get("ms") for r in rows if r["ok"]]
            e[ph] = {"attempted": len(rows), "ok": sum(1 for r in rows if r["ok"]), "right": c, "judged": j,
                     "pct": A.pct(c, j), "unsettled": un, "pct_no_def_fields": A.pct(c2, j2),
                     "ms_p50": med(ms), "ms_p90": p90(ms)}
        e["by_field"] = {}
        for f in schemas.SCORED[PT]:
            c, j, _ = A.acc(table, tr, src, PT, have, [f])
            e["by_field"][f] = {"right": c, "judged": j, "pct": A.pct(c, j)}
        e["by_site"] = {}
        for site in sorted({table[u]["item"]["site"] for u in have}):
            us = {u for u in have if table[u]["item"]["site"] == site}
            c, j, _ = A.acc(table, tr, src, PT, us)
            e["by_site"][site] = {"right": c, "judged": j, "pct": A.pct(c, j)}
        out["sources"][src] = e

    # speed of the new sources end to end: the October fetch of the same URL plus the model's time on the saved copy
    for name in new:
        tot = []
        for u in uids:
            o = table[u]["row"].get("ours")
            r = table[u]["row"][name]
            fm = ((o or {}).get("rec") or {}).get("fetch") or {}
            if o and o["ok"] and r["ok"] and fm.get("ms") is not None and r["rec"].get("ms") is not None:
                tot.append(fm["ms"] + r["rec"]["ms"])
        out["sources"][name]["derived_fetch_plus_model_ms"] = {"p50": med(tot), "p90": p90(tot), "pages": len(tot)}
    fetch = [((table[u]["row"].get("ours") or {}).get("rec") or {}).get("fetch", {}).get("ms") for u in uids]
    oct_laya = [(((table[u]["row"].get("ours") or {}).get("rec") or {}).get("server_ms") or {}).get("laya") for u in uids]
    out["october_fetch_ms"] = {"p50": med(fetch), "p90": p90(fetch)}
    out["october_model_ms_on_laya_routes"] = {"p50": med(oct_laya), "p90": p90(oct_laya)}

    outside = []
    for name in new:
        for u in uids:
            r = table[u]["row"][name]
            if not r["ok"]:
                continue
            for f in schemas.SCORED[PT]:
                tv = tr[A.key(u, f)][0]
                v = r["norm"].get(f)
                if v is None or tv is None or A.right(f, tv, v, r["norm"].get("_sku_alts")):
                    continue
                shown = f == "in_stock" or A.on_page("b", u, f, v)
                outside.append({"source": name, "uid": u, "url": table[u]["item"]["url"], "field": f, "value": v,
                                "truth": tv, "rule": tr[A.key(u, f)][1], "shown_on_a_saved_copy": bool(shown)})
    json.dump(out, open(out_path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    json.dump(outside, open(out_path.replace(".json", ".outside.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)

    print(f"{len(uids)} product pages, {len({table[u]['item']['site'] for u in uids})} shops (dropped: {sorted(drop) or 'none'}); "
          f"judge decisions applied: {judged_keys}")
    print(f"{'source':<16}{'ok/att':>9}{'all':>14}{'cold':>7}{'held':>7}{'no-def':>8}{'p50 ms':>8}{'p90 ms':>8}")
    for src, e in out["sources"].items():
        a = e["all"]
        print(f"{src:<16}{a['ok']:>4}/{a['attempted']:<4}{a['right']:>5}/{a['judged']:<5}{str(a['pct']):>5}"
              f"{str(e['cold']['pct']):>7}{str(e['held']['pct']):>7}{str(a['pct_no_def_fields']):>8}"
              f"{str(a['ms_p50']):>8}{str(a['ms_p90']):>8}")
    print("by field:", "  ".join(schemas.SCORED[PT]))
    for src, e in out["sources"].items():
        print(f"{src:<16}" + "  ".join(f"{str(e['by_field'][f]['pct']):>5}" for f in schemas.SCORED[PT]))
    for name in new:
        o = [x for x in outside if x["source"] == name]
        print(f"{name}: {len(o)} values outside the settled truth, {sum(x['shown_on_a_saved_copy'] for x in o)} of them shown "
              f"on a saved copy; fetch+model p50 {out['sources'][name]['derived_fetch_plus_model_ms']}")
    print("October fetch ms", out["october_fetch_ms"], "October model ms", out["october_model_ms_on_laya_routes"])


if __name__ == "__main__":
    main()
