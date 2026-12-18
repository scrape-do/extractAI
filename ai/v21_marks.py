# -*- coding: utf-8 -*-
"""Product round v21 (17 Dec 2026): marks on the option texts of the product questions, read from the question texts
and the page's address alone, so a stored training row gets them from its own texts exactly as a served page does
(training/2026-12-product-v21/v21_rows.py calls apply()). Each part is OFF unless its name is in LIVE_OPTS; with none
of them on, engine.pick_many never calls this module and nothing a page is asked changes.

  oldmain2   (with oldmain) an old-price option stands beside this product's own price also when the text around it
             prints that price ("161 Lei 112 Lei" beside 112). Round v17's test only knew the pairs fix_price found
             for the first three price options; on the working sets most right old prices were marked "not beside".
             The option's old mark is replaced, never doubled.
  ratescope  rating and review-count options say what the number is when the text shows it: a shop-wide rating
             (Trusted Shops, Trustpilot, "shop reviews"...), one reviewer's stars, the scale's maximum ("0 out of 5":
             the 5), or a page that says there are no reviews. A page-data option marked "printed nowhere" whose
             value another option's text prints with more decimals (4.7 in "4.7228913 / 5") is printed after all.
  shopname   a brand option that is the shop's own name (the site's address without its ending) says so.

The served value of an option never changes here: only the words the model reads about it."""
import re
import unicodedata

OLD_MINE, OLD_OTHER = "[beside this product's price]", "[not beside this product's price]"
_BESIDE = re.compile(r"\[beside the price (-?\d+(?:\.\d+)?)\]")
_AMOUNT = re.compile(r"(?<![\d])(\d{1,3}(?:[   .,']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?![\d])")

SHOP_WIDE = re.compile(
    r"trusted ?shops?|trustbadge|trustpilot|ekomi|shopvote|shopauskunft|feefo|reviews\.io|google customer reviews|"
    r"shopper ?approved|trusted ?stores|avis[ -]v[ée]rifi[ée]s|opiniones verificadas|verified reviews|"
    r"shop[- ]?(?:reviews?|bewertung(?:en)?|rating)|store[- ]?(?:reviews?|rating)|site[- ]?reviews?|"
    r"h[äa]ndler(?:bewertung|-?bewertung)|kundenbewertungen des shops|our customers|unsere kunden|nos clients|"
    r"bewertungen f[üu]r (?:den|unseren) shop|seller rating|merchant rating", re.I)
ONE_REVIEW = re.compile(r"review[-_]?(?:item|author|content|body|header|date|meta|metadata|text|title|card)|reviewer|"
                        r"comment[-_]?(?:item|author|body)|\bspr-review\b|jdgm-rev\b|stamped-review\b|okeReviews-review", re.I)
NO_REVIEWS = re.compile(r"\bno reviews?\b|\b0 (?:reviews?|ratings?|bewertungen|avis|recensioni|opiniones|отзыв)|"
                        r"based on 0\b|be the first to|keine bewertungen|noch keine|aucun avis|nessuna recensione|"
                        r"sin opiniones|нет отзывов|brak opinii|geen reviews", re.I)
SCALE_OF = r"(?:out of|of|von|sur|su|de|из|z|van|av|af|/)"
NOT_PRINTED_HEAD = re.compile(r"\[page data, NOT printed\]")


def _flat(s):
    s = unicodedata.normalize("NFKD", str(s))
    return re.sub(r"[\W_]+", "", "".join(c for c in s if not unicodedata.combining(c)).casefold())


def _parts(text):
    head, _sep, ctx = (text or "").partition(" | ")
    return head, ctx


def _head_value(text):
    head, _ = _parts(text)
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)", re.sub(r"\[[^\[\]]*\]", "", head))
    return float(m.group(1)) if m else None


def _amounts(text):
    """Every amount printed in a text, as numbers: "4.300.000đ" 4300000, "€33,02" 33.02, "1 600 руб." 1600."""
    out = []
    for tok in _AMOUNT.findall(text or ""):
        m = re.search(r"[.,](\d{1,2})$", tok)
        if m and not re.search(r"[   .,']\d{3}$", tok):
            whole, dec = tok[:m.start()], m.group(1)
        else:
            whole, dec = tok, ""
        digits = re.sub(r"\D", "", whole)
        if not digits:
            continue
        out.append(float(digits + ("." + dec if dec else "")))
    return out


def _numbers(text):
    """Plain numbers with their decimals as printed ("4.7228913" -> 4.7228913, "4,5" -> 4.5)."""
    return [float(x.replace(",", ".")) for x in re.findall(r"(?<![\d.,])(\d+(?:[.,]\d+)?)(?![\d])", text or "")]


def _own_price(price_crit):
    keys = [k for k in price_crit if k != "none"]
    data = [k for k in keys if "[page data" in _parts(price_crit[k])[0]]
    return _head_value(price_crit[data[0]] if data else price_crit.get("c0"))


