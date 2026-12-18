# -*- coding: utf-8 -*-
"""Rules for the product-page fields sku, review_count and rating that run after the two readers were reconciled.

Entry point: apply(page, url, data, source, alone, only=None) -> {field: (new_value, source_tag)}
  page   candidates.Page(raw_html, url)
  data   the reconciled answer (field -> value), source: field -> source tag ("laya:0.93", "structured:0.95", "agree:0.97")
  alone  the model's own picks (the model-alone answer); in model-alone mode pass the same answer
  only   optional set of sub-rule names (see RULES)

Everything a rule reads comes from view_of(page): the visible text, the title, what the page's own data names for the
three fields. A view is a plain dict, so it can be cached; apply_view(view, ...) is the same call on a cached view.
No rule is keyed to a site, a URL or one platform's class names: they use token shape, label wording lists in many
languages, and number logic.

Sub-rules, in the order they run (RULES); measured by measure.py on the stored answers (26 Nov 2026):
  sku_piece         the value holds a code a second reader confirms (the page's own data, or a code label): that code
  sku_tidy          a label, bracket or repeat left in the value ('(SKU): X', '197734)', 'Referentie 386', 'A1 A1')
  sku_words         words in front of / behind the code that are not words of the product's name
  sku_not_code      the value is a label or plain words while the page's own data names a printed code
  sku_markup_labelled  (round 2) the readers disagree and the data's code is printed next to a shop-code label: that code
  sku_label_shop    several codes printed: the first one next to a shop-code label replaces an EAN, id or stray number
                    (round 2: also a pick that is that code with a part joined on, or only a part of it)
  sku_label_model   no shop-code label: a model-labelled code replaces a pick nothing confirms (round 2: or a later one)
  sku_label_generic (round 2) no known shop label: a label read by its word roots replaces a barcode or the same code + part
  sku_label_fill    nothing came back: the best labelled code (shop, model, generic, barcode, id)
  rev_fill_printed  (round 2) empty count, one count printed on the page, in the block under the product's heading
  rating_percent    the page's own data rates on 0-100: /20
  rating_range      the model's rating is above 5, the page's own data says 0-5
  rev_shop_wide     the count / rating is the shop's own (Organization, Store) rating: dropped
  rev_total         the model took one histogram row; the page prints a larger total twice
  rev_zero_fill     empty count, the page says zero reviews (wider wording than the engine's zero_reviews)
  rev_zero_over     a count above zero that the page prints nowhere next to a review word, and the page says zero
  rating_no_reviews OPT-IN: zero reviews and a model rating: dropped

Two finders here are not rules: they find options for the model (ai/engine.py live_options, LIVE_OPTS) and change no answer.
  labelled_codes(text)            codes printed next to a code label                          (LIVE_OPTS "codes")
  data_codes(html, url, names)    the product's code in the shop's embedded product data      (LIVE_OPTS "datacodes")
"""
import html as _html
import json
import re

TEXT_LIMIT = 120000
REVIEW_TEXT = 60000   # the engine's zero_reviews reads this much of the page

# ------------------------------------------------------------------------------------------------------------- view

_CODE_PROPS = ("sku", "mpn", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "productID", "isbn", "model", "identifier")
_SHOP_TYPES = {"Organization", "LocalBusiness", "Store", "OnlineStore", "WebSite", "Corporation", "Brand", "OnlineBusiness",
               "AutoPartsStore", "ClothingStore", "ElectronicsStore", "FurnitureStore", "HardwareStore", "HomeGoodsStore",
               "JewelryStore", "PetStore", "ShoeStore", "SportingGoodsStore", "ToyStore", "Pharmacy", "BookStore"}


def _walk(node, owner_type, codes, aggs, depth=0):
    if depth > 7:
        return
    if isinstance(node, list):
        for x in node[:40]:
            _walk(x, owner_type, codes, aggs, depth + 1)
        return
    if not isinstance(node, dict):
        return
    t = node.get("@type", owner_type)
    t = t[0] if isinstance(t, list) and t else t
    t = t if isinstance(t, str) else owner_type
    for k, v in node.items():
        if k in _CODE_PROPS and isinstance(v, (str, int, float)) and str(v).strip():
            codes.append(["ld", str(t), k, str(v).strip()[:120]])
        elif k == "aggregateRating" and isinstance(v, dict):
            aggs.append({"type": str(t), "rv": v.get("ratingValue"), "rc": v.get("reviewCount"), "rtc": v.get("ratingCount"),
                         "best": v.get("bestRating"), "name": str(node.get("name") or "")[:80]})
        if isinstance(v, (dict, list)) and k not in ("review", "reviews", "isRelatedTo", "isSimilarTo", "@graph"):
            _walk(v, t, codes, aggs, depth + 1)


def view_of(page, url=""):
    """Everything the rules read from a page, as a plain dict."""
    from candidates import structured, clean_ws
    from fields import FIELDS
    fdefs = {f["name"]: f for f in FIELDS["ecommerce_product"]}
    mk = {}
    for n in ("sku", "rating", "review_count"):
        try:
            v, loc = structured(page, fdefs[n])
        except Exception:  # noqa: BLE001
            v, loc = None, None
        mk[n] = [v, loc]
    codes, aggs = [], []
    for node in getattr(page, "ld", []) or []:
        if isinstance(node, dict):
            _walk(node, "", codes, aggs)
    props = getattr(page, "itemprops", {}) or {}
    for prop in _CODE_PROPS:
        for el in props.get(prop, [])[:8]:
            val = el.get("content") or clean_ws(el.text_content())
            if val:
                codes.append(["itemprop", "", prop, str(val).strip()[:120]])
    for el in props.get("aggregateRating", [])[:12]:
        owner = el.xpath("ancestor::*[@itemscope][1]")
        otype = (owner[0].get("itemtype") or "").rstrip("/").split("/")[-1] if owner else ""
        got = {}
        for p in ("ratingValue", "reviewCount", "ratingCount", "bestRating"):
            sub = el.xpath(f".//*[@itemprop='{p}']")
            if sub:
                got[p] = sub[0].get("content") or clean_ws(sub[0].text_content())
        aggs.append({"type": otype, "rv": got.get("ratingValue"), "rc": got.get("reviewCount"), "rtc": got.get("ratingCount"),
                     "best": got.get("bestRating"), "name": "", "micro": True})
    best = [el.get("content") or clean_ws(el.text_content()) for el in props.get("bestRating", [])[:4]]
    h1 = page.doc.xpath("//h1")
    return {"url": url, "text": page.text(TEXT_LIMIT), "title_tag": page.title_tag or "",
            "h1": clean_ws(h1[0].text_content())[:300] if h1 else "", "mk": mk, "codes": codes, "aggs": aggs, "best": best,
            "n_rating_props": len(props.get("ratingValue", []))}


# ------------------------------------------------------------------------------------------------------- code shapes

def _sq(s):
    """Codes compared the way the scorer does: spaces, dashes, dots and underscores do not count."""
    return re.sub(r"[\s\-_.]", "", str(s if s is not None else "")).lower()


def _codeish(tok):
    """A token that looks like a code: it has a digit, or it is two or more upper-case letters ("DLDD", "MU", "МВ")."""
    t = tok.strip("()[]{}.,;:\"'«»")
    if not t:
        return False
    if any(ch.isdigit() for ch in t):
        return True
    letters = [ch for ch in t if ch.isalpha()]
    return len(letters) >= 2 and all(ch.isupper() for ch in letters)


def _plain(tok):
    """A natural-language word: letters, no digit, not all upper-case."""
    return any(ch.isalpha() for ch in tok) and not _codeish(tok)


def _strong(s):
    """A code that stands on its own: letters and digits together, or four or more digits."""
    q = _sq(s)
    digits = sum(ch.isdigit() for ch in q)
    return digits >= 4 or (digits >= 1 and any(ch.isalpha() for ch in q) and len(q) >= 4)


def _caseless(ch):
    return ch.isalpha() and not ch.isupper() and not ch.islower()


_OPEN, _CLOSE = {"(": ")", "[": "]", "{": "}"}, {")": "(", "]": "[", "}": "{"}
_EDGE = " \t:：#.,;|/\\-–—•·*«»„“”"   # round 3: quotes around a printed code ('Код товару «2225с»')
_ASCII_RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-_/.+]*")


def _edges(s):
    for _ in range(3):
        s = s.strip(_EDGE)
        if s[:1] in _OPEN and s.count(s[0]) > s.count(_OPEN[s[0]]):
            s = s[1:]
        elif s[-1:] in _CLOSE and s.count(s[-1]) > s.count(_CLOSE[s[-1]]):
            s = s[:-1]
        elif len(s) > 2 and s[0] in _OPEN and s[-1] == _OPEN[s[0]] and s.count(s[0]) == 1 and re.search(r"\d", s):
            s = s[1:-1]
        else:
            break
    return s.strip(_EDGE)


# ------------------------------------------------------------------------------------------------ code label wording

_L = r"(?<![^\W\d_])"   # no letter right before
_R = r"(?![^\W\d_])"    # no letter right after

