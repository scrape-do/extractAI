"""Normalise every source's values to comparable forms, and decide whether two values mean the same thing.

Applied identically to ours, Laya and every provider:
- numbers parsed from strings with locale separators; 0 / "N/A" / "No content available" style placeholders -> empty;
- original_price kept only when above the price (the autoparser runtime's own rule);
- currency symbols and words -> ISO codes ("$" is a dollar wildcard: it matches USD, ARS, CAD, ...);
- in_stock strings (InStock, in_stock, available, sold out ...) -> booleans;
- area in m2 converted to sqft when the source says m2 and the other side is in sqft is NOT attempted: area compares the
  number shown (US listings in this set are all sqft).
Matching: title/brand/address are lenient (containment or token overlap), numbers within 1% (area 2%), rating 0.05.
"""
import html as htmlmod
import re
import unicodedata

PLACEHOLDER = re.compile(r"^(n/?a|none|null|unknown|not available|not specified|no content available|not found|"
                         r"not provided|not listed|-|—|\?|0\.0|0)$", re.I)
NUMERIC = {"price", "original_price", "rating", "review_count", "bedrooms", "bathrooms", "area"}
ZERO_IS_EMPTY = {"price", "original_price", "rating", "review_count", "area", "bedrooms", "bathrooms"}

CUR_MAP = [
    (r"\bUSD\b|US\$|U\.S\.", "USD"), (r"\bEUR\b|€|euro", "EUR"), (r"\bGBP\b|£", "GBP"),
    (r"\bTRY\b|₺|\bTL\b", "TRY"), (r"\bPLN\b|zł|\bzl\b", "PLN"), (r"\bRON\b|\blei\b", "RON"),
    (r"\bUAH\b|₴|грн", "UAH"), (r"\bRUB\b|₽|руб|\bр\.", "RUB"), (r"\bSEK\b|\bkr\b", "SEK"),
    (r"\bPHP\b|₱", "PHP"), (r"\bARS\b", "ARS"), (r"\bKYD\b|CI\$", "KYD"), (r"\bCAD\b|C\$", "CAD"),
    (r"\bAUD\b|A\$", "AUD"), (r"\bMXN\b", "MXN"), (r"\bINR\b|₹", "INR"), (r"\bJPY\b|¥", "JPY"),
    (r"\bCHF\b", "CHF"), (r"\bDKK\b", "DKK"), (r"\bNOK\b", "NOK"), (r"\bCZK\b|Kč", "CZK"), (r"\bHUF\b|\bFt\b", "HUF"),
    (r"\bBRL\b|R\$", "BRL"), (r"\bGEL\b|₾", "GEL"),
]
DOLLAR = {"USD", "ARS", "CAD", "AUD", "MXN", "KYD", "NZD", "SGD", "HKD", "CLP", "COP"}


def empty(v):
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, (list, dict)) and not v)


def clean_text(v):
    if v is None:
        return None
    if isinstance(v, (list, dict)):
        return None
    s = htmlmod.unescape(str(v))
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not s or PLACEHOLDER.match(s):
        return None
    return s


