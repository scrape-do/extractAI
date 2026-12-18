"""Price and currency input of real-estate pages (17 Dec 2026, reader path of the real-estate lane, phase 7; each switch
off by default, real-estate pages only). Written from gates 1-7 (working sets); nothing here names a portal.

RE_CTX2=1: an option's context starts with its own text. The reader's context is the parent element's text cut to 90
  characters; when the option sits further down a long parent ("Detaje të pronës Lokalizimi: ... Tipi: ..." with the
  price "700 Euro në muaj" 300 characters in), the model is asked about a value it cannot see next to its label. The
  context becomes "<own text> / <parent text>" in that case only (price, beds, baths, area and address options).
RE_PRICE2=1: a price search filter is not a price. An element that lists four or more amounts ("Preț min. Oricare
  50,000€ 80,000€ 100,000€ ...", the min/max lists of a search form), or any element inside a search/filter block
  (class or id search, filter, facet, refine, up to 8 levels up), gives no price option (cand_modes.element_candidates). On a page whose
  model answer is unsure, the engine's fill otherwise takes the filter's first amount.
RE_CUR2=1: currencies a dollar sign does not settle.
  a dollar sign with a country's letters before it ("CA$292,500", "CI $1,500,000", "AU$", "KY$", "J$", "TT$") is that
    country's dollar: the reader read it as USD. Fixed AFTER the model's pick (engine currency fill, the picked amount
    looked up in the page text): changing the options' currency before the question made the model answer "none" on
    4 of 4 gate-7 pages that print "CI $" (first read of RE_CUR2: gate 7 750/875 against 754)
  a bare "$" (or "Rs") on a page whose own data or contacts place it in a country with its own dollar (or rupee):
    schema.org addressCountry first, then the international dialling code of the page's phone numbers. As
    engine.dollar_country does for country domains; a page that prints US$ or USD keeps USD.
"""
import os
import re

RE_CTX2 = os.environ.get("RE_CTX2", "0") == "1"
RE_CUR2 = os.environ.get("RE_CUR2", "0") == "1"
RE_PRICE2 = os.environ.get("RE_PRICE2", "0") == "1"


def own_first(el, own_txt, ctx, n=90):
    """ctx unchanged when it already shows the option's own text; else '<own text> / <ctx>'."""
    from candidates import clean_ws
    own = clean_ws(own_txt or "")
    if not own:
        return ctx
    head = ctx.split(" [class:")[0]
    if own[:40] in head:
        return ctx
    return (own[:n] + " / " + ctx)[: n * 2 + 40]


# a dollar sign with country letters before it (the reader's table has C$, A$, NZ$, HK$, S$, NT$, MX$, R$ already)
_PREFIX_DOLLAR = {"CA": "CAD", "CAD": "CAD", "AU": "AUD", "AUD": "AUD", "CI": "KYD", "KY": "KYD", "KYD": "KYD", "J": "JMD",
                  "JA": "JMD", "TT": "TTD", "EC": "XCD", "BDS": "BBD", "BD": "BMD", "BZ": "BZD", "B": "BSD", "NZ": "NZD",
                  "SG": "SGD", "HK": "HKD", "US": "USD"}
_PREFIX_RE = re.compile(r"(?<![A-Za-z])(CAD|CA|AUD|AU|KYD|CI|KY|JA|J|TT|EC|BDS|Bds|BD|BZ|B|NZ|SG|HK|US)\s?\$\s?"
                        r"(\d{1,3}(?:[,.\s]\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)")


def prefixed_currency(text, value):
    """The currency of a country-letters dollar that prints this value in text, or None."""
    from candidates import price_number
    for m in _PREFIX_RE.finditer(text or ""):
        n = price_number(m.group(2).replace(" ", ""))
        if n is not None and value is not None and abs(float(n) - float(value)) < 0.5:
            return _PREFIX_DOLLAR[m.group(1).upper()]
    return None


def fix_prefixed(out, units=None):
    """Price options whose context (or element text) shows CA$ / CI $ / AU$ ... get that country's dollar."""
    res = []
    for c in out:
        v = c.get("value")
        if isinstance(v, dict) and v.get("currency") in ("USD", None) and v.get("value") is not None:
            cur = prefixed_currency(c.get("context", ""), v["value"])
            if cur and cur != v.get("currency"):
                c = dict(c, value=dict(v, currency=cur))
        res.append(c)
    return res


