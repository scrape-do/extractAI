"""Per-item fields from the item's DOM: local rules per field, then template voting across the list's items (the slot
most items use for a field is re-applied to every item, so a field is decided once per list).

item_fields(items, entity, base) -> [{field: raw value}], [{field: slot path}]
slot_options(items, field, entity, base) -> candidate slots with sample values (approach C asks Laya to choose one)
"""
import re
from collections import Counter

from common import text_of, ws, SKIP_TAGS
from dom import sig, class_tokens, img_src, value_of
import norm

STRUCK = re.compile(r"(?:^|[-_ ])(old|was|regular|before|strike|struck|crossed|uvp|rrp|msrp|list-?price|original|compare|"
                    r"prev|former|reference|statt|vorher|eski|barre|antes|tachado)(?:$|[-_ ])", re.I)
DATE_RX = re.compile(r"\b(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d+\s*(?:min|mins|minutes?|hours?|hrs?|h|days?|d|weeks?|"
                     r"months?|years?)\s*ago|vor\s+\d+\s*(?:Minuten|Stunden|Tagen|Wochen|Monaten)|\d+\s*(?:gün|saat|dakika|hafta|ay)"
                     r"\s*önce|il y a \d+|hace \d+|today|yesterday|heute|gestern|bugün|dün|aujourd'hui|hier|hoy|ayer|"
                     r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?|"
                     r"\d{1,2}\.?\s+(?:jan|feb|mär|mar|apr|mai|may|jun|jul|aug|sep|okt|oct|nov|dez|dec|ocak|şubat|mart|nisan|"
                     r"mayıs|haziran|temmuz|ağustos|eylül|ekim|kasım|aralık)[a-zäöüışğ]*\.?(?:\s+\d{4})?)\b", re.I)
SALARY_RX = re.compile(r"(?:[$€£₺¥]|\b(?:EUR|USD|GBP|CHF|TL|zł|kr)\b)\s?[\d.,]+.*(?:hour|hr|year|annum|month|week|day|jahr|monat|"
                       r"stunde|saat|ay|yıl|mois|an|mes|año|h\b)|salary|gehalt|maaş|salaire|salario", re.I)
BEDS_RX = re.compile(r"(\d+(?:[.,]\d)?)\s*(?:bd|bed|beds|bedrooms?|br\b|zimmer|zi\.?|oda|pièces?|habitaciones?|hab\.|camere|locali|"
                     r"pokoje|pokoi|rum|rok|\+\s*1)", re.I)
BATHS_RX = re.compile(r"(\d+(?:[.,]\d)?)\s*(?:ba|bath|baths|bathrooms?|bad|banyo|baños?|bagni|łazienk)", re.I)
AREA_RX = re.compile(r"(\d[\d.,]*)\s*(?:m²|m2|qm|sq\.?\s?ft|sqft|ft²|metrekare|m\b)", re.I)
F_TOKENS = {
    "title": {"title", "name", "headline", "heading", "hdr"},
    "price": {"price", "amount", "cost", "fiyat", "preis", "prix", "precio", "prezzo", "cena", "prijs"},
    "rating": {"rating", "stars", "star", "score", "review", "reviews"},
    "badge": {"badge", "label", "tag", "flag", "pill", "sticker", "promo", "ribbon", "chip", "highlight"},
    "company": {"company", "employer", "brand", "seller", "advertiser", "org", "organization", "firm", "agency", "recruiter", "shop", "store", "merchant", "vendor"},
    "location": {"location", "address", "city", "region", "place", "locality", "area", "loc", "konum", "ort", "lieu", "ubicacion"},
    "date": {"date", "time", "posted", "ago", "published", "timestamp", "datetime", "age"},
    "salary": {"salary", "compensation", "pay", "wage", "gehalt", "maas"},
    "author": {"author", "byline", "by", "writer", "contributor"},
    "snippet": {"snippet", "description", "desc", "summary", "excerpt", "teaser", "abstract", "dek", "lede", "caption", "text"},
    "category": {"category", "section", "kicker", "eyebrow", "rubric", "topic", "overline", "dachzeile"},
    "display_url": {"cite", "url", "domain", "breadcrumb", "displayurl"},
}
EXTRAS = {"product": ["original_price", "brand"], "listing": ["location", "beds", "baths", "area", "date"],
          "job": ["company", "location", "salary", "date"], "article": ["date", "author", "snippet", "category"],
          "serp": ["snippet", "display_url"], "generic": ["snippet", "date"]}


