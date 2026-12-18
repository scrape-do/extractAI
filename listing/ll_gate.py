"""Laya listing: the page confidence ("no mistakes" mode) from yes/no checks that need no label, combined by counting.

  python listing/ll_gate.py signals r1                    every signal on dev (eval2): how often it holds, how often the page is then right
  python listing/ll_gate.py explain r1 --where "rules+t"  the wrong pages inside a rule, with what went wrong (dev gold)
  python listing/ll_gate.py fit r1                        the gate: operating points on dev, the cut by leave-one-out -> LL/models/<name>.gate.json

"Final" is the page's final list (ll_sel.decode2 with the dev-chosen settings); "own" is Laya's own reading (entry and ad
at 0.5, nothing chosen on dev).

The coordinator's six signals (12 Nov), as measured:
  rules+t      1. Laya agrees with the rules: its own entries equal the ship pipeline's list and its types the rules' types
  two          2. two readings agree: Laya's own entries and types with the rule views hidden equal those with them shown
  final=hidden    ... the reading with the rule views hidden gives the final list (entries)
  data         3. the page's own data agrees: its embedded records match the final entries one to one
  count        4. the count fits: a stated range ("1-24 of 3,412"), a small total, or a page size in the URL equals the
                  number of entries (all, or the organic ones)
  firstlast    5. Laya's first / last choices are the final list's first and last card; m_entry / m_type / m_block: how far
                  the least sure card, the least sure type and the block choice are from a coin flip
  template     6. every final card shares one template

The gate counts seven checks (CHECKS). A page with all seven is "sure", with at least `cut` of them "likely", else
flagged. `cut` is the only fitted number: the widest cut whose answered dev pages reach the target, and it is chosen
again without each page in turn for the leave-one-out figures. No weights.
"""
import argparse
import itertools
import math
import os
import re
import sys
from collections import Counter
from urllib.parse import parse_qsl, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import ll_data as LD  # noqa: E402
import ll_run as R  # noqa: E402
import ll_sel as SEL  # noqa: E402

NUM = r"(\d{1,3}(?:[.,\s'’ ]\d{3})+|\d+)"
RANGE = re.compile(r"(?<![\d.,])(\d{1,4})\s*(?:-|–|—|to|bis|à|al|t/m|do|до|~)\s*(\d{1,5})\s*(?:of|von|de|sur|di|van|z|из|av|af|out of|/|su|dari|із|από|от|din|iz|od|ze)\s*"
                   r"(?:about|over|circa|ca\.?|más de|plus de|über|meer dan|more than)?\s*" + NUM, re.I)
TOTAL = re.compile(r"(?<![\d.,])" + NUM + r"\s*\+?\s*(?:results?|ergebnisse|treffer|résultats?|resultados?|risultati|resultaten|wyników|wyniki|"
                   r"ofert[ay]?|annonces?|anuncios?|anúncios|annunci|jobs?|stellen(?:angebote)?|vacatures|offres|ofertas|offerte|products?|"
                   r"produkte|produits|productos|prodotti|produtos|artikel|articles?|items|listings?|properties|homes|immobilien|biens|"
                   r"propiedades|imóveis|inserate|anzeigen|объявлени[йя]|ваканси[йи]|товар(?:ов|а)?|ilan|sonuç|ürün|hits|matches|entries|"
                   r"annonser|ilmoitusta|tulosta|rezultate|výsledk[ůy]|találat|bolig(?:er)?|件|개|건)", re.I)
SIZE_KEYS = {"limit", "per_page", "perpage", "pagesize", "page_size", "ps", "size", "count", "rows", "hitsperpage", "items_per_page",
             "resultsperpage", "itemsperpage", "n", "num", "pp", "show"}
CHECKS = ["final=hidden", "types=rules", "net", "sib", "plain", "no-clash", "one-box"]
CHECK_TEXT = {"final=hidden": "a second reading, with the rules' views hidden from Laya, gives the same list",
              "types=rules": "the final types (organic / sponsored) are the rules' types",
              "net": "the measurements net agrees on every card (entry or not)",
              "sib": "no card of the list's usual template is left out",
              "plain": "no final card is sponsored or carries an ad cue",
              "no-clash": "the page's own data and its stated counts do not contradict the list",
              "one-box": "every final card sits in the list's usual box"}