def parse_num(v, field=None):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict):
        for k in ("value", "amount", "price"):
            if k in v:
                return parse_num(v[k], field)
        return None
    s = clean_text(v)
    if not s:
        return None
    m = re.search(r"\d[\d.,\s'  ]*", s)
    if not m:
        return None
    t = re.sub(r"[\s'  ]", "", m.group(0)).rstrip(".,")
    if "," in t and "." in t:
        dec = "," if t.rfind(",") > t.rfind(".") else "."
        t = t.replace("." if dec == "," else ",", "")
        t = t.replace(",", ".")
    elif "," in t:
        parts = t.split(",")
        if len(parts[-1]) == 3 and field not in ("rating",):
            t = t.replace(",", "")
        else:
            t = "".join(parts[:-1]) + "." + parts[-1]
    elif "." in t:
        parts = t.split(".")
        if len(parts) > 2 or (len(parts[-1]) == 3 and field in ("price", "original_price", "area", "review_count")):
            t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def to_bool(v):
    if isinstance(v, bool):
        return v
    if v is None:
        return None
    s = unicodedata.normalize("NFKD", str(v).lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[\W_\d]", "", s)
    if not s:
        return None
    if any(x in s for x in ("outofstock", "soldout", "unavailable", "notavailable", "discontinued", "nostock",
                            "outstock", "agotado", "niedostepn", "brak", "tukendi", "slutsald", "epuise", "nedostup",
                            "uitverkocht", "nietbestelbaar", "nietleverbaar", "nuesteinstoc", "stoktayok", "stokyok",
                            "нетвналичии", "отсутств", "немаєвнаявност", "немаэвнаявност", "закінчив", "εξαντλ",
                            "μηδιαθεσιμ", "sinstock", "esgotado", "nostock", "notinstock")):
        return False
    if s in ("false", "no", "0", "n"):
        return False
    if any(x in s for x in ("instock", "available", "true", "yes", "limitedavailability", "preorder", "presale",
                            "onlineonly", "instoreonly", "backorder", "madetoorder", "stokta", "disponible", "dostepn",
                            "voorraad", "lager", "lowstock", "limited", "вналичии", "внаявност", "διαθεσιμ", "instoc", "enstock")):
        return True
    return None


def to_currency(v):
    s = clean_text(v)
    if not s:
        return None
    alias = {"LEI": "RON", "RUR": "RUB", "YTL": "TRY", "TL": "TRY", "ZL": "PLN", "KR": "SEK", "EURO": "EUR"}
    if s.upper() in alias:
        return alias[s.upper()]
    if re.fullmatch(r"[A-Za-z]{3}", s):
        return s.upper()
    for rx, code in CUR_MAP:
        if re.search(rx, s, re.I):
            return code
    if "$" in s:
        return "$"
    return None


def norm_tokens(s):
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9Ѐ-ӿͰ-Ͽ]+", s)


def normalize(field, v, rec=None):
    """-> comparable value or None."""
    if empty(v):
        return None
    if field in NUMERIC:
        if field in ("bedrooms", "bathrooms", "review_count") and isinstance(v, str) and not re.search(r"\d", v):
            return None
        n = parse_num(v, field)
        if n is None:
            return None
        if field in ZERO_IS_EMPTY and n == 0:
            return None
        return n
    if field == "currency":
        return to_currency(v)
    if field == "in_stock":
        return to_bool(v)
    if field == "breadcrumbs":
        if isinstance(v, str):
            v = re.split(r"\s*[>/›»|]\s*", v)
        if not isinstance(v, list):
            return None
        out = [clean_text(x if not isinstance(x, dict) else (x.get("name") or x.get("text") or x.get("label"))) for x in v]
        return [x for x in out if x] or None
    if field == "image":
        s = clean_text(v if not isinstance(v, dict) else v.get("url"))
        return s
    if isinstance(v, (list, dict)):
        if isinstance(v, list) and v and isinstance(v[0], str):
            v = v[0]
        else:
            return None
    return clean_text(v)


def finish(record_data, page_type):
    """Normalise a whole record; apply the original_price rule."""
    from schemas import SCORED, SECONDARY
    out = {}
    for f in SCORED[page_type] + SECONDARY[page_type]:
        out[f] = normalize(f, record_data.get(f))
    if page_type == "ecommerce_product":
        op, pr = out.get("original_price"), out.get("price")
        if op is not None and (pr is None or op <= pr):
            out["original_price"] = None
        alts = record_data.get("sku_alts") or []
        out["_sku_alts"] = [clean_text(a) for a in alts if clean_text(a)]
    return out


def _alnum(s):
    s = unicodedata.normalize("NFKD", str(s).lower())
    return re.sub(r"[\W_]", "", "".join(c for c in s if not unicodedata.combining(c)))