def rel_path(el, root):
    parts = []
    e = el
    while e is not None and e is not root:
        parts.append(sig(e))
        e = e.getparent()
    return "/".join(reversed(parts))


def _leaves(item):
    """Leaf-ish elements with own text, images and links: (el, own_text)."""
    out = []
    for e in item.iter():
        if not isinstance(e.tag, str) or e.tag in SKIP_TAGS:
            continue
        own = ws(" ".join([e.text or ""] + [c.tail or "" for c in e if isinstance(c.tag, str) or True]))
        if own or e.tag in ("img", "a", "time"):
            out.append((e, own))
    return out


def _struck(el, item):
    e = el
    for _ in range(4):
        if e is None:
            break
        if e.tag in ("del", "s", "strike") or STRUCK.search(" ".join([e.get("class") or "", e.get("data-testid") or "", e.get("aria-label") or ""])):
            return True
        if e is item:
            break
        e = e.getparent()
    return False


def _tok(el, item, levels=3):
    toks = set()
    e = el
    for _ in range(levels):
        if e is None:
            break
        toks |= class_tokens(e)
        for a in ("itemprop", "data-testid", "data-test", "aria-label", "id"):
            v = e.get(a)
            if v:
                toks |= {t for t in re.split(r"[^a-z]+", v.lower()) if len(t) > 1}
        if e is item:
            break
        e = e.getparent()
    return toks