SIX = [("rules+t", "1 Laya's own reading = the rules' list and types"), ("two", "2 two readings agree (views hidden / shown), entries and types"),
       ("final=hidden", "2 the reading with views hidden gives the final list"), ("data", "3 the page's own data matches one to one"),
       ("count", "4 the stated count fits"), ("m_entry>=.45", "5 least sure card far from the threshold"),
       ("m_type>=.45", "5 least sure type far from the threshold"), ("m_block>=.45", "5 block choice well ahead"),
       ("firstlast", "5 first/last choices = the list's first and last"), ("template", "6 one template")]
EXTRA = [("types=rules", "the final types are the rules' types"), ("net", "the measurements net agrees on every card"),
         ("sib", "no card of the usual template left out"), ("plain", "no ad sign in the list"),
         ("no-clash", "page data / counts do not contradict"), ("one-box", "every card in the list's usual box")]
BOOLS = [k for k, _ in SIX] + [k for k, _ in EXTRA] + ["rules", "two-list", "final=ship", "data-clash", "count-clash"]


def _int(s):
    d = re.sub(r"\D", "", s or "")
    return int(d) if d and len(d) <= 9 else None


def count_hints(pid, sub, root=None, url=None):
    """Numbers the page states about its list: range sizes, small totals, a page size in the URL. No label is read."""
    import ll_feat
    try:
        raw, meta = ll_feat.load(pid, sub, root)
    except Exception:  # noqa
        return {"ranges": [], "totals": [], "url": []}
    url = url or meta.get("url") or ""
    doc = C.parse_doc(raw)
    body = doc.find("body")
    text = C.text_of(body)[:300000] if body is not None else ""
    ranges, totals, us = set(), set(), set()
    for m in itertools.islice(RANGE.finditer(text), 40):
        a, b, tot = int(m.group(1)), int(m.group(2)), _int(m.group(3))
        if 1 <= a <= b and 2 <= b - a + 1 <= 500 and (tot is None or tot >= b):
            ranges.add(b - a + 1)
    for m in itertools.islice(TOTAL.finditer(text), 60):
        t = _int(m.group(1))
        if t is not None and 3 <= t <= 200:
            totals.add(t)
    try:
        for k, v in parse_qsl(urlparse(url).query):
            if k.lower() in SIZE_KEYS and v.isdigit() and 5 <= int(v) <= 200:
                us.add(int(v))
    except ValueError:
        pass
    return {"ranges": sorted(ranges), "totals": sorted(totals), "url": sorted(us)}


def _own(rec, o):
    return [(l, t) for l, t, _ in R.decode(rec, o, R.DEFAULT)["main"]] if o else None