# shop / article codes: the label names the seller's own code for the product
_SHOP = [
    r"s\.?k\.?u\.?", r"art(?:ikel|icle|ículo|iculo|icolo|igo|ikl|ikal|ykuł|ikkel)?\.?[\s\-]*(?:nr|no|n°|nº|num(?:ber|mer)?|nummer|numéro|número|numero)\.?",
    r"artikelnummer", r"artikelnr\.?", r"artikkelnummer", r"artikkelnr\.?", r"artikuls", r"artikul", r"артикул", r"арт\.",
    r"item\s*(?:no\.?|nr\.?|number|code|#)", r"product\s*(?:code|no\.?|nr\.?|number|#|sku)", r"produkt[\s\-]*(?:nr\.?|nummer|code|kode|kod)",
    r"produktnummer", r"produktnr\.?", r"k[oó]d\s*(?:produktu|tovaru|towaru|zboží|výrobku|proizvoda|artikla|izdelka|produkta)",
    r"katalogov[éý]\s*číslo", r"číslo\s*(?:zboží|produktu|výrobku|artiklu|položky)", r"skladov[éý]\s*(?:číslo|kód)",
    r"objednací\s*(?:číslo|kód)", r"náš\s*kód", r"[šs]ifra(?:\s*(?:artikla|proizvoda|izdelka|artikala))?", r"koda\s*izdelka",
    r"kataloški\s*broj", r"cikkszám", r"cikksz\.", r"termékkód", r"r[eé]f[eé]rence", r"referencia", r"referência", r"referentie",
    r"referin[tț][aă]", r"referenca", r"riferimento", r"referenz", r"referans",
    r"c[oó]digo\s*(?:de[l]?\s*|do\s*)?(?:producto|produto|artículo|articulo|artigo)", r"cod\s*produs", r"codice\s*(?:articolo|prodotto)",
    r"code\s*(?:article|produit|artikel)", r"n[uú]mero\s*de\s*(?:produto|producto|artículo|artigo|referencia)",
    r"κωδικός(?:\s*(?:προϊόντος|είδους))?", r"κωδ\.", r"код\s*(?:товара|товару|продукта|на\s*продукта|изделия)",
    r"каталож(?:ен|ный)\s*номер", r"номер\s*(?:товара|артикула)", r"шифра", r"prekės\s*kodas", r"preces\s*kods", r"toote\s*kood",
    r"tootekood", r"tuotekoodi", r"tuotetunnus", r"tuotenumero", r"tuotenro\.?", r"varenummer", r"varenr\.?", r"varunummer", r"varunr\.?",
    r"best(?:ell|el)[\s\-]*(?:nr\.?|nummer)", r"stok\s*kodu", r"ürün\s*(?:kodu|no)", r"indeks\s*katalogowy",
    r"nr\s*(?:produktu|katalogowy|kat\.|artykułu)", r"numer\s*(?:produktu|katalogowy|artykułu)",
    r'מק"ט', r"מק״ט", r"מקט", r"דאנאקוד", r"رمز\s*المنتج", r"رقم\s*(?:المنتج|القطعة|الصنف)", r"كود\s*المنتج", r"الصنف",
    r"شناسه\s*(?:محصول|کالا)", r"کد\s*(?:محصول|کالا)", r"商品コード", r"商品番号", r"品番", r"商品貨號", r"貨號", r"货号", r"商品編號",
    r"商品编号", r"產品編號", r"产品编号", r"書碼", r"品號", r"รหัสสินค้า", r"mã\s*(?:sản\s*phẩm|sp|hàng)", r"상품\s*코드", r"상품\s*번호", r"품번",
    r"catalog(?:ue)?\s*(?:no\.?|number|#)", r"stock\s*(?:no\.?|number|code|#)", r"order\s*(?:no\.?|number|code)",
]
# the same, but words that also mean other things ("code", "kod pocztowy", "ref"): only at the start of a line
_SHOP_START = [r"ref\.?", r"réf\.?", r"k[oó]d", r"c[oó]digo", r"c[oó]d\.?", r"codice", r"code", r"код", r"kodas", r"kods", r"kood", r"koda",
               r"indeks", r"symbol", r"կոդ", r"კოდი", r"编号", r"編號", r"арт"]
_MODEL = [r"model(?:\s*(?:no\.?|number|nr\.?|#|code))?", r"modelo", r"modell(?:nummer|nr\.?)?", r"modèle", r"modello", r"модель", r"модел",
          r"модификация", r"მოდელი", r"型号", r"型號", r"型番", r"mpn", r"manufacturer\s*(?:part\s*)?(?:no\.?|number|code|sku)",
          r"part\s*(?:no\.?|number|#)", r"item\s*model\s*(?:no\.?|number)", r"style\s*(?:#|no\.?|number|code)",
          r"mfr?\.?\s*(?:part\s*)?(?:no\.?|number|#)", r"hersteller[\s\-]*(?:nr\.?|nummer|artikelnummer)", r"herstellernummer",
          r"codice\s*(?:articolo\s*)?produttore", r"referencia\s*(?:del\s*)?fabricante", r"код\s*производителя", r"kod\s*producenta",
          r"kód\s*výrobce"]
_BARCODE = [r"ean(?:[\s\-]?(?:13|8))?(?:[\s\-]?(?:k[oó]d|code|codice|código))?", r"gtin(?:[\s\-]?(?:8|12|13|14))?", r"upc(?:[\s\-]?a)?",
            r"isbn(?:[\s\-]?1[03])?", r"barcode", r"bar\s*code", r"čárový\s*kód", r"čiarový\s*kód", r"vonalkód", r"штрих[\s\-]?код", r"баркод",
            r"barkod", r"jan(?:コード)?", r"strichcode", r"streepjescode", r"code[\s\-]barres?", r"codice\s*a\s*barre", r"c[oó]digo\s*de\s*barras",
            r"kod\s*kreskowy", r"viivakoodi", r"streckkod", r"stregkode", r"k[oó]d\s*ean"]
_ID = [r"(?:product|produkt|item|artikel|article|produit|producto|produto)[\s\-]*id", r"id\s*(?:товара|produktu|proizvoda|продукта)", r"id", r"ид"]

KINDS = ("shop", "model", "barcode", "id")
_LABELS = [("barcode", _BARCODE, False), ("model", _MODEL, False), ("id", _ID[:2], False), ("shop", _SHOP, False),
           ("shop", _SHOP_START, True), ("id", _ID[2:], True)]
_LABEL_RX = [(kind, re.compile(rf"{_L}(?:{'|'.join(alts)}){_R}", re.I), start_only) for kind, alts, start_only in _LABELS]
_ALL_LABELS = "|".join(_SHOP + _MODEL + _BARCODE + _ID + _SHOP_START)
_ANY_LABEL = re.compile(rf"{_L}(?:{'|'.join(_SHOP + _MODEL + _BARCODE + _ID[:2])}){_R}\s*(?:\([^)\n]{{1,14}}\))?\s*[:：#№]", re.I)
_IS_LABEL = re.compile(rf"[\s\W_]{{0,3}}(?:{_ALL_LABELS})\s*(?:\([^)\n]{{1,14}}\))?[\s:：#№.]*", re.I)
_LEAD_LABEL = re.compile(rf"^[\s\W_]{{0,3}}(?:{_ALL_LABELS}){_R}\s*(?:\([^)\n]{{1,14}}\))?[\s:：#№.\-]*\s+(?=\S)", re.I)
_LEAD = re.compile(r"^[\s\W_]{0,4}$")
_AFTER = re.compile(r"\s*(?:\(([^)\n]{1,14})\))?\s*([:：#№]?)\s*")


def is_label(v):
    """The value is a code label and nothing else ('Reference', 'SKU:', 'Артикул:')."""
    return isinstance(v, str) and bool(v.strip()) and _IS_LABEL.fullmatch(v.strip()) is not None


def tidy(v, colon=True):
    """The code inside a returned value that still carries its label or page punctuation:
    '(SKU): Allegan Fog' -> 'Allegan Fog' (text before a colon that has no digit is a label), '197734)' -> '197734',
    'Referentie 386' / 'Indeks MW900' / 'Artikuls DLDD' -> the code (a known code label in front of it),
    'MO20A3B MO20A3B' and 'C1-A01 Na stanju ... C1-A01' -> the code once, 'KT-119個' -> 'KT-119'."""
    if not isinstance(v, str):
        return v
    s = _edges(re.sub(r"\s+", " ", v).strip())
    for _ in range(2 if colon else 0):
        m = re.match(r"^([^:：]{1,40})[:：]\s*(\S.*)$", s)
        if not m or re.search(r"\d", m.group(1)):
            break
        s = _edges(m.group(2))
    for _ in range(2):
        m = _LEAD_LABEL.match(s)
        if not m or not any(_codeish(t) for t in s[m.end():].split()):
            break
        s = _edges(s[m.end():])
    toks = s.split()
    if len(toks) >= 2 and _codeish(toks[0]) and _sq(toks[0]) == _sq(toks[-1]) and (len(toks) == 2 or any(_plain(t) for t in toks[1:-1])):
        s = _edges(toks[0])
    if s and " " not in s and not s.isascii():
        runs = _ASCII_RUN.findall(s)
        rest = _ASCII_RUN.sub("", s)
        if len(runs) == 1 and re.search(r"\d", runs[0]) and rest and all(_caseless(ch) for ch in rest):
            s = runs[0]
    return s or v


def _words(s):
    return {w for w in re.split(r"[\W_]+", str(s or "").lower()) if w}


def strip_words(v, leading=True, keep=frozenset()):
    """Words around a code are not part of it: 'Black p10000998-A01-001' -> 'p10000998-A01-001', 'RCL2502510B Cargando
    comentarios' -> 'RCL2502510B'. Only words of two letters or more go ('12611 с' keeps its suffix), never a word of
    the product's own name (`keep`: 'CASTLE 1 LD champagne', 'BB-25 cm'), and only when what is left is a code that
    stands on its own ('3 panels Aluminium Bifold Doors' stays whole)."""
    if not isinstance(v, str):
        return v
    toks = v.split()
    if len(toks) < 2 or not any(_codeish(t) for t in toks):
        return v
    word = lambda t: _plain(t) and sum(ch.isalpha() for ch in t) >= 2 and not (_words(t) & keep)  # noqa: E731
    i, j = 0, len(toks)
    while leading and i < j and word(toks[i]):
        i += 1
    while j > i and word(toks[j - 1]):
        j -= 1
    core = _edges(" ".join(toks[i:j]))
    return core if core and _strong(core) else v


def _printed(code, text):
    """The code stands in the visible text as a whole token."""
    c = str(code or "").strip()
    if len(c) < 2:
        return False
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(c)}(?![A-Za-z0-9])", text, re.I) is not None


def _piece(whole, part):
    """`part` stands inside `whole` as whole words (bounded by spaces, not by a dash: 'ABC-123' is not a piece of
    'ABC-123-XL'), and `whole` has more than that."""
    w = [t.strip("()[]{}:：,;#\"'") for t in str(whole).split()]
    p = [t.strip("()[]{}:：,;#\"'") for t in str(part).split()]
    w, p = [t.lower() for t in w if t], [t.lower() for t in p if t]
    if not p or len(p) >= len(w):
        return False
    return any(w[i:i + len(p)] == p for i in range(len(w) - len(p) + 1))


# ------------------------------------------------------------------------------------------- labelled codes in text

_AMOUNT = re.compile(r"[$€£¥₺₹₽₫₩₪]|^[\d.,/]+\s+[^\W\d_]{2,}\.?$")   # '9,890 MKD', '1/2 Inch', '25 cm': a price or a measure


def _code_value(raw, colon):
    """The code at the start of the text after a label, or None. Returns (value, weak): weak = it has no digit, so it
    is only usable when a second reader repeats it ('Kód: IBOGGRAA' can be a bank code, 'CÓDIGO PROMOCIONAL' a coupon)."""
    s = raw.strip()
    m = _ANY_LABEL.search(s)
    if m and m.start() > 0:
        s = s[:m.start()]
    s = re.split(r"\s[|•·]\s|;|\s{2,}", s)[0].strip()
    inner = re.search(r"\s+([^\s:：]{2,})[:：](?:\s+|$)", s)
    if inner:   # 'X1 Categories: Audio' ends at the next field; 'APLIQUE GU10 COD: PW1181' holds its own label: the code follows it
        s = s[inner.end():].strip() if is_label(inner.group(1)) and s[inner.end():].strip() else s[:inner.start()].strip()
        colon = True if is_label(inner.group(1)) else colon
    if not s:
        return None, False
    if not colon:   # round 3: the label goes on for one more word before its colon ('Cod articol:WR65767', 'Cod intern: X')
        more = re.match(r"^([^\W\d_]{2,20})[:：]\s*(\S.*)$", s)
        if more and not _GEN_NOT.match(more.group(1).lower()):
            s, colon = more.group(2).strip(), True
    if not colon and not _codeish(s.split()[0]):
        return None, False   # "Kod pocztowy 00-001", "Κωδικός Τράπεζας (BIC) : X": no colon, so the code must follow at once
    for cand in (s, s.split(", ")[0]):   # the whole rest of the line; else its part before the first comma ('50, Фреон R22, , $87.00, ...')
        v = tidy(cand, colon=False)   # 'Код: 1150л - 8 бар' keeps its last word
        if v and len(v) <= 40 and len(v.split()) <= 5 and any(ch.isalnum() for ch in v) and not _AMOUNT.search(v) and not is_label(v):
            return v, not re.search(r"\d", v)
    return None, False


