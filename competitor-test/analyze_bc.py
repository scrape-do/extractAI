"""Truth and scores for the second run (parts B, C2, C3). Ours is one voter like every vendor: no value rests on ours.

  python analyze_bc.py b|c2|c3 [score|blind-keys]        (run WITHOUT CT_DATA: this script picks each data set itself)

Voters: ours and each vendor once (zyte_http does not vote: same vendor as zyte). Rules per (url, field), in order:
  judge       the blind judge's decision (data/<set>/decisions_blind.json, written by blind_pack_bc.py score)
  nobody      no voter returned a value                                              -> ABSENT
  agree       >= 2 voters agree and no voter gave a different value                  -> that value
  majority    >= 3 voters agree and outnumber every other value 2:1                  -> that value; for numbers and
              addresses, a minority value that a saved copy of the page also shows goes to the judge
  not-on-page a value only one voter gave, on no saved copy of the page (ours or any provider's) -> ABSENT (invented)
  blind       everything else, including a value only one voter gave that the page shows -> the blind judge
C2 is scored against the first run's settled truth for the same URLs (so tuned and first-run numbers share one truth).
A C2 value outside that truth goes to the judge when a saved copy shows it or two C2 sources agree on it (the page may
have changed overnight, or it is a second right answer nobody gave in the first run); otherwise it is wrong.
"""
import json
import os
import re
import statistics
import sys

import ctlib
import evidence
import normalize as N
import schemas

ABSENT = "__ABSENT__"
BIG = os.path.join(os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "run"), "competitor-test")   # <run folder>/competitor-test
CHECK_DISSENT = {"price", "original_price", "rating", "review_count", "bedrooms", "bathrooms", "area", "address"}
DEF_FIELDS = {"brand", "sku", "in_stock", "original_price"}  # the fields whose definitions differ most between vendors
SETS = {
    "b": {"sources": ["ours", "zyte", "zyte_http", "scrapfly", "scrapingbee", "firecrawl", "scrapegraphai"],
          "files": {"ours": "ours_server"},
          "voters": ["ours", "zyte", "scrapfly", "scrapingbee", "firecrawl", "scrapegraphai"],
          "pages": ["scrapedo", "zyte", "scrapfly", "firecrawl"]},
    "c3": {"sources": ["ours", "zyte", "zyte_http", "scrapfly", "scrapingbee", "firecrawl", "scrapegraphai"],
           "files": {"firecrawl": "firecrawl_full"},
           "voters": ["ours", "zyte", "scrapfly", "scrapingbee", "firecrawl", "scrapegraphai"],
           "pages": ["scrapedo", "zyte", "scrapfly", "firecrawl"]},
    "c2": {"sources": ["ours", "firecrawl_t", "scrapegraphai_t", "scrapingbee", "scrapfly_p", "zyte_t", "ours_sf"],
           "files": {},
           "voters": ["ours", "firecrawl_t", "scrapegraphai_t", "scrapingbee", "scrapfly_p", "zyte_t"],
           "pages": ["scrapedo", "firecrawl_t", "scrapfly_p", "zyte_t"]},
}
FIRST_PAGES = ["scrapedo", "zyte", "scrapfly", "zenrows", "firecrawl"]  # first-run copies (data/html), C2 evidence too


def ds_dir(ds):
    return os.path.join(ctlib.ROOT_DATA, ds)


def page_path(ds, prov, uid):
    for name in (uid, uid + ".a2"):
        p = os.path.join(BIG, ds, "html", prov, name + ".html.gz")
        if os.path.exists(p):
            return p
    return None


def pages(ds, uid):
    """[(source, path)] of every saved copy of this URL in this data set (C2 adds the first run's copies)."""
    out = [(p, page_path(ds, p, uid)) for p in SETS[ds]["pages"]]
    out = [(s, p) for s, p in out if p]
    if ds == "c2":
        for p in FIRST_PAGES:
            q = os.path.join(ctlib.ROOT_DATA, "html", p, uid + ".html")
            if os.path.exists(q):
                out.append(("first-" + p, q))
    return out


def on_page(ds, uid, field, value):
    return any(evidence.found(evidence.find(p, field, value)) for _, p in pages(ds, uid))