def signals(rec, o, oh, dec, hints):
    """The label-free signals of one page. o: the inference, oh: the same with the rule views hidden, dec: the final
    decode, hints: count_hints."""
    cards = o["pool"]["cards"]
    by = {c["lid"]: c for c in cards}
    final = [(l, t) for l, t, _ in dec["main"]]
    fl = [l for l, _ in final]
    fset = set(fl)
    ship = rec.get("ship_main") or []
    sset, st = {x[0] for x in ship}, {x[0]: x[1] for x in ship}
    own, ownh = _own(rec, o), _own(rec, oh)
    s = {"n": len(fl)}
    s["rules"] = bool(sset) and {l for l, _ in own} == sset
    s["rules+t"] = s["rules"] and all(t == st.get(l) for l, t in own)
    s["final=ship"] = bool(sset) and fset == sset and all(t == st.get(l) for l, t in final)
    s["two"] = ownh is not None and bool(own) and own == ownh
    s["two-list"] = ownh is not None and bool(own) and [l for l, _ in own] == [l for l, _ in ownh]
    s["final=hidden"] = ownh is not None and bool(fl) and fl == [l for l, _ in ownh]
    m = re.search(r"(\d+) records, (\d+) matched", rec.get("dsum") or "")
    nrec, nmat = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    s["data"] = bool(rec.get("d_used")) and bool(fl) and nrec == nmat == len(fl) and all(by.get(l, {}).get("d", 0) >= 1.0 for l in fl)
    s["data-clash"] = nrec >= 3 and not s["data"]
    n_all, n_org = len(fl), sum(1 for _, t in final if t == "organic")
    hard = list(hints.get("ranges", [])) + list(hints.get("url", []))
    s["count"] = bool(fl) and any(x in (n_all, n_org) for x in hard + list(hints.get("totals", [])))
    s["count-clash"] = bool(hard) and not any(x in (n_all, n_org) for x in hard)
    s["no-clash"] = bool(fl) and not s["data-clash"] and not s["count-clash"]
    pe = {c["lid"]: c["p"][0] + c["p"][1] for c in cards}
    alt = {c["lid"] for c in cards if c.get("alt_of") in fset} | {by[l].get("alt_of") for l in fl if l in by}
    acc = [pe[l] for l in fl if l in pe]
    rej = [pe[c["lid"]] for c in cards if c["lid"] not in fset and c["lid"] not in alt]
    s["m_entry"] = round(max(0.0, min((min(acc) - 0.5) if acc else 0.0, (0.5 - max(rej)) if rej else 0.5)), 4)
    pad = [by[l]["p"][1] / max(1e-6, pe[l]) for l in fl if l in by]
    s["m_type"] = round(min([abs(x - 0.5) for x in pad] or [0.0]), 4)
    q = sorted(o.get("q1") or [1.0], reverse=True)
    s["m_block"] = round(q[0] - (q[1] if len(q) > 1 else 0.0), 4)
    if cards and fl:
        fi, li = max(cards, key=lambda c: c.get("pf", 0.0)), max(cards, key=lambda c: c.get("pl", 0.0))
        s["firstlast"] = fi["lid"] == fl[0] and li["lid"] == fl[-1]
    else:
        s["firstlast"] = False
    inpool = bool(fl) and all(l in by for l in fl)
    sigs = Counter(by[l]["sig"] for l in fl if l in by)
    s["template"] = inpool and len(sigs) == 1
    maj = sigs.most_common(1)[0][0] if sigs else None
    s["sib"] = bool(fl) and not any(c["sig"] == maj and c["lid"] not in fset and c["lid"] not in alt and c.get("alt_of") is None for c in cards)
    nn = [(c["lid"] in fset) == (c["n"][0] >= 0.5) for c in cards if c.get("n") and c["lid"] not in alt]
    s["net"] = bool(fl) and bool(nn) and all(nn)
    s["types=rules"] = bool(fl) and all(t == (st.get(l) or ("sponsored" if (l in by and any(by[l]["f"][7:11])) else "organic")) for l, t in final)
    s["plain"] = bool(fl) and all(t == "organic" for _, t in final) and not any(any(by[l]["f"][7:12]) or by[l]["f"][26] for l in fl if l in by)
    # a card outside the list's usual box carries a "box ..." note before its own labels and text (ll_feat.pool_record)
    s["one-box"] = inpool and not any(" | box " in ((by[l].get("line") or "").split(" | '")[0] + " ") for l in fl)
    s["m_entry>=.45"], s["m_type>=.45"], s["m_block>=.45"] = s["m_entry"] >= 0.45, s["m_type"] >= 0.45, s["m_block"] >= 0.45
    s["votes"] = sum(bool(s[c]) for c in CHECKS)
    return s


def apply(gate, s):
    """A page's gate verdict from its signals: votes, level (sure / likely / flagged), confidence."""
    v = int(s["votes"])
    level = "sure" if v >= gate["cut_sure"] else "likely" if v >= gate["cut"] else "flagged"
    return {"votes": v, "level": level, "flagged": level == "flagged", "confidence": gate["conf"].get(str(v), 0.0),
            "failed": [c for c in gate["checks"] if not s[c]]}


