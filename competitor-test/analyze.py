"""Truth, verdicts and scores.

  python analyze.py worksheet   -> data/adjudicate/worksheet.txt (every (url, field) the rules below cannot settle)
  python analyze.py score       -> data/scores.json + printed tables

Truth per (url, field) is a set of acceptable values, or ABSENT. Our parser is not ground truth. Rules, in order:
  nobody      no source returned a value                                   -> ABSENT
  agree       ours + at least one other vendor agree, nobody disagrees     -> ours
  majority    ours + >= 2 vendors agree and outnumber every other value 2:1 -> ours; but for numbers and addresses,
              when a minority value is also on the page, a person decides (audit_auto.py samples the rest)
  on-page     a text value (title, brand, sku, currency) that >= 2 sources gave and ours did not, found in our
              same-minute HTML (visible text, JSON-LD or meta), no competing value -> that value; numbers go manual
  not-on-page a value only one vendor gave, found in neither our page nor its own page -> ABSENT (invented)
  manual      everything else: settled by reading the saved HTML, recorded in data/adjudicate/decisions.json
Voters: ours and each vendor once (zyte_http and Laya do not vote: same vendor / same system).
"""
import json
import os
import statistics
import sys

import ctlib
import evidence
import normalize as N
import schemas

ABSENT = "__ABSENT__"
SOURCES = ["ours", "laya", "zyte", "zyte_http", "scrapfly", "zenrows", "scrapingbee", "firecrawl", "scrapegraphai",
           "apify", "scrapingant", "scraperapi"]
VOTERS = ["ours", "zyte", "scrapfly", "zenrows", "scrapingbee", "firecrawl", "scrapegraphai", "apify", "scrapingant", "scraperapi"]
CHECK_DISSENT = {"price", "original_price", "rating", "review_count", "bedrooms", "bathrooms", "area", "address"}
ADJ = os.path.join(ctlib.DATA, "adjudicate")
DECISIONS = os.path.join(ADJ, "decisions.json")


def load_results():
    out = {}
    d = os.path.join(ctlib.DATA, "results")
    for p in SOURCES:
        recs = {}
        # firecrawl_full = the docs' fix (onlyMainContent=false), run where the default returned zeros: it replaces them
        for name in ([p, p + "_full"] if p == "firecrawl" else [p]):
            path = os.path.join(d, name + ".jsonl")
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8") as f:
                for line in f:
                    r = json.loads(line)
                    if r.get("label") == "probe" or r.get("skipped"):
                        continue
                    recs[r["uid"]] = r
        if recs:
            out[p] = recs
    return out


def build():
    items = ctlib.load_json(os.path.join(ctlib.DATA, "testset.json"))
    res = load_results()
    table = {}
    for it in items:
        uid, pt = it["uid"], it["page_type"]
        row = {}
        for p in SOURCES:
            if p == "laya":
                d = (it.get("laya") or {}).get("data")
                if d:
                    row[p] = {"ok": True, "norm": N.finish(d, pt), "raw": d}
                continue
            r = res.get(p, {}).get(uid)
            if r is None:
                continue
            row[p] = {"ok": bool(r.get("ok")), "norm": N.finish(r.get("data") or {}, pt) if r.get("ok") else None,
                      "raw": r.get("data") or {}, "rec": r}
        table[uid] = {"item": it, "row": row}
    return table


def clusters(field, vals):
    """vals: {src: normalised value} (non-None). -> list of [rep, [srcs]] largest first."""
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


def ours_html(uid):
    return ctlib.html_path(uid)


