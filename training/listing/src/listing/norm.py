"""Field kinds, normalisation and comparison: one definition for gold, predictions and scoring."""
import re
from urllib.parse import urlparse

from common import canon_url, ws
from candidates import parse_price, parse_rating, parse_count, to_number, price_number

CORE_FIELDS = ["title", "url", "image", "price", "currency", "rating", "review_count", "badge"]
EXTRA_FIELDS = {
    "product": ["original_price", "brand", "availability"],
    "listing": ["location", "beds", "baths", "area", "date"],
    "job": ["company", "location", "salary", "date"],
    "article": ["date", "author", "snippet", "category"],
    "serp": ["snippet", "display_url"],
    "generic": ["snippet", "date"],
}
KIND = {"title": "text", "url": "url", "image": "image", "price": "price", "original_price": "price", "currency": "currency",
        "rating": "rating", "review_count": "count", "badge": "text", "brand": "text", "availability": "text",
        "location": "text", "beds": "number", "baths": "number", "area": "text", "date": "text", "company": "text",
        "salary": "text", "author": "text", "snippet": "text", "category": "text", "display_url": "text"}
SCORED_FIELDS = [f for f in KIND]  # position is derived from segmentation and not scored as a field


TLD_DOLLAR = {"mx": "MXN", "au": "AUD", "ca": "CAD", "nz": "NZD", "sg": "SGD", "hk": "HKD", "ar": "ARS", "cl": "CLP", "co": "COP",
              "tw": "TWD"}
_CODE = re.compile(r"(?<![A-Za-z])(EUR|USD|GBP|TRY|PLN|JPY|INR|CHF|SEK|NOK|DKK|CZK|BRL|MXN|AUD|CAD|AED|ZAR|NGN|HUF|RON)(?![A-Za-z])")


def clean_price_text(s):
    """Price text as shops print it -> text parse_price reads: '539 ,00 zł', '199,– €', '8,030円', '₹ 6,25,000'."""
    s = s.replace("￥", "¥").replace(" ", " ").replace(" ", " ")
    s = re.sub(r"(\d)\s*([.,])\s*(\d)", r"\1\2\3", s)        # 170 , 99 -> 170,99
    s = re.sub(r"(\d)[.,]\s*[–—-]{1,2}", r"\1", s)            # 199,– -> 199
    s = re.sub(r"(?<!\d)(\d{1,2}(?:,\d{2})+,\d{3})(?!\d)", lambda m: m.group(1).replace(",", ""), s)  # lakh grouping
    if "円" in s and "¥" not in s:
        s = "¥" + s.replace("円", " ")
    return s


def _price(s, base=""):
    s = clean_price_text(s)
    p = parse_price(s)
    code = _CODE.search(s)
    if not p and code:
        p = parse_price(s.replace(code.group(1), "€" if code.group(1) == "EUR" else "$"))
        if p:
            p["currency"] = code.group(1)
    if not p:
        m = re.search(r"\d[\d.,\s]*", s)
        v = price_number(m.group(0).strip()) if m and re.fullmatch(r"[^\d]{0,6}\d[\d.,\s]*[^\d]{0,12}", s) else None
        return (v, code.group(1) if code else None) if v is not None else None
    cur = p["currency"]
    if cur == "USD" and "US$" not in s and base:
        tld = (re.search(r"https?://[^/]+\.([a-z]{2})(?:[:/]|$)", base) or [None, None])[1]
        cur = TLD_DOLLAR.get(tld, cur)
    return p["value"], cur


def normalize(field, raw, base=""):
    """Raw page value -> comparable value (None when empty or unparsable)."""
    if raw is None or raw == "":
        return None
    k = KIND.get(field, "text")
    if isinstance(raw, (int, float)) and k in ("price", "rating", "count", "number"):
        return raw
    s = ws(str(raw))
    if k == "url":
        return canon_url(s, base)
    if k == "image":
        u = canon_url(s, base)
        return u.split("?")[0] if u else None
    if k == "price":
        p = _price(s, base)
        return p[0] if p else None
    if k == "currency":
        if re.fullmatch(r"[A-Z]{3}", s):
            return s
        p = _price(s if re.search(r"\d", s) else s + " 1", base)
        return p[1] if p and p[1] else None
    if k == "rating":
        r = parse_rating(s)
        if r is None:
            m = re.fullmatch(r"\(?(\d(?:[.,]\d{1,2})?)\)?", s)
            r = float(m.group(1).replace(",", ".")) if m else None
        return r
    if k == "count":
        c = parse_count(s)
        if c is None:
            m = re.search(r"\(?\s*([\d][\d.,]*\s?[KkMm]?)\s*\)?", s)
            if m:
                t = m.group(1).strip()
                mult = 1000 if t[-1] in "Kk" else 1_000_000 if t[-1] in "Mm" else 1
                t = re.sub(r"[.,](?=\d{3}\b)", "", t.rstrip("KkMm").strip())
                v = to_number(t)
                c = int(v * mult) if v is not None else None
        return c
    if k == "number":
        m = re.search(r"\d+(?:[.,]\d+)?", s)
        return to_number(m.group(0)) if m else None
    return s


def _text_key(s):
    s = ws(str(s)).casefold()
    s = re.sub(r"(…|\.\.\.)$", "", s).strip(" \t-–|·•:,.")
    return s


def same(field, pred, gold):
    """Comparable values equal under the field's rule."""
    if pred is None or gold is None:
        return False
    k = KIND.get(field, "text")
    if k in ("price",):
        try:
            return abs(float(pred) - float(gold)) <= max(0.011, 0.005 * abs(float(gold)))
        except (TypeError, ValueError):
            return False
    if k == "rating":
        try:
            return abs(float(pred) - float(gold)) <= 0.051
        except (TypeError, ValueError):
            return False
    if k in ("count", "number"):
        try:
            return float(pred) == float(gold)
        except (TypeError, ValueError):
            return False
    if k == "url":
        if pred == gold:
            return True
        a, b = urlparse(pred), urlparse(gold)
        return a.netloc == b.netloc and a.path.rstrip("/") == b.path.rstrip("/") and len(a.path) > 3
    if k == "image":
        if pred == gold:
            return True
        fa, fb = urlparse(pred).path.rsplit("/", 1)[-1], urlparse(gold).path.rsplit("/", 1)[-1]
        strip = lambda f: re.sub(r"[._-](?:\d{2,4}x\d{2,4}|w\d+|h\d+|small|medium|large|thumb)\b", "", f.lower())
        return len(fa) > 5 and strip(fa) == strip(fb)
    if k == "currency":
        return str(pred).upper() == str(gold).upper()
    a, b = _text_key(pred), _text_key(gold)
    if not a or not b:
        return False
    if a == b:
        return True
    lo, hi = (a, b) if len(a) <= len(b) else (b, a)
    return lo in hi and len(lo) / len(hi) >= 0.8
