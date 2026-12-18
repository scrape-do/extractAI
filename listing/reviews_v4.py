"""Reviews reader v4 (17 Dec 2026, phase 7): switch LISTING_REVIEWS_V4=1 on top of LISTING_REVIEWS_V3=1, off by default
(with the switch off nothing here is imported). Ratings only, where v1-v3 read none:
  f. a rating written as a value and its scale in any language: "4.4 از 5", "4 of 5", "8/10", "4,5 sur 5", "9 из 10"
  g. star icons that share one class among other children of their box ("rating-star" images beside a date): the
     given ones by a full/active class, the rest by an empty/gray class; all alike -> their number (5 at most)
"""
import re

import reviews_v3 as V3

SCALE = re.compile(r"^\s*(10|[0-9](?:[.,]\d{1,2})?)\s*(?:/|از|of|out of|sur|von|de|su|из|из|van|av|z|na)\s*(5|10)\s*(?:stars?|sterne|étoiles|estrellas)?\s*$", re.I)


def _digits(t):
    return (t or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


def rating_v4(card):
    if card is None:
        return None
    for e in card.iter():
        if not isinstance(e.tag, str):
            continue
        own = _digits(V3._t(e) if len(e) == 0 else (e.text or ""))
        m = SCALE.match(own or "")
        if m and float(m.group(1).replace(",", ".")) <= float(m.group(2)):
            return m.group(1)
    for p in card.iter():
        if not isinstance(p.tag, str):
            continue
        kids = [k for k in p if isinstance(k.tag, str) and V3.STARISH.search(V3._cls(k))]
        if not 1 <= len(kids) <= 10 or len({k.tag for k in kids}) != 1:
            continue
        cls = [V3._cls(k) for k in kids]
        full = sum(1 for c in cls if V3.FULL3.search(c) and not V3.EMPTY3.search(c))
        empty = sum(1 for c in cls if V3.EMPTY3.search(c))
        if full and full + empty == len(kids):
            return str(full)
        if len(set(cls)) == 1 and not empty and 1 <= len(kids) <= 5 and len(kids) >= 3:
            return str(len(kids))
    return None


def apply(out, card):
    w = dict(out)
    if w.get("rating") in (None, ""):
        r = rating_v4(card)
        if r:
            w["rating"] = r
    return w