def auto_truth(uid, field, row):
    vals = {s: row[s]["norm"].get(field) for s in VOTERS if s in row and row[s]["ok"] and row[s]["norm"]}
    vals = {s: v for s, v in vals.items() if v is not None}
    if not vals:
        return ABSENT, "nobody", []
    cl = clusters(field, vals)
    ours_v = vals.get("ours")
    if ours_v is not None:
        oc = next(c for c in cl if "ours" in c[1])
        others = [c for c in cl if c is not oc]
        if not others:
            if len(oc[1]) >= 2:
                return [oc[0]], "agree", cl
            ev = evidence.find(ours_html(uid), field, oc[0])
            if field == "in_stock" or evidence.found(ev):
                return [oc[0]], "ours-only-on-page", cl
            return None, "manual", cl
        big = max(len(c[1]) for c in others)
        if len(oc[1]) >= 3 and len(oc[1]) >= 2 * big:
            # a number or address the minority gave that the page also shows (a half bath, a street line, a
            # second price) may be a second right answer: a person decides
            if field in CHECK_DISSENT and any(evidence.found(evidence.find(ours_html(uid), field, c[0])) for c in others):
                return None, "manual", cl
            return [oc[0]], "majority", cl
        return None, "manual", cl
    # ours empty
    if len(cl) == 1:
        v, srcs = cl[0]
        ev = evidence.find(ours_html(uid), field, v)
        if field not in CHECK_DISSENT and field != "in_stock" and evidence.found(ev):
            return ([v], "on-page", cl) if len(srcs) >= 2 else (None, "manual", cl)
        if field in CHECK_DISSENT and evidence.found(ev):
            return None, "manual", cl  # a number on the page is not proof it is this field (2.14 acres is not floor area)
        if len(srcs) == 1 and field != "in_stock":
            ph = evidence.provider_html(srcs[0], uid)
            ev2 = evidence.find(ph, field, v) if ph else None
            if not evidence.found(ev2) and isinstance(v, (int, float, str)):
                return ABSENT, "not-on-page", cl
        return None, "manual", cl
    return None, "manual", cl


def key(uid, field):
    return f"{uid}|{field}"


def load_decisions():
    """Every data/adjudicate/decisions*.json, merged in name order (a later file overrides an earlier one)."""
    dec = {}
    if os.path.isdir(ADJ):
        for n in sorted(os.listdir(ADJ)):
            if n.startswith("decisions") and n.endswith(".json"):
                dec.update(ctlib.load_json(os.path.join(ADJ, n), {}))
    return dec


def truths(table):
    dec = load_decisions()
    out = {}
    for uid, t in table.items():
        pt = t["item"]["page_type"]
        for f in schemas.SCORED[pt]:
            k = key(uid, f)
            if k in dec:
                d = dec[k]
                if d["truth"] == ABSENT:
                    tv = ABSENT
                else:  # a list; "__ABSENT__" inside it = leaving the field empty is also right
                    tv = [ABSENT if x == ABSENT else N.normalize(f, x) for x in d["truth"]]
                out[k] = (tv, "manual:" + d.get("note", "")[:60], None)
            else:
                out[k] = auto_truth(uid, f, t["row"])
    return out


def fmt(v):
    return json.dumps(v, ensure_ascii=False)[:120]


def worksheet():
    table = build()
    tr = truths(table)
    os.makedirs(ADJ, exist_ok=True)
    lines, n = [], 0
    rules = {}
    for (k, (tv, rule, cl)) in tr.items():
        rules[rule.split(":")[0]] = rules.get(rule.split(":")[0], 0) + 1
        if tv is not None:
            continue
        uid, f = k.split("|")
        t = table[uid]
        n += 1
        lines.append(f"### {k}   {t['item']['url']}")
        for c in cl:
            v = c[0]
            ev = evidence.find(ours_html(uid), f, v)
            where = "" if not ev else " ".join(f"{a}:{len(ev[a])}" for a in ("visible", "jsonld", "meta") if ev[a])
            lines.append(f"  {fmt(v):<60} <- {','.join(c[1])}   [ours page: {where or 'NOT FOUND'}]")
            if ev:
                for a in ("visible", "jsonld", "meta"):
                    for snip in ev[a][:1]:
                        lines.append(f"       {a}: ...{snip}...")
            if not evidence.found(ev):
                for s in c[1]:
                    ph = evidence.provider_html(s, uid)
                    if ph:
                        ev2 = evidence.find(ph, f, v)
                        if evidence.found(ev2):
                            a = next(x for x in ("visible", "jsonld", "meta") if ev2[x])
                            lines.append(f"       on {s}'s own page ({a}): ...{ev2[a][0]}...")
        empt = [s for s in VOTERS if s in t["row"] and t["row"][s]["ok"] and t["row"][s]["norm"].get(f) is None]
        lines.append(f"  (empty: {','.join(empt)})")
        for fx in evidence.facts(ours_html(uid), f):
            lines.append(f"  page fact  {fx}")
        lines.append("")
    path = os.path.join(ADJ, "worksheet.txt")
    ctlib.write_text(path, "\n".join(lines))
    print(f"{n} items need a decision -> {path}")
    print("rules:", rules)


