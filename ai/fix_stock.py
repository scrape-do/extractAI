"""Rules for in_stock, currency and title on product pages, applied after the engine has answered (26 Nov 2026).

    apply(page, url, data, source, alone, only=None) -> {field: (new_value, source_tag)}

page = candidates.Page(raw_html, url); data / source = the engine's answer (both readers + today's rules);
alone = the model's own picks (not needed by these rules, kept for the shared signature); only = sub-rule names.
One function per sub-rule, in RULES order; a later rule sees what an earlier one changed. No state between pages
except a per-page cache on the Page object. Needs stock_words.py and stock_read.py beside this file.

Order matters for one field: run the price rules first. currency_printed reads the currency printed next to the
price the engine returns, so it follows whatever price was settled on.
"""
import re

from candidates import CUR, CUR_MORE_BOTH, CUR_MORE_POST, NUM_RE, price_number, clean_ws, ld_nodes, ld_type
import stock_read
from stock_words import OOS_RE, IN_RE, PRE_RE

# ============================================================ in_stock


def _sig(page, data):
    s = getattr(page, "_stock_sig", None)
    if s is None:
        s = stock_read.signals(page, data.get("title"))
        page._stock_sig = s
    return s


def _sig_out(page, data):
    """The signals for the rules that only ask "does the page say it cannot be bought": the full signals when
    something on the page carries such wording, the empty answer straight away when nothing does."""
    s = getattr(page, "_stock_sig", None)
    if s is None:
        s = getattr(page, "_stock_sig_out", None)
        if s is None:
            s = stock_read.signals(page, data.get("title"), out_only=True)
            page._stock_sig_out = s
    return s


def _from_markup(source):
    return str(source.get("in_stock") or "").split(":")[0] in ("structured", "agree", "memory")


_AV_OUT = re.compile(r"outofstock|out of stock|out-of-stock|soldout|sold out|discontinued|\boos\b|unavailable|not available", re.I)
_AV_IN = re.compile(r"instock|in stock|in-stock|onlineonly|instoreonly|limitedavailability|\bavailable\b", re.I)
_AV_PRE = re.compile(r"preorder|pre-order|presale|backorder|back-order|madetoorder", re.I)


def _av_kind(v):
    s = str(v or "").strip().rsplit("/", 1)[-1]
    if not s:
        return None
    if _AV_OUT.search(s) or (OOS_RE.search(s) and len(s) <= 40):
        return "out"
    if _AV_PRE.search(s) or (PRE_RE.search(s) and len(s) <= 40):
        return "in"  # orderable now: the answer key counts pre-order and back-order as buyable
    if _AV_IN.search(s) or (IN_RE.search(s) and len(s) <= 40):
        return "in"
    return None