def local(item, entity, base):
    """{field: element-or-value} by local rules on one item."""
    out = {}
    leaves = _leaves(item)
    # title
    title_el = None
    for e in item.iter("h1", "h2", "h3", "h4", "h5", "h6"):
        if 3 <= len(text_of(e)) <= 300:
            title_el = e
            break
    if title_el is None:
        for e, own in leaves:
            if e.tag not in ("img",) and _tok(e, item, 1) & F_TOKENS["title"] and 3 <= len(text_of(e)) <= 300:
                title_el = e
                break
    if title_el is None:
        links = [a for a in item.iter("a") if a.get("href")] + ([item] if item.tag == "a" else [])
        links = [a for a in links if 3 <= len(text_of(a)) <= 300]
        if links:
            title_el = max(links, key=lambda a: len(text_of(a)))
    if title_el is None:
        imgs = [i for i in item.iter("img") if 3 <= len(i.get("alt") or "") <= 300]
        if imgs:
            out["title"] = ("@alt", imgs[0])
    if title_el is not None:
        out["title"] = ("text", title_el)
    # url: the link around/inside the title, else the first real link
    link = None
    if title_el is not None:
        anc = next((a for a in title_el.iterancestors() if a.tag == "a" and a.get("href")), None)
        if anc is not None and (anc is item or any(x is item for x in anc.iterancestors())):
            link = anc
        else:
            inner = [a for a in title_el.iter("a") if a.get("href")]
            link = inner[0] if inner else None
    if link is None:
        cands = ([item] if item.tag == "a" and item.get("href") else []) + [a for a in item.iter("a") if a.get("href")]
        cands = [a for a in cands if not (a.get("href") or "").startswith(("#", "javascript"))]
        link = cands[0] if cands else None
    if link is not None:
        out["url"] = ("@href", link)
    # image
    for i in item.iter("img"):
        w = i.get("width") or ""
        if w.isdigit() and int(w) <= 24:
            continue
        if img_src(i, base):
            out["image"] = ("img", i)
            break
    # prices
    prices = []
    for e, own in leaves:
        t = own if own else ""
        if not t or len(t) > 40 or not re.search(r"\d", t):
            continue
        full = text_of(e)
        if len(full) > 60:
            continue
        v = norm.normalize("price", full, base)
        if v is None or not (norm.clean_price_text(full) and re.search(r"[$€£¥₺₹]|\b(?:TL|zł|kr|EUR|USD|R\$|CHF|Kč|lei|Ft)\b|円", full)):
            continue
        prices.append((e, _struck(e, item), bool(_tok(e, item) & F_TOKENS["price"])))
    cur = [p for p in prices if not p[1]]
    if cur:
        cur.sort(key=lambda p: (not p[2],))
        out["price"] = ("text", cur[0][0])
    old = [p for p in prices if p[1]]
    if old:
        out["original_price"] = ("text", old[0][0])
    # rating / reviews
    for e in item.iter():
        if not isinstance(e.tag, str) or e.tag in SKIP_TAGS:
            continue
        lab = " ".join(x for x in (e.get("aria-label"), e.get("title"), e.get("alt")) if x)
        if lab and norm.normalize("rating", lab) is not None and re.search(r"star|stern|étoile|estrella|yıldız|rating|out of|von 5|sur 5|/\s*5", lab, re.I):
            out["rating"] = ("@label", e)
            break
        if _tok(e, item, 1) & F_TOKENS["rating"]:
            t = text_of(e)
            if re.fullmatch(r"\(?\d(?:[.,]\d)?\)?", t or ""):
                out["rating"] = ("text", e)
                break
    for e, own in leaves:
        if re.fullmatch(r"\(\s*\d[\d.,]*\s*[KkMm]?\s*\)", own or "") or (own and len(own) < 40 and norm.parse_count(own)):
            out["review_count"] = ("text", e)
            break
    # badge
    badges = []
    for e, own in leaves:
        if own and len(own) <= 25 and _tok(e, item, 1) & F_TOKENS["badge"] and e is not title_el:
            badges.append(e)
    if badges:
        out["badge"] = ("join", badges[:4])
    # extras
    for f in EXTRAS.get(entity, []):
        if f in out:
            continue
        if f in ("company", "location", "author", "category", "display_url", "snippet"):
            best = None
            for e, own in leaves:
                if e is title_el or not own:
                    continue
                if e.tag == "cite" and f == "display_url":
                    best = e
                    break
                if _tok(e, item, 1) & F_TOKENS[f]:
                    t = text_of(e)
                    if f == "snippet" and len(t) < 40:
                        continue
                    if f != "snippet" and len(t) > 120:
                        continue
                    best = e
                    break
            if best is None and f == "snippet":
                ps = [e for e, own in leaves if e.tag in ("p", "div", "span") and len(text_of(e)) >= 60 and e is not title_el
                      and not any(x is e for x in (title_el.iterancestors() if title_el is not None else []))]
                if ps:
                    best = ps[0]
            if best is not None:
                out[f] = ("text", best)
        elif f == "date":
            t = item.xpath(".//time")
            if t:
                out["date"] = ("text", t[0])
            else:
                for e, own in leaves:
                    if own and len(own) < 50 and DATE_RX.search(own):
                        out["date"] = ("text", e)
                        break
        elif f == "salary":
            for e, own in leaves:
                if own and len(own) < 80 and (SALARY_RX.search(own) or _tok(e, item, 1) & F_TOKENS["salary"]):
                    out["salary"] = ("text", e)
                    break
        elif f in ("beds", "baths", "area"):
            rx = {"beds": BEDS_RX, "baths": BATHS_RX, "area": AREA_RX}[f]
            for e, own in leaves:
                if own and len(own) < 40 and rx.search(own):
                    out[f] = ("text", e)
                    break
        elif f == "brand":
            for e, own in leaves:
                if own and len(own) < 40 and _tok(e, item, 1) & {"brand", "manufacturer", "marke", "marka", "marque"}:
                    out["brand"] = ("text", e)
                    break
    return out