def explain(rec, o, dec):
    """What is wrong with a final list (dev gold): missing / extra entries and wrong types, compactly."""
    items, G_ = rec["gold"]["items"], rec["gold"]["main"]
    gpos = {gi: n for n, gi in enumerate(G_)}
    by = {c["lid"]: c for c in o["pool"]["cards"]}
    used, pairs, extra = set(), [], []
    for pi, (l, t, eq) in enumerate(dec["main"]):
        hit = next((gi for gi in sorted(i for i in (eq or []) if i in gpos) if gi not in used), None)
        if hit is None:
            extra.append(pi)
        else:
            used.add(hit)
            pairs.append((pi, hit))
    inpool = {}
    for c in o["pool"]["cards"]:
        for gi in c.get("g") or []:
            inpool.setdefault(gi, c)
    out = [f"final {len(dec['main'])} gold {len(G_)}"]
    miss = [gi for gi in G_ if gi not in used]
    if miss:
        d = []
        for gi in miss[:3]:
            c = inpool.get(gi)
            d.append(f"#{gpos[gi] + 1} {items[gi][2][:3]} " + (f"{c['sig']} {'in' if c.get('b') else 'out'} pe{c['p'][0] + c['p'][1]:.2f} net{(c.get('n') or [0])[0]:.2f}"
                                                               if c else "not in the pool"))
        out.append(f"missing {len(miss)}: " + "; ".join(d))
    if extra:
        d = []
        for pi in extra[:3]:
            c = by.get(dec["main"][pi][0])
            d.append(f"#{pi + 1} " + (f"{c['sig']} {'in' if c.get('b') else 'out'} pe{c['p'][0] + c['p'][1]:.2f} net{(c.get('n') or [0])[0]:.2f} cue{int(any(c['f'][7:12]))}"
                                      if c else "ship card outside the pool"))
        out.append(f"extra {len(extra)}: " + "; ".join(d))
    bad = [(pi, gi) for pi, gi in pairs if items[gi][2] != dec["main"][pi][1]]
    if bad:
        d = []
        for pi, gi in bad[:3]:
            c = by.get(dec["main"][pi][0])
            d.append(f"#{pi + 1} said {dec['main'][pi][1][:3]}" + (f" pa{c['p'][1] / max(1e-6, c['p'][0] + c['p'][1]):.2f} cue{int(any(c['f'][7:12]))}" if c else ""))
        out.append(f"wrong type {len(bad)}: " + "; ".join(d))
    return " | ".join(out)


def dev_rows(name, P=None, with_explain=False):
    """Per dev page: the signals and whether the final list is fully right / first+last right."""
    _, dev, _ = R.load_recs(["eval2"])
    ld = lambda n: C.jload(os.path.join(LD.LL, "infer", n)) if os.path.exists(os.path.join(LD.LL, "infer", n)) else {}  # noqa: E731
    inf, infh = ld(name + "_dev.json"), ld(name + "_dev_hidden.json")
    if P is None:
        sp = os.path.join(LD.LL, "models", name + ".sel.json")
        P = (C.jload(sp) if os.path.exists(sp) else SEL.select(name))["P"]
    rows = []
    for r in dev:
        o = inf.get(r["pid"])
        if o is None:
            continue
        dec = SEL.decode2(r, o, P)
        sc = R.score(r, dec)
        s = signals(r, o, infh.get(r["pid"]), dec, count_hints(r["pid"], r["sub"], r.get("root"), r["url"]))
        s.update(pid=r["pid"], right=bool(sc["exact_typed"]), fl_right=bool(sc["boundary"]), entries_right=bool(sc["exact_items"]))
        if with_explain and not s["right"]:
            s["why"] = explain(r, o, dec)
        rows.append(s)
    return rows, P, bool(infh)


def wilson(k, m, z=1.96):
    if not m:
        return 0.0, 0.0
    p, den = k / m, 1 + z * z / m
    c, h = p + z * z / (2 * m), z * math.sqrt(p * (1 - p) / m + z * z / (4 * m * m))
    return round((c - h) / den, 3), round((c + h) / den, 3)


