"""Candidate sources for the product specialist, chosen with CAND_MODE (strategy test, 24 Oct 2026):
  finders   our deterministic finders (+ span model when SPANS is on): the October engine, the baseline
  elements  finders first, then every short page element whose text fits the field, ranked by cheap features
  markdown  the page as Markdown lines only (no DOM): every line whose text fits the field, ranked the same way
CAND_K caps the options Laya chooses from (default 20).
"""
import os
import re

from candidates import _clean_value, clean_ws, context_of, dedupe, locator_for, switch_on

MODE = os.environ.get("CAND_MODE", "finders")
K = int(os.environ.get("CAND_K", "20"))
INSTALMENT_FILTER = os.environ.get("INSTALMENT_FILTER", "1") != "0"
# a bare "1" (cart badge, quantity box) is not a review count: the element or its parent must name reviews/ratings
COUNT_NEEDS_WORD = os.environ.get("COUNT_NEEDS_WORD", "1") != "0"
MAXLEN = 300

# words that name a field in class/id/itemprop or in a nearby label, several languages
KEYWORDS = {
    "title": ["title", "name", "product", "heading", "headline", "titel", "titre", "titulo", "nome", "nazwa", "baslik", "urun"],
    "org": ["brand", "marke", "marque", "marca", "merk", "marka", "manufacturer", "hersteller", "fabricant", "fabricante",
            "producent", "vendor", "maker", "бренд", "производитель"],
    "code": ["sku", "mpn", "model", "code", "art", "ref", "item", "part", "ean", "gtin", "upc", "isbn", "kod", "codigo",
             "codice", "artikel", "nummer", "stok", "артикул"],
    "price": ["price", "preis", "prix", "precio", "prezzo", "preco", "cena", "fiyat", "prijs", "pris", "цена", "amount",
              "sale", "offer", "current", "final"],
    "rating": ["rating", "stars", "star", "score", "bewertung", "note", "valoracion", "puan", "ocena", "рейтинг"],
    "count": ["review", "rating", "count", "bewertung", "avis", "opinion", "recensioni", "degerlendirme", "yorum", "opinie", "отзыв"],
    # real-estate listing fields
    "beds": ["bed", "bd", "bedroom", "schlafzimmer", "chambre", "dormitorio", "habitacion", "camere", "sypialn", "oda"],
    "baths": ["bath", "ba", "bathroom", "badezimmer", "salle", "bano", "bagni", "lazienk", "banyo"],
    "area": ["sqft", "sq ft", "square", "area", "size", "living", "m2", "m²", "wohnflache", "surface", "superficie", "metraz"],
    "address": ["address", "street", "location", "city", "zip", "adresse", "direccion", "indirizzo", "adres", "lokalizacja"],
    # discussion pages (kind "replies", 16 Dec 2026)
    "replies": ["repl", "answer", "comment", "response", "antwort", "kommentar", "beitr", "réponse", "reponse", "respuesta",
                "comentario", "resposta", "rispost", "commenti", "yanıt", "cevap", "yorum", "ответ", "коммент", "сообщен",
                "odpowied", "komentarz", "reactie", "svar", "回复", "评论", "コメント", "返信", "답변", "댓글"],
    "poster": ["author", "user", "poster", "member", "nick", "profile", "byline", "creator", "postedby", "posted-by"],
}


def _value(kind, txt):
    if kind == "title":
        return txt if 3 <= len(txt) <= 200 else None
    if kind == "code" and CODE_STRICT:
        m = CODE_LABEL_ONLY.match(txt.split(None, 1)[0] + " ") if " " in txt.strip() else None
        if m:  # "Артикул 2000219": the label without a colon
            txt = txt.strip().split(None, 1)[1]
        v = _clean_value(kind, txt)
        return v if v and len(str(v).split()) <= 3 and CODE_LIKE.search(str(v)) else None
    return _clean_value(kind, txt)


CODE_WORDS = (r"kod|kód|code|codice|c[oó]digo|cod|product|produkt|produktu|prod|item|art|artikel|artikelnummer|ref|r[eé]f[eé]rence|"
              r"referencia|refer[eê]ncia|model|modelo|sku|mpn|ean|gtin|upc|isbn(?:-1[03])?|nr|no|number|nummer|towaru|"
              r"termékkód|арт|артикул|код|товара|stok|kodu|ürün")