def load_results(ds):
    out = {}
    d = os.path.join(ds_dir(ds), "results")
    for p in SETS[ds]["sources"]:
        name = SETS[ds]["files"].get(p, p)
        path = os.path.join(d, name + ".jsonl")
        if not os.path.exists(path):
            continue
        recs = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("skipped") or r.get("evidence_only"):
                    continue
                # C2: ours was fetched twice, beside the first four providers (label c2) and beside Scrapfly's prompt
                # run (label c2-scrapfly). The c2 copy votes; the other is reported as ours_sf.
                if ds == "c2" and p == "ours" and r.get("label") != "c2":
                    out.setdefault("ours_sf", {})[r["uid"]] = r
                    continue
                recs[r["uid"]] = r  # latest line per uid wins
        out[p] = recs
    return out


def testset(ds):
    if ds == "b":
        items = []
        res = load_results("b")
        seen = {}
        for p, recs in res.items():
            for uid, r in recs.items():
                seen.setdefault(uid, r.get("page_type"))
        sites = {s["short"]: s for s in ctlib.load_json(os.path.join(ds_dir("b"), "sites.json"))}
        # a URL counts once every call for it has come back: b_run prints its line only then
        done = set(re.findall(r"^\[(?:cold|held)\] (\S+)", ctlib.read_text(os.path.join(ds_dir("b"), "run.log")), re.M))
        for uid, pt in sorted(seen.items()):
            if uid not in done:
                continue
            short, tag = uid.rsplit("-", 1)
            s = sites[short]
            lst = {"c": s["cold"], "s": s["spares"], "h": s["held"]}[tag[0]]
            items.append({"uid": uid, "url": lst[int(tag[1:])], "page_type": s["page_type"], "host": s["host"],
                          "phase": "held" if tag[0] == "h" else "cold", "site": short})
        return items
    t = ctlib.load_json(os.path.join(ds_dir(ds), "testset.json"))
    if ds == "c2":
        t = [x for x in t if not x.get("dev")]
    return t


def build(ds):
    items = testset(ds)
    res = load_results(ds)
    table = {}
    for it in items:
        uid, pt = it["uid"], it["page_type"]
        row = {}
        for p in SETS[ds]["sources"]:
            if ds == "c3" and p == "ours":  # the failed sites: ours = Laya's recorded answer (snapshot)
                lay = it.get("laya")
                if isinstance(lay, str):
                    try:
                        import ast
                        lay = ast.literal_eval(lay)
                    except (ValueError, SyntaxError):
                        lay = None
                d = (lay or {}).get("data")
                if d:
                    row[p] = {"ok": True, "norm": N.finish(d, pt), "raw": d, "rec": {"ms": (lay or {}).get("laya_ms")}}
                continue
            r = res.get(p, {}).get(uid)
            if r is None:
                continue
            row[p] = {"ok": bool(r.get("ok")), "norm": N.finish(r.get("data") or {}, pt) if r.get("ok") else None,
                      "raw": r.get("data") or {}, "rec": r}
        table[uid] = {"item": it, "row": row}
    return table


def clusters(field, vals):
    cl = []
    for s, v in vals.items():
        for c in cl:
            if N.same(field, c[0], v):
                c[1].append(s)
                break
        else:
            cl.append([v, [s]])
    cl.sort(key=lambda c: -len(c[1]))
    return cl


def auto_truth(ds, uid, field, row):
    vals = {s: row[s]["norm"].get(field) for s in SETS[ds]["voters"] if s in row and row[s]["ok"] and row[s]["norm"]}
    vals = {s: v for s, v in vals.items() if v is not None}
    if not vals:
        return ABSENT, "nobody", []
    cl = clusters(field, vals)
    top = cl[0]
    if len(cl) == 1 and len(top[1]) >= 2:
        return [top[0]], "agree", cl
    if len(cl) > 1:
        big = max(len(c[1]) for c in cl[1:])
        if len(top[1]) >= 3 and len(top[1]) >= 2 * big:
            if field in CHECK_DISSENT and any(on_page(ds, uid, field, c[0]) for c in cl[1:]):
                return None, "blind", cl
            return [top[0]], "majority", cl
        return None, "blind", cl
    # one voter alone
    v = top[0]
    if field != "in_stock" and isinstance(v, (int, float, str)) and not isinstance(v, bool) and \
            not on_page(ds, uid, field, v):
        return ABSENT, "not-on-page", cl
    return None, "blind", cl