def point(rows, cond):
    sub = [x for x in rows if cond(x)]
    k, r_, f_ = len(sub), sum(x["right"] for x in sub), sum(x["fl_right"] for x in sub)
    lo, hi = wilson(r_, k)
    return {"answered": k, "coverage": round(k / max(1, len(rows)), 3), "right": r_, "precision": round(r_ / max(1, k), 3), "lo": lo, "hi": hi,
            "fl": f_, "fl_precision": round(f_ / max(1, k), 3), "wrong": [x["pid"].rsplit("_", 1)[0] for x in sub if not x["right"]]}


def _cut(rows, target, min_n):
    for k in range(0, len(CHECKS) + 1):
        a = [x for x in rows if x["votes"] >= k]
        if len(a) >= min_n and sum(x["right"] for x in a) / len(a) >= target:
            return k
    return None


def fit(name, P=None, target=0.9, min_n=10):
    """The gate for a round, from its dev inference: the vote table, the cut for `target`, leave-one-out figures."""
    rows, P, hidden = dev_rows(name, P)
    n, nc = len(rows), len(CHECKS)
    cut = _cut(rows, target, min_n)
    loo = {"answered": 0, "right": 0, "fl": 0, "cuts": {}}
    for i, x in enumerate(rows):
        k = _cut(rows[:i] + rows[i + 1:], target, min_n)
        loo["cuts"][str(k)] = loo["cuts"].get(str(k), 0) + 1
        if k is not None and x["votes"] >= k:
            loo["answered"] += 1
            loo["right"] += x["right"]
            loo["fl"] += x["fl_right"]
    loo.update(coverage=round(loo["answered"] / max(1, n), 3), precision=round(loo["right"] / max(1, loo["answered"]), 3),
               fl_precision=round(loo["fl"] / max(1, loo["answered"]), 3))
    reached = cut is not None
    cut = cut if reached else nc
    byv, conf = {}, {}
    for v in range(nc + 1):
        sub = [x for x in rows if x["votes"] == v]
        byv[str(v)] = {"pages": len(sub), "right": sum(x["right"] for x in sub), "fl": sum(x["fl_right"] for x in sub)}
    low = [x for x in rows if x["votes"] < cut - 1]
    for v in range(nc + 1):  # confidence: the smoothed share of dev pages with that many checks that were fully right
        b = byv[str(v)] if v >= cut - 1 else {"pages": len(low), "right": sum(x["right"] for x in low)}
        conf[str(v)] = round((b["right"] + 1) / (b["pages"] + 2), 3)
    sig = {}
    for k, _ in SIX + EXTRA + [("data-clash", ""), ("count-clash", "")]:
        on, off = point(rows, lambda x: x[k]), point(rows, lambda x: not x[k])
        sig[k] = {"holds": on["answered"], "right": on["right"], "fl": on["fl"], "else_pages": off["answered"], "else_right": off["right"]}
    gate = {"kind": "votes", "name": name, "checks": CHECKS, "cut": cut, "cut_sure": nc, "target": target, "target_reached": reached,
            "hidden_reading": hidden, "pages": n, "base": {"right": sum(x["right"] for x in rows), "fl": sum(x["fl_right"] for x in rows)},
            "by_votes": byv, "conf": conf, "loo": loo, "signals": sig,
            "points": {"sure": point(rows, lambda x: x["votes"] >= nc), "likely": point(rows, lambda x: x["votes"] >= cut),
                       "wide": point(rows, lambda x: x["votes"] >= cut - 1)}}
    os.makedirs(os.path.join(LD.LL, "gate"), exist_ok=True)
    C.jdump({"name": name, "P": P, "rows": rows}, os.path.join(LD.LL, "gate", name + "_rows.json"))
    C.jdump(gate, os.path.join(LD.LL, "models", name + ".gate.json"))
    return gate


def fmt_point(p):
    return (f"answers {p['coverage']:.0%} of pages ({p['answered']}), {p['precision']:.0%} of those fully right ({p['right']}; 95% interval "
            f"{p['lo']:.0%}-{p['hi']:.0%}), first+last right on {p['fl_precision']:.0%}")