CODE_PREFIX = re.compile(rf"^\s*(?:(?:{CODE_WORDS})(?:[.:#：\s-]+))+", re.I)


def clean_code(v):
    """'Kod towaru 100062' -> '100062', 'Produkt-Code GF300060' -> 'GF300060', 'MAT09016015, EAN:' -> 'MAT09016015'
    (screenshot check, 25 Oct: most wrong SKUs on fresh shops still carried their label)."""
    if not isinstance(v, str):
        return v
    s = CODE_PREFIX.sub("", v).strip() if CODE_PREFIX.match(v) else v.strip()
    s = re.split(r",|;|\s(?:EAN|GTIN|UPC|MPN|ISBN)\b", s)[0].strip(" :#.-")
    return s if s and re.search(r"\d", s) or (s and s.isupper()) else v.strip()


# a product code has a digit or is an upper-case token ("AB-1200", "1070655", "SKU123"); "Winkelmand 0 artikel" is not one
CODE_STRICT = os.environ.get("CODE_STRICT", "1") != "0"
CODE_LIKE = re.compile(r"\d|^[A-Z0-9][A-Z0-9\-_./]{2,}$")
CODE_LABEL_ONLY = re.compile(r"^\s*(?:sku|mpn|ean|gtin|upc|isbn|art(?:ikel)?(?:\.|-)?\s*(?:nr|no|nummer)\.?|artikelnummer|item\s*(?:#|no\.?|number)|"
                             r"model(?:\s*(?:no\.?|number|nr))?|ref(?:erence|erencia)?\.?|c[oó]digo|codice|kod(?:\s*produktu)?|product\s*code|"
                             r"part\s*(?:no\.?|number)|артикул|код(?:\s*товара)?|stok\s*kodu|ürün\s*kodu)\s*[:#：.]?\s*$", re.I)


def _next_element(el):
    """The next sibling that is an element. An HTML comment after a code label ("SKU:<!-- -->123") is not one: asking
    it for its text raised and the whole page came back empty (3 of 1,315 dev pages, 22 training pages, 26 Nov)."""
    nxt = el.getnext()
    while nxt is not None and not isinstance(nxt.tag, str):
        nxt = nxt.getnext()
    return nxt


def _labelled_codes(units):
    """The value next to a code label: <dt>Artikelnummer</dt><dd>1070655</dd>, <th>SKU</th><td>AB-1</td>, 'Model:' + span."""
    out = []
    for i, (el, txt, _) in enumerate(units):
        if not CODE_LABEL_ONLY.match(txt):
            continue
        nxt = _next_element(el)
        if nxt is None and el.getparent() is not None:
            nxt = _next_element(el.getparent())
        val = clean_ws(nxt.text_content()) if nxt is not None else ""
        if not val and el.tail:
            val = clean_ws(el.tail)
        v = _value("code", val) if val else None
        if v:
            out.append((i, nxt if nxt is not None else el, v, txt))
    return out


# an instalment or per-unit amount is never the product's price ("4 x $38.75", "or 4 payments of $38.75 with Afterpay",
# "12 cuotas de", "ab 9,99 € / Monat", "1,20 €/100 g"): 25 Oct, the screenshot answer key caught v5 picking them
INSTALMENT = re.compile(
    r"\b\d{1,2}\s*[x×]\s*$|\b\d{1,2}\s*[x×]\s*(?:de\s*)?[^\d\s]{0,3}\s*$|payments?\s+of|instal+ments?\s+of|interest[- ]free|"
    r"afterpay|klarna|sezzle|affirm|zip\s*pay|atome|tabby|tamara|shop\s*pay|pay\s+in\s+\d|cuotas|parcelas?|\d\s*rate\s+da|"
    r"raten|taksit|rat[ay]\b|per\s+month|/\s*mo(?:nth)?\b|al\s+mes|par\s+mois|pro\s+monat|monatlich|mensual|/\s*mes\b|"
    r"/\s*\d*\s*(?:kg|g|l|ml|m2|m²|st|stk|pcs?)\b|per\s+(?:kg|100\s*g|litre|liter|unit)", re.I)