def labelled_codes(text, limit=40):
    """Codes printed next to a code label, in page order: [{"kind", "label", "value", "line", "weak"}].
    'Art. nr:7702', 'Kód produktu: 733237', 'Referentie' + next line '386', '●商品貨號：G2040072'.
    A label word that also means other things ('Code', 'Kod', 'Ref') counts only at the start of a line; without a
    colon the code must follow the label at once; a price, a measure or another label after it is not a code."""
    out, seen = [], set()
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        if len(ln) > 400 or not ln.strip():
            continue
        for kind, rx, start_only in _LABEL_RX:
            for m in rx.finditer(ln):
                at_start = bool(_LEAD.match(ln[:m.start()]))
                if start_only and not at_start:
                    continue
                a = _AFTER.match(ln, m.end())
                colon = bool(a.group(2))
                if not at_start and not colon:
                    continue
                rest = ln[a.end():]
                if a.end() == m.end() and rest[:1].isalnum():
                    continue   # the label runs on into another word
                value, weak, line = None, False, i
                if rest.strip() and not is_label(rest):
                    value, weak = _code_value(rest, colon)
                elif at_start or colon:
                    nxt = next((k for k in range(i + 1, min(i + 4, len(lines))) if any(ch.isalnum() for ch in lines[k])), None)
                    if nxt is not None and len(lines[nxt]) <= 60 and not any(r.match(lines[nxt].strip()) for _, r, _ in _LABEL_RX):
                        value, weak = _code_value(lines[nxt], True)
                        line = nxt
                if not value:
                    continue
                if kind == "barcode" and not re.fullmatch(r"[\d\-\s]{8,20}[\dXx]?", value):
                    continue
                key = (kind, _sq(value))
                if key in seen:
                    continue
                seen.add(key)
                out.append({"kind": kind, "label": m.group(0), "value": value, "line": line, "weak": weak})
                if len(out) >= limit:
                    return out
        if out and out[-1]["line"] in (i, i + 1, i + 2, i + 3):
            continue   # a known label already read this line
        if not _GEN_STEM.search(ln):
            continue   # speed: no stem of a code or number word in the line, so _generic_label cannot say yes
        g = _GEN_LINE.match(ln)   # a label this list does not know, read by its word roots ("Numer da l'artitgel", "Aerosus Codice")
        if not g or not _generic_label(g.group(1)):
            continue
        val, line = g.group(2), i
        if not (val or "").strip():
            nxt = next((k for k in range(i + 1, min(i + 3, len(lines))) if any(ch.isalnum() for ch in lines[k])), None)
            val, line = (lines[nxt], nxt) if nxt is not None and len(lines[nxt]) <= 40 else (None, i)
        value, weak = _code_value(val, True) if val else (None, False)
        if (value and not weak and _strong(value) and len(value) <= 40 and len(value.split()) <= 3 and not any(_sq(o["value"]) == _sq(value) for o in out)
                and not (sum(ch.isdigit() for ch in value) >= 9 and (" " in value or value.startswith("+")))):
            seen.add(("generic", _sq(value)))
            out.append({"kind": "generic", "label": g.group(1).strip(), "value": value, "line": line, "weak": False})
    return out


# a code label read by word roots instead of a fixed list: a code word (cod*, kod*, код, šifra, sku, artik*, ...nummer,
# ...code) or a number word together with an item word; never a postcode, coupon, order, phone, tax, colour, size ...
_GEN_LINE = re.compile(r"^[\s\W_]{0,3}([^:：\d\n]{2,40}?)\s*(?:[:：]\s*(\S.*)?)?$")
_GEN_CODE = re.compile(r"(?:cod(?:e|ice|igo|i|ul|es)?|c[oó]d|k[oó]d\w{0,3}|код\w{0,2}|[šs]ifr\w{0,2}|sku|artik\w{1,4}|артикул\w{0,2}|"
                       r"\w{3,}(?:nummer|number|kood|koodi|code|kode|szám))", re.I)
_GEN_NUM = re.compile(r"(?:num[eé]r\w{0,2}|n[uú]mero|nummer|number|номер\w{0,2}|číslo|broj|nr|n°|№)", re.I)
# every word _GEN_CODE or _GEN_NUM accepts contains one of these stems (a cheap test before the per-word work)
_GEN_STEM = re.compile(r"cod|cód|kod|kód|код|ifr|sku|artik|артикул|nummer|number|kood|kode|szám|n[uú]m[eé]r|номер|číslo|broj|nr|n°|№", re.I)
_GEN_ITEM = re.compile(r"(?:art\w{2,}|prod\w+|item|tovar\w*|товар\w*|katalog\w*|catalog\w*|model\w*|part|teil\w*)", re.I)
_GEN_NOT = re.compile(
    r"(?:post|zip|plz|pocz|pošt|почт|пошт|irány|promo|промо|kup[oó]n|купон|coupon|cup[oó]n|gutsch|rabat|discount|descuent|scont|réduc|reduc|"
    r"slev|zľav|скидк|знижк|voucher|gift|cadeau|regal|track|order|pedido|bestell|zamówi|objedn|command|ordin|rendel|заказ|замов|invoice|"
    r"faktur|rechnung|kunde|custom|client|klient|tel|тел|phone|fax|mobil|vat|tax|steuer|nip|regon|iban|bic|swift|bank|banc|банк|konto|"
    r"account|captcha|secur|sicher|verif|activ|aktiv|licen|lizen|pag|page|seite|stron|stran|color|colour|farb|kolor|couleur|barv|цвет|колір|"
    r"size|größe|rozmiar|taille|talla|taglia|qr|bar|ean|gtin|upc|isbn|issn|country|land|pays|paese|país|area|área|taric|zoll|douan|fiscal|"
    r"tribut|access|accès|zugang|pin|otp|sms|referral|affiliat|partner|store|shop|magazin|filial|lager|warehouse|sklad|склад|of$|"
    r"nuolaid|akci|акци|korting|zniżk|znizk|alennus|indirim|kedvezm|offer|ofert|offre|angebot|aktion|sale|deal|bonus|su$|with$|mit$|avec$|con$|"
    r"seri|regist|handelsreg|haus|mitglied|auftrag|sendung|länd|pass|gewinn)", re.I)


def _generic_label(s):
    words = [w for w in re.split(r"[\s/.'’\-()]+", str(s or "").strip().lower()) if w]
    if not 1 <= len(words) <= 4 or any(_GEN_NOT.match(w) for w in words):
        return False
    return any(_GEN_CODE.fullmatch(w) for w in words) or (any(_GEN_NUM.fullmatch(w) for w in words) and any(_GEN_ITEM.fullmatch(w) for w in words))


# ---------------------------------------------------------------------------------- codes in the shop's product data

# A shop's page carries its product as data for its own scripts: Shopify's variant list ({"id": 1, "title": "Small",
# "sku": "BOX-SBA"}), WooCommerce's variations in an attribute (data-product_variations="[{&quot;sku&quot;: ...}]"), a
# tag manager's item, the state of a single-page shop. data_codes() reads the "sku" keys of that JSON. It is an option
# finder (LIVE_OPTS "datacodes"): what it returns is offered to the model, it decides nothing.
_DATA_SKU = ("sku", "SKU", "Sku")
_DATA_LD = re.compile(r"<script\b[^>]*\bld\+json[^>]*>.*?</script\s*>", re.I | re.S)   # the page's markup: read elsewhere
_DATA_KEY = re.compile(r'"(?:sku|SKU|Sku)"\s*:')                                      # {"sku": "A1"}
_DATA_KEY_ESC = re.compile(r'\\"(?:sku|SKU|Sku)\\"\s*:')                              # the same inside a script string
_DATA_KEY_ENT = re.compile(r"(?i:&(?:quot|#0*34|#x0*22);)(?:sku|SKU|Sku)(?i:&(?:quot|#0*34|#x0*22);)")   # ... inside an attribute
_DATA_KEYNAME = re.compile(r'"((?:[^"\\]|\\.){1,60})"\s*:\s*$')
_DATA_MAX = 4_000_000     # the longest JSON value read, in characters
_DATA_TRIES = 500         # JSON decodes spent on one page
_JSON = json.JSONDecoder()
# keys that name a product or give its address, compared without case, "_" and "-"
_DATA_NAME_KEYS = {"name", "title", "itemname", "productname", "producttitle", "displayname", "fullname"}
_DATA_URL_KEYS = {"url", "handle", "slug", "urlkey", "permalink", "link", "href", "producturl", "canonicalurl"}
_DATA_ID_KEYS = ("id", "variantid", "variationid")
_DATA_PRODUCT_KEYS = {"product", "item", "parent"}   # a variant's own product, inside it ("productVariant": {"product": {...}})
_DATA_PLAIN_PATHS = {"index", "product", "products", "item", "items", "shop", "store", "detail", "details", "view", "default"}
# keys that hold other products inside a product's data: never the page's own variants
_DATA_RELATED = re.compile(r"relat|upsell|up_?sell|cross|recommend|similar|accessor|bundle|recent|compare|wish|cart|basket|suggest|"
                           r"featured|also_?(?:bought|like|view)|bought|complement|alternat|substitut|bestsell|popular|trending|search|"
                           r"collection", re.I)
_DATA_PLACEHOLDER = {"", "na", "null", "none", "nil", "undefined", "nan", "false", "true", "tbd", "tba", "sku", "string", "text",
                     "default", "notset", "notavailable", "unknown", "nosku"}