def read(kind, node, base):
    if kind == "join":
        return ws(" ".join(text_of(e) for e in node)) or None
    if kind == "@href":
        return value_of(node, "href", base)
    if kind == "@alt":
        return ws(node.get("alt") or "") or None
    if kind == "@label":
        return ws(" ".join(x for x in (node.get("aria-label"), node.get("title"), node.get("alt")) if x)) or None
    if kind == "img":
        return img_src(node, base)
    return value_of(node, None, base)


def _node_path(kind, node, item):
    if kind == "join":
        return None
    return kind + "|" + rel_path(node, item)


def _by_path(item, path):
    """First element under item whose rel_path equals path."""
    for e in item.iter():
        if isinstance(e.tag, str) and rel_path(e, item) == path:
            return e
    return None


def item_fields(items, entity, base, vote=True):
    locs = [local(it, entity, base) for it in items]
    vals = [{f: read(k, n, base) for f, (k, n) in L.items()} for L in locs]
    paths = [{f: _node_path(k, n, it) for f, (k, n) in L.items()} for L, it in zip(locs, items)]
    if vote and len(items) >= 3:
        for f in {f for P in paths for f in P}:
            c = Counter(P.get(f) for P in paths if P.get(f))
            if not c:
                continue
            best, n = c.most_common(1)[0]
            if n < 0.5 * len(items):
                continue
            kind, rp = best.split("|", 1)
            for i, it in enumerate(items):
                if paths[i].get(f) == best:
                    continue
                e = _by_path(it, rp) if rp else it
                if e is not None:
                    v = read(kind, e, base)
                    if v:
                        vals[i][f] = v
                        paths[i][f] = best
    for v in vals:
        for f in list(v):
            if v[f] in (None, ""):
                v.pop(f)
    return vals, paths


def slot_options(items, base, max_opts=12):
    """Candidate slots shared by the list's items: (kind|path, coverage, sample values) for approach C."""
    cnt = Counter()
    sample = {}
    for it in items[:12]:
        seen = set()
        for e in it.iter():
            if not isinstance(e.tag, str) or e.tag in SKIP_TAGS:
                continue
            rp = rel_path(e, it)
            for kind in (("@href",) if e.tag == "a" and e.get("href") else ()) + (("img",) if e.tag == "img" else ()) + \
                    (("text",) if text_of(e, 300) and len(e) <= 4 else ()):
                key = kind + "|" + rp
                if key in seen:
                    continue
                seen.add(key)
                cnt[key] += 1
                if len(sample.setdefault(key, [])) < 3:
                    v = read(kind, e, base)
                    if v:
                        sample[key].append(v[:80])
    n = min(12, len(items))
    opts = [(k, c / n, sample.get(k, [])) for k, c in cnt.items() if c >= max(2, 0.4 * n) and sample.get(k)]
    return opts


# 16 Dec 2026 (lists lane): the entry title and price reader v2 (values_v2.py) only when LISTING_READER_V2=1; off by default.
if __import__("os").environ.get("LISTING_READER_V2") == "1":
    import values_v2 as _values_v2
    _values_v2.install(globals())
# 16 Dec 2026 (lists lane): reader v3 = v2 + a broader price reader (values_v3.py) only when LISTING_READER_V3=1; off by default.
if __import__("os").environ.get("LISTING_READER_V3") == "1":
    import values_v3 as _values_v3
    _values_v3.install(globals())
# 17 Dec 2026 (lists lane, phase 7): entry title reader v4 (values_v4.py) on top of v3, only when LISTING_READER_V4=1; off by default.
if __import__("os").environ.get("LISTING_READER_V4") == "1" and __import__("os").environ.get("LISTING_READER_V3") == "1":
    import values_v4 as _values_v4
    _values_v4.install(globals())
# 17 Dec 2026 (phase 8, lane M): entry price reader v5 (values_v5.py) on top of v3 (and v4), only when LISTING_READER_V5=1; off by default.
if __import__("os").environ.get("LISTING_READER_V5") == "1" and __import__("os").environ.get("LISTING_READER_V3") == "1":
    import values_v5 as _values_v5
    _values_v5.install(globals())