def _instalment(el, txt):
    """True when the words right before this amount (own text, or the parent's text up to it) mark an instalment."""
    if INSTALMENT.search(txt) or re.match(r"\s*\d{1,2}\s*[x×]\s*(?:de\s*)?\D{0,4}\d", txt, re.I):
        return True
    p = el.getparent()
    if p is None:
        return False
    ptxt = clean_ws(p.text_content())
    i = ptxt.find(txt[:20])
    before = ptxt[max(0, i - 40):i] if i > 0 else ""
    nums = list(re.finditer(r"\d[\d.,]*", before))
    rest = before[nums[-1].end():] if nums else before  # only the words since the previous amount: "12 cuotas de $4.900 $58.800"
    after = ptxt[i + len(txt): i + len(txt) + 25] if i >= 0 else ""
    return (bool(rest and (INSTALMENT.search(rest) or re.fullmatch(r"\s*[x×]\s*(?:de\s*)?", rest, re.I)))
            or bool(re.match(r"\s*(?:/\s*(?:mo|month|mes|monat|kg|100\s*g)|x\s*\d)", after, re.I)))


def _score(kind, hay, tag, pos):
    kws = KEYWORDS.get(kind, []) + _re_lang_words(kind)
    s = 3.0 * sum(1 for k in kws if k in hay)
    if kind == "title" and tag in ("h1", "h2"):
        s += 4 if tag == "h1" else 1
    return s + (1.0 - pos)  # earlier in the page breaks ties


# BRAND_RANK (26 Nov 2026): every short element is a brand option, so page furniture ("Search the shop",
# "3 cuotas de $330.000", a phone line) outranked the brand on 1 dev page in 10 where the brand was on the page.
# A brand named in the product's own title moves up; text with amounts, links or many words moves down.
BRAND_RANK = os.environ.get("BRAND_RANK", "0") == "1"
# BRAND_OPTS (26 Nov 2026, off by default; a model must be trained with it): on half of the brand misses of two
# screenshot-keyed sets the right brand was not among the options at all (inside the title, in a "Brand:" row, a logo's
# alt text). ai/brand_read.options() puts those in front of the page's elements (with names from a brand name list
# until 18 Dec 2026, when the list was removed: "1" now reads none either).
BRAND_OPTS = os.environ.get("BRAND_OPTS", "0") in ("1", "2", "3", "4")
# "2" (27 Nov 2026): the same places without the name list (brand_read.options_live): nothing built from training or
# corpus data is read at serving time; the model was trained to tell the brand among what the page itself shows.
BRAND_OPTS_LIVE = os.environ.get("BRAND_OPTS", "0") in ("2", "3", "4")
# "3": "2" plus more of the title (its first two or three words, words that read like a name, its 2nd to 4th and last word), up to 18 options in all; for a model that was taught names (training/name_rows.py)
BRAND_OPTS_WIDE = os.environ.get("BRAND_OPTS", "0") in ("3", "4")
# "4": "3" plus the shop's name read off its web address and the parts of the browser title beside the product's name,
# the shop's names before the title's loose words. On the design pages 80 of 610 shown brands were not among the
# options of "3" (work/brand_missing.py): mostly the shop's own name, or a name only the browser title carries.
BRAND_OPTS_MORE = os.environ.get("BRAND_OPTS", "0") == "4"
_ORG_JUNK = re.compile(r"\d{3}|[$€£¥₺₹₽₫₩₪]|@|\.\.\.|…|https?:|www\.|:$")


def _title_low(page, units):
    if getattr(page, "_title_low", None) is None:
        h = _h1_index(page, units)
        page._title_low = (units[h][1] if h >= 0 else (page.title_tag or "")).lower()
    return page._title_low


def _org_rank(page, units, txt):
    t, title = txt.lower().strip(), _title_low(page, units)
    s = 0.0
    if 2 <= len(t) <= 40 and t != title and t in title and re.search(rf"(?<![^\W_]){re.escape(t)}(?![^\W_])", title):
        s += 4.0
    if _ORG_JUNK.search(txt) or len(txt.split()) > 5:
        s -= 3.0
    return s