_DOLLAR_CC = {"AU": "AUD", "CA": "CAD", "NZ": "NZD", "KY": "KYD", "SG": "SGD", "HK": "HKD", "JM": "JMD", "TT": "TTD",
              "BS": "BSD", "BB": "BBD", "BM": "BMD", "BZ": "BZD", "TW": "TWD", "MX": "MXN", "AR": "ARS", "CL": "CLP",
              "CO": "COP", "UY": "UYU", "FJ": "FJD", "NA": "NAD", "LR": "LRD", "GY": "GYD", "SR": "SRD", "BN": "BND"}
_RUPEE_CC = {"PK": "PKR", "LK": "LKR", "NP": "NPR", "MU": "MUR", "SC": "SCR", "IN": "INR"}
_DIAL = [("+1 345", "KY"), ("+1-345", "KY"), ("+1 (345)", "KY"), ("+1345", "KY"), ("+1 876", "JM"), ("+1-876", "JM"),
         ("+1 868", "TT"), ("+1-868", "TT"), ("+1 242", "BS"), ("+1-242", "BS"), ("+1 246", "BB"), ("+1-246", "BB"),
         ("+1 441", "BM"), ("+1-441", "BM"), ("+61", "AU"), ("+64", "NZ"), ("+65", "SG"), ("+852", "HK"), ("+886", "TW"),
         ("+52", "MX"), ("+54", "AR"), ("+56", "CL"), ("+57", "CO"), ("+598", "UY"), ("+92", "PK"), ("+94", "LK"),
         ("+977", "NP"), ("+230", "MU"), ("+248", "SC"), ("+91", "IN"), ("+679", "FJ"), ("+501", "BZ")]
_COUNTRY_NAMES = {"australia": "AU", "new zealand": "NZ", "cayman islands": "KY", "pakistan": "PK", "sri lanka": "LK",
                  "nepal": "NP", "canada": "CA", "singapore": "SG", "hong kong": "HK", "jamaica": "JM", "mauritius": "MU"}


def page_country(page):
    """ISO country of the page's own data (addressCountry), else of the commonest dialling code among its phone links
    and text, or None."""
    from collections import Counter
    for node in getattr(page, "ld", []) or []:
        for path in (("address", "addressCountry"), ("location", "address", "addressCountry"), ("addressCountry",),
                     ("offers", "areaServed", "addressCountry")):
            v = node
            for k in path:
                v = v.get(k) if isinstance(v, dict) else None
            if isinstance(v, dict):
                v = v.get("name") or v.get("@id")
            if isinstance(v, str) and v.strip():
                s = v.strip()
                if len(s) == 2:
                    return s.upper()
                cc = _COUNTRY_NAMES.get(s.lower())
                if cc:
                    return cc
    seen = Counter()
    hay = " ".join(a.get("href", "") for a in page.doc.xpath("//a[starts-with(@href,'tel:')]")[:20]) + " " + page.text(200000)
    for pre, cc in _DIAL:
        k = hay.count(pre)
        if k:
            seen[cc] += k
    if seen:
        # "+1 345" also counts as "+1..."; longer prefixes were listed first and their country wins ties
        return seen.most_common(1)[0][0]
    return None


def local_currency(page, url, cur):
    """A country's own dollar or rupee for a bare '$' (read USD) or 'Rs' (read INR); None to keep cur."""
    if cur not in ("USD", "INR"):
        return None
    txt = page.text(40000)
    if cur == "USD" and re.search(r"\bUS\s?\$|\bUSD\b", txt):
        return None
    if cur == "INR" and re.search(r"\bINR\b|₹", txt):
        return None
    cc = page_country(page)
    if not cc:
        return None
    table = _DOLLAR_CC if cur == "USD" else _RUPEE_CC
    alt = table.get(cc)
    return alt if alt and alt != cur else None


_FILTER_CLS = re.compile(r"(?:^|[\s_-])(?:search|filter|filters|facet|facets|refine)(?:$|[\s_-])", re.I)


def is_price_filter(el, txt):
    """A price search filter: four or more amounts in one element, or an amount inside a search/filter block."""
    from candidates import PRICE_RE
    n = len(PRICE_RE.findall(txt or ""))
    if n >= 4:
        return True
    a = el
    for _ in range(8):
        a = a.getparent() if a is not None else None
        if a is None or not isinstance(a.tag, str):
            return False
        if a.tag in ("form", "select") and _FILTER_CLS.search(" ".join(filter(None, [a.get("class"), a.get("id")]))):
            return True
        if _FILTER_CLS.search(" ".join(filter(None, [a.get("class"), a.get("id")]))):
            return True
    return False


def drop_filters(out):
    """Price options whose context reads as a price filter (four or more amounts in it), from any reader."""
    from candidates import PRICE_RE
    keep = [c for c in out if len(PRICE_RE.findall(str(c.get("context", "")).split(" [class:")[0])) < 4]
    return keep if keep else out
