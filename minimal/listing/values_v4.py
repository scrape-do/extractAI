"""Entry title reader v4 (17 Dec 2026, phase 7, lists lane): switch LISTING_READER_V4=1 on top of LISTING_READER_V3=1,
off by default (with the switch off nothing here is imported; output equals v3 exactly).

One rule, after v3 has read every entry of a list: a title that is the card's texts run together (it holds the
entry's price written with its currency) is replaced by the first
text of the card, in page order, that is none of these: not a text that a quarter or more of the entries carry (digits
counted alike), not a price, not a button's words, at least two letters and mostly letters.
"""
import re
from collections import Counter

import values_v3 as V3

MIN_SEG = 4


def _segs(item):
    out = []
    for e in item.iter():
        if not isinstance(e.tag, str) or e.tag in ("script", "style", "noscript", "template", "svg"):
            continue
        t = V3.ws(e.text or "")
        if t:
            out.append((e, t))
        for c in e:
            tl = V3.ws(c.tail or "") if isinstance(c.tag, str) or True else ""
            if tl:
                out.append((e, tl))
    return out


def _key(t):
    return re.sub(r"\d+", "#", t.lower())


def _price_like(t, base):
    return bool(re.search(r"\d", t)) and bool(V3.CUR3.search(t)) and V3._parses(t, base) and len(t) <= 40


def _has_price(t):
    """a currency sign or word right before or after digits inside the text ("Rp 1.999.000", "205.000 €", "1.265 TL")"""
    c = "(?:" + V3.CUR3.pattern + ")"
    return bool(re.search(c + r"\s?\d", t) or re.search(r"\d[\d.,]*\s?" + c + r"(?![^\W\d_])", t))


def _letters(t):
    n = sum(ch.isalpha() for ch in t)
    return n >= 2 and n >= 0.4 * len(t.replace(" ", ""))


def fix_titles(items, vals, base):
    if len(items) < 3:
        return
    segs = [_segs(it) for it in items]
    rep = Counter()
    for ss in segs:
        for k in {_key(t) for _, t in ss}:
            rep[k] += 1
    lim = max(3, 0.25 * len(items))
    for i, it in enumerate(items):
        t = V3.ws((vals[i] or {}).get("title") or "")
        if not t:
            continue
        inside = [s for _, s in segs[i] if len(s) >= 2 and s in t]
        if len(inside) < 2:
            continue
        owns = {V3.own_text(e) for e in it.iter() if isinstance(e.tag, str)}
        if not any(o and o in t and o != t and _price_like(o, base) for o in owns):   # the title holds the entry's price
            continue
        for e, s in segs[i]:
            if rep[_key(s)] >= lim or _price_like(s, base) or not _letters(s) or len(s) < MIN_SEG:
                continue
            if V3.bad_title(s, base, e, it) or V3._buttonish(e, it):
                continue
            if s != t:
                vals[i]["title"] = s
            break


CYR_CUR = re.compile(r"^\d[\d\s.,]*\s?(?:ЕУР|ЕВР|евра|ДЕН|ден\.?|денари)$")
CENTS = re.compile(r"^(\d{2})\s?(\S{1,4})$")


def fix_prices(items, vals, base):
    """Two price forms v3 misses: a currency written in Macedonian / Cyrillic words ("1 ЕУР", "3.000 ден") in a price-named
    element when no price was read; and cents read alone ("33 zł") when the whole sits split in three elements
    ("98" "," "33 zł"): the joined text of their parent is the price."""
    for i, it in enumerate(items):
        v = vals[i]
        if v is None:
            continue
        pr = V3.ws(v.get("price") or "")
        if not pr:
            for e in it.iter():
                if isinstance(e.tag, str) and re.search(r"price|цена|cena", e.get("class") or "", re.I):
                    t = V3.ws(e.text_content())
                    if CYR_CUR.match(t):
                        v["price"] = t
                        break
            continue
        m = CENTS.match(pr)
        if not m or not V3.CUR3.search(m.group(2)):
            continue
        hits = [e for e in it.iter() if isinstance(e.tag, str) and V3.ws(e.text_content()) == pr]
        if len(hits) != 1 or hits[0].getparent() is None:
            continue
        whole = V3.ws(hits[0].getparent().text_content())
        if re.fullmatch(r"\d[\d\s.]*\s?[,.]\s?" + re.escape(pr), whole):
            v["price"] = whole


def install(g):
    prev = g.get("item_fields")
    if prev is None:
        return

    def item_fields(items, entity, base, vote=True):
        vals, paths = prev(items, entity, base, vote)
        try:
            fix_titles(list(items), vals, base)
            fix_prices(list(items), vals, base)
        except Exception:  # noqa: a reader rule never breaks the page
            pass
        return vals, paths
    g["item_fields"] = item_fields