def key(uid, field):
    return f"{uid}|{field}"


def judge_decisions(ds):
    return ctlib.load_json(os.path.join(ds_dir(ds), "decisions_blind.json"), {})


_FIRST = []


def first_run_truth():
    if not _FIRST:
        import analyze as A  # data/ (CT_DATA unset): the first run's table and settled truth
        table = A.build()
        _FIRST.append((table, A.truths(table)))
    return _FIRST[0]


def truths(ds, table):
    dec = judge_decisions(ds)
    out = {}
    if ds == "c2":
        _, tr0 = first_run_truth()
    for uid, t in table.items():
        pt = t["item"]["page_type"]
        for f in schemas.SCORED[pt]:
            k = key(uid, f)
            if k in dec:  # stored already normalised by blind_pack_bc.py score
                out[k] = (dec[k], "judge", None)
                continue
            if ds != "c2":
                out[k] = auto_truth(ds, uid, f, t["row"])
                continue
            tv0 = tr0[k][0]
            vals = {s: t["row"][s]["norm"].get(f) for s in SETS[ds]["voters"]
                    if s in t["row"] and t["row"][s]["ok"] and t["row"][s]["norm"]}
            vals = {s: v for s, v in vals.items() if v is not None}
            if tv0 is None:
                out[k] = (None, "blind", clusters(f, vals))
                continue
            new = [c for c in clusters(f, vals) if not (tv0 != ABSENT and any(N.same(f, x, c[0]) for x in tv0 if x != ABSENT))]
            hard = [c for c in new if len(c[1]) >= 2 or (f != "in_stock" and on_page(ds, uid, f, c[0]))
                    or f == "in_stock"]
            out[k] = (None, "blind", clusters(f, vals)) if hard else (tv0, "first-run", None)
    return out


def target_status(ds, prov, uid):
    name = SETS[ds]["files"].get(prov, prov)
    for nm in (uid + ".a2", uid):
        p = os.path.join(BIG, ds, "raw", name if name != "firecrawl_full" else "firecrawl", nm + ".json.gz")
        if os.path.exists(p):
            import gzip
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                d = json.load(fh)
            b = d.get("body") if isinstance(d, dict) else None
            try:
                if prov.startswith("firecrawl"):
                    return ((b or {}).get("data") or {}).get("metadata", {}).get("statusCode")
                if prov.startswith("scrapingbee"):
                    s = d.get("initial_status")
                    return int(s) if s else None
                if prov.startswith("scrapfly"):
                    return ((b or {}).get("result") or {}).get("status_code")
                if prov.startswith("zyte"):
                    return (b or {}).get("statusCode")
            except (AttributeError, ValueError, TypeError):
                return None
    return None


def right(f, tv, v, alts=None):
    if tv == ABSENT:
        return v is None
    if v is None:
        return ABSENT in tv
    return any((N.same(f, x, v, alts) if f == "sku" else N.same(f, x, v)) for x in tv if x != ABSENT)


def acc(table, tr, src, pt, uids=None, fields=None):
    """-> (correct, judged, unsettled) for one source; an empty answer where empty is right is not judged."""
    c = j = un = 0
    for uid, t in table.items():
        if uids is not None and uid not in uids:
            continue
        if t["item"]["page_type"] != pt:
            continue
        r = t["row"].get(src)
        if not r or not r["ok"]:
            continue
        for f in schemas.SCORED[pt]:
            if fields is not None and f not in fields:
                continue
            tv = tr[key(uid, f)][0]
            if tv is None:
                un += 1
                continue
            v = r["norm"].get(f)
            if v is None and (tv == ABSENT or ABSENT in tv):
                continue
            j += 1
            c += right(f, tv, v, r["norm"].get("_sku_alts"))
    return c, j, un


def pct(c, j):
    return None if not j else round(100 * c / j, 1)


def p50(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs) / 1000, 2) if xs else None