_DATA_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
# where a page says which variant is chosen: an address parameter, the cart form's fields, a "selected variant" key
_DATA_ADDR_KEYS = {"variant", "variantid", "variation", "variationid"}
_DATA_INPUT = re.compile(r"<input\b[^>]*>", re.I)
_DATA_INPUT_ID = re.compile(r"""(?<![\w\-])name\s*=\s*["']?(?:id|variant|variant_id|variation_id|variantId|variationId)["'\s>/]""", re.I)
_DATA_OPTION = re.compile(r"<option\b[^>]*>", re.I)
_DATA_SELECT = re.compile(r"<select\b([^>]*)>(.*?)</select\s*>", re.I | re.S)
_DATA_NAME = re.compile(r"""(?<![\w\-])name\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_DATA_VALUE = re.compile(r"""(?<![\w\-])value\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_DATA_ON = re.compile(r"\b(?:selected|checked)\b", re.I)
_DATA_CHOSEN_KEY = re.compile(r'"(?:(?:selected|current|active|default|initial|chosen)[_\-]?(?:variant|variation)[_\-]?(?:id)?|'
                              r'(?:variant|variation)[_\-]?(?:id)?[_\-]?(?:selected|current))"\s*:\s*"?([\w\-:/.]{1,80})', re.I)
_DATA_ORDER = {"selected": 0, "product": 1, "only": 2, "same": 2}


def _dflat(s):
    """Letters and digits only, caseless: how the engine compares one option's value with another's."""
    return re.sub(r"[\W_]+", "", str(s if s is not None else "")).casefold()


def _tag_attr(rx, tag):
    m = rx.search(tag)
    return _html.unescape(next(x for x in m.groups() if x is not None)) if m else None


def _json_at(text, q):
    """The JSON value that starts at text[q]: (value, end) or None. It is decoded on a slice that grows: a failed
    decode counts the lines of everything it was handed, so a miss on a 1 MB page must not be handed the page."""
    n, win = len(text), 4096
    while True:
        part = text[q:q + win]
        try:
            v, end = _JSON.raw_decode(part)
            return v, q + end
        except json.JSONDecodeError as e:
            if q + win >= n or win >= _DATA_MAX or not (e.pos >= len(part) - 8 or e.msg.startswith("Unterminated")):
                return None
            win *= 8
        except Exception:  # noqa: BLE001  a value nested too deep
            return None


_JSON_FIRST = {"{": '"}', "[": '{["-0123456789tfn]'}   # what can follow the opening bracket of a JSON object / list


def _json_around(text, p, opener, end, budget, tries):
    """The nearest JSON object ("{") or list ("[") that starts before text[p] and reaches `end`: (value, start, stop).
    None: there is none. False: the search was given up (out of tries), so there may be one.
    A bracket that cannot open JSON (script code, or the escaped JSON inside a long text value: {\\"type\\": ...) costs
    no try: a product's record often has such a text right before its "sku" key."""
    q, skipped, n = p, 0, len(text)
    while tries > 0 and skipped < 5000:
        q = text.rfind(opener, 0, q)
        if q < 0:
            return None
        j = q + 1
        while j < n and text[j] in " \t\r\n":
            j += 1
        if j >= n or text[j] not in _JSON_FIRST[opener]:
            skipped += 1
            continue
        if budget[0] <= 0:
            return False
        budget[0] -= 1
        tries -= 1
        got = _json_at(text, q)
        if got is not None and got[1] >= end:
            return got[0], q, got[1]
    return False


def _before(text, a):
    """Index of the last character before text[a] that is not white space (-1: none)."""
    i = a - 1
    while i >= 0 and text[i] in " \t\r\n":
        i -= 1
    return i


def _data_islands(text, budget, out):
    """Every JSON value of `text` that holds a "sku" key, read where it stands (script code may stand around it): the
    object with the key, then the list that object is a member of, then the object that holds that list.
    out gets [value, the key the value sits under, the gap to the value before it in this text, cut short?]."""
    done, last_end = 0, None
    for m in _DATA_KEY.finditer(text):
        p = m.start()
        if p < done:
            continue
        if budget[0] <= 0 or len(out) >= 80:
            budget[0] = 0   # not all of the page's data was read
            return
        got = _json_around(text, p, "{", p + 1, budget, 40)
        if not got:
            continue
        top, a, b = got
        first, cut = a, False
        for _ in range(2):
            i = _before(text, a)
            pc = text[i] if i >= 0 else ""
            nxt = None
            if pc == "[":
                budget[0] -= 1
                g = _json_at(text, i)
                nxt = (g[0], i, g[1]) if g is not None and g[1] >= b else None
            elif pc == ",":
                j = _before(text, i)
                if j >= 0 and text[j] in "}]":
                    nxt = _json_around(text, a, "[", b, budget, 30)
            elif pc == ":" and _DATA_KEYNAME.search(text[max(0, i - 80):i + 1]):
                nxt = _json_around(text, a, "{", b, budget, 80)
            if not nxt:
                cut = nxt is False
                break
            top, a, b = nxt
        i = _before(text, a)
        km = _DATA_KEYNAME.search(text[max(0, i - 80):i + 1]) if i >= 0 and text[i] == ":" else None
        out.append([top, km.group(1) if km else "", (first - last_end) if last_end is not None and a == first else None, cut])
        done, last_end = b, b


def _quote_end(text, i, step):
    """From text[i], the next (step 1) or the previous (step -1) double quote that no backslash escapes; -1: none."""
    while True:
        i = text.find('"', i) if step > 0 else text.rfind('"', 0, i)
        if i < 0:
            return -1
        k = i - 1
        while k >= 0 and text[k] == "\\":
            k -= 1
        if (i - 1 - k) % 2 == 0:
            return i
        i += 1 if step > 0 else 0


def _data_texts(text, budget, out, depth=0):
    """The JSON of `text`, and of what it holds one level in: a script string with escaped quotes ({\\"sku\\":\\"A1\\"}),
    an attribute with HTML-escaped quotes (data-product_variations="[{&quot;sku&quot;: ...")."""
    if _DATA_KEY.search(text):
        _data_islands(text, budget, out)
    if depth >= 2:
        return
    done = 0
    for m in _DATA_KEY_ESC.finditer(text):
        p = m.start()
        if p < done or budget[0] <= 0:
            continue
        a, b = _quote_end(text, p, -1), _quote_end(text, m.end(), 1)   # the string the key stands in
        a, b = max(a + 1, p - _DATA_MAX // 2), min(b if b >= 0 else len(text), p + _DATA_MAX // 2)
        part = text[a:b].replace("\\\\", "\x00").replace('\\"', '"').replace("\\/", "/").replace("\x00", "\\")
        _data_texts(part, budget, out, depth + 1)
        done = b
    if depth == 0:
        seen = set()
        for m in _DATA_KEY_ENT.finditer(text):
            p = m.start()
            a, b = text.rfind('"', 0, p), text.find('"', p)   # the attribute value: its own quotes are the only real ones
            if a < 0 or b < 0 or (a, b) in seen or b - a > _DATA_MAX or budget[0] <= 0:
                continue
            seen.add((a, b))
            _data_texts(_html.unescape(text[a + 1:b]), budget, out, 1)


def _has_sku(d):
    return any(k in d for k in _DATA_SKU)


def _data_walk(node, path, found, count):
    if len(path) > 9 or count[0] > 20000:
        return
    count[0] += 1
    if isinstance(node, dict):
        if _has_sku(node):
            found.append((path, node))
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                _data_walk(v, path + (k,), found, count)
    elif isinstance(node, list):
        for i, v in enumerate(node[:400]):
            if isinstance(v, (dict, list)):
                _data_walk(v, path + (i,), found, count)


def _data_key(k):
    return str(k).lower().replace("_", "").replace("-", "")


def _data_id(d, fallback=None):
    for k, v in d.items():
        if _data_key(k) in _DATA_ID_KEYS and isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip():
            return str(v).strip().rsplit("/", 1)[-1]   # "gid://shop/ProductVariant/123" -> "123"
    return str(fallback) if fallback is not None and re.fullmatch(r"\d{3,}", str(fallback)) else None


def _data_value(d):
    """The record's code as written, or None: empty, a placeholder ("N/A", "null", "-", "0"), a code label from a
    translation table ("sku": "Artikelnummer"), a database id (a UUID, or the record's own id repeated), or not a
    short one-line text."""
    v = next((d[k] for k in _DATA_SKU if k in d), None)
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        return None
    s = re.sub(r"[ \t]+", " ", _html.unescape(str(v))).strip()
    q = _dflat(s)
    if q in _DATA_PLACEHOLDER or not q.strip("0") or not (2 <= len(s) <= 60) or "\n" in s or len(s.split()) > 5:
        return None
    if is_label(s) or _DATA_UUID.fullmatch(s):
        return None
    if any(_data_key(k).endswith("id") and isinstance(x, (str, int)) and not isinstance(x, bool) and str(x).strip() == s for k, x in d.items()):
        return None
    return s


def _page_names(names):
    """What the page calls its product, as letters and digits: the first name given (the heading) first, then every
    name in full and its part before a ' | ' or ' - ' (a browser title ends with the shop's name)."""
    out = []
    for n in names or ():
        n = str(n or "").strip()
        for part in (n, re.split(r"\s[|\-–—:·•]\s", n)[0]):
            q = _dflat(part)
            if len(q) >= 3 and q not in out:
                out.append(q)
    return out


def _same_name(r, pages):
    """A name in the data and a name of the page are one product's: equal; or the data's name is the page's heading and
    goes on with the variant ('Fall Hoodie - XS / Cozy'); or one holds the other and is at least half of it."""
    for i, p in enumerate(pages):
        if r == p or (i == 0 and len(p) >= 6 and r.startswith(p)):
            return True
        lo, hi = sorted((len(r), len(p)))
        if lo >= 6 and 2 * lo >= hi and (p in r or r in p):
            return True
    return False


def _addr_path(u):
    """The path of an address, or a bare handle, lower-case, without a trailing slash or '.html'."""
    from urllib.parse import unquote, urlparse
    try:
        path = unquote(urlparse(str(u).strip()).path if "/" in str(u) else str(u).strip())
    except Exception:  # noqa: BLE001
        return ""
    return re.sub(r"\.(?:html?|php|aspx?)$", "", path.strip().lower().rstrip("/"))


def _names_page(d, pages, page_path):
    """Does this record name the page's product? True: one of its names is the page's, or its address is the page's.
    False: it carries a name or an address, and none is the page's. None: it carries neither."""
    if not isinstance(d, dict):
        return None
    said = None
    for k, v in d.items():
        if not isinstance(v, str) or not (2 <= len(v) <= 400):
            continue
        kk = _data_key(k)
        if kk in _DATA_NAME_KEYS:
            r = _dflat(_html.unescape(v))
            if not r:
                continue
            if pages and _same_name(r, pages):
                return True
            said = False if pages else said
        elif kk in _DATA_URL_KEYS and page_path:
            u = _addr_path(v)
            if not u:
                continue
            last = page_path.rsplit("/", 1)[-1]
            if u == page_path or (u.rsplit("/", 1)[-1] == last and len(last) >= 4 and last not in _DATA_PLAIN_PATHS):
                return True
            said = False
    return said


def _data_records(html, pages, page_path):
    """Every record of the page's embedded data that has a "sku" key, in page order, and whether all the data was read.
    A record: {"value": its code or None, "id", "group": the records of one list share it, "single": it is in no list,
    "state": "self" (it names the page's product) | "other" (it names another one) | "unknown" (it names none), ...}."""
    budget, islands = [_DATA_TRIES], []
    _data_texts(_DATA_LD.sub(" ", html) if "ld+json" in html else html, budget, islands)
    whole = budget[0] > 0
    recs, gid = [], 0
    prev = None   # (group, keys) of the last record that stood alone: see the end of the loop
    for n, (top, key, gap, cut) in enumerate(islands):
        found, count = [], [0]
        _data_walk(top, (), found, count)
        whole = whole and count[0] <= 20000
        related_root = bool(key and _DATA_RELATED.search(key))
        groups, many = {}, {}
        for path, d in found:
            parent = top
            for k in path[:-1]:
                parent = parent[k]
            sibs = None   # the list, or the object keyed by id, whose members are this record and its like
            if path and isinstance(parent, list):
                sibs = path[:-1]
            elif path:
                if id(parent) not in many:
                    many[id(parent)] = sum(1 for x in parent.values() if isinstance(x, dict) and _has_sku(x)) >= 2
                sibs = path[:-1] if many[id(parent)] else None
            owner = parent if sibs is None and path else None   # what the record, or its list, stands in
            if sibs:
                owner = top
                for k in sibs[:-1]:
                    owner = owner[k]
            keys = [k for k in path if isinstance(k, str)]
            related = related_root or any(_DATA_RELATED.search(k) for k in keys)
            own = _names_page(d, pages, page_path)
            for k, v in d.items():
                if own is not True and isinstance(v, dict) and _data_key(k) in _DATA_PRODUCT_KEYS:
                    sub = _names_page(v, pages, page_path)
                    own = sub if sub is not None else own
            up = None if related else _names_page(owner, pages, page_path)
            state = "self" if own is True or up is True else "other" if related or own is False or up is False else "unknown"
            if state == "unknown" and cut:
                state = "other"   # what stands around it was not read: whose record it is cannot be told
            if sibs is None:
                gid += 1
                g = gid
            else:
                if sibs not in groups:
                    gid += 1
                    groups[sibs] = gid
                g = groups[sibs]
            last = path[-1] if path else None
            attrs = next((v for k, v in d.items() if _data_key(k) == "attributes" and isinstance(v, dict)), None)
            recs.append({"value": _data_value(d), "id": _data_id(d, last if sibs is not None and isinstance(last, str) else None),
                         "group": g, "state": state, "single": sibs is None, "island": n, "path": path,
                         "attrs": {str(k): str(v) for k, v in attrs.items() if isinstance(v, (str, int))} if attrs else None,
                         "name": next((_dflat(v) for k, v in d.items() if _data_key(k) in _DATA_NAME_KEYS and isinstance(v, str)), "")})
        # records that stand alone, have the same keys and follow each other in the text (the rows of a data stream)
        # are one list
        if len(found) == 1 and not found[0][0] and isinstance(top, dict):
            shape = frozenset(top)
            if prev and gap is not None and gap <= 24 and prev[1] == shape:
                for r in recs:
                    if r["group"] == prev[0]:
                        r["single"] = False
                recs[-1]["group"], recs[-1]["single"] = prev[0], False
            prev = (recs[-1]["group"], shape)
        else:
            prev = None
    return recs, whole


def _form_choices(html, names):
    """What the page's form has chosen for these field names: {name: value}, from a selected <option> or a checked input."""
    out = {}
    if not names:
        return out
    for m in _DATA_SELECT.finditer(html):
        n = _tag_attr(_DATA_NAME, m.group(1))
        if n in names:
            on = [o.group(0) for o in _DATA_OPTION.finditer(m.group(2)) if _DATA_ON.search(o.group(0))]
            v = _tag_attr(_DATA_VALUE, on[0]) if len(on) == 1 else None
            if v:
                out[n] = v
    for m in _DATA_INPUT.finditer(html):
        tag = m.group(0)
        if _DATA_ON.search(tag):
            n = _tag_attr(_DATA_NAME, tag)
            if n in names and n not in out:
                v = _tag_attr(_DATA_VALUE, tag)
                if v:
                    out[n] = v
    return out


def _data_chosen(html, url, g, recs):
    """The variant of list `g` that the page itself marks as chosen: (record, how) or (None, None).
    how "address": the page address names its id (?variant=<id>). "form": the cart form holds its id (<input name="id"
    value=...>, a selected <option>), or the options chosen in the form are this variant's "attributes". "data": a
    "selected variant" key names its id, or the page embeds this one variant on its own beside the list."""
    from urllib.parse import parse_qsl, urlparse
    by_id = {r["id"]: r for r in reversed(g) if r["id"]}
    if by_id:
        try:
            u = urlparse(url or "")
            pairs = parse_qsl(u.query) + parse_qsl(u.fragment)
        except Exception:  # noqa: BLE001
            pairs = []
        for k, v in pairs:
            if v in by_id and (_data_key(k) in _DATA_ADDR_KEYS or len(v) >= 6):
                return by_id[v], "address"
        held, on = set(), set()
        for m in _DATA_INPUT.finditer(html):
            tag = m.group(0)
            if _DATA_INPUT_ID.search(tag):
                v = _tag_attr(_DATA_VALUE, tag)
                if v in by_id:
                    held.add(v)
                    if _DATA_ON.search(tag):
                        on.add(v)
        opts = {v for v in (_tag_attr(_DATA_VALUE, m.group(0)) for m in _DATA_OPTION.finditer(html) if _DATA_ON.search(m.group(0)))
                if v in by_id}
        for one in (held, on, opts):
            if len(one) == 1:
                return by_id[next(iter(one))], "form"
    with_attrs = [r for r in g if r["attrs"]]
    if with_attrs:
        chosen = _form_choices(html, {k for r in with_attrs for k in r["attrs"]})
        fit = [r for r in with_attrs if any(v and chosen.get(k) == v for k, v in r["attrs"].items())
               and all(not v or chosen.get(k) == v for k, v in r["attrs"].items())]
        if len(fit) == 1:
            return fit[0], "form"
    alone = [r for r in recs if r["single"] and r["group"] != g[0]["group"]]
    if by_id:
        keyed = {m.group(1).rsplit("/", 1)[-1] for m in _DATA_CHOSEN_KEY.finditer(html)} & set(by_id)
        if len(keyed) == 1:
            return by_id[keyed.pop()], "data"
        lone = {r["id"] for r in alone if r["id"] in by_id}
        if len(lone) == 1:
            return by_id[lone.pop()], "data"
    else:
        codes = {_dflat(r["value"]): r for r in reversed(g) if r["value"] is not None}
        lone = {_dflat(r["value"]) for r in alone if r["value"] is not None} & set(codes)
        if len(lone) == 1:
            return codes[lone.pop()], "data"
    return None, None


def data_codes(html, url="", names=()):
    """The product's code in the data a shop embeds in its page: the "sku" keys of JSON in <script> blocks (not JSON-LD:
    that is the page's markup, read elsewhere) and of escaped JSON in attributes (data-product_variations="[{&quot;sku&quot;...").
    html: the page as it was fetched (Page() drops the scripts from its tree). names: what the page calls its product,
    the heading first, then the browser title.
    Returns at most 2 of {"value", "how", "at", "of", "by", "tie"}, best first:
      how  "selected"  the variant the page marks as chosen (`by`: see _data_chosen); at / of: it is variant 2 of 5
           "same"      all `of` variants carry this code            "only"   the data holds one record
           "product"   the product's own code, above its `of` variants (beside one of the three above)
      tie  "name": the record names the page's product (by a name or by its address). "": it names no product, and it
           is the only such data on the page.
    Variants that carry different codes with no sign of which one is chosen give nothing: the first variant's code,
    offered as a guess, was the right code on 0 of 11 pages of the two measured sets (15 Dec 2026).
    Records of other products (related, recently viewed, in the cart: they carry another name or address) are left
    out; when data that names no product could be several products', nothing of it is returned. Empty values,
    placeholders ("N/A", "null", "-"), code labels, ids and a value that is only the product's title are skipped.
    Never raises."""
    try:
        if not isinstance(html, str) or not any(k in html for k in _DATA_SKU):
            return []
        return _data_codes(html, url or "", names)
    except Exception:  # noqa: BLE001  odd data never costs the page its other options
        return []


def _data_codes(html, url, names):
    pages = _page_names(names)
    recs, whole = _data_records(html, pages, _addr_path(url) if url else "")
    recs = [r for r in recs if r["state"] != "other"]
    for r in recs:
        if r["value"] is not None and (_dflat(r["value"]) in pages or (r["name"] and _dflat(r["value"]) == r["name"])):
            r["value"] = None   # the "code" is only the product's title
    groups = {}
    for r in recs:
        groups.setdefault(r["group"], []).append(r)
    live = [g for g in groups.values() if any(r["value"] is not None for r in g)]
    vals = lambda g: {_dflat(r["value"]) for r in g if r["value"] is not None}  # noqa: E731
    ids = lambda g: {r["id"] for r in g if r["id"]}  # noqa: E731
    biggest = lambda gs: max(gs, key=lambda g: (len(g), -g[0]["group"]))  # noqa: E731  ties: the first on the page

    def above(g):   # the records this list stands inside: the product over its variants
        h = g[0]
        return [r for r in recs if r["island"] == h["island"] and len(r["path"]) < len(h["path"]) and h["path"][:len(r["path"])] == r["path"]
                and r["value"] is not None]

    out = []

    def tell(g, tie):
        n, coded = len(g), [r for r in g if r["value"] is not None]
        if len(coded) == n and len({_dflat(r["value"]) for r in coded}) == 1:   # one record, or every variant with the one code
            out.append({"value": coded[0]["value"], "how": "only" if n == 1 else "same", "at": None, "of": n, "by": None, "tie": tie})
        else:
            r, by = _data_chosen(html, url, g, recs)
            if r is None:
                return   # the variants differ and nothing says which one is chosen: nothing of this product is offered
            if r["value"] is not None:   # (a chosen variant without a code: no other variant's code stands in for it)
                out.append({"value": r["value"], "how": "selected", "at": g.index(r) + 1, "of": n, "by": by, "tie": tie})
        for r in above(g)[-1:]:
            out.append({"value": r["value"], "how": "product", "at": None, "of": n, "by": None, "tie": tie})

    own = [g for g in live if any(r["state"] == "self" for r in g)]
    covered = set()
    if own:
        first = biggest(own)
        tell(first, "name")
        covered = vals(first) | {_dflat(r["value"]) for r in above(first)}
        for g in own:   # the page's product under a second code: its own record beside the list of its variants
            if g is not first and not (vals(g) & covered) and not (ids(g) & ids(first)):
                tell(g, "name")
                covered |= vals(g)
                break
    # data that names no product: the page's own when it is the only such data (one list, and copies of its records)
    rest = [g for g in live if g not in own and not (vals(g) <= covered)]
    if rest and whole:
        m = biggest(rest)
        up = above(m)
        inside = vals(m) | {_dflat(r["value"]) for r in up}
        if all(vals(g) <= inside or any(r in up for r in g) for g in rest):
            tell(m, "")
    seen, res = set(), []
    for o in sorted(out, key=lambda o: _DATA_ORDER[o["how"]]):
        k = _dflat(o["value"])
        if k not in seen:
            seen.add(k)
            res.append(o)
    return res[:2]


def _markup_code(view):
    v = (view.get("mk") or {}).get("sku", [None])[0]
    return tidy(str(v)) if v not in (None, "") else None


def _title(view):
    return f"{view.get('h1') or ''} {view.get('title_tag') or ''}"


def _labelled(view):
    if "_labelled" not in view:
        view["_labelled"] = labelled_codes(view.get("text") or "")
    return view["_labelled"]


def _family(a, b):
    """One code is the other plus a part joined by a separator ('Y2417501' / 'Y2417501_024', '10323-1' / 'NS-10323-1')."""
    a, b = str(a).strip().lower(), str(b).strip().lower()
    if len(a) > len(b):
        a, b = b, a
    if not a or a == b:
        return bool(a)
    return (b.startswith(a) and not b[len(a)].isalnum()) or (b.endswith(a) and not b[-len(a) - 1].isalnum())


def _usable(view):
    """Labelled codes a rule may return: those with a digit, or repeated by the markup's code."""
    m = _sq(_markup_code(view))
    return [t for t in _labelled(view) if not t["weak"] or (m and _sq(t["value"]) == m)]


def _confirmed(view, v):
    """A second reader repeats the returned value in full: the page's own data, or a code label printed before it."""
    q = _sq(v)
    if not q:
        return False
    m = _markup_code(view)
    return bool(m and _sq(m) == q) or any(_sq(t["value"]) == q for t in _labelled(view))


# ---------------------------------------------------------------------------------------------------------- sku rules

def _clean_tag(source):
    """The reader keeps its name and confidence when only the text around its code was removed: 'laya+clean:0.93'."""
    src = str((source or {}).get("sku") or "laya")
    name, _, conf = src.partition(":")
    return f"{name.replace('+clean', '')}+clean" + (f":{conf}" if conf else "")


def sku_piece(view, data, source, alone):
    """The returned value holds a code that a second reader confirms, with more text around it: return that code.
    Second reader = the page's own data ('الصنف MU 42122' vs markup 'MU 42122') or a code printed next to a code label
    ('მაცივარი Hisense DT27DR4-SILVER' vs 'მოდელი: DT27DR4-SILVER')."""
    v = data.get("sku")
    if not isinstance(v, str) or not v.strip():
        return None
    m = _markup_code(view)
    if _confirmed(view, v):
        return None
    cands = ([m] if m else []) + [t["value"] for t in _usable(view)]
    hits = [c for c in cands if c and (len(_sq(c)) >= 3 or _codeish(c)) and _piece(v, c)]
    # a piece without a digit is a name, not a code, unless all that is cut away is the label ('(SKU): Allegan Fog')
    hits = [c for c in hits if re.search(r"\d", c) or is_label(re.sub(re.escape(c), " ", v, flags=re.I))]
    if not hits:
        return None
    best = hits[0] if m and hits[0] == m else max(hits, key=lambda c: len(_sq(c)))
    return {"sku": (best, "agree:0.97" if m and best == m else "page-label:0.90")}


def sku_tidy(view, data, source, alone):
    """Label, bracket or repeat left in the returned value (see tidy). A value the page's own data repeats is left alone."""
    v = data.get("sku")
    if not isinstance(v, str) or not v.strip():
        return None
    if _confirmed(view, v):
        return None
    s = tidy(v)
    return {"sku": (s, _clean_tag(source))} if s and s != v.strip() and _sq(s) != _sq(v) else None


def sku_words(view, data, source, alone):
    """Words in front of or behind the code (see strip_words). A value the page's own data repeats is left alone."""
    v = data.get("sku")
    if not isinstance(v, str) or not v.strip():
        return None
    if _confirmed(view, v):
        return None
    s = tidy(strip_words(v, keep=frozenset(_words(_title(view)))))
    return {"sku": (s, _clean_tag(source))} if s and _sq(s) != _sq(v) else None


def sku_not_code(view, data, source, alone):
    """The returned value is a code label ('Reference') or plain words ('Ni na voljo' = not available) while the page's
    own data names a code that is printed on the page: take that one. A bare label with nothing behind it is dropped."""
    v = data.get("sku")
    if not isinstance(v, str) or not v.strip():
        return None
    m = _markup_code(view)
    if m and _sq(m) == _sq(v):
        return None
    label = is_label(v)
    words = not any(_codeish(t) for t in v.split())
    if not (label or words):
        return None
    if m and re.search(r"\d", m) and _printed(m, view.get("text") or ""):
        return {"sku": (m, "structured:0.84")}
    return {"sku": (None, "dropped: a label, not a code")} if label else None


_KIND_ORDER = ("shop", "model", "generic", "barcode", "id")


def sku_label_shop(view, data, source, alone):
    """Which code a person copies when the page prints several (learnt from the labels in the screenshot key: with a
    shop code and another kind both printed, the key took the shop code 17 times of 21): the first code printed next
    to a shop-code label (SKU, Art.-Nr., Kód produktu, Šifra, Referencia, Артикул, 商品コード ...). It replaces a pick that
    is another code (EAN, product id, a related product's code, a number from the description)."""
    T = _usable(view)
    v = data.get("sku")
    if not T or not isinstance(v, str) or not v.strip():
        return None
    shop = [t for t in T if t["kind"] == "shop"]
    if not shop:
        return None
    s = shop[0]["value"]
    if _sq(s) == _sq(v):
        return None
    labels = [t["label"].lower().strip(" .:") for t in shop]
    if max(labels.count(x) for x in labels) >= 3:
        return None   # the same label three times: a list of products or variants, the first is not the page's own
    # round 2 (fresh4): the key copies what stands after the label in full, so a pick that is that code plus a variant
    # part ('170470-4' for 'Codice: 170470') or only a part of it ('AHC01 B' for 'Alessi AHC01 B') is replaced too
    # round 3 (fresh6): the pick is itself a shop-labelled code printed within 3 lines of the first one ('Κωδικός
    # Προϊόντος: STR-…' / 'SKU: 0248112'): same block, the model chose between neighbours, nothing here overrules it
    if any(_sq(t["value"]) == _sq(v) and abs(t["line"] - shop[0]["line"]) <= 3 for t in shop[1:]):
        return None
    m = _markup_code(view)
    if m and _sq(m) == _sq(v) and any(_sq(t["value"]) == _sq(v) for t in shop[1:]):
        return None   # the page's own data and a shop-code label both name the pick
    return {"sku": (s, "page-label-shop:0.90")}


def sku_label_model(view, data, source, alone):
    """No shop-code label on the page, and the pick is neither printed next to any code label nor named by the page's
    own data: a code printed next to a model label (Model, Модификация, MPN, Part number) replaces it."""
    T = _usable(view)
    v = data.get("sku")
    if not T or not isinstance(v, str) or not v.strip() or any(t["kind"] == "shop" for t in T):
        return None
    m = _markup_code(view)
    model = _model_codes(T)
    if not model or _sq(model[0]["value"]) == _sq(v) or (m and _sq(m) == _sq(v)):
        return None
    later = any(t["kind"] == "model" and _sq(t["value"]) == _sq(v) for t in T)   # 'Model: 201.28843' ... 'MPN: 28843': the first
    if not later and (any(_sq(t["value"]) == _sq(v) for t in T) or _piece(model[0]["value"], v) or _family(model[0]["value"], v)):
        return None
    return {"sku": (model[0]["value"], "page-label-model:0.80")}


def sku_markup_labelled(view, data, source, alone):
    """The two readers disagree and the page prints the code its own data names next to a shop-code label: two signs
    for that code (the data and the label) against one for the pick."""
    v = data.get("sku")
    m = _markup_code(view)
    if not m or not isinstance(v, str) or not v.strip() or _sq(m) == _sq(v):
        return None
    T = _usable(view)
    if not any(t["kind"] == "shop" and _sq(t["value"]) == _sq(m) for t in T):
        return None
    # round 3 (fresh6): not when the pick is the code the page labels first ('Κωδικός Προϊόντος: 013-093-0015' above
    # the manufacturer's number the data names): the data's code must be labelled before the pick, or the pick unlabelled
    first = lambda code: min((t["line"] for t in T if _sq(t["value"]) == _sq(code)), default=None)  # noqa: E731
    lv, lm = first(v), first(m)
    if lv is not None and lm is not None and lv <= lm:
        return None
    return {"sku": (m, "structured+label:0.90")}


def sku_label_generic(view, data, source, alone):
    """No known shop-code label on the page, but a line whose label reads as a code label by its word roots ('Numer da
    l'artitgel', 'Aerosus Codice') with a code after it. It replaces a pick that is a barcode (EAN, ISBN) or that is
    this same code with a part joined on ('170470-4'). Nothing else: such a label is a weaker sign than a known one."""
    T = _usable(view)
    v = data.get("sku")
    gen = [t for t in T if t["kind"] == "generic"]
    if not gen or not isinstance(v, str) or not v.strip() or any(t["kind"] == "shop" for t in T):
        return None
    g = gen[0]["value"]
    if _sq(g) == _sq(v):
        return None
    if _family(g, v):   # round 3: the labelled value holds the pick itself ('Stilnummer: A,B' for A): no further sign needed
        return {"sku": (g, "page-label-generic:0.75")}
    # a barcode pick: the line must sit among the page's other code lines (within 4 lines of a known code label), not in a banner
    if not any(t["kind"] != "generic" and abs(t["line"] - gen[0]["line"]) <= 4 for t in _labelled(view)):
        return None
    if any(t["kind"] == "barcode" and _sq(t["value"]) == _sq(v) for t in T):
        return {"sku": (g, "page-label-generic:0.75")}
    return None


def sku_url_code(view, data, source, alone):
    """Nothing came back and no known label was found: a code the page prints after any 'label:' that is also a whole
    segment of the page's own address ('Product: NL-20001105-1' on .../artikel/bloemen/nl-20001105-1/)."""
    if data.get("sku") not in (None, "", []):
        return None
    from urllib.parse import unquote, urlparse
    text = view.get("text") or ""
    low = None
    for seg in unquote(urlparse(view.get("url") or "").path).lower().split("/"):
        seg = re.sub(r"\.(?:html?|php|aspx?)$", "", seg)
        if not (5 <= len(seg) <= 40) or not _strong(seg) or not re.search(r"\d{3}", seg):
            continue
        low = text.lower() if low is None else low
        if seg not in low:
            continue
        m = re.search(rf"(?mi)^[^\n:：\d]{{2,30}}[:：][ \t]*({re.escape(seg)})[ \t]*$", text)
        if m:
            return {"sku": (m.group(1), "page-url-code:0.75")}
    return None


def _model_codes(T):
    """Model-labelled values that are codes ('Model: DT27DR4-SILVER'), not names ('Modèle: Axopar 29 Sun Top')."""
    return [t for t in T if t["kind"] == "model" and any(_strong(x) for x in t["value"].split())]


def sku_label_fill(view, data, source, alone):
    """Nothing came back: the first code printed next to a code label, shop code first, then model, barcode, product id."""
    if data.get("sku") not in (None, "", []):
        return None
    T = _usable(view)
    for k in _KIND_ORDER:
        hit = _model_codes(T) if k == "model" else [t for t in T if t["kind"] == k]
        if hit:
            return {"sku": (hit[0]["value"], f"page-label-{k}:0.80")}
    return None


# ------------------------------------------------------------------------------------------------------ review wording

# words for "review" next to a count; strict = reviews and ratings, loose = comments (a shop may count something else)
_REV_STRICT = (r"reviews?|review\(s\)|ratings?|recenz\w*|recens\w*|mnenj\w*|opin\w+|rese[ñn]as?|valoraci\w+|avalia\w+|beoordeling\w*|"
               r"bewertung\w*|rezension\w*|kundenmeinung\w*|meinung\w*|avis|omdöme\w*|anmeldelse\w*|vurdering\w*|arvostelu\w*|arvio\w*|"
               r"értékelés\w*|vélemény\w*|отзыв\w*|отзив\w*|відгук\w*|оцен\w+|оцін\w+|мнени\w+|ревю\w*|препорак\w*|đánh giá|nhận xét|"
               r"κριτικ\w*|αξιολογ\w*|yorum\w*|değerlendirme\w*|sharh\w*|atsiliepim\w*|atsauksm\w*|arvustus\w*|hodnocen\w*|"
               r"hodnoten\w*|ocen\w*|ocjen\w*|ulasan|penilaian")
_REV_LOOSE = r"commentaires?|comments?|coment[aá]rios?|komentar\w*|komentář\w*|komentarz\w*|коментар\w*|комментари\w*|σχόλι\w*|bình luận"
_REV_NOSPACE = (r"후기|리뷰|상품평|구매평|レビュー|口コミ|クチコミ|评价|評價|评论|評論|تقييم\w*|مراجع\w*|نظر\w*|نقد\w*|دیدگاه\w*|ביקורות|חוות דעת|รีวิว|"
                r"მიმოხილვ\w*")
_RS = rf"(?:{_L}(?:{_REV_STRICT}){_R}|(?:{_REV_NOSPACE}))"
_RA = rf"(?:{_L}(?:{_REV_STRICT}|{_REV_LOOSE}){_R}|(?:{_REV_NOSPACE}))"
_OF = r"(?:/|out of|of|von|van|de|di|sur|su|из|z|av|af|od|iš|no)"


def _zero_rx(rev):
    return re.compile(
        rf"{rev}(?:-[^\W\d_]{{1,5}})?[ \t]*[:：]?[ \t]*[(（\[][ \t]*0[ \t]*[)）\]]"                # Reviews (0), 후기(0), Review-uri (0)
        rf"|{rev}[ \t]*[:：]?[ \t]*0(?![\d.,%])(?![ \t]*{_OF}[ \t]*\d)"                        # Відгуків: 0, Comentarios 0
        rf"|(?<![\d.,/:\-–])0[ \t]*[)）\]]?[ \t]*(?:\w+[ \t]+)?(?:{rev}|[^\W\d_]{{1,3}}(?:{_REV_NOSPACE}))"   # 0 reviews, (0) Atsiliepimai, (0 التقييمات)
        rf"|(?m:^[^\n\d]{{0,30}}{rev}[^\n\d]{{0,12}}$\n^[ \t]*[(（\[]?[ \t]*0(?:[ \t]+[^\W\d_]{{1,6}}\.?)?[ \t]*[)）\]]?[ \t]*$)"   # Beoordelingen ⏎ (0), Anna arviosi ⏎ (0 kpl)
        rf"|{rev}[^\n\d]{{0,20}}(?<![\d.,])0[ \t]*{_OF}[ \t]*0(?![\d.,])", re.I)               # Oceny 0 z 0


_ZERO_S, _ZERO_A = _zero_rx(_RS), _zero_rx(_RA)

# "no reviews (yet)" / "be the first to review": a negation right before the review word, the review word right
# before a negation, or a first-reviewer invitation on the same line as the review word
_NEG_PRE = (r"no|zero|keine|keinen|aucun|aucune|sin|nessun|nessuna|geen|sem|nenhum|nenhuma|нет|немає|нема|няма|brak|żadn\w+|žádn\w+|"
            r"žiadn\w+|nincs|nincsenek|nicio|nema|καμία|κανένα|inga|ingen|ingen|ei|chưa có|belum ada|bez|без|ohne|sans|senza|zonder|"
            r"utan|uden|uten|ilman|ni|nav|nėra|pole|yok")
_NEG_POST = (r"nėra|нет|немає|няма|yok|nincs|nincsenek|nema|nav|pole|ei ole|ni|никто не|ніхто не|niko nije|nitko nije|nikdo ne|nikt nie|"
             r"mevcut değil|bulunmamaktadır|bulunmuyor|yapılmamış")
_FIRST = (r"be the first|sé el primero|sea el primero|se el primero|soyez le premier|sois le premier|sii il primo|seja o primeiro|sê o primeiro|"
          r"sei der erste|seien sie der erste|wees de eerste|bądź pierwsz\w*|buďte první|buďte prvý|buďte prvn\w+|legyen ön az első|legyél te az első|"
          r"будьте первым|станьте первым|будьте першим|станьте першим|бъдете първи\w*|budite prvi|bodite prvi|fi[iț]i primul|fii primul|"
          r"γίνετε ο πρώτος|ilk yorumu|ilk değerlendirmeyi|būkite pirm\w+|esi pirmais|ole esimene|ole ensimmäinen|bli den första|vær den første|"
          r"bliv den første|hãy là người đầu tiên|jadilah yang pertama|первым|першим|pirmi|as first")
# the ordinal "first" right before a review word: an invitation to write the first one, so there is none yet
_ORD = (r"first|1st|erste[nrs]?|premi[eè]re?|primera?|primeir[ao]|prim[ao]|pierwsz\w{1,3}|první|prvn\w{1,2}|prvú|prvý|első|перв\w{2,3}|перш\w{1,3}|"
        r"prv[aiou]|ilk|πρώτη|pirm\w{1,4}|ensimmäi\w{1,4}|första|første|eerste|prima|primul|prvo")


def _none_rx(rev):
    return re.compile(
        rf"{_L}(?:{_NEG_PRE})[ \t]+(?:[^\W\d_]+[ \t]+){{0,2}}?{rev}"
        rf"|{rev}(?:[ \t]+[^\W\d_]+){{0,4}}?[ \t]+(?:{_NEG_POST}){_R}"
        rf"|{_L}(?:{_FIRST}){_R}[^\n\d]{{0,60}}?{rev}"
        rf"|{rev}[^\n\d]{{0,40}}?{_L}(?:{_FIRST}){_R}"
        rf"|{_L}(?:{_ORD})[ \t]+{rev}"   # round 3: 'write the first review', 'ilk yorumu siz yapın', 'erste Bewertung'
        r"|not yet rated|not rated yet|レビューはまだ|レビューがありません|まだレビュー|口コミはまだ|暂无评[价论]|暫無評[價論]|还没有评[价论]|尚無評[價論]|"
        r"目前沒有評[價論]|후기가 없습니다|리뷰가 없습니다|(?:후기|리뷰|상품평)[가이은는]? ?(?:없습니다|없어요)|لا توجد (?:تقييمات|مراجعات|آراء)|"
        r"لا يوجد (?:تقييم|مراجعات|تعليقات)|هنوز (?:نظری|دیدگاهی|نقدی)|هیچ (?:نظری|دیدگاهی|نقدی)|אין (?:ביקורות|חוות דעת)|ยังไม่มีรีวิว|ไม่มีรีวิว",
        re.I)


_NONE_S, _NONE_A = _none_rx(_RS), _none_rx(_RA)

# speed (round 3): every pattern of the review rules has a review word (or one of the fixed 'no reviews' phrases) on the
# first line of its match and ends on that line or the next one. So the text is scanned once for those words, and the
# patterns then run only on the line blocks that hold one (same string, pos/endpos at line ends: identical matches).
_REV_CAND = re.compile(rf"{_RA}|not yet rated{_NONE_A.pattern.split('|not yet rated', 1)[1]}", re.I)
_SPANS = [None]


def _review_spans(text):
    """(t, spans): t = the part of the text the review rules read, spans = [(pos, endpos)] of its line blocks that hold a
    review word: each such line plus the line after it, neighbours merged."""
    c = _SPANS[0]
    if c is not None and c[0] is text:
        return c[1], c[2]
    t = text[:REVIEW_TEXT]
    spans, pos, n = [], 0, len(t)
    while True:
        m = _REV_CAND.search(t, pos)
        if not m:
            break
        a = t.rfind("\n", 0, m.start()) + 1
        e1 = t.find("\n", m.end())
        e2 = -1 if e1 == -1 else t.find("\n", e1 + 1)
        b = n if e2 == -1 else e2
        if spans and a <= spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], max(spans[-1][1], b))
        else:
            spans.append((a, b))
        if e1 == -1:
            break
        pos = e1
    _SPANS[0] = (text, t, spans)
    return t, spans