def same(field, a, b, alts_b=None):
    """Do two normalised values mean the same thing?"""
    if a is None or b is None:
        return a is None and b is None
    if field in ("price", "original_price"):
        return abs(a - b) <= max(0.011, 0.01 * max(abs(a), abs(b)))
    if field == "area":
        return abs(a - b) <= max(1, 0.02 * max(abs(a), abs(b)))
    if field == "rating":
        return abs(a - b) <= 0.051
    if field in ("review_count", "bedrooms", "bathrooms"):
        return abs(a - b) < 0.01
    if field == "currency":
        if a == b:
            return True
        if a == "$":
            return b in DOLLAR
        if b == "$":
            return a in DOLLAR
        return False
    if field == "in_stock":
        return a == b
    if field == "sku":
        xa = _alnum(a)
        cands = [b] + list(alts_b or [])
        for c in cands:
            xc = _alnum(c)
            if xa and xc and (xa == xc or (min(len(xa), len(xc)) >= 5 and (xa in xc or xc in xa))):
                return True
        return False
    if field == "brand":
        xa, xb = _alnum(a), _alnum(b)
        return bool(xa and xb) and (xa == xb or (min(len(xa), len(xb)) >= 3 and (xa in xb or xb in xa)))
    if field in ("title",):
        # a title may carry the site name after a separator (" | 101 munten", " | MLS# ..."): compare the front parts too
        for va in _title_variants(a):
            for vb in _title_variants(b):
                if _title_same(va, vb):
                    return True
        return False
    if field == "address":
        return address_same(a, b)
    if field == "image":
        return _img_key(a) == _img_key(b)
    if field == "breadcrumbs":
        na = [" ".join(norm_tokens(x)) for x in a]
        nb = [" ".join(norm_tokens(x)) for x in b]
        na = [x for x in na if x not in ("home", "inicio", "anasayfa", "start", "strona glowna", "главная", "accueil")]
        nb = [x for x in nb if x not in ("home", "inicio", "anasayfa", "start", "strona glowna", "главная", "accueil")]
        return bool(na) and bool(nb) and (set(na) <= set(nb) or set(nb) <= set(na))
    return str(a).lower() == str(b).lower()


ABBR = {"street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln", "court": "ct", "place": "pl",
        "boulevard": "blvd", "terrace": "ter", "highway": "hwy", "circle": "cir", "trail": "trl", "north": "n",
        "south": "s", "east": "e", "west": "w", "parkway": "pkwy", "square": "sq", "way": "way"}


def _addr_parts(s):
    toks = [ABBR.get(t, t) for t in norm_tokens(s)]
    z = [t for t in toks if re.fullmatch(r"\d{5}", t)]
    first = re.split(r",", s)[0]
    street = [ABBR.get(t, t) for t in norm_tokens(first)]
    return toks, street, (z[-1] if z else None)


def _title_variants(s):
    out = [s]
    m = re.split(r"\s+[|–—]\s+|\s+-\s+", s)
    if len(m) > 1 and len(m[0]) >= 8:
        out.append(m[0])
    return out


def _title_same(a, b):
    ta, tb = norm_tokens(a), norm_tokens(b)
    if not ta or not tb:
        return False
    sa, sb = " ".join(ta), " ".join(tb)
    if sa == sb or sa in sb or sb in sa:
        return True
    xa, xb = _alnum(a), _alnum(b)  # same text with a lost space ("4 East StreetFoxboro")
    if min(len(xa), len(xb)) >= 12 and (xa in xb or xb in xa):
        return True
    ja = len(set(ta) & set(tb)) / len(set(ta) | set(tb))
    return ja >= 0.7


def address_same(a, b):
    xa, xb = _alnum(a), _alnum(b)
    if min(len(xa), len(xb)) >= 12 and (xa in xb or xb in xa):
        return True
    ta, sa, za = _addr_parts(a)
    tb, sb, zb = _addr_parts(b)
    if za and zb and za != zb:
        return False
    if not sa or not sb:
        return False
    # the street part of the shorter side must appear in the other address
    short, other = (sa, tb) if len(sa) <= len(sb) else (sb, ta)
    return all(t in other for t in short)


def _img_key(u):
    u = str(u).split("?")[0].split("#")[0]
    name = u.rstrip("/").split("/")[-1].lower()
    name = re.sub(r"(_|-)(\d{2,4}x\d{2,4}|small|medium|large|thumb|grande|master|\d{2,4}w)(?=\.)", "", name)
    name = re.sub(r"\.(jpe?g|png|webp|avif|gif)(:[a-z]+)?$", "", name)
    return name