def _set_old_mark(text, mark):
    head, sep, ctx = text.partition(" | ")
    head = head.replace(" " + OLD_MINE, "").replace(" " + OLD_OTHER, "").replace(OLD_MINE, "").replace(OLD_OTHER, "").rstrip()
    return f"{head} {mark}{sep}{ctx}"


def _add_mark(text, mark):
    head, sep, ctx = text.partition(" | ")
    if mark in head:
        return text
    return f"{head} {mark}{sep}{ctx}"


def _close(a, b):
    return abs(a - b) <= max(0.011, abs(b) * 0.002)


def old_marks(qs):
    if "original_price" not in qs or "price" not in qs:
        return qs
    own = _own_price(qs["price"]["criteria"])
    crit = qs["original_price"]["criteria"]
    for k in [k for k in crit if k != "none"]:
        head, ctx = _parts(crit[k])
        mine = False
        if own is not None:
            mine = any(_close(float(x), own) for x in _BESIDE.findall(head))
            v = _head_value(crit[k])
            if not mine and v is not None and not _close(v, own) and v > own:
                mine = any(_close(a, own) for a in _amounts(ctx))
        crit[k] = _set_old_mark(crit[k], OLD_MINE if mine else OLD_OTHER)
    return qs


def _rating_marks(crit, field):
    keys = [k for k in crit if k != "none"]
    texts = {k: crit[k] for k in keys}
    for k in keys:
        head, ctx = _parts(texts[k])
        v = _head_value(texts[k])
        marks = []
        if SHOP_WIDE.search(ctx):
            marks.append("[a shop-wide rating]")
        cls = ctx.split(" · ", 1)[0] if " · " in ctx else ""
        if ONE_REVIEW.search(cls) or re.search(r"\(\d(?:[.,]\d)?\s*/\s*5\)", ctx):
            marks.append("[one review]")
        if field == "rating" and v is not None and v in (5.0, 10.0, 100.0) and re.search(
                rf"\d(?:[.,]\d+)?\s*{SCALE_OF}\s*{int(v)}(?!\d)", ctx, re.I) and not re.search(rf"(?<![\d.,]){int(v)}(?:[.,]0+)?\s*{SCALE_OF}\s*{int(v)}(?!\d)", ctx, re.I):
            marks.append("[the scale's maximum]")
        if NO_REVIEWS.search(ctx):
            marks.append("[the page says no reviews]")
        for m in marks:
            texts[k] = _add_mark(texts[k], m)
    if field == "rating":
        for k in keys:
            if not NOT_PRINTED_HEAD.search(_parts(texts[k])[0]):
                continue
            v = _head_value(texts[k])
            if v is None or v == int(v):
                continue
            nd = len(_parts(texts[k])[0].split()[0].split(".")[1]) if "." in _parts(texts[k])[0].split()[0] else 0
            others = " ".join(_parts(texts[j])[1] for j in keys if j != k)
            if any(n != int(n) and round(n, nd) == round(v, nd) for n in _numbers(others)):
                head, ctx = _parts(texts[k])
                texts[k] = f"{NOT_PRINTED_HEAD.sub('[page data]', head)} | printed on the page"
    for k in keys:
        crit[k] = texts[k]


def rating_marks(qs):
    for f in ("rating", "review_count"):
        if f in qs:
            _rating_marks(qs[f]["criteria"], f)
    return qs


def shop_stem(url):
    host = re.sub(r"^[a-z]+://", "", str(url or "").lower()).split("/")[0].split(":")[0]
    host = re.sub(r"^www\d?\.", "", host)
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac", "gov", "edu", "gob", "nic") and len(parts[-1]) == 2:
        return _flat(parts[-3])
    return _flat(parts[-2] if len(parts) >= 2 else (parts[0] if parts else ""))


def brand_marks(qs, url):
    if "brand" not in qs:
        return qs
    stem = shop_stem(url)
    if len(stem) < 4:
        return qs
    crit = qs["brand"]["criteria"]
    for k in [k for k in crit if k != "none"]:
        head, _ = _parts(crit[k])
        value = _flat(re.sub(r"(?:\s*\[[^\[\]]*\])+\s*$", "", head))
        if len(value) >= 4 and (stem in value or value in stem):
            crit[k] = _add_mark(crit[k], "[the shop's own name]")
    return qs


PARTS = ("oldmain2", "ratescope", "shopname")


def apply(qs, url, opts):
    """The v21 marks named in opts (a set of LIVE_OPTS names) on the questions qs (changed in place and returned)."""
    if "oldmain2" in opts:
        old_marks(qs)
    if "ratescope" in opts:
        rating_marks(qs)
    if "shopname" in opts:
        brand_marks(qs, url)
    return qs