# a count above zero next to a review word, on one line ("408 사용후기": letters may be glued in front of the word)
def _some_rx(rev):
    return re.compile(
        rf"{rev}[ \t]*[:：]?[ \t]*[(（\[]?[ \t]*(?P<a>[1-9]\d{{0,2}}(?:[.,  ]?\d{{3}})*|[1-9]\d*)(?![\d.,]*[ \t]*{_OF}[ \t]*\d)"
        rf"|(?<![\d.,/:\-–])(?P<b>[1-9]\d{{0,2}}(?:[.,  ]?\d{{3}})*|[1-9]\d*)[ \t]*[)）\]]?[ \t]*(?:[^\W\d_]+[ \t]+)?(?:{rev}|[^\W\d_]{{1,4}}(?:{_REV_NOSPACE}))",
        re.I)


_SOME_RX, _SOME_STRICT = _some_rx(_RA), _some_rx(_RS)
_SCALE_BEFORE = re.compile(rf"(?:{_OF}|[.,])[ \t]*$", re.I)
# a count printed without a review word, in brackets after the stars or the average: '★★★★☆ (12)', '4.5 (12)'
_STAR_COUNT = re.compile(r"(?:[★☆⭐]|(?<![\d.,])[0-5][.,]\d{1,2})[ \t]*[(（\[][ \t]*([1-9]\d{0,2}(?:[.,  ]?\d{3})*|[1-9]\d*)[ \t]*[)）\]]")