def target_status(provider, uid):
    """The target site's own HTTP status as the provider reported it (None when the provider does not say)."""
    p = os.path.join(ctlib.DATA, "raw", provider, uid + ".json")
    for suf in (".a2", ""):
        q = os.path.join(ctlib.DATA, "raw", provider, uid + suf + ".json")
        if os.path.exists(q):
            p = q
            break
    if not os.path.exists(p):
        return None
    d = json.load(open(p, encoding="utf-8"))
    b = d.get("body") if isinstance(d, dict) else None
    try:
        if provider == "firecrawl":
            return ((b or {}).get("data") or {}).get("metadata", {}).get("statusCode")
        if provider == "scrapingbee":
            s = d.get("initial_status")
            return int(s) if s else None
        if provider == "scrapfly":
            return ((b or {}).get("result") or {}).get("status_code")
        if provider in ("zyte", "zyte_http"):
            return (b or {}).get("statusCode")
    except (AttributeError, ValueError, TypeError):
        return None
    return None


def pct(a, b):
    return None if not b else round(100 * a / b, 1)


def score(quiet=False):
    table = build()
    tr = truths(table)
    res = load_results()
    out = {"providers": {}, "verdicts": {}, "unsettled": 0}
    per_field = {}
    for p in SOURCES:
        recs = [table[u]["row"].get(p) for u in table]
        att = [r for r in recs if r is not None]
        if not att:
            continue
        s = {"attempted": len(att), "ok": sum(1 for r in att if r["ok"])}
        # data returned although the target answered with an error page (a block, a 404): the provider still says 200
        blocked = []
        for uid in table:
            r = table[uid]["row"].get(p)
            if r and r["ok"] and p not in ("ours", "laya"):
                ts = target_status(p, uid)
                if isinstance(ts, int) and ts >= 400:
                    blocked.append(f"{uid}:{ts}")
        s["data_from_error_page"] = blocked
        s["ok_real_page"] = s["ok"] - len(blocked)
        for pt in schemas.SCORED:
            c = j = wrong = missed = invented = 0
            for uid, t in table.items():
                if t["item"]["page_type"] != pt:
                    continue
                r = t["row"].get(p)
                if not r or not r["ok"]:
                    continue
                for f in schemas.SCORED[pt]:
                    tv, rule, _ = tr[key(uid, f)]
                    if tv is None:
                        out["unsettled"] += 1
                        continue
                    v = r["norm"].get(f)
                    alts = r["norm"].get("_sku_alts")
                    if tv == ABSENT:
                        if v is None:
                            continue  # not judged: correct omission
                        j += 1
                        invented += 1
                        pf = per_field.setdefault((p, f), [0, 0])
                        pf[1] += 1
                        continue
                    if v is None and ABSENT in tv:
                        continue  # leaving it empty is one of the right answers: not judged
                    j += 1
                    ok = v is not None and any(N.same(f, x, v, alts) if f == "sku" else N.same(f, x, v)
                                               for x in tv if x != ABSENT)
                    pf = per_field.setdefault((p, f), [0, 0])
                    pf[1] += 1
                    if ok:
                        c += 1
                        pf[0] += 1
                    elif v is None:
                        missed += 1
                    else:
                        wrong += 1
            s[pt] = {"correct": c, "judged": j, "acc": pct(c, j), "wrong": wrong, "missed": missed, "invented": invented}
        # latency and cost (laya: model time from the demo run)
        if p == "laya":
            ms = [table[u]["item"]["laya"]["laya_ms"] for u in table if table[u]["item"]["laya"].get("laya_ms") is not None]
        else:
            ms = [r["rec"].get("ms") for r in att if r["ok"] and r["rec"].get("ms") is not None]
        if ms:
            ms = sorted(ms)
            s["p50_s"] = round(statistics.median(ms) / 1000, 2)
            s["p90_s"] = round(ms[min(len(ms) - 1, int(0.9 * len(ms)))] / 1000, 2)
        if p not in ("laya",):
            usd = sum(float(r["rec"].get("usd") or 0) for r in att)
            s["usd"] = round(usd, 4)
            s["usd_per_1k_attempted"] = round(1000 * usd / len(att), 3)
            s["usd_per_1k_ok"] = round(1000 * usd / max(1, s["ok"]), 3)
            cr = [r["rec"].get("credits") for r in att if r["rec"].get("credits") is not None]
            s["credits_mean"] = round(sum(cr) / len(cr), 2) if cr else None
        if p == "ours":
            pms = [r["rec"].get("parse_ms") for r in att if r["ok"] and r["rec"].get("parse_ms") is not None]
            fms = [r["rec"].get("fetch_ms") for r in att if r["ok"] and r["rec"].get("fetch_ms") is not None]
            s["parse_p50_ms"] = round(statistics.median(pms), 1) if pms else None
            s["parse_p90_ms"] = round(sorted(pms)[int(0.9 * len(pms))], 1) if pms else None
            s["fetch_p50_s"] = round(statistics.median(fms) / 1000, 2) if fms else None
            s["super_used"] = sum(1 for r in att if r["rec"].get("level") == "super")
        out["providers"][p] = s
    # verdicts vs ours, per disagreement
    for p in SOURCES:
        if p == "ours":
            continue
        v = {"both right": 0, "ours right": 0, "theirs right": 0, "neither": 0, "agree": 0}
        for uid, t in table.items():
            ro, rp = t["row"].get("ours"), t["row"].get(p)
            if not ro or not rp or not ro["ok"] or not rp["ok"]:
                continue
            for f in schemas.SCORED[t["item"]["page_type"]]:
                a, b = ro["norm"].get(f), rp["norm"].get(f)
                if a is None and b is None:
                    continue
                alts = rp["norm"].get("_sku_alts")
                if a is not None and b is not None and (N.same(f, a, b, alts) if f == "sku" else N.same(f, a, b)):
                    v["agree"] += 1
                    continue
                tv, rule, _ = tr[key(uid, f)]
                if tv is None:
                    continue

                def right(x, al=None):
                    if tv == ABSENT:
                        return x is None
                    if x is None:
                        return ABSENT in tv
                    return any(N.same(f, y, x, al) if f == "sku" else N.same(f, y, x) for y in tv if y != ABSENT)
                oa, ob = right(a), right(b, alts)
                v["both right" if oa and ob else "ours right" if oa else "theirs right" if ob else "neither"] += 1
        out["verdicts"][p] = v
    out["per_field"] = {f"{p}|{f}": {"correct": c, "judged": j, "acc": pct(c, j)} for (p, f), (c, j) in per_field.items()}
    rules = {}
    for k, (tv, rule, _) in tr.items():
        rules[rule.split(":")[0]] = rules.get(rule.split(":")[0], 0) + 1
    out["truth_rules"] = rules
    ctlib.save_json(os.path.join(ctlib.DATA, "scores.json"), out)
    if not quiet:
        print("truth rules:", rules, " unsettled field-judgements skipped:", out["unsettled"])
        print(f"{'source':<14}{'ok/att':>9}{'prod acc':>10}{'re acc':>9}{'p50 s':>8}{'p90 s':>8}{'$/1K':>9}")
        for p, s in out["providers"].items():
            pa, ra = s.get("ecommerce_product", {}), s.get("real_estate_listing", {})
            print(f"{p:<14}{s['ok']:>4}/{s['attempted']:<4}{str(pa.get('acc')):>10}{str(ra.get('acc')):>9}"
                  f"{str(s.get('p50_s')):>8}{str(s.get('p90_s')):>8}{str(s.get('usd_per_1k_attempted')):>9}")
        print("verdicts on disagreements with ours:")
        for p, v in out["verdicts"].items():
            print(f"  {p:<14} {v}")
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "score"
    if cmd == "worksheet":
        worksheet()
    else:
        score()