def _attrs(el):
    p = el.getparent()
    parts = []
    for e in (el, p):
        if e is not None:
            parts += [e.get("class") or "", e.get("id") or "", e.get("itemprop") or "", e.get("data-testid") or "", e.get("aria-label") or ""]
    return " ".join(parts).lower()


# OPTION_FLAGS (25 Oct, more layers of information for Laya): each option carries short tags on where it
# sits, so Laya can tell the main product's sale price from a struck-through, related-product or instalment amount
OPTION_FLAGS = os.environ.get("OPTION_FLAGS", "0") == "1"
STRUCK = re.compile(r"(?:^|[\s_-])(?:old|was|compare|regular|strike|struck|crossed|line-?through|before|list-?price|rrp|uvp|"
                    r"original|antes|alt|vorher|ancien|prezzo-pieno|price-?old|old-?price|full-?price)(?:$|[\s_-])", re.I)
SALE = re.compile(r"(?:^|[\s_-])(?:sale|special|final|current|now|offer|promo|discount|actual|reduced|price-?new|new-?price)(?:$|[\s_-])", re.I)
RELATED = re.compile(r"related|recommend|similar|upsell|up-sell|cross-?sell|recent|also-?like|carousel|swiper|slider|you-?may|"
                     r"product-?grid|products-?list|bundle|accessor|complete-?the|frequently", re.I)
CODE_LABEL = re.compile(r"\b(?:sku|mpn|ean|gtin|upc|isbn|art(?:ikel)?\.?\s*-?\s*n(?:r|o)|item\s*(?:#|no)|model|ref|c[oó]digo|codice|kod|"
                        r"артикул|код)\b", re.I)


def _h1_index(page, units):
    if getattr(page, "_h1_i", None) is None:
        page._h1_i = next((i for i, (el, _, _) in enumerate(units) if el.tag == "h1" or el.getparent() is not None and el.getparent().tag == "h1"), -1)
    return page._h1_i


def option_flags(page, units, i, el, kind):
    tags = []
    anc, cls = el, []
    for _ in range(8):
        if anc is None or not isinstance(anc.tag, str):
            break
        cls.append(f"{anc.tag} {anc.get('class') or ''} {anc.get('id') or ''}")
        anc = anc.getparent()
    near = " ".join(cls[:3])
    if kind == "price":
        if el.tag in ("del", "s", "strike") or re.search(r"\b(?:del|s|strike)\b", " ".join(c.split(" ", 1)[0] for c in cls[:3])) or STRUCK.search(near):
            tags.append("struck-through")
        elif SALE.search(near):
            tags.append("sale")
    if kind == "code":
        p = el.getparent()
        if CODE_LABEL.search(clean_ws(p.text_content())[:60] if p is not None else ""):
            tags.append("labelled code")
    h = _h1_index(page, units)
    if h >= 0 and abs(i - h) <= 25:
        tags.append("near title")
    if RELATED.search(" ".join(cls)):
        tags.append("related products")
    return " ".join(f"[{t}]" for t in tags)


def _page_units(page):
    """(element, text, lowercased attributes) for every short element: computed once per page, shared by all fields."""
    if getattr(page, "_units", None) is None:
        page._units = [(el, txt, _attrs(el) + " " + txt.lower()) for el, txt in page.small(MAXLEN)]
    return page._units