def report(g, log=print):
    n = g["pages"]
    log(f"== gate for {g['name']}: {n} dev pages, {g['base']['right']} fully right ({g['base']['right'] / n:.0%}), first+last right on {g['base']['fl']}"
        + ("" if g["hidden_reading"] else " | NO hidden-view inference: 'final=hidden' never holds"))
    log("   signal: holds on | fully right when it holds | first+last right | fully right when it does not hold")
    for k, text in SIX + EXTRA + [("data-clash", "(the page has data and it does not match)"), ("count-clash", "(a stated count does not fit)")]:
        s = g["signals"][k]
        h = max(1, s["holds"])
        log(f"   {text[:62]:62s} {s['holds']:3d} ({s['holds'] / n:4.0%}) | {s['right']:2d} ({s['right'] / h:4.0%}) | {s['fl']:2d} ({s['fl'] / h:4.0%}) | "
            f"{s['else_right']}/{s['else_pages']}")
    log("   checks that hold (of " + str(len(g["checks"])) + "): " + " | ".join(
        f"{v}: {b['right']}/{b['pages']}" for v, b in sorted(g["by_votes"].items(), key=lambda kv: -int(kv[0])) if b["pages"]))
    for k, tag in (("sure", f"sure   (all {g['cut_sure']})"), ("likely", f"likely (at least {g['cut']})"), ("wide", f"wide   (at least {g['cut'] - 1})")):
        log(f"   {tag}: {fmt_point(g['points'][k])}")
    lo = g["loo"]
    log(f"   cut for {g['target']:.0%}: {g['cut']}{'' if g['target_reached'] else ' (target not reached on dev; all checks required)'} | chosen without "
        f"each page in turn: {lo['cuts']} -> answers {lo['coverage']:.0%} ({lo['answered']}), {lo['precision']:.0%} fully right ({lo['right']}), "
        f"first+last {lo['fl_precision']:.0%}")
    log("   wrong inside 'likely': " + ", ".join(g["points"]["likely"]["wrong"]))


def cmd_signals(a):
    rows, P, _ = dev_rows(a.name)
    n = len(rows)
    print(f"{a.name}: {n} dev pages, final list fully right on {sum(x['right'] for x in rows)}, first+last right on {sum(x['fl_right'] for x in rows)}")
    for b in BOOLS:
        on, off = point(rows, lambda x: x[b]), point(rows, lambda x: not x[b])
        print(f"   {b:13s} {on['answered']:3d} ({on['coverage']:4.0%}) | right {on['right']:2d} ({on['precision']:4.0%}) | first+last {on['fl']:2d} "
              f"({on['fl_precision']:4.0%}) | else {off['right']}/{off['answered']}")


def cmd_explain(a):
    rows, P, _ = dev_rows(a.name, with_explain=True)
    atoms = [t.strip() for t in a.where.split("&") if t.strip()]
    test = lambda x: all((not x[t[1:].strip()]) if t.startswith("!") else bool(x[t]) for t in atoms)  # noqa: E731
    sub = [x for x in rows if test(x)]
    print(f"{a.where}: {len(sub)} pages, {sum(x['right'] for x in sub)} fully right; the wrong ones:")
    for x in sub:
        if not x["right"]:
            print(f" - {x['pid'].rsplit('_', 1)[0]} [{'entries' if not x['entries_right'] else 'types'}{'' if x['fl_right'] else ', first/last'}] {x['why']}")
            print(f"     votes {x['votes']}, fails: {' '.join(c for c in CHECKS if not x[c])} | m_entry {x['m_entry']} m_type {x['m_type']} m_block {x['m_block']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("name")
    ap.add_argument("--where", default="rules+t")
    ap.add_argument("--target", type=float, default=0.9)
    a = ap.parse_args()
    if a.cmd == "fit":
        report(fit(a.name, target=a.target))
    else:
        {"signals": cmd_signals, "explain": cmd_explain}[a.cmd](a)