def _walk_av(node, out, depth=0):
    if depth > 8:
        return
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "availability" and isinstance(v, (str, dict)):
                out.append(v.get("@id") or v.get("name") if isinstance(v, dict) else v)
            elif k not in ("isRelatedTo", "isSimilarTo", "isAccessoryOrSparePartFor", "review", "reviews"):
                _walk_av(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _walk_av(v, out, depth + 1)


def markup_statements(page):
    """Every availability statement of the page's own data for its main product: all offers of the first Product /
    ProductGroup node (variants, nested offers), the availability meta tags, the availability itemprops."""
    vals = []
    main = [n for n in ld_nodes(page) if ld_type(n) in ("Product", "ProductGroup", "IndividualProduct")]
    if main:
        _walk_av(main[0], vals)
    vals += [v for k, v in page.meta.items() if k.lower() in ("product:availability", "og:availability", "availability")]
    for e in page.itemprops.get("availability", []):
        vals.append(e.get("href") or e.get("content") or clean_ws(e.text_content()))
    return [k for k in (_av_kind(v) for v in vals) if k]


def stock_markup_more(page, url, data, source, alone):
    """The engine's reader found no availability (variants, nested offers, "oos", "PreOrder", a printed "En Stock"),
    but the page's data states it, and every statement says the same: that is the answer, not the model's guess."""
    if _from_markup(source):
        return None
    kinds = set(markup_statements(page))
    if len(kinds) != 1:
        return None
    v = kinds == {"in"}
    return {"in_stock": (v, 0.90)} if data.get("in_stock") is not v else None


def stock_title_out(page, url, data, source, alone):
    """The product's own heading says sold out ("Tracking dogs (Sold out)"): the shop wrote it there by hand."""
    if data.get("in_stock") is not False and _sig_out(page, data)["h1_oos"]:
        return {"in_stock": (False, 0.85)}
    return None


def stock_gone(page, url, data, source, alone):
    """A status line in the product's own area says the product is no longer sold: false even beside a buy button
    and an InStock in the data (the data and the button outlive the product)."""
    if data.get("in_stock") is not False and _sig_out(page, data)["gone"]:
        return {"in_stock": (False, 0.85)}
    return None


def stock_page_out(page, url, data, source, alone):
    """The product's own area says out of stock (a status line or the buy button itself), nothing there says in
    stock, and no live buy button contradicts it: the visible page overrules an InStock in the data and the model."""
    if data.get("in_stock") is False:
        return None
    s = _sig_out(page, data)
    if not (s["oos"] or s["oos_btn"]) or s["instock"] or s["pre"]:
        return None
    live = [t for t, off in s["buy"] if not off]
    dead = [t for t, off in s["buy"] if off]
    if (live or s["submit"]) and not dead:
        return None  # both states are in the page (a theme's hidden label): not decidable without rendering
    return {"in_stock": (False, 0.85)}


def stock_notify_only(page, url, data, source, alone):
    """Where the buy button belongs there is only a "notify me when it is back" button: no buy button at all (live
    or greyed out), no live cart form, nothing that says in stock."""
    if data.get("in_stock") is False:
        return None
    s = _sig_out(page, data)
    if s["notify_btn"] and not s["buy"] and not s["submit"] and not s["instock"] and not s["pre"]:
        return {"in_stock": (False, 0.80)}
    return None


def stock_buy_button(page, url, data, source, alone):
    """No availability in the data and the model said no: a live buy button in the product's own area with no
    sold-out wording anywhere near it says yes."""
    if data.get("in_stock") is not False or _from_markup(source):
        return None
    if str(source.get("in_stock") or "").startswith("stock_"):
        return None
    s = _sig(page, data)
    if s["oos"] or s["oos_btn"] or s["gone"] or s["zero"] or s["h1_oos"] or s["notify_btn"] or s["notify"]:
        return None
    if any(not off for _, off in s["buy"]) and not any(off for _, off in s["buy"]):
        return {"in_stock": (True, 0.80)}
    return None


# ============================================================ currency

_ISO3 = re.compile(r"[A-Z]{3}")
_FRANC = {"fr": "CHF", "fr.": "CHF", "sfr": "CHF", "sfr.": "CHF", "chf.": "CHF", "frs": "CHF", "frs.": "CHF"}
# three-letter names in everyday use that are not the ISO code (toman "IRT" is left alone: see the report)
_ALIAS = {"NIS": "ILS", "RMB": "CNY", "RUR": "RUB", "BYR": "BYN", "NTD": "TWD", "UKP": "GBP", "STG": "GBP", "YEN": "JPY", "SFR": "CHF"}
_SYM = {**CUR, **CUR_MORE_BOTH, **CUR_MORE_POST}
_SYM_LOW = {k.lower(): v for k, v in _SYM.items() if len(k) > 1}


def currency_code(page, url, data, source, alone):
    """A currency that is a symbol or a local abbreviation, not a code ("Fr", "€", "zł", "eur"): its code."""
    c = data.get("currency")
    if not isinstance(c, str) or not c.strip():
        return None
    v = c.strip()
    if v.upper() in _ALIAS:
        return {"currency": (_ALIAS[v.upper()], 0.90)}
    if _ISO3.fullmatch(v):
        return None
    new = v.upper() if _ISO3.fullmatch(v.upper()) and v.upper() in set(_SYM.values()) else \
        _SYM.get(v) or _FRANC.get(v.lower()) or _SYM_LOW.get(v.lower())
    return {"currency": (new, 0.90)} if new and new != c else None


def _walk_cur(node, out, depth=0):
    if depth > 8:
        return
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "priceCurrency" and isinstance(v, str) and v.strip():
                out.append(v.strip().upper())
            elif k not in ("isRelatedTo", "isSimilarTo", "isAccessoryOrSparePartFor", "review", "reviews", "shippingDetails",
                           "hasMerchantReturnPolicy"):
                _walk_cur(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _walk_cur(v, out, depth + 1)


def currency_markup_more(page, url, data, source, alone):
    """The currency came from a "$" in the price text (or was inferred) because the engine's reader found no code in
    the data, but the main product's data names one, and only one, deeper down (offers[].priceSpecification[],
    variants): that code."""
    if str(source.get("currency") or "").split(":")[0] not in ("price", "price+tld", "inferred", "None", ""):
        return None
    main = [n for n in ld_nodes(page) if ld_type(n) in ("Product", "ProductGroup", "IndividualProduct")]
    vals = []
    if main:
        _walk_cur(main[0], vals)
    codes = {v for v in vals if _ISO3.fullmatch(v)}
    if len(codes) != 1:
        return None
    code = codes.pop()
    return {"currency": (code, 0.90)} if code != data.get("currency") else None


# a mark that names one currency wherever it is printed. Left out on purpose: a bare "$" (which dollar?), "kr"
# (three countries), "лв" and "kn" (printed beside the euro in dual-price displays), "din", "Rs", "Ft" (also feet)
_COUNTRY_DOLLAR = {"AU$": "AUD", "A$": "AUD", "AUD$": "AUD", "CA$": "CAD", "C$": "CAD", "CAD$": "CAD", "NZ$": "NZD", "NZD$": "NZD",
                   "US$": "USD", "USD$": "USD", "HK$": "HKD", "S$": "SGD", "SG$": "SGD", "NT$": "TWD", "MX$": "MXN", "R$": "BRL"}
_SURE = {"€": "EUR", "£": "GBP", "₹": "INR", "₺": "TRY", "₽": "RUB", "₴": "UAH", "₪": "ILS", "₫": "VND", "₩": "KRW", "฿": "THB",
         "₱": "PHP", "zł": "PLN", "Kč": "CZK", "грн": "UAH", "₸": "KZT", "₾": "GEL", "֏": "AMD", "₼": "AZN", "₮": "MNT", "₦": "NGN",
         "৳": "BDT", **_COUNTRY_DOLLAR,
         **{c: c for c in ("EUR", "USD", "GBP", "CHF", "PLN", "CZK", "HUF", "RON", "SEK", "NOK", "DKK", "AUD", "CAD", "NZD", "JPY",
                           "CNY", "INR", "TRY", "RUB", "UAH", "BRL", "MXN", "ZAR", "AED", "SAR", "ILS", "SGD", "HKD", "KRW")}}
_MARK = "(" + "|".join(rf"(?<![^\W\d_]){re.escape(k)}(?![^\W\d_])" if k[0].isalpha() and k[-1].isalpha() else
                       (rf"(?<![^\W\d_]){re.escape(k)}" if k[0].isalpha() else re.escape(k))
                       for k in sorted(_SURE, key=len, reverse=True)) + ")"
_PRINTED = re.compile(rf"{_MARK}\s?{NUM_RE}(?!\d)|(?<![\d.,]){NUM_RE}\s?{_MARK}")
# cheap necessary conditions for _PRINTED: a decimal digit, and one of the marks spelled exactly (the pattern is case-sensitive)
_DIGIT = re.compile(r"\d")
_MARKQ = re.compile("|".join(re.escape(k) for k in sorted(_SURE, key=len, reverse=True)))


def printed_currency(page, price):
    """The currency mark printed with this very amount in the page's short texts: (code, share of the marked sightings)."""
    if not isinstance(price, (int, float)) or isinstance(price, bool) or price <= 0:
        return None, 0.0
    seen = {}
    texts = [txt for _, txt in page.small(80)[:4000]]
    marked = stock_read._hits(_MARKQ, stock_read._blob(texts))  # the texts that spell one of the marks: one pass for all
    for txt in texts:
        if txt not in marked or not _DIGIT.search(txt):
            continue  # a sighting needs one of the marks, as written, and a number: nothing else can match below
        for m in _PRINTED.finditer(txt):
            mark, num = m.group(1) or m.group(4), m.group(2) or m.group(3)
            v = price_number(num)
            if v is not None and abs(v - price) <= max(0.011, abs(price) * 0.005):
                seen[_SURE[mark]] = seen.get(_SURE[mark], 0) + 1
    if not seen:
        return None, 0.0
    code = max(seen, key=seen.get)
    return code, seen[code] / sum(seen.values())


def currency_printed(page, url, data, source, alone):
    """The returned price is printed on the page with a mark that names one currency ("236,00 €", "AU$1500",
    "7.90€") and the returned currency is another one (a stale code in the data: HRK, a default USD; a "$" read as
    US dollars): the printed one wins."""
    cur = data.get("currency")
    code, share = printed_currency(page, data.get("price"))
    if not code or share < 0.8 or code == cur:
        return None
    return {"currency": (code, 0.90)}


def _tld(url):
    from urllib.parse import urlparse
    return (urlparse(url).hostname or "").rsplit(".", 1)[-1].lower()


# a printed mark several countries share, read as one country's money, on a shop with another country's ending
_SHARED_MARK = {
    "SEK": {"no": "NOK", "dk": "DKK", "fo": "DKK", "gl": "DKK", "is": "ISK"},   # kr
    "RUB": {"by": "BYN"},                                                         # руб, р.
    "RON": {"md": "MDL"},                                                         # lei
    "INR": {"pk": "PKR", "lk": "LKR", "np": "NPR", "mu": "MUR"},                 # Rs
    "AED": {"ma": "MAD"},                                                         # DH, dhs, درهم
    "JPY": {"cn": "CNY"},                                                         # ¥
}
_NOT_FROM_DATA = ("price", "price+tld", "inferred")


def currency_country_mark(page, url, data, source, alone):
    """The currency was read off a mark that several countries print ("kr", "руб", "lei", "Rs", "DH", "¥") and the
    shop's country ending is one of the others (.no, .dk, .is, .by, .md, .pk, .lk, .ma, .cn): that country's money,
    unless the page itself spells the first one's code. Never when the page's data named the currency."""
    cur = data.get("currency")
    if str(source.get("currency") or "").split(":")[0] not in _NOT_FROM_DATA:
        return None
    new = _SHARED_MARK.get(cur, {}).get(_tld(url))
    if not new or re.search(rf"(?<![^\W\d_]){cur}(?![^\W\d_])", page.text(20000)):
        return None
    return {"currency": (new, 0.85)}


# country endings whose shops price in the national money (left out: euro newcomers and dual-price countries, .ir)
_COUNTRY_MONEY = {
    "by": "BYN", "am": "AMD", "ge": "GEL", "az": "AZN", "kz": "KZT", "uz": "UZS", "kg": "KGS", "md": "MDL", "ua": "UAH",
    "al": "ALL", "rs": "RSD", "ba": "BAM", "mk": "MKD", "ch": "CHF", "li": "CHF", "no": "NOK", "dk": "DKK", "se": "SEK", "is": "ISK",
    "pl": "PLN", "cz": "CZK", "hu": "HUF", "ro": "RON", "tr": "TRY", "uk": "GBP",
    "ma": "MAD", "dz": "DZD", "tn": "TND", "eg": "EGP", "sa": "SAR", "ae": "AED", "qa": "QAR", "kw": "KWD", "bh": "BHD", "om": "OMR",
    "jo": "JOD", "il": "ILS", "pk": "PKR", "lk": "LKR", "bd": "BDT", "np": "NPR", "in": "INR", "id": "IDR", "my": "MYR", "th": "THB",
    "vn": "VND", "ph": "PHP", "kr": "KRW", "jp": "JPY", "cn": "CNY", "tw": "TWD", "hk": "HKD", "sg": "SGD", "au": "AUD", "nz": "NZD",
    "nc": "XPF", "pf": "XPF", "ca": "CAD", "mx": "MXN", "br": "BRL", "ar": "ARS", "cl": "CLP", "co": "COP", "pe": "PEN", "uy": "UYU",
    "za": "ZAR", "ng": "NGN", "ke": "KES", "gh": "GHS",
    **{c: "EUR" for c in ("de", "fr", "es", "it", "nl", "pt", "gr", "at", "be", "ie", "fi", "sk", "si", "lt", "lv", "ee", "lu", "mt", "cy")},
}


def currency_country_fill(page, url, data, source, alone):
    """No currency was returned at all (no code in the data, no mark the reader knows next to the price): the money
    of the shop's country ending, as a low-confidence fill."""
    if data.get("currency") not in (None, "") or data.get("price") in (None, ""):
        return None  # only beside a returned price: a page without a price has no currency to name
    new = _COUNTRY_MONEY.get(_tld(url))
    return {"currency": (new, 0.60)} if new else None


def currency_country_fill_noprice(page, url, data, source, alone):
    """The same fill when no price was returned either. Kept apart so it can be left out by name: it is right where
    the page shows a price the readers missed, and it also fills pages that show no price at all."""
    if data.get("currency") not in (None, "") or data.get("price") not in (None, ""):
        return None
    new = _COUNTRY_MONEY.get(_tld(url))
    return {"currency": (new, 0.50)} if new else None


# ============================================================ title

def _norm(s):
    return re.sub(r"[\W_]+", " ", str(s or "")).strip().lower()


def _alnum(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def _same(a, b):
    na, nb = _norm(a), _norm(b)
    return bool(na) and na == nb


def shop_names(page, url):
    """The shop's own names: og:site_name (whole and in parts), application-name, the host label."""
    from urllib.parse import urlparse
    names = {page.meta.get("og:site_name", ""), page.meta.get("application-name", "")}
    names |= {p for n in list(names) for p in re.split(r"\s[|\-–—:·•/]\s", n or "")}
    labels = (urlparse(url).hostname or "").lower().split(".")
    names |= {x for x in labels[:-1] if x not in _HOST_GENERIC}  # web.whitesun.jp -> whitesun
    return {_alnum(x) for x in names if len(_alnum(x)) >= 3}


_HOST_GENERIC = {"www", "web", "shop", "store", "eshop", "e-shop", "online", "m", "mobile", "en", "catalog", "boutique", "tienda", "loja",
                 "co", "com", "net", "org", "gov", "edu", "ac", "or", "ne"}


def shoplike(v, shops):
    nv = _alnum(v)
    return bool(nv) and any(s == nv or (len(nv) > 4 and len(s) > 4 and (nv in s or s in nv) and min(len(nv), len(s)) / max(len(nv), len(s)) >= 0.6)
                            for s in shops)


def _anchored(text, page, url):
    """The heading shares a word with what the page says about itself elsewhere (<title>, og:title, its data's name,
    the URL): not a placeholder ("FROM_JS") or a banner."""
    ref = " ".join(filter(None, [page.title_tag, page.meta.get("og:title"), page.meta.get("twitter:title"), _ld_name(page)]))
    try:
        from urllib.parse import unquote
        ref += " " + unquote(url)
    except Exception:
        pass
    ref = _norm(ref)
    words = [w for w in _norm(text).split() if len(w) >= 3]
    if any(f" {w} " in f" {ref} " or (len(w) >= 5 and w in ref) for w in words):
        return True
    squashed, r2 = _alnum(text), _alnum(ref)
    return any(squashed[i:i + 3] in r2 for i in range(0, max(1, len(squashed) - 2))) if not text.isascii() else False


def _ld_name(page):
    for n in ld_nodes(page):
        if ld_type(n) in ("Product", "ProductGroup", "IndividualProduct") and isinstance(n.get("name"), str) and n["name"].strip():
            return clean_ws(n["name"])
    return None


def headings(page, url=None):
    """The page's visible h1 texts that can name the product: not hidden, not the shop's own name, anchored."""
    url = url or page.url
    shops = shop_names(page, url)
    out = []
    for h in page.doc.xpath("//body//h1"):
        t = clean_ws(h.text_content())
        if not t or len(t) < 3 or len(t) > 300 or stock_read.hidden(h) or any(stock_read.hidden(a) for a in h.iterancestors()):
            continue
        if shoplike(t, shops) or not _anchored(t, page, url):
            continue
        if t not in out:
            out.append(t)
    return out


def _contains(a, b):
    """a says the same as b or holds it whole (a heading with a subtitle, a pick cut from the heading)."""
    na, nb = _norm(a), _norm(b)
    return bool(na) and bool(nb) and (na == nb or f" {nb} " in f" {na} " or f" {na} " in f" {nb} ")


def _one_heading(page, url, data):
    """The page's only usable main heading, when the returned title says something else; else None."""
    t = data.get("title")
    cached = getattr(page, "_heads", None)  # two rules ask for the same headings of the same page
    if cached is None or cached[0] != url:
        cached = page._heads = (url, headings(page, url))
    hs = cached[1]
    if len(hs) != 1 or not isinstance(t, str) or not t.strip() or _contains(hs[0], t):
        return None
    return hs[0]


def title_heading_markup(page, url, data, source, alone):
    """Model and data disagreed on the title and the model won, but the page's only main heading says what the
    data says (its Product name or og:title): two of three readings agree, and one of them is the visible heading."""
    h = _one_heading(page, url, data)
    if not h:
        return None
    import html as _html
    for m in (_ld_name(page), page.meta.get("og:title")):
        m = clean_ws(_html.unescape(_html.unescape(m or "")))
        if m and _norm(m) == _norm(h):
            return {"title": (h, 0.90)}
    return None


def _slug_words(url):
    from urllib.parse import urlparse, unquote
    segs = [s for s in unquote(urlparse(url).path).split("/") if s]
    best = max(segs, key=lambda s: len(re.findall(r"[^\W\d_]{3,}", s)), default="")
    return [w for w in _norm(re.sub(r"\.(?:html?|php|aspx?)$", "", best)).split() if len(w) >= 3 and not w.isdigit()]


def title_heading_slug(page, url, data, source, alone):
    """The page's only main heading spells out the page's own address (4+ words of the URL's name part, nearly all
    of them in the heading) and the returned title does not: the heading is this page's product, the returned title
    is a shortened or SEO name."""
    h = _one_heading(page, url, data)
    if not h:
        return None
    slug = _slug_words(url)
    if len(slug) < 4:
        return None
    hw, tw = set(_norm(h).split()), set(_norm(data.get("title")).split())
    in_h, in_t = sum(w in hw for w in slug) / len(slug), sum(w in tw for w in slug) / len(slug)
    if in_h >= 0.8 and in_t <= 0.5:
        return {"title": (h, 0.85)}
    return None


def _garbled(s):
    """Text decoded with the wrong character set: replacement marks or private-use characters in it."""
    s = str(s or "")
    bad = sum(1 for ch in s if ch == "�" or "" <= ch <= "" or ord(ch) >= 0xF0000)
    return bad >= 2 or (bad == 1 and len(s) <= 12)


def title_not_garbled(page, url, data, source, alone):
    """The returned title is unreadable (the page's text was decoded with the wrong character set) and the page's
    data carries the product's name intact (JSON keeps it escaped): the data's name."""
    t = data.get("title")
    if not isinstance(t, str) or not _garbled(t):
        return None
    import html as _html
    for cand in (_ld_name(page), page.meta.get("og:title")):
        cand = clean_ws(_html.unescape(_html.unescape(cand or "")))
        if len(cand) >= 2 and not _garbled(cand):
            return {"title": (cand, 0.85)}
    return None


def title_not_shop(page, url, data, source, alone):
    """The returned title is the shop's own name and the page has no usable heading: the name in the page's data,
    else the part of <title> that is not the shop."""
    t = data.get("title")
    if not isinstance(t, str) or not t.strip():
        return None
    import html as _html
    shops = shop_names(page, url)
    if _alnum(t) not in shops:
        return None  # only a pick that IS the shop's name ("6x Braut & Bräutigam Magazin" of that magazine's shop is a product)
    for cand in [_ld_name(page), page.meta.get("og:title")] + re.split(r"\s[|\-–—:·•/]\s", page.title_tag or ""):
        cand = clean_ws(_html.unescape(_html.unescape(cand or "")))
        if len(cand) >= 3 and not shoplike(cand, shops) and not _same(cand, t):
            return {"title": (cand, 0.80)}
    return None


RULES = [
    ("stock_markup_more", stock_markup_more), ("stock_title_out", stock_title_out), ("stock_gone", stock_gone),
    ("stock_page_out", stock_page_out), ("stock_notify_only", stock_notify_only), ("stock_buy_button", stock_buy_button),
    ("currency_code", currency_code), ("currency_markup_more", currency_markup_more), ("currency_printed", currency_printed),
    ("currency_country_mark", currency_country_mark), ("currency_country_fill", currency_country_fill),
    ("currency_country_fill_noprice", currency_country_fill_noprice),
    ("title_heading_markup", title_heading_markup), ("title_heading_slug", title_heading_slug), ("title_not_garbled", title_not_garbled),
    ("title_not_shop", title_not_shop),
]


def apply(page, url, data, source, alone=None, only=None):
    """Returns {field: (new_value, source_tag)} for the fields these rules change. data and source are not modified."""
    d, s, out = dict(data), dict(source), {}
    for name, fn in RULES:
        if only is not None and name not in only:
            continue
        for f, (v, conf) in (fn(page, url, d, s, alone) or {}).items():
            if v is None or (v == d.get(f) and type(v) is type(d.get(f))):
                continue
            d[f], s[f] = v, f"{name}:{conf:.2f}"
            out[f] = (v, s[f])
    return out