def element_candidates(page, f, base):
    kind = f["kind"]
    units = _page_units(page)
    n = max(len(units), 1)
    scored = []
    for i, (el, txt, hay) in enumerate(units):
        v = _value(kind, txt)
        if v is None or (kind == "price" and INSTALMENT_FILTER and _instalment(el, txt)):
            continue
        if kind == "count" and COUNT_NEEDS_WORD and not any(k in hay for k in KEYWORDS["count"]):
            continue
        if kind == "replies" and not any(k in hay for k in KEYWORDS["replies"]):
            continue   # a bare number counts replies only where the element or its text names them
        scored.append((_score(kind, hay, el.tag, i / n) + (_org_rank(page, units, txt) if kind == "org" and switch_on(BRAND_RANK) else 0.0),
                       i, el, v))
    labelled = {}
    if kind == "code" and CODE_STRICT:
        for i, el, v, lab in _labelled_codes(units):
            scored.append((20.0 + (1.0 - i / n), i, el, v))  # a value printed next to "SKU:" outranks loose matches
            labelled[str(v)] = lab
    scored.sort(key=lambda x: (-x[0], x[1]))
    out, seen = list(base), {str(c["value"]) for c in base}
    k_max = K
    if kind == "org" and switch_on(BRAND_OPTS):
        import brand_read
        found = brand_read.options_live(page, wide=BRAND_OPTS_WIDE, more=BRAND_OPTS_MORE) if BRAND_OPTS_LIVE else brand_read.options(page)
        extra = [{"value": v, "context": ctx} for v, ctx in found if str(v) not in seen]
        out = extra + out
        seen |= {str(c["value"]) for c in extra}
        k_max = K + min(len(extra), 10 if BRAND_OPTS_MORE else 8 if BRAND_OPTS_WIDE else 4 if BRAND_OPTS_LIVE else 2)  # the page's elements keep at least 8 of the 10 places
    for _, i, el, v in scored:  # context and locator only for the options actually kept
        if len(out) >= k_max:
            break
        if str(v) in seen:
            continue
        if kind == "price" and _re_switch_on("RE_PRICE2"):   # 17 Dec 2026, off by default: ai/re_price2.py is_price_filter
            import re_price2
            if re_price2.is_price_filter(el, units[i][1]):
                continue
        seen.add(str(v))
        c = {"value": v, "context": (f"{labelled[str(v)]} {v}" if str(v) in labelled else context_of(el)), "locator": locator_for(el)}
        if kind in _RE_CARD_KINDS and _re_switch_on("RE_CTX2"):   # 17 Dec 2026, off by default: ai/re_price2.py own_first
            import re_price2
            c["context"] = re_price2.own_first(el, units[i][1], c["context"])
        if OPTION_FLAGS:
            c["flags"] = option_flags(page, units, i, el, kind)
        if kind in _RE_CARD_KINDS and _re_switch_on("RE_FORMS"):   # 16 Dec 2026, off by default: re_finders.card_flag
            import re_finders
            c["context"] = re_finders.card_flag(el) + c["context"]
        if kind == "area" and _re_switch_on("RE_KIND"):   # 16 Dec 2026, round 4, off by default: re_finders.area_flag
            import re_finders
            c["context"] = re_finders.area_flag(el, units[i][1]) + c["context"]
        out.append(c)
    if kind == "price" and _re_rent_on():   # RE_RENT=1 (16 Dec 2026, off by default): ai/re_finders.py rent_first
        import re_finders
        out = re_finders.rent_first(page, units, _h1_index(page, units), out, context_of, locator_for)
    if kind == "price" and _re_switch_on("RE_FORMS3") and _re_switch_on("RE_FORMS2"):   # 17 Dec 2026, off by default: re_finders.monthly_first
        import re_finders
        out = re_finders.monthly_first(page, units, out, context_of, locator_for)
    if kind == "price" and _re_switch_on("RE_FORMS4") and _re_switch_on("RE_FORMS3"):   # 17 Dec 2026, off by default: re_finders.man_yen_first
        import re_finders
        out = re_finders.man_yen_first(page, units, out, context_of, locator_for)
    if kind == "price" and _re_switch_on("RE_PRICE2"):   # 17 Dec 2026, off by default: ai/re_price2.py drop_filters
        import re_price2
        out = re_price2.drop_filters(out)
    if kind == "price" and _re_switch_on("RE_PRICE_STRICT"):   # 16 Dec 2026, off by default: ai/re_finders.py price_strict
        import re_finders
        out = re_finders.price_strict(out)
    if kind in ("beds", "baths", "area") and _re_switch_on("RE_FORMS"):   # 16 Dec 2026, round 3, off by default
        import re_finders
        out = re_finders.forms_options(page, units, kind, dedupe(out)[:k_max], context_of, locator_for)
        k_max += 4
    if kind == "baths" and _re_switch_on("RE_BATH2") and _re_switch_on("RE_FORMS"):   # 17 Dec 2026, off by default: ai/re_bath2.py
        import re_bath2, re_finders
        out = re_bath2.bath2_options(page, units, kind, dedupe(out)[:k_max], context_of, locator_for,
                                     re_finders.PARSERS["baths"], re_finders.card_flag)
        k_max += 4
    if kind in ("beds", "area") and _re_switch_on("RE_BED2") and _re_switch_on("RE_FORMS"):   # 17 Dec 2026, off by default: ai/re_bed2.py
        import re_bed2, re_finders
        out = re_bed2.options(page, units, kind, dedupe(out)[:k_max], context_of, locator_for,
                              re_finders.PARSERS[kind], re_finders.card_flag)
        k_max += 4
    if kind == "area" and _re_switch_on("RE_AREA3"):   # 17 Dec 2026, phase 8, off by default: ai/re_area3.py table_options
        import re_area3
        out = re_area3.table_options(page, dedupe(out)[:k_max], context_of, locator_for)
        k_max += 3
    if kind == "address" and _re_switch_on("RE_ADDR_GUARD"):   # 17 Dec 2026, off by default: re_finders.address_ok
        import re_finders
        out = [c for c in out if re_finders.address_ok(c.get("value"))]
    return dedupe(out)[:k_max]