def score(ds, quiet=False):
    table = build(ds)
    tr = truths(ds, table)
    rules = {}
    for k, (tv, rule, _) in tr.items():
        rules[rule] = rules.get(rule, 0) + 1
    out = {"set": ds, "truth_rules": rules, "providers": {}}
    phases = {"all": None}
    if ds == "b":
        phases = {"cold": {u for u, t in table.items() if t["item"]["phase"] == "cold"},
                  "held": {u for u, t in table.items() if t["item"]["phase"] == "held"}}
    nodef = {pt: [f for f in schemas.SCORED[pt] if f not in DEF_FIELDS] for pt in schemas.SCORED}
    for src in SETS[ds]["sources"]:
        s = {}
        for ph, uids in phases.items():
            recs = [t["row"][src] for u, t in table.items() if src in t["row"] and (uids is None or u in uids)]
            if not recs:
                continue
            e = {"attempted": len(recs), "ok": sum(1 for r in recs if r["ok"])}
            for pt in schemas.SCORED:
                c, j, un = acc(table, tr, src, pt, uids)
                c2, j2, _ = acc(table, tr, src, pt, uids, nodef[pt])
                e[pt] = {"correct": c, "judged": j, "acc": pct(c, j), "unsettled": un, "acc_no_def_fields": pct(c2, j2)}
            ms = [r["rec"].get("ms") for r in recs if r["ok"]]
            e["p50_s"] = p50(ms)
            e["p90_s"] = round(sorted(ms)[int(0.9 * (len(ms) - 1))] / 1000, 2) if ms else None
            usd = sum(float(r["rec"].get("usd") or 0) for r in recs)
            if src == "ours" and ds != "c3":
                cr = sum(float(r["rec"].get("credits") or 0) for r in recs)
                usd = cr * float(os.environ.get("CT_RATE_SCRAPEDO", "") or 0.0)
                e["credits_per_page"] = round(cr / len(recs), 2)
            e["usd_per_1k"] = round(1000 * usd / len(recs), 3)
            blocked = [u for u, t in table.items() if (uids is None or u in uids) and src in t["row"] and
                       t["row"][src]["ok"] and src != "ours" and isinstance(target_status(ds, src, u), int) and
                       target_status(ds, src, u) >= 400]
            e["data_from_error_page"] = blocked
            if ds == "b" and src == "ours":
                e["routes"] = {}
                for r in recs:
                    e["routes"][r["rec"].get("route")] = e["routes"].get(r["rec"].get("route"), 0) + 1
            s[ph] = e
        out["providers"][src] = s
    ctlib.save_json(os.path.join(ds_dir(ds), "scores_bc.json"), out)
    if not quiet:
        print(f"[{ds}] truth rules: {rules}")
        for ph in phases:
            print(f"-- {ph}")
            print(f"{'source':<16}{'ok/att':>9}{'prod':>7}{'(nodef)':>8}{'re':>7}{'(nodef)':>8}{'unset':>6}{'p50 s':>7}{'$/1K':>8}")
            for src, s in out["providers"].items():
                e = s.get(ph)
                if not e:
                    continue
                pa, ra = e["ecommerce_product"], e["real_estate_listing"]
                print(f"{src:<16}{e['ok']:>4}/{e['attempted']:<4}{str(pa['acc']):>7}{str(pa['acc_no_def_fields']):>8}"
                      f"{str(ra['acc']):>7}{str(ra['acc_no_def_fields']):>8}{pa['unsettled'] + ra['unsettled']:>6}"
                      f"{str(e['p50_s']):>7}{str(e['usd_per_1k']):>8}")
    return out, table, tr


def blind_keys(ds):
    table = build(ds)
    tr = truths(ds, table)
    ks = sorted(k for k, (tv, rule, _) in tr.items() if tv is None)
    by = {}
    for k in ks:
        f = k.split("|")[1]
        by[f] = by.get(f, 0) + 1
    print(f"[{ds}] {len(ks)} keys for the blind judge of {len(tr)}: {by}")
    return ks, table, tr


if __name__ == "__main__":
    if os.environ.get("CT_DATA"):
        sys.exit("run without CT_DATA")
    a = sys.argv[1:]
    if not a or a[0] not in SETS:
        sys.exit(__doc__)
    cmd = a[1] if len(a) > 1 else "score"
    if cmd == "blind-keys":
        blind_keys(a[0])
    else:
        score(a[0])