def _num(s):
    """A printed count as an int ('1.234', '1 234', '12'); a number stays what it is (12.0 -> 12)."""
    if isinstance(s, bool) or s is None:
        return None
    if isinstance(s, (int, float)):
        return int(s)
    try:
        return int(re.sub(r"[.,  \s]", "", str(s)))
    except ValueError:
        return None


def shop_wide(view):
    """(ratings, counts) the page's own data gives for the shop itself (Organization, Store, WebSite), not the product."""
    ratings, counts = set(), set()
    for a in view.get("aggs") or []:
        if a.get("type") in _SHOP_TYPES:
            for k in ("rc", "rtc"):
                n = _num(a.get(k)) if a.get(k) not in (None, "") else None
                if n:
                    counts.add(n)
            try:
                ratings.add(round(float(str(a.get("rv")).replace(",", ".")), 2))
            except (TypeError, ValueError):
                pass
    return ratings, counts


def printed_counts(text, ignore=(), stars=True):
    """Counts above zero that the page prints next to a review word (same line), and with `stars` also in brackets
    right after the stars or the average. `ignore`: the shop's own counts."""
    out = []
    t, spans = _review_spans(text)
    for a, b in spans:
        for m in _SOME_RX.finditer(t, a, b):
            grp = "a" if m.group("a") else "b"
            n = _num(m.group(grp))
            if not n or n in ignore:
                continue
            if grp == "b" and n in (5, 10, 100) and _SCALE_BEFORE.search(t[max(0, m.start("b") - 8):m.start("b")]):
                continue   # "3.8 out of 5 Customer Rating": the scale, not a count
            out.append(n)
    for m in _STAR_COUNT.finditer(t) if stars else ():
        n = _num(m.group(1))
        if n and n not in ignore:
            out.append(n)
    return out