_RE_CARD_KINDS = ("price", "address", "beds", "baths", "area")


def _re_rent_on():
    """RE_RENT=1 on real-estate pages only (and where no page type is named: row builds, tests)."""
    if os.environ.get("RE_RENT", "0") != "1":
        return False
    import candidates
    return candidates._PAGE_TYPE[0] in (None, "real_estate_listing")


def _re_switch_on(name):
    """A real-estate switch (RE_PRICE_STRICT, RE_LANG) is on, on real-estate pages only (and where no page type is
    named: row builds, tests)."""
    if os.environ.get(name, "0") != "1":
        return False
    import candidates
    return candidates._PAGE_TYPE[0] in (None, "real_estate_listing")


def _re_lang_words(kind):
    """RE_LANG=1 (16 Dec 2026, off by default): the words of beds, baths and area in other languages (re_finders)."""
    if kind not in ("beds", "baths", "area") or not _re_switch_on("RE_LANG"):
        return []
    import re_finders
    return re_finders.ML_KEYWORDS.get(kind, [])


_MD_MARK = re.compile(r"^[\s>#*\-+|]+|[*_`|]+|\[([^\]]*)\]\([^)]*\)")


def markdown_lines(page):
    if getattr(page, "_md_lines", None) is None:
        from markdownify import markdownify
        from lxml import html as LH
        body = page.doc.find("body")
        raw = LH.tostring(body if body is not None else page.doc, encoding="unicode")
        md = markdownify(raw, strip=["script", "style", "img"])
        lines = []
        for ln in md.splitlines():
            h = re.match(r"^\s*(#{1,6})\s", ln)
            t = clean_ws(_MD_MARK.sub(lambda m: m.group(1) or " ", ln))
            if t:
                lines.append((t, f"h{len(h.group(1))}" if h else ""))
        page._md_lines = lines
    return page._md_lines


def markdown_candidates(page, f):
    kind = f["kind"]
    lines = markdown_lines(page)
    n = max(len(lines), 1)
    scored = []
    for i, (t, tag) in enumerate(lines):
        if len(t) > MAXLEN:
            continue
        v = _value(kind, t)
        if v is None:
            continue
        prev = lines[i - 1][0] if i else ""
        ctx = (prev[:60] + " / " + t[:60]).strip(" /")
        scored.append((_score(kind, (prev + " " + t).lower(), tag, i / n),
                       {"value": v, "context": ctx}))
    scored.sort(key=lambda x: -x[0])
    return dedupe([c for _, c in scored])[:K]


def apply(page, f, finder_cands):
    if f["kind"] in ("image", "text") or f["name"] == "original_price":
        return finder_cands  # dedicated finders (product_finders.py); generic element text is not a photo or a description
    if MODE == "elements":
        return element_candidates(page, f, finder_cands)
    if MODE == "markdown":
        return markdown_candidates(page, f)
    return finder_cands
