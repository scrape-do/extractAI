"""Laya listing: the page confidence from yes/no checks that need no label, counted (sure / likely / flagged).
The cut and the confidence per count come from the model folder's gate.json.
Copied by tools/listing_sync.py from scrape-ai/listing/ll_gate.py: only the definitions the serving path needs, each
character for character and in source order (11 kept; left out: SIX, EXTRA, BOOLS, explain, dev_rows, wilson, point, _cut, fit, fmt_point, report, cmd_signals, cmd_explain).
"""
import itertools
import re
from collections import Counter
from urllib.parse import parse_qsl, urlparse

import common as C
import ll_run as R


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