def zero_evidence(text):
    """'strong': the page prints a zero count next to a review/rating word, or says there are no reviews yet.
    'loose': the zero stands next to a comment word only. None: no such line."""
    t, spans = _review_spans(text)
    if any(_ZERO_S.search(t, a, b) or _NONE_S.search(t, a, b) for a, b in spans):
        return "strong"
    return "loose" if any(_ZERO_A.search(t, a, b) or _NONE_A.search(t, a, b) for a, b in spans) else None


# ------------------------------------------------------------------------------------------- review and rating rules

def _same_num(a, b):
    try:
        return abs(float(a) - float(b)) < 0.011
    except (TypeError, ValueError):
        return False


def rev_shop_wide(view, data, source, alone):
    """A review count or rating equal to the one the page's own data gives for the shop itself (an Organization or
    Store rating, 'WebwinkelKeur 9.7 / 301 reviews') is the shop's, not the product's: dropped."""
    ratings, counts = shop_wide(view)
    if not ratings and not counts:
        return None
    prod = [a for a in view.get("aggs") or [] if a.get("type") not in _SHOP_TYPES]
    out = {}
    c, r = data.get("review_count"), data.get("rating")
    if c not in (None, "") and _num(c) in counts and not any(_num(a.get("rc")) == _num(c) or _num(a.get("rtc")) == _num(c) for a in prod
                                                                if a.get("rc") or a.get("rtc")):
        out["review_count"] = (None, "dropped: the shop's own count")
    if r not in (None, "") and any(_same_num(r, x) for x in ratings) and not any(_same_num(r, str(a.get("rv")).replace(",", ".")) for a in prod):
        out["rating"] = (None, "dropped: the shop's own rating")
    return out or None


def _zero_state(view, data):
    text = view.get("text") or ""
    ev = zero_evidence(text)
    if not ev:
        return None, []
    return ev, printed_counts(text, shop_wide(view)[1])


def rev_zero_fill(view, data, source, alone):
    """No count came back and the page says there are none: 'Reviews (0)', '(0) Atsiliepimai', '0 отзива', 'Oceny 0 z 0',
    'Beoordelingen' + '(0)' on the next line, 'Be the first to write your review', 'Brak ocen', 'Отзывов еще никто не
    оставлял'. Not when a count above zero stands next to a review word anywhere on the page. A zero next to a
    comment word alone counts only when no rating came back either."""
    if data.get("review_count") not in (None, ""):
        return None
    ev, some = _zero_state(view, data)
    if not ev or some:
        return None
    if ev == "loose" and data.get("rating") not in (None, ""):
        return None
    return {"review_count": (0, "page-zero:0.90")}


def rev_zero_over(view, data, source, alone):
    """A count above zero came back (from the page's own data or from the model), the page prints a zero count or 'no
    reviews yet' for reviews, and that number stands next to no review word on the page: the page's zero wins.
    (Placeholder markup '1 review, 5 stars' on products nobody reviewed; a count taken from a menu or a histogram.)"""
    c = data.get("review_count")
    if c in (None, "") or _num(c) in (0, None):
        return None
    ev, some = _zero_state(view, data)
    if ev != "strong" or some:
        return None
    if not str(source.get("review_count") or "").startswith("laya") and _num(c) >= 10 and _printed(str(_num(c)), (view.get("text") or "")[:REVIEW_TEXT]):
        return None   # the page's own data gives a count the page also prints somewhere, without a review word: not a placeholder
    return {"review_count": (0, "page-zero-over:0.85")}


def rating_no_reviews(view, data, source, alone):
    """OFF by default (pass it in `only` to use it). The page says zero reviews (set by the rules above or by the
    engine's own zero rule) and the model still returned a rating: that rating belongs to nothing. A rating the page's
    own data gives is kept. Not scored on the design sets (the key shows no rating on these pages); it loses a value
    where a page prints a rating next to a zero count ('5/5 basado en 0 reseñas')."""
    if data.get("rating") in (None, "") or data.get("review_count") != 0:
        return None
    if not str(source.get("review_count") or "").startswith("page-zero") or not str(source.get("rating") or "").startswith("laya"):
        return None
    return {"rating": (None, "dropped: no reviews")}


def rating_percent(view, data, source, alone):
    """The page's own data gives the rating on a 0-100 scale (93 = '93 %'): a shopper sees stars, so it is /20 on the
    0-5 scale (4.65). The visible reader cannot read a percent as a rating, so its pick on such a page is not used."""
    m = (view.get("mk") or {}).get("rating", [None])[0]
    try:
        m = float(m)
    except (TypeError, ValueError):
        m = None
    r = data.get("rating")
    try:
        rf = float(r) if r not in (None, "") else None
    except (TypeError, ValueError):
        rf = None
    if m is not None and 10 < m <= 100:
        new = round(m / 20, 2)
        return None if rf is not None and abs(rf - new) < 0.011 else {"rating": (new, "structured-scale:0.90")}
    if rf is not None and 10 < rf <= 100:
        return {"rating": (round(rf / 20, 2), "scale:0.80")}
    return None


def rating_range(view, data, source, alone):
    """The model's rating is above 5 while the page's own data gives one within 0-5: the model read a count or another
    scale ('6' from 'Komentarze (6)'), the page's own rating is used."""
    r = data.get("rating")
    m = (view.get("mk") or {}).get("rating", [None])[0]
    try:
        rf, mf = float(r), float(m)
    except (TypeError, ValueError):
        return None
    if rf > 5 and 0 < mf <= 5 and abs(rf - mf) > 0.011 and str(source.get("rating") or "").startswith("laya"):
        return {"rating": (m, "structured:0.84")}
    return None


def rating_rounded(view, data, source, alone):
    """The model read the stars (a half-star step: 4.5) and the page's own data gives the average they were rounded
    from (4.4): the exact one."""
    r = data.get("rating")
    m = (view.get("mk") or {}).get("rating", [None])[0]
    try:
        rf, mf = float(r), float(m)
    except (TypeError, ValueError):
        return None
    if (str(source.get("rating") or "").startswith("laya") and 0 < mf <= 5 and 0.011 < abs(rf - mf) <= 0.25
            and abs(rf * 2 - round(rf * 2)) < 1e-9 and abs(mf * 2 - round(mf * 2)) > 1e-9):
        return {"rating": (m, "structured:0.84")}
    return None


def rev_total(view, data, source, alone):
    """The model's count is one row of a star histogram ('363 reviews with 5 stars') while the page prints a larger
    total next to a review word at least twice ('408 사용후기', '사용후기 (408)'): the total."""
    c = data.get("review_count")
    if c in (None, "") or not str(source.get("review_count") or "").startswith("laya"):
        return None
    n = _num(c)
    if not n:
        return None
    seen = printed_counts(view.get("text") or "", shop_wide(view)[1], stars=False)
    tot = [x for x in set(seen) if seen.count(x) >= 2 and x > n]
    if len(tot) == 1 and seen.count(n) <= 1:
        return {"review_count": (tot[0], "page-total:0.80")}
    return None


def rev_fill_printed(view, data, source, alone):
    """No count came back and the page prints one count, and only one, next to a review or rating word ('( 7 Reseñas )',
    '1 recenzija'): that count. Two different printed counts (the product's and a related product's) leave it empty."""
    if data.get("review_count") not in (None, ""):
        return None
    t, spans = _review_spans(view.get("text") or "")
    ignore, hits = shop_wide(view)[1], []
    for a, b in spans:
        for m in _SOME_STRICT.finditer(t, a, b):
            grp = "a" if m.group("a") else "b"
            n = _num(m.group(grp))
            if n and n not in ignore and not (grp == "b" and n in (5, 10, 100) and _SCALE_BEFORE.search(t[max(0, m.start("b") - 8):m.start("b")])):
                hits.append((n, m.start()))
    if len({n for n, _ in hits}) != 1 or hits[0][0] >= 100000:
        return None
    # one count on the whole page, and it stands in the block under the product's own heading (not on a related product's card)
    h = _sq(view.get("h1"))
    at = next((i for i, ln in enumerate(t.split("\n")) if len(h) >= 6 and _sq(ln) == h), None)
    if at is not None and any(at - 3 <= t.count("\n", 0, pos) <= at + 15 for _, pos in hits):
        return {"review_count": (hits[0][0], "page-count:0.70")}
    return None


# ------------------------------------------------------------------------------------------------------------ entry

# order matters: the confirmed piece first, then the cleaning, then the choice between codes; the shop's own rating is
# dropped before the zero rules look at the count
RULES = [("sku_piece", sku_piece), ("sku_tidy", sku_tidy), ("sku_words", sku_words), ("sku_not_code", sku_not_code),
         ("sku_markup_labelled", sku_markup_labelled), ("sku_label_shop", sku_label_shop), ("sku_label_model", sku_label_model),
         ("sku_label_generic", sku_label_generic), ("sku_label_fill", sku_label_fill), ("sku_url_code", sku_url_code),
         ("rating_percent", rating_percent), ("rating_range", rating_range), ("rating_rounded", rating_rounded),
         ("rev_shop_wide", rev_shop_wide),
         ("rev_total", rev_total), ("rev_fill_printed", rev_fill_printed), ("rev_zero_fill", rev_zero_fill),
         ("rev_zero_over", rev_zero_over), ("rating_no_reviews", rating_no_reviews)]
OPT_IN = {"rating_no_reviews"}
DEFAULT = {n for n, _ in RULES} - OPT_IN


def apply_view(view, data, source, alone=None, only=None, trace=None):
    """Run the sub-rules in order, each seeing what the ones before it changed. Returns {field: (value, source_tag)}.
    trace: an optional list that receives (rule, field, old_value, new_value) for every change."""
    want = DEFAULT if only is None else set(only)
    d, s, out = dict(data or {}), dict(source or {}), {}
    for name, fn in RULES:
        if name not in want:
            continue
        try:
            res = fn(view, d, s, alone or {})
        except Exception as e:  # noqa: BLE001  a rule never breaks a parse; the answer stays as it was
            if trace is not None:
                trace.append((name, "error", None, repr(e)))
            continue
        for f, (val, tag) in (res or {}).items():
            if trace is not None:
                trace.append((name, f, d.get(f), val))
            d[f], s[f] = val, tag
            out[f] = (val, tag)
    return out


def apply(page, url, data, source, alone, only=None):
    return apply_view(view_of(page, url), data, source, alone, only)
