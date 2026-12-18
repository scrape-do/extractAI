"""Finds candidate values for each field in a page, and replays saved locators.

Sources, best first: JSON-LD, meta tags, microdata (itemprop), then DOM text that
matches the field's kind. Every candidate carries a `locator` so a winning pick can
be saved per site and replayed on the next page without asking Laya.
"""
import functools
import json
import os
import re
from lxml import html as lhtml
from dates import find_date

# ---------- page model ----------

BLOCK_TAGS = {"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "table", "thead", "tbody", "tfoot",
              "section", "article", "header", "footer", "nav", "aside", "br", "dt", "dd", "dl", "form", "blockquote", "pre", "figure",
              "figcaption", "main", "address", "option", "button", "label", "hr", "caption", "summary", "details", "fieldset", "legend"}
SUP_CENTS = re.compile(r"\s*\d{2}\s*")


class Page:
    def __init__(self, raw_html, url=""):
        self.url = url
        self.doc = lhtml.fromstring(raw_html or "<html></html>")
        for bad in self.doc.xpath("//script[not(@type='application/ld+json')]|//style|//noscript|//svg|//template"):
            bad.drop_tree()
        self.ld = []
        for s in self.doc.xpath("//script[@type='application/ld+json']"):
            try:
                self._add_ld(json.loads(s.text_content()))
            except Exception:
                pass
            s.drop_tree()
        # lxml's text_content() joins block elements with nothing between them ("449Naaptol.com", "LtdCompany");
        # a line break around every block keeps neighbouring blocks apart for every text pattern and the span model
        for el in self.doc.iter():
            if isinstance(el.tag, str) and el.tag in BLOCK_TAGS:
                el.tail = "\n" + (el.tail or "")
                if el.tag != "br":
                    el.text = "\n" + (el.text or "")
            elif el.tag == "sup" and SUP_CENTS.fullmatch(el.text or "") and not len(el):
                # superscript cents: "215<sup>00</sup>" reads 21500 as text; shoppers see 215.00 (25 Oct, Lucardi)
                prev = el.getprevious()
                before = (prev.tail if prev is not None else el.getparent().text) or ""
                if re.search(r"\d\s*$", before) and not re.search(r"[.,]\d{1,2}\s*$", before):
                    el.text = ("," if re.search(r"\.\d{3}\s*$", before) else ".") + el.text.strip()  # 1.299<sup>00</sup>: 1.299,00
        self.itemtypes = [t.rstrip("/").split("/")[-1] for t in self.doc.xpath("//@itemtype")]
        self.meta = {}
        for m in self.doc.xpath("//meta[@content]"):
            k = m.get("property") or m.get("name") or m.get("itemprop")
            if k and k not in self.meta:
                self.meta[k.strip()] = m.get("content").strip()
        t = self.doc.xpath("//title")
        self.title_tag = clean_ws(t[0].text_content()) if t else ""
        self.itemprops = {}
        for el in self.doc.xpath("//*[@itemprop]"):
            self.itemprops.setdefault(el.get("itemprop"), []).append(el)
        self._text = self._small = self._attr = self._labels = self._items = None

    def _add_ld(self, node):
        if isinstance(node, list):
            for n in node:
                self._add_ld(n)
        elif isinstance(node, dict):
            if "@graph" in node:
                self._add_ld(node["@graph"])
            self.ld.append(node)

    def text(self, limit=20000):
        if self._text is None:
            body = self.doc.find("body")
            self._text = clean_ws_lines((body if body is not None else self.doc).text_content())
            self._text_low = self._text.lower()
        return self._text[:limit]

    def text_low(self):
        self.text(0)
        return self._text_low

    SKIP = {"head", "option", "select", "nav", "footer", "button", "script", "style", "svg", "noscript"}

    def small(self, maxlen=160):
        """Near-leaf elements (<= 6 children) with short text: computed once per page."""
        if self._small is None:
            body = self.doc.find("body")
            out = []
            for el in (body if body is not None else self.doc).iter():
                if not isinstance(el.tag, str) or el.tag in self.SKIP or len(el) > 6:
                    continue
                txt = clean_ws(el.text_content())
                if txt and len(txt) <= maxlen:
                    out.append((el, txt))
            self._small = out
        return self._small

    def attr_els(self):
        """Short elements whose class/id/itemprop/testid/aria-label can name a field."""
        if self._attr is None:
            out = []
            for el in self.doc.xpath("//body//*[@class or @id or @itemprop or @data-testid or @data-test or @rel or @aria-label]"):
                if not isinstance(el.tag, str) or el.tag in self.SKIP or el.tag in ("img", "input") or len(el) > 25:
                    continue
                txt = clean_ws(el.text_content())
                if not txt or len(txt) > 160:
                    continue
                a = " ".join(filter(None, [el.get("class"), el.get("id"), el.get("itemprop"), el.get("data-testid"),
                                           el.get("data-test"), el.get("rel"), el.get("aria-label")])).lower()
                if a:
                    out.append((el, a, txt))
            self._attr = out
        return self._attr

    def label_els(self):
        """Elements that can be a label of a label/value pair ('Brand: Sony', <th>SKU</th>)."""
        if self._labels is None:
            out = []
            for el, txt in self.small():
                if el.tag not in ("dt", "th", "td", "span", "div", "li", "p", "strong", "b", "label", "h2", "h3", "h4", "h5", "h6", "small", "em"):
                    continue
                own = txt if el.tag in ("dt", "th") else clean_ws(el.text or "")
                if own and len(own) <= 40:
                    out.append((el, own))
            self._labels = out
        return self._labels


_WS = re.compile(r"\s+")


@functools.lru_cache(maxsize=65536)
def _clean_ws_short(s):
    return _WS.sub(" ", s).strip()


def clean_ws(s):
    """Runs of white space as one blank, ends trimmed. Called for every short element of a page once per field (400,000
    times on 60 product pages), so short strings are remembered: same result, a quarter of the time."""
    if not s:
        return ""
    # str(s): lxml hands out strings that keep their document alive; the memory holds plain copies only
    return _clean_ws_short(str(s)) if len(s) <= 160 else _WS.sub(" ", s).strip()


def clean_ws_lines(s):
    out, prev = [], None
    for line in (s or "").splitlines():
        line = clean_ws(line)
        if line and line != prev:
            out.append(line)
            prev = line
    return "\n".join(out)

# ---------- value parsers per kind ----------

CUR = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₺": "TRY", "₹": "INR", "C$": "CAD", "A$": "AUD", "TL": "TRY",
       "฿": "THB", "zł": "PLN", "Kč": "CZK", "₽": "RUB", "₴": "UAH", "₪": "ILS", "₫": "VND", "₩": "KRW", "R$": "BRL", "kr": "SEK", "CHF": "CHF",
       "PLN": "PLN", "SEK": "SEK", "NOK": "NOK", "DKK": "DKK", "CZK": "CZK", "RUB": "RUB", "BRL": "BRL", "MXN": "MXN", "THB": "THB",
       "Rs.": "INR", "Rs": "INR", "Rp": "IDR", "RM": "MYR", "S/": "PEN", "lei": "RON", "Ft": "HUF", "₦": "NGN", "KSh": "KES", "zl": "PLN",
       "NT$": "TWD", "HK$": "HKD", "S$": "SGD", "MX$": "MXN", "NZ$": "NZD", "₱": "PHP", "₸": "KZT", "лв": "BGN", "৳": "BDT", "₨": "PKR",
       "грн": "UAH", "руб": "RUB", "AED": "AED", "SAR": "SAR", "IDR": "IDR", "MYR": "MYR", "SGD": "SGD", "HKD": "HKD", "NZD": "NZD",
       "ZAR": "ZAR", "PHP": "PHP", "VND": "VND", "KRW": "KRW", "HUF": "HUF", "RON": "RON", "BGN": "BGN", "ILS": "ILS", "EGP": "EGP",
       "NGN": "NGN", "KES": "KES", "PKR": "PKR", "COP": "COP", "CLP": "CLP", "ARS": "ARS", "PEN": "PEN", "UAH": "UAH", "KZT": "KZT", "TWD": "TWD"}
# longest first; letter codes must not touch other letters ("FORM 12" is not 12 ringgit)
CUR_RE = "(" + "|".join(rf"(?<![^\W\d_]){re.escape(k)}(?![^\W\d_])" if re.search(r"[^\W\d_]", k) else re.escape(k)
                        for k in sorted(CUR, key=len, reverse=True)) + ")"
NUM_RE = r"(\d{1,3}(?:[,.\s]\d{3})+(?:[.,]\d{1,2})?|\d{1,7}(?:[.,]\d{1,2})?)"
# a price is never a long digit run glued to other digits (SKUs, phone numbers): the number must not touch more digits
PRICE_RE = re.compile(rf"{CUR_RE}\s?{NUM_RE}(?!\d)|(?<![\d.,]){NUM_RE}\s?{CUR_RE}")


def to_number(s):
    s = str(s).strip().replace(" ", "").replace(" ", "")
    if re.search(r"\d[.,]\d{3}[.,]\d{1,2}$", s) or re.search(r"\d\.\d{3},\d{1,2}$", s):
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif re.search(r",\d{1,2}$", s) and "." not in s:
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        f = float(re.sub(r"[^\d.\-]", "", s))
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


def price_number(num):
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", num.strip()):
        num = num.replace(".", "")  # 1.299 € / Rp 150.000: dots group thousands when no decimals follow
    return to_number(num)


_HAS_DIGIT = re.compile(r"\d")

# ---------- more currencies (PRICE_CUR_EXT=1, 26 Nov 2026) ----------
# On 1,315 dev pages of shops the product model never saw, 13% of the prices a shopper sees were never offered to Laya:
# the reader above does not know the currency as printed ("146,20 EUR", "￥46,200", "1,467,000원", "300.000 VNĐ",
# "4,925,000 تومان", "R 1,299"). CUR, CUR_RE and PRICE_RE stay exactly as they are (the listing model's features and
# the parser runtime read them). The longer table is asked only when the reader above finds no price at all, and only
# with the switch on: a text that had a price keeps it, a text that had none may get one.
PRICE_CUR_EXT = os.environ.get("PRICE_CUR_EXT", "0") == "1"
# The option switches (PRICE_CUR_EXT here, BRAND_RANK in cand_modes.py) belong to the product specialist, and one
# server process parses every page type. The engine names the type of the page it is parsing (set_page_type) and the
# switches then apply to product pages only. Outside the engine (row building, tests) no type is named and a switch
# applies as set.
SWITCH_TYPES = {"ecommerce_product"}
_PAGE_TYPE = [None]


def set_page_type(t):
    _PAGE_TYPE[0] = t


def _re_forms_prices():
    """RE_FORMS=1 (16 Dec 2026, round 3, off by default): listing pages read prices in the wider currency table that
    PRICE_CUR_EXT gives product pages ("USh 550,000,000"); never on product pages."""
    return os.environ.get("RE_FORMS") == "1" and _PAGE_TYPE[0] in (None, "real_estate_listing")


def switch_on(flag):
    return bool(flag) and (_PAGE_TYPE[0] is None or _PAGE_TYPE[0] in SWITCH_TYPES)
# before or after the number
CUR_MORE_BOTH = {
    "￥": "JPY", "￦": "KRW", "₾": "GEL", "֏": "AMD", "₼": "AZN", "₮": "MNT", "₭": "LAK", "₲": "PYG", "₡": "CRC", "₵": "GHS",
    "GH₵": "GHS", "﷼": "IRR", "៛": "KHR", "RD$": "DOP",
    "EUR": "EUR", "USD": "USD", "GBP": "GBP", "JPY": "JPY", "CNY": "CNY", "RMB": "CNY", "CAD": "CAD", "AUD": "AUD", "INR": "INR",
    "TRY": "TRY", "GEL": "GEL", "UZS": "UZS", "RSD": "RSD", "BYN": "BYN", "AZN": "AZN", "MDL": "MDL", "MKD": "MKD", "ISK": "ISK",
    "TND": "TND", "DZD": "DZD", "QAR": "QAR", "KWD": "KWD", "BHD": "BHD", "OMR": "OMR", "JOD": "JOD", "LKR": "LKR", "NPR": "NPR",
    "BDT": "BDT", "GHS": "GHS", "TZS": "TZS", "UGX": "UGX", "XOF": "XOF", "XAF": "XAF", "FCFA": "XOF", "UYU": "UYU", "DOP": "DOP",
    "GTQ": "GTQ", "KGS": "KGS", "MNT": "MNT", "IRR": "IRR", "IQD": "IQD", "KShs": "KES", "Kshs": "KES", "Ksh": "KES", "KSH": "KES",
    "TSh": "TZS", "Tsh": "TZS", "USh": "UGX", "Dhs": "AED", "DHS": "AED", "Tk": "BDT",
}
# before the number only. "R 1,299.00" is rand; "R16" (a tyre) and "R134a" are not: see _price_more
CUR_MORE_PRE = {"R": "ZAR"}
# after the number only: words and single letters that are a currency only when a number stands before them
CUR_MORE_POST = {
    "円": "JPY", "元": "CNY", "원": "KRW", "đ": "VND", "Đ": "VND", "VNĐ": "VND", "vnđ": "VND", "Vnđ": "VND", "vnd": "VND",
    "đồng": "VND", "Lei": "RON", "LEI": "RON", "Ron": "RON", "ron": "RON", "rsd": "RSD", "Rsd": "RSD", "рсд": "RSD", "РСД": "RSD",
    "дин": "RSD", "din": "RSD", "тңг": "KZT", "тг": "KZT", "тенге": "KZT", "сум": "UZS", "сўм": "UZS", "so'm": "UZS",
    "so‘m": "UZS", "soʻm": "UZS", "сом": "KGS", "eur": "EUR", "Eur": "EUR", "euro": "EUR", "Euro": "EUR", "EURO": "EUR",
    "euros": "EUR", "Euros": "EUR", "usd": "USD", "تومان": "IRT", "ریال": "IRR", "ريال": "SAR", "درهم": "AED", "د.إ": "AED",
    "ر.س": "SAR", "ج.م": "EGP", "جنيه": "EGP", "د.ك": "KWD", "ש\"ח": "ILS", "ש״ח": "ILS", "บาท": "THB", "ლარი": "GEL", "ლ": "GEL",
    "դր": "AMD", "դրամ": "AMD", "টাকা": "BDT",
}
# 円, 元 and 원 are written without a space before the next word ("46,200円税込"): no letter boundary after them
_CUR_NO_BOUNDARY = {"円", "元", "원"}
_CUR_MORE_ALL = {**CUR, **CUR_MORE_BOTH, **CUR_MORE_PRE, **CUR_MORE_POST}


def _cur_alt(keys):
    return "(" + "|".join(rf"(?<![^\W\d_]){re.escape(k)}(?![^\W\d_])" if re.search(r"[^\W\d_]", k) and k not in _CUR_NO_BOUNDARY
                          else re.escape(k) for k in sorted(keys, key=len, reverse=True)) + ")"


PRICE_MORE_RE = re.compile(rf"{_cur_alt({**CUR, **CUR_MORE_BOTH, **CUR_MORE_PRE})}\s?{NUM_RE}(?!\d)"
                           rf"|(?<![\d.,]){NUM_RE}\s?{_cur_alt({**CUR, **CUR_MORE_BOTH, **CUR_MORE_POST})}")
# marks no shopper sees: left-to-right and right-to-left marks around "‏128.00 ‏₪", zero-width spaces
_UNSEEN = re.compile("[​-‏‪-‮⁠-⁩﻿]")
# shop builders glue a hidden label to the amount: "TRY 55.00Price", "￥3,300価格", "128.00 ₪מחיר"
_GLUED_LABEL = re.compile(r"(\d)(Price|Preis|Prix|Precio|Prezzo|Preço|Prijs|Pris|Cena|Fiyat|Цена|価格|价格|가격|מחיר|السعر)")
# a letter code before a number is no price when a measure follows: "GEL 250 ml", "CAD 12 mm"
_UNIT_AFTER = re.compile(r"\s?(?:ml|cl|l|lt|g|gr|kg|mg|mm|cm|m|oz|lbs?|pcs?|pk|gb|mb|tb|w|v|mah|hz|kw|x)\b|\s?[%\"″']", re.I)


# Speed (27 Nov): the extended reader is asked for every text with a digit and no ordinary price. It can only answer
# when one of its marks is in the text, so a cheap look for a mark comes first: any character outside Latin and
# Cyrillic (most marks: 円, ₾, تومان, ...), or a whole word that is one of the letter marks ("EUR", "R", "дин").
_MORE_TOKEN = re.compile(r"[^\W\d_]+")
_MORE_WORDS = frozenset(tok for k in _CUR_MORE_ALL for tok in _MORE_TOKEN.findall(k))
# every character of a mark that is not part of such a word: "$", "£", "¥", "€", "₾" ... (never space, dot or quote)
_MORE_SIGNS = "".join(sorted({c for k in _CUR_MORE_ALL for c in k if not c.isalnum() and c not in " .'\"‘’ʻ״"}))
_MORE_OTHER_SCRIPT = re.compile("[^\u0000-\u024f\u0400-\u04ff]|[" + re.escape(_MORE_SIGNS) + "]")


def _more_possible(text):
    return bool(_MORE_OTHER_SCRIPT.search(text)) or not _MORE_WORDS.isdisjoint(_MORE_TOKEN.findall(text))


def _price_more(text):
    if not _more_possible(text):
        return None
    t = _GLUED_LABEL.sub(r"\1 \2", _UNSEEN.sub("", text))
    for m in PRICE_MORE_RE.finditer(t):
        before, sym, num = m.group(1) is not None, m.group(1) or m.group(4), m.group(2) or m.group(3)
        if before and sym.isascii() and sym.isalpha():
            after = t[m.end(): m.end() + 5]
            if re.match(r"[^\W\d_]", after) or _UNIT_AFTER.match(after):
                continue  # "R134a", "GEL 250 ml"
            if sym == "R" and not (len(re.sub(r"\D", "", num)) >= 3 or re.search(r"[.,]\d{2}$", num)):
                continue  # "R16", "R 5"
        v = price_number(num)
        if v is not None:
            return v, _CUR_MORE_ALL.get(sym, sym)
    return None


@functools.lru_cache(maxsize=200_000)
def _parse_price(text, ext=False):
    # ext is part of the cache key: one process parses product pages (switch on) and other page types (off), and a
    # result cached for one must not be handed to the other
    if not _HAS_DIGIT.search(text):
        return None  # a price always has a digit: skip the long multilingual pattern (most page elements have none)
    m = PRICE_RE.search(text)
    if not m:
        return _price_more(text) if ext else None
    sym = m.group(1) or m.group(4)
    v = price_number(m.group(2) or m.group(3))
    return None if v is None else (v, CUR.get(sym, sym))


def parse_price(text):
    # cached per text (the same element is parsed for price, old price, finders and element candidates); a fresh
    # dict per call so no caller can change another's result
    r = _parse_price(text or "", switch_on(PRICE_CUR_EXT) or _re_forms_prices())
    return None if r is None else {"value": r[0], "currency": r[1]}


WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
# the same phrases in the languages our sites use: "4,6 von 5 Sternen", "4,6 sur 5", "5 üzerinden 4,6", "1.234 Bewertungen"
RATING_OF = r"out of|of|von|sur|de|su|z|из|от|van|af|av"
STAR_WORDS = r"stars?|★|sternen?|sterne|étoiles?|estrellas?|estrelas?|stelle|gwiazd\w*|yıldız|звезд\w*|sterren|stjerner|stjärnor|hvězd\w*"
RATING_LABELS = r"rated|rating|bewertung|calificación|valoración|avaliação|valutazione|ocena|puan|рейтинг|beoordeling|hodnocení"
COUNT_WORDS = (r"reviews?|ratings?|votes?|customer reviews|değerlendirme(?:ler)?|yorum(?:lar)?|bewertungen|rezensionen|kundenrezensionen"
               r"|avis|évaluations|reseñas|opiniones|valoraciones|avaliações|avaliacoes|recensioni|opinii|recenzji|ocen|opinie"
               r"|отзыв(?:ов|а)?|оцен(?:ок|ки|ка)|beoordelingen|recensies|anmeldelser|omdömen|recensioner|arvostelua|hodnocení|recenzí")


def parse_rating(text):
    return _parse_rating(text or "")


@functools.lru_cache(maxsize=200_000)
def _parse_rating(t):
    if not _HAS_DIGIT.search(t) and "star-rating" not in t.lower():
        return None  # every pattern below needs a digit, except "star-rating Four"
    m = re.search(r"star-rating\s+(One|Two|Three|Four|Five)", t, re.I)
    if m:
        return WORD_NUM[m.group(1).lower()]
    m = (re.search(r"(?<![\d.,])(\d(?:[.,]\d{1,2})?)\s*(?:out of|/)\s*(?:5|10)\b", t)
         or re.search(rf"(\d[.,]\d{{1,2}})\s*(?:{RATING_OF})\s*(?:5|10)\b", t, re.I)
         or re.search(r"\b(?:5|10)\s*üzerinden\s*(\d(?:[.,]\d{1,2})?)", t, re.I)
         or re.search(rf"(?:{RATING_LABELS}):?\s*(\d(?:[.,]\d)?)(?!\d)", t, re.I)
         or re.search(rf"(\d[.,]\d{{1,2}})\s*(?:{STAR_WORDS})", t, re.I)
         or re.search(r"[★⭐]\s*(\d(?:[.,]\d{1,2})?)(?![\d.,])", t))
    return to_number(m.group(1).replace(",", ".")) if m else None


def parse_phone(text):
    """A phone number in any national format: 7 to 15 digits, optional +country code, spaces/dots/dashes/brackets."""
    for m in re.finditer(r"(?<![\w+])(\+?\(?\d[\d\s().-]{5,20}\d)(?![\w])", text or ""):
        s = m.group(1).strip()
        digits = re.sub(r"\D", "", s)
        if not 7 <= len(digits) <= 15 or re.fullmatch(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", s) or re.fullmatch(r"(19|20)\d\d\s*[-–]\s*(19|20)\d\d", s):
            continue  # dates and year ranges are not phone numbers
        if re.fullmatch(r"[\d.,]+", s) and not s.startswith("0"):
            continue  # a bare 1234567 or 1.234.567 is a count or a price, not a phone
        if re.fullmatch(r"\d{2,5}\s*[-–]\s*\d{2,5}", s):
            continue  # 1200-1400 is a range (hours, prices), not a phone
        return s
    return None


def parse_count(text):
    return _parse_count(text or "")


@functools.lru_cache(maxsize=200_000)
def _parse_count(text):
    if not _HAS_DIGIT.search(text):
        return None
    m = re.search(rf"([\d][\d,.]*\s?[KkMm]?)\s*(?:global\s+)?(?:{COUNT_WORDS})\b", text, re.I)
    if not m:
        return None
    s = m.group(1).strip()
    mult = 1000 if s[-1] in "Kk" else 1_000_000 if s[-1] in "Mm" else 1
    s = s.rstrip("KkMm").strip()
    if mult == 1 and re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s):
        s = re.sub(r"[.,]", "", s)  # 1.234 Bewertungen / 1,234 reviews: a count has no decimals
    v = to_number(s)
    return None if v is None else int(v * mult)


# 16 Dec 2026, kind "replies" (discussion pages only; no other page type has a field of this kind): the number of
# replies, answers or comments of a thread, "12 replies", "Antworten: 4", "3 answers". A bare number is taken only from
# an element that names replies (cand_modes.element_candidates, hint_candidates).
REPLY_WORDS = (r"repl(?:y|ies)|answers?|comments?|responses?|antwort(?:en)?|kommentare?|beitr[aä]ge?|réponses?|commentaires?"
               r"|respuestas?|comentarios?|respostas?|comentários?|rispost[ae]|commenti|yanıt(?:lar)?|cevap(?:lar)?|yorum(?:lar)?"
               r"|ответ(?:а|ов|ы)?|комментари(?:й|я|ев)|сообщени(?:е|я|й)|odpowied(?:ź|zi)|komentarz(?:e|y)?|reacties?|antwoorden"
               r"|svar|kommentarer|回复|评论|コメント|返信|답변|댓글")
_REPLIES_AFTER = re.compile(rf"(?<![\d.,])(\d{{1,3}}(?:[.,\s]\d{{3}})+|\d{{1,6}}(?:[.,]\d)?\s?[KkMm]?)\s*(?:{REPLY_WORDS})(?![a-zA-Z])", re.I)
_REPLIES_BEFORE = re.compile(rf"(?:{REPLY_WORDS})\s*[:：(]?\s*(\d{{1,3}}(?:[.,\s]\d{{3}})+|\d{{1,6}})(?![\d.,:/-])", re.I)


def parse_replies(text):
    t = text or ""
    if not _HAS_DIGIT.search(t):
        return None
    m = _REPLIES_AFTER.search(t) or _REPLIES_BEFORE.search(t)
    if not m:
        return None
    s = m.group(1).strip()
    mult = 1000 if s[-1] in "Kk" else 1_000_000 if s[-1] in "Mm" else 1
    s = s.rstrip("KkMm").strip()
    if mult == 1:
        s = re.sub(r"[.,\s]", "", s) if re.fullmatch(r"\d{1,3}(?:[.,\s]\d{3})+", s) else s
    v = to_number(s)
    return None if v is None else int(v * mult)


def rx(pattern, conv=lambda m: clean_ws(m.group(0))):
    r = re.compile(pattern, re.I)
    return lambda text: (conv(m) if (m := r.search(text or "")) else None)


PARSERS = {
    "price": parse_price,
    "rating": parse_rating,
    "count": parse_count,
    "beds": rx(r"(\d+(?:\.\d)?)\s*(?:bd|beds?|bedrooms?)\b", lambda m: to_number(m.group(1))),
    "baths": rx(r"(\d+(?:\.\d)?)\s*(?:ba|baths?|bathrooms?)\b", lambda m: to_number(m.group(1))),
    "area": rx(r"(\d[\d,]*)\s*(sq\.?\s?ft|sqft|square feet|m²|m2|sq\.?\s?m)", lambda m: {"value": to_number(m.group(1)), "unit": m.group(2)}),
    "mileage": rx(r"(\d[\d,]*)\s*(mi\.?|miles|km)\b", lambda m: {"value": to_number(m.group(1)), "unit": m.group(2).rstrip(".")}),
    "year": rx(r"\b(19[5-9]\d|20[0-4]\d)\b", lambda m: int(m.group(1))),
    "percent": rx(r"[+\-−]?\d+(?:[.,]\d+)?\s?%", lambda m: to_number(m.group(0).replace("−", "-").rstrip("% "))),
    "bigmoney": rx(r"\$?\s?\d+(?:\.\d+)?\s?(?:T|B|M|trillion|billion|million)\b"),
    "phone": parse_phone,
    "date": lambda text: (lambda f: f[0] if f else None)(find_date(text)),  # 10 languages + numeric forms (ai/dates.py)
    "duration": rx(r"\d+\s*(?:hrs?|hours?|mins?|minutes?|weeks?|months?)(?:\s*\d+\s*(?:mins?|minutes?))?"),
    "servings": rx(r"(?:serves|servings|yield|porciones|porções|porzioni|portionen|portions?|personen|persone|personnes|kişilik|osób)\D{0,8}?(\d{1,3})\b"
                   r"|(\d{1,3})\s*(?:servings|porciones|porções|porzioni|portionen|portions|personen|persone|personnes|kişilik|kisilik|osób|people)\b",
                   lambda m: int(m.group(1) or m.group(2))),
    "version": rx(r"\bv?\d+\.\d+(?:\.\d+)?(?:[a-z]+\d*)?\b"),
    "address": rx(r"\b\d{1,6}\s+[A-Za-z0-9 .'#-]{2,40},\s*[A-Za-z .'-]{2,30},?\s*(?:[A-Z]{2}\s*\d{5}(?:-\d{4})?|\d{4,5}\s+[A-Za-z .-]+|[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})"),
    # a labelled code with at least one digit ("Model: Apple" is not a code)
    "replies": parse_replies,
    "code": rx(r"(?<!\w)(?:ASIN|SKU|UPC|EAN|GTIN|MPN|ISBN|Model(?:\s*(?:No\.?|Number|#))?|Art\.?\s*-?\s*Nr|Artikel(?:nummer|-Nr)|Réf(?:érence)?"
               r"|Ref\.?\s*No\.?|Ref(?:erencia)?|Código|Codice|K[oó]d(?:\s*produktu)?|Stok\s*Kodu|Ürün\s*Kodu|Артикул|Item\s*(?:#|No\.?|Number|Code)"
               r"|Part\s*(?:#|No\.?|Number)|Product\s*(?:Code|ID|No\.?)|Stock\s*(?:#|No\.?|Number)|Article\s*(?:No\.?|Number))(?!\w)\W{0,4}"
               r"((?=[\w-]*\d)[A-Z0-9][\w-]{3,24})", lambda m: m.group(1)),
}

# RE_FINDERS=1 (16 Dec 2026, off by default; a model must be trained with it): bedrooms, bathrooms and area in the forms
# listing portals print and the three patterns above miss ("2 Full Baths", "Total Bathrooms: 3", "Square Feet: 1,021",
# "0.41 Acres"): ai/re_finders.py. Only the kinds beds, baths and area change; only real-estate fields have them.
if os.environ.get("RE_FINDERS") == "1":
    import re_finders
    PARSERS.update(re_finders.PARSERS)

# ---------- JSON-LD / meta lookups ----------

LD_KEYS = {
    # 16 Dec 2026, kind "replies" (discussion pages only): the thread's count of replies, answers or comments; when both
    # are absent, structured() reads interactionStatistic (CommentAction) as well (_ld_comment_action)
    "replies": ["commentCount", "answerCount", "mainEntity.commentCount", "mainEntity.answerCount"],
    "title": ["name", "headline", "title"],
    "price": ["offers.price", "offers.lowPrice", "offers.0.price", "price", "baseSalary.value.value", "baseSalary.value.minValue", "offers.priceSpecification.price"],
    "currency": ["offers.priceCurrency", "offers.0.priceCurrency", "priceCurrency", "baseSalary.currency"],
    "rating": ["aggregateRating.ratingValue"],
    "count": ["aggregateRating.reviewCount", "aggregateRating.ratingCount"],
    "org": ["brand.name", "brand", "hiringOrganization.name", "organizer.name", "manufacturer.name", "publisher.name", "provider.name", "seller.name", "offers.seller.name"],
    "person": ["author.name", "author.0.name", "author", "director.name", "director.0.name", "creator.name", "creator.0.name"],
    "date": ["datePublished", "startDate", "datePosted", "dateCreated", "releaseDate", "uploadDate"],
    "address": ["address", "jobLocation.address", "location.address", "location.name", "jobLocation.0.address"],
    "phone": ["telephone"],
    "code": ["sku", "gtin13", "gtin12", "gtin", "mpn", "productID"],
    "text": ["description"],
    "image": ["image.url", "image.0", "image", "thumbnailUrl"],
    "duration": ["totalTime", "timeRequired"],
    "duration_prep": ["prepTime"],
    "duration_cook": ["cookTime"],
    "steps": ["recipeInstructions"],
    "calories": ["nutrition.calories"],
    "category": ["recipeCategory", "category"],
    "cuisine": ["recipeCuisine"],
    "breadcrumbs": [],
    "servings": ["recipeYield"],
    "list": ["recipeIngredient"],
    "year": ["vehicleModelDate", "modelDate", "productionDate"],
    "mileage": ["mileageFromOdometer.value"],
    "beds": ["numberOfRooms", "numberOfBedrooms"],
    "baths": ["numberOfBathroomsTotal"],
    "area": ["floorSize.value"],
    "version": ["softwareVersion"],
    "price_range": ["priceRange"],
    "section": ["articleSection"],
    "bool": ["offers.availability", "offers.0.availability", "jobLocationType"],
}
META_KEYS = {
    "title": ["og:title", "twitter:title"],
    "price": ["product:price:amount", "og:price:amount", "price"],
    "currency": ["product:price:currency", "og:price:currency", "priceCurrency"],
    "text": ["description", "og:description", "twitter:description"],
    "image": ["og:image", "twitter:image"],
    "person": ["author", "article:author"],
    "date": ["article:published_time", "datePublished", "pubdate"],
    "section": ["article:section"],
    "org": ["og:site_name"],
    "bool": ["product:availability", "og:availability", "availability"],
}


def iso_duration(v):
    """PT1H30M -> {"minutes": 90, "text": "1 h 30 min"}; plain text passes through."""
    s = str(v)
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?", s.strip())
    if not m or not any(m.groups()):
        return clean_ws(s) or None
    mins = int(m.group(1) or 0) * 1440 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)
    h, mm = divmod(mins, 60)
    return {"minutes": mins, "text": (f"{h} h " if h else "") + (f"{mm} min" if mm or not h else "").strip()}


# words that head recipe sections, in the languages we see most
ING_WORDS = ["ingredients", "malzemeler", "malzeme listesi", "zutaten", "ingrédients", "ingredientes", "ingredienti", "ingrediënten"]
STEP_WORDS = ["instructions", "directions", "method", "preparation", "steps", "how to make", "yapılışı", "hazırlanışı",
              "tarifin yapılışı", "nasıl yapılır", "zubereitung", "préparation", "preparación", "elaboración", "procedimento", "bereiding"]


def section_list(page, words, limit=60):
    """Items of the list that follows a heading/label such as 'Malzemeler' or 'Instructions'."""
    for el in page.doc.iter():
        if not isinstance(el.tag, str) or el.tag in ("script", "style", "a", "button", "option", "nav", "footer"):
            continue
        own = clean_ws(el.text or "").lower().rstrip(":?！!. ")
        if not own or len(own) > 40 or not any(own == w or own.startswith(w + " ") or own.endswith(" " + w) for w in words):
            continue
        # the first list after the heading: inside the parent, or in the following siblings
        cur = el
        for _ in range(4):
            sib = cur.getnext()
            hops = 0
            while sib is not None and hops < 4:
                lis = sib.xpath(".//li") if isinstance(sib.tag, str) else []
                if sib.tag in ("ul", "ol") or lis:
                    out = [clean_ws(li.text_content()) for li in (sib.xpath("./li") if sib.tag in ("ul", "ol") else lis)]
                    out = [x for x in out if 1 < len(x) < 600]
                    if len(out) >= 2:
                        return out[:limit]
                ps = sib.xpath(".//p") if isinstance(sib.tag, str) else []
                if len(ps) >= 2:
                    out = [clean_ws(x.text_content()) for x in ps]
                    out = [x for x in out if 10 < len(x) < 800]
                    if len(out) >= 2:
                        return out[:limit]
                sib = sib.getnext()
                hops += 1
            cur = cur.getparent()
            if cur is None:
                break
    return None


def recipe_times(page):
    """'15dk Hazırlık, 30dk Pişirme' / 'Prep time: 15 mins' -> {'prep': 15, 'cook': 30}"""
    t = page.text(60000).lower()
    out = {}
    unit = r"(?:dk|dakika|min|mins|minutes|minuten|minutos)"
    for key, words in (("prep", "hazırlık|hazirlik|prep|preparation|zubereitungszeit|préparation"),
                       ("cook", "pişirme|pisirme|cook|cooking|kochzeit|backzeit|cuisson|cocción"),
                       ("total", "toplam|total|gesamtzeit")):
        m = re.search(rf"(\d+)\s*{unit}\.?\s*(?:{words})", t) or re.search(rf"(?:{words})(?:\s*time)?\s*:?\s*(\d+)\s*{unit}", t)
        if m:
            out[key] = int(m.group(1))
    return out


def recipe_servings(page):
    t = page.text(60000)
    m = re.search(r"(\d+)\s*(?:kişilik|kisilik|porsiyon|servings|portionen|personnes|porciones|persone)", t, re.I) \
        or re.search(r"(?:serves|servings|yield|porsiyon)\s*:?\s*(\d+)", t, re.I)
    return int(m.group(1)) if m else None


def breadcrumbs(page):
    for node in page.ld:
        if isinstance(node, dict) and ld_type(node) == "BreadcrumbList":
            out = []
            for it in node.get("itemListElement", []):
                if isinstance(it, dict):
                    n = it.get("name") or (it.get("item") or {}).get("name") if isinstance(it.get("item"), dict) else it.get("name")
                    if n:
                        out.append(clean_ws(n))
            if out:
                return out
    els = page.doc.xpath("//*[contains(translate(@class,'BREADCUMB','breadcumb'),'breadcrumb') or @aria-label='breadcrumb' or @aria-label='Breadcrumb']")
    if els:
        items = [clean_ws(a.text_content()) for a in els[0].xpath(".//a|.//li")]
        items = [x for i, x in enumerate(items) if x and x not in items[:i] and len(x) < 60]
        return items or None
    return None


def ld_get(node, path):
    cur = node
    for k in path.split("."):
        if isinstance(cur, list):
            if k.isdigit() and int(k) < len(cur):
                cur = cur[int(k)]
                continue
            cur = cur[0] if cur else None
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    if isinstance(cur, list) and cur and not isinstance(cur[0], (dict, list)) and path.split(".")[-1] not in ("recipeIngredient",):
        cur = cur[0] if path.split(".")[-1] in ("image", "author") else cur
    return cur


def ld_type(node):
    t = node.get("@type", "")
    return t[0] if isinstance(t, list) and t else t


def norm_value(kind, v):
    """Turn a raw structured value into the field's shape."""
    if v is None or v == "" or v == []:
        return None
    if kind == "address" and isinstance(v, dict):
        parts = [v.get(k) for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry")]
        parts = [p if isinstance(p, str) else (p or {}).get("name") if isinstance(p, dict) else None for p in parts]
        return ", ".join(p for p in parts if p) or None
    if kind == "image" and isinstance(v, list):
        v = v[0] if v else None
    if kind == "replies" and not isinstance(v, (dict, list, bool)):
        # 16 Dec 2026 (discussion pages only): a declared count, 5, "5" or "1,903"; text such as "12 replies" is parsed
        s = str(v).strip()
        n = v if isinstance(v, (int, float)) else to_number(s) if re.fullmatch(r"\d[\d.,\s]*", s) else parse_replies(s)
        if isinstance(n, dict):
            n = n.get("value")
        return int(n) if isinstance(n, (int, float)) and n >= 0 and float(n).is_integer() else None
    if isinstance(v, dict):
        if kind == "image":
            v = v.get("url") or v.get("contentUrl") or v.get("contentURL") or v.get("thumbnail") or v.get("@id")
        else:
            v = v.get("name") or v.get("url") or v.get("value") or v.get("@id")
    if kind in ("price", "rating", "count", "beds", "baths", "area", "mileage", "year", "servings"):
        if isinstance(v, (int, float)):
            return v
        p = PARSERS.get(kind)
        n = to_number(v) if re.fullmatch(r"[\d.,\s]+", str(v).strip()) else (p(str(v)) if p else None)
        if isinstance(n, dict):
            n = n.get("value")
        return n
    if kind == "bool":
        s = str(v).lower()
        if "instock" in s or "in stock" in s or "telecommute" in s or s in ("true", "yes"):
            return True
        if "outofstock" in s or "soldout" in s or "discontinued" in s or s in ("false", "no"):
            return False
        return None
    if kind == "list":
        return [clean_ws(str(x)) for x in v] if isinstance(v, list) else [clean_ws(str(v))]
    if kind == "steps":
        out = []
        for st in (v if isinstance(v, list) else [v]):
            if isinstance(st, dict) and st.get("itemListElement"):
                out += [clean_ws(x.get("text") or x.get("name") or "") for x in st["itemListElement"] if isinstance(x, dict)]
            elif isinstance(st, dict):
                out.append(clean_ws(st.get("text") or st.get("name") or ""))
            else:
                out.append(clean_ws(str(st)))
        return [x for x in out if x] or None
    if kind in ("duration", "duration_prep", "duration_cook"):
        return iso_duration(v)
    if kind == "calories":
        n = to_number(re.sub(r"[^\d.,]", "", str(v)) or "x")
        return n
    if kind in ("category", "cuisine"):
        return ", ".join(clean_ws(str(x)) for x in v) if isinstance(v, list) else clean_ws(str(v))
    if kind == "person" and isinstance(v, list):
        v = ", ".join(clean_ws(x.get("name") if isinstance(x, dict) else str(x)) for x in v)
    if isinstance(v, list):
        v = v[0] if v else None
    return clean_ws(str(v))[:1000] if v is not None else None


MAIN_TYPES = ("Product", "JobPosting", "NewsArticle", "Article", "BlogPosting", "Recipe", "Event", "Hotel", "LodgingBusiness",
              "LocalBusiness", "Restaurant", "Movie", "Book", "VideoGame", "SoftwareApplication", "MobileApplication", "Course",
              "Car", "Vehicle", "SingleFamilyResidence", "House", "Apartment", "Residence", "RealEstateListing", "Offer", "TVSeries",
              "SoftwareSourceCode", "WebPage")


def ld_nodes(page):
    """Main-entity JSON-LD nodes first."""
    def rank(n):
        t = ld_type(n)
        return MAIN_TYPES.index(t) if t in MAIN_TYPES else len(MAIN_TYPES)
    return sorted([n for n in page.ld if isinstance(n, dict)], key=rank)


# RE_MARKUP_GUARD=1 (16 Dec 2026, off by default): two slips of the markup reader seen on the 8 portals of the competitor
# run, where its value is served without a question: the address taken from a breadcrumb's itemprop="name" (19 pages
# of one portal answered "Home") and a declared floor area under 10 (4 pages). With the switch the reader gives no
# value there and the model is asked. Training rows are built with the page's markup hidden, so they do not change.
RE_MARKUP_GUARD = os.environ.get("RE_MARKUP_GUARD") == "1"
# RE_AGENT_GUARD=1 (16 Dec 2026, off by default): on one portal of the same 8 the page's data holds the agency as a
# RealEstateAgent node, and the reader served its name as the listing's title ("Foxtons" on 17 of 18 pages, 9 of them
# judged wrong) and once its office as the listing's address. With the switch the reader passes over the nodes of an
# agent or a business, as it already does for Organization: the next source answers, else the model is asked.
RE_AGENT_GUARD = os.environ.get("RE_AGENT_GUARD") == "1"
AGENT_LD_TYPES = ("RealEstateAgent", "LocalBusiness", "Person")
# RE_LANG=1 (16 Dec 2026, phase 3, off by default): numberOfRooms is a room count, never the bedrooms (17 bedroom values
# of the first real-estate gate were a portal's room count). ai/re_finders.py holds the rest of the switch.
RE_LANG = os.environ.get("RE_LANG") == "1"


def _title_shown(page, v):
    """RE_MARKUP_GUARD: does the page show this declared title, in its visible text or in its <title>? On one portal
    of that run the declared name ("Flat for Sale in E8 3DL") was shown nowhere and the page's own title was another
    (16 of the 18 declared titles the page did not show were wrong; 124 of the 125 it did show were right)."""
    key = re.sub(r"[\W_]+", "", str(v).casefold())
    if not key:
        return False
    if getattr(page, "_flat_shown", None) is None:
        page._flat_shown = re.sub(r"[\W_]+", "", (page.text(10**6) + " " + (getattr(page, "title_tag", "") or "")).casefold())
    return key in page._flat_shown


def _ld_comment_action(node):
    """16 Dec 2026 (kind "replies", discussion pages only): the userInteractionCount of the node's interactionStatistic
    whose interactionType is CommentAction (schema.org), the count forum software declares when it gives no
    commentCount; the comparison's emulated served reader counts the same value."""
    me = node.get("mainEntity")
    st = node.get("interactionStatistic") or (me.get("interactionStatistic") if isinstance(me, dict) else None)
    for x in (st if isinstance(st, list) else [st]):
        if not isinstance(x, dict):
            continue
        it = x.get("interactionType")
        it = (it.get("@type") or it.get("@id") or "") if isinstance(it, dict) else str(it or "")
        if "CommentAction" in str(it):
            return norm_value("replies", x.get("userInteractionCount"))
    return None


def structured(page, field):
    """JSON-LD then meta. Returns (value, locator) or (None, None)."""
    kind = field["kind"]
    name = field["name"]
    key = "count" if kind == "count" else kind
    if name == "original_price":
        return None, None  # never the structured price
    for node in ld_nodes(page):
        t = ld_type(node)
        if t in ("BreadcrumbList", "WebSite", "SearchAction", "Organization", "ItemList", "ImageObject") and kind not in ("org",):
            continue
        if RE_AGENT_GUARD and t in AGENT_LD_TYPES and kind not in ("org",):
            continue   # the agency's own node: its name and office are not the listing's
        for path in LD_KEYS.get(key, []):
            if RE_LANG and key == "beds" and path == "numberOfRooms":
                continue   # a room count is not a bedroom count
            v = norm_value(kind, ld_get(node, path))
            if RE_MARKUP_GUARD and kind == "area" and isinstance(v, (int, float)) and v < 10:
                continue   # a floor area of 1 or 3 is the site's own slip ("1.676 sq ft" declared as 1): ask the model instead
            if RE_MARKUP_GUARD and kind == "title" and v is not None and not _title_shown(page, v):
                continue   # a declared name the page shows nowhere: try the next source, else the model is asked
            if v is not None:
                return v, f"ld:{t}:{path}"
        if kind == "replies":   # 16 Dec 2026, discussion only: no commentCount or answerCount on this node
            v = _ld_comment_action(node)
            if v is not None:
                return v, f"ld:{t}:interactionStatistic.CommentAction"
    for k in META_KEYS.get(key, []):
        if k in page.meta:
            v = norm_value(kind, page.meta[k])
            if RE_MARKUP_GUARD and kind == "title" and v is not None and not _title_shown(page, v):
                continue
            if v is not None:
                return v, f"meta:{k}"
    props = [ITEMPROP.get(name, name)] + [p.split(".")[-1] for p in LD_KEYS.get(key, []) if not p.split(".")[-1].isdigit()]
    for prop in dict.fromkeys(props):
        if RE_MARKUP_GUARD and kind == "address" and prop == "name":
            continue   # "location.name" above turns into a bare itemprop="name": the first one is a breadcrumb ("Home")
        if RE_LANG and kind == "beds" and prop == "numberOfRooms":
            continue   # a room count is not a bedroom count
        v = itemprop_value(page, prop, kind)
        if RE_MARKUP_GUARD and kind == "title" and v is not None and not _title_shown(page, v):
            continue
        if v is not None:
            return v, f"itemprop:{prop}"
    return None, None


def itemprop_value(page, prop, kind):
    els = page.itemprops.get(prop, [])
    if not els:
        return None
    if kind in ("list", "steps"):
        out = []
        for el in els:
            lis = el.xpath(".//li")
            out += [clean_ws(x.text_content()) for x in lis] if lis else [clean_ws(el.get("content") or el.text_content())]
        out = [x for x in out if x]
        return out or None
    el = els[0]
    raw = el.get("content") or el.get("datetime") or el.get("href") if el.tag in ("meta", "link", "time") else (el.get("content") or el.get("datetime") or clean_ws(el.text_content()))
    return norm_value(kind, raw)


ITEMPROP = {"title": "name", "review_count": "reviewCount", "rating": "ratingValue", "published": "datePublished", "currency": "priceCurrency"}

# ---------- DOM candidates ----------

def stable_classes(el):
    return [c for c in (el.get("class") or "").split() if c and not re.search(r"\d{2,}|^(css|sc|jsx|emotion|tw)-|__[a-z0-9]{5,}$", c)][:2]


def locator_for(el):
    """Short class/id-based xpath for el (up to 3 levels), replayable on sibling pages."""
    parts = []
    cur = el
    for _ in range(3):
        if cur is None or not isinstance(cur.tag, str) or cur.tag in ("html", "body"):
            break
        if cur.get("id") and not re.search(r"\d{3,}", cur.get("id")):
            parts.append(f"{cur.tag}[@id='{cur.get('id')}']")
            break
        cls = stable_classes(cur)
        parts.append(cur.tag + "".join(f"[contains(concat(' ',normalize-space(@class),' '),' {c} ')]" for c in cls))
        cur = cur.getparent()
    return "//" + "//".join(reversed(parts))


def small_elements(page, maxlen=160):
    return page.small(maxlen)


def context_of(el, n=90):
    p = el.getparent()
    ctx = clean_ws(p.text_content()) if p is not None else ""
    cls = " ".join(stable_classes(el) + (stable_classes(p) if p is not None else []))
    return (ctx[:n] + (f" [class: {cls}]" if cls else "")).strip()


HINTS = {
    "person": ["author", "byline", "by-line", "writer", "creator", "director", "contributor", "chef"],
    "org": ["brand", "company", "employer", "organizer", "organiser", "seller", "dealer", "provider", "store", "manufacturer",
            "publisher", "developer", "hiring", "partner", "vendor", "merchant"],
    "address": ["address", "location", "street", "locality", "venue", "neighborhood"],
    "date": ["date", "time", "published", "posted", "timestamp", "release"],
    "code": ["sku", "asin", "upc", "model-number", "item-number", "product-id", "mpn", "p-code", "product-code", "productcode",
             "product_code", "item-code", "itemcode", "article-number", "artnr", "art-nr", "product-reference", "product-ref",
             "part-number", "partnumber", "model-no", "ref-no"],
    "price": ["price", "cost", "amount", "salary", "pay"],
    "rating": ["rating", "stars", "score"],
    "count": ["review-count", "reviewcount", "rating-count", "ratingcount", "reviews", "ratings", "votes"],
    "duration": ["time", "duration", "length"],
    "year": ["year"], "mileage": ["mileage", "miles", "odometer"],
    "phone": ["phone", "tel"],
    "replies": ["reply-count", "replycount", "replies", "reply_count", "comment-count", "commentcount", "comments-count", "comment_count",
                "answer-count", "answercount", "answers", "responses", "num-comments", "numcomments"],
    # kind "poster" (discussion pages only, 16 Dec 2026): the member who wrote the first post, a name or a handle
    "poster": ["author", "username", "user-name", "user_name", "poster", "postedby", "posted-by", "posted_by", "byline", "nickname",
               "display-name", "displayname", "member-name", "membername", "creator", "userlink", "user-link", "profile-name"],
}
LABELS = {
    "person": ["author", "by", "written by", "director", "directed by", "creator", "created by", "chef", "recipe by",
               "autor", "auteur", "autore", "yazar", "автор", "auteur(s)", "regie", "réalisateur", "director/a",
               "twórca", "twórcy", "reżyseria", "reżyser", "regisseur", "réalisé par", "dirigida por", "dirigido por", "diretor",
               "regista", "yönetmen", "режиссёр", "режиссер", "developer", "developers", "entwickler", "développeur",
               "desarrollador", "sviluppatore", "geliştirici", "разработчик", "producent", "publisher", "door", "von", "par", "por"],
    "org": ["brand", "company", "manufacturer", "seller", "sold by", "ships from", "dealer", "organizer", "organised by",
            "organized by", "provider", "offered by", "publisher", "developer", "employer", "hiring company", "brand name",
            "marke", "hersteller", "marque", "fabricant", "marca", "fabricante", "merk", "fabrikant", "marka", "üretici",
            "produttore", "producent", "бренд", "производитель", "verkäufer", "vendeur", "vendedor", "venditore", "satıcı"],
    "address": ["address", "location", "venue", "where", "located in", "adresse", "anschrift", "dirección", "direccion",
                "endereço", "indirizzo", "adres", "адрес", "ubicación", "localização", "standort", "lieu", "konum"],
    "date": ["date", "published", "posted", "released", "release date", "start date", "starts", "when", "updated", "date posted",
             "datum", "veröffentlicht", "publié", "publié le", "fecha", "publicado", "data", "pubblicato", "tarih", "дата",
             "erscheinungsdatum", "date de sortie", "fecha de lanzamiento", "yayın tarihi"],
    "code": ["sku", "asin", "upc", "model", "model number", "item number", "item model number", "mpn", "isbn", "ean", "gtin",
             "product code", "product id", "part number", "item #", "item no.", "art.-nr.", "art.-nr", "art.nr.", "artikelnummer",
             "artikel-nr.", "réf.", "référence", "ref.", "referencia", "código", "codice", "kod produktu", "stok kodu", "ürün kodu",
             "артикул", "modelo", "modèle", "modell", "modelnummer", "numéro de modèle", "kód", "kod", "ref no", "ref no.",
             "ref. no.", "reference", "reference no", "stock no", "stock no.", "stock number", "product no", "product no.",
             "article no", "article no.", "article number", "item code", "kód produktu", "katalog no"],
    "duration": ["total time", "duration", "total", "cook time", "time"],
    "servings": ["servings", "serves", "yield"],
    "year": ["year", "model year"], "mileage": ["mileage", "miles"],
    "phone": ["phone", "telephone", "call", "tel", "tel.", "telefon", "téléphone", "teléfono", "telefone", "telefono", "телефон"],
    "replies": ["replies", "answers", "comments", "responses", "antworten", "kommentare", "réponses", "respuestas", "comentarios",
                "respostas", "risposte", "commenti", "yanıtlar", "cevaplar", "ответы", "ответов", "odpowiedzi", "reacties"],
    "poster": ["posted by", "asked by", "started by", "written by", "created by", "author", "by", "von", "geschrieben von", "autor",
               "auteur", "écrit par", "autore", "publicado por", "escrito por", "автор", "yazar"],
}


def _attrs(el):
    return " ".join(filter(None, [el.get("class"), el.get("id"), el.get("itemprop"), el.get("data-testid"), el.get("data-test"),
                                  el.get("rel"), el.get("aria-label")])).lower()


def _clean_value(kind, txt):
    txt = clean_ws(txt)
    if kind == "person":
        txt = re.sub(r"^(by|written by|author:?|directed by|recipe by)\s+", "", txt, flags=re.I)
        txt = txt.strip(" |/·•-–—,:")  # "|EFE", "- Redacción"
        if re.search(r"(?<!\w)\d+(?!\w)", txt) or len(txt) > 80:
            return None  # names carry no dates or counts ("von 5 Sternen", "by 12 May 2026")
    if kind == "org":
        txt = re.sub(r"^(visit the|brand:?|sold by|by)\s+", "", txt, flags=re.I)
        txt = re.sub(r"\s+store$", "", txt, flags=re.I)
    if kind == "rating":
        v = parse_rating(txt)
        if v is None and (m := re.match(r"^(\d(?:[.,]\d{1,2})?)(?:\s|$|\(|/)", txt)):
            v = to_number(m.group(1).replace(",", "."))
        return v if v is not None and 0 < v <= 10 else None
    if kind == "count":
        # an element named review-count usually holds just "(1.234)" or "1,234"
        v = parse_count(txt)
        if v is None and (m := re.fullmatch(r"\(?\s*(\d{1,3}(?:[.,\s]\d{3})+|\d{1,7})\s*\)?", txt)
                          or re.search(r"\((\d{1,3}(?:[.,\s]\d{3})+|\d{1,7})\)", txt)):
            v = int(re.sub(r"[.,\s]", "", m.group(1)))
        return v
    if kind == "poster":
        # a name or a handle ("jane_d42"): short, a few words, never a date line or a sentence
        txt = re.sub(r"^(posted by|asked by|started by|written by|created by|by|von|autor|author)\s*[:：]?\s+", "", txt, flags=re.I)
        txt = txt.strip(" |/·•-–—,:")
        if not 1 < len(txt) <= 40 or len(txt.split()) > 4 or re.search(r"\d{1,2}[./:-]\d{1,2}|\b(?:19|20)\d\d\b", txt):
            return None
        return txt
    if kind == "replies":
        # an element named reply-count usually holds just "12" or "(12)"
        v = parse_replies(txt)
        if v is None and (m := re.fullmatch(r"\(?\s*(\d{1,3}(?:[.,\s]\d{3})+|\d{1,6})\s*\)?", txt)):
            v = int(re.sub(r"[.,\s]", "", m.group(1)))
        return v
    if kind == "price":
        # an element named offer-price often holds the bare number ("449"); the currency sits elsewhere
        v = parse_price(txt)
        if v is None and (m := re.fullmatch(rf"(?:from|dès|ab|desde|da|od|от)?\s*{NUM_RE}\s*\*?", txt, re.I)):
            n = price_number(m.group(1))
            v = {"value": n, "currency": None} if n else None
        return v
    if kind == "address":
        # the label or class already says "address"; the strict pattern below only knows US/UK formats
        return txt[:160] if re.search(r"\d", txt) and 5 < len(txt) <= 160 else PARSERS["address"](txt)
    if kind == "code":
        # "Cod Produs: 716", "SKU# AB-1": the value without its label; a code is short, a 200-char blob is not one
        m = re.match(r"^[^\d:：#]{2,30}[:：#]\s*(\S.*)$", txt)
        if m and re.search(r"\d", m.group(1)):
            txt = m.group(1).strip()
        return txt if 1 < len(txt) <= 60 else None
    if kind in PARSERS:
        v = PARSERS[kind](txt)
        return v
    return txt[:200] if 1 < len(txt) <= 200 else None


# "© 2026 Must Have Ideas Ltd", "© 2026, Velba s.r.o. Všechna práva vyhrazena", "Copyright © 2026 X | Powered by Shopify"
COPYRIGHT_RE = re.compile(r"(?:©|\(c\)|copyright)(?:\s*(?:©|copyright))?\s*(?:\d{4}(?:\s*[-–]\s*\d{4})?)?\s*[,.]?\s*"
                          r"([^\n©|•·]{2,60}?)\s*(?:,|\s[-–]\s|[|•·]|\.\s+(?=[^\W\d_])|\.?\s*$|all rights|tous droits|alle rechte"
                          r"|todos los derechos|tutti i diritti|wszelkie prawa|tüm hakları|všechna práva|все права|powered by)", re.I | re.M)


def site_names(page):
    """The site's own name where pages show it: the © line, the header logo, the <title> suffix, the domain name in the text."""
    out = []
    text = page.text(10**7)
    m = COPYRIGHT_RE.search(text[-4000:])
    if m:
        v = clean_ws(m.group(1)).strip(" -–")
        if 1 < len(v) <= 60 and re.search(r"[^\W\d_]", v):
            out.append({"value": v, "context": "© line", "locator": "site:copyright"})
    for el in page.doc.xpath("//*[contains(@class,'logo') or contains(@id,'logo')]")[:5]:
        alt = next((i.get("alt") for i in el.xpath(".//img[@alt]")), None)
        v = clean_ws(el.text_content()) or clean_ws(alt or el.get("alt") or el.get("title") or el.get("aria-label") or "")
        if 1 < len(v) <= 40:
            out.append({"value": v, "context": "logo", "locator": locator_for(el)})
            break
    parts = re.split(r"\s[|\-–—·•]\s", page.title_tag or "")
    if len(parts) > 1 and 1 < len(parts[-1].strip()) <= 40:
        out.append({"value": parts[-1].strip(), "context": "<title> suffix", "locator": "title:suffix"})
    from urllib.parse import urlparse
    labels = [p for p in (urlparse(page.url).hostname or "").split(".") if p != "www" and len(p) > 3]
    if labels:
        m = re.search(rf"(?<![\w.]){re.escape(max(labels, key=len))}(?:\.[a-z]{{2,3}}){{0,2}}(?!\w)", text, re.I)
        if m:
            out.append({"value": m.group(0), "context": "domain name", "locator": "site:domain"})
    return dedupe(out)


def hint_candidates(page, kind, limit=40):
    """Elements whose class/id/itemprop/testid names the field, plus <time>/<address> tags and label:value pairs."""
    out = []
    words = HINTS.get(kind, [])
    if kind == "date":
        for el in page.doc.xpath("//time"):
            v = el.get("datetime") or clean_ws(el.text_content())
            if v:
                out.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
    if kind == "address":
        for el in page.doc.xpath("//address"):
            v = clean_ws(el.text_content())
            if v:
                out.append({"value": v[:200], "context": "<address>", "locator": locator_for(el)})
    if kind == "person":
        for el in page.doc.xpath("//a[@rel='author']"):
            out.append({"value": clean_ws(el.text_content()), "context": "rel=author", "locator": locator_for(el)})
    if words:
        for el, a, txt in page.attr_els():
            if not any(w in a for w in words):
                continue
            v = _clean_value(kind, txt)
            if v is not None:
                out.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
            if len(out) >= limit:
                break
    if kind == "poster":
        # links to a member's profile: on a thread page the first ones after the page's own menu are the first post's
        n0 = len(out)
        for el in page.doc.xpath("//a[@rel='author' or contains(@href,'/user') or contains(@href,'/member') or contains(@href,'/profile')"
                                 " or contains(@href,'/u/') or contains(@href,'/author') or contains(@href,'/people/')"
                                 " or contains(@href,'action=profile') or contains(@href,'/account/')]")[:60]:
            v = _clean_value(kind, el.text_content())
            if v is not None:
                out.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
            if len(out) - n0 >= 12:
                break
    # label/value pairs: <dt>Brand</dt><dd>Sony</dd>, <th>SKU</th><td>…</td>, "Brand: Sony"
    labels = sorted(LABELS.get(kind, []), key=len, reverse=True)
    if labels:
        for el, own in page.label_els():
            # "Brand: Sony" / "Marke: Sony" (label up to the colon), "Brand" alone in a dt/th, or "By Jane Doe"
            low = own.lower()
            m = re.match(r"^(.{2,30}?)\s*[:：]\s*(.*)$", own)
            if m:
                # a text with its own "Label:" is that label or nothing ("Company Number: 1129" is not "company")
                if m.group(1).strip().lower() not in labels:
                    continue
                lab, rest = m.group(1).strip().lower(), m.group(2).strip()
            else:
                lab = next((x for x in labels if low == x or low.startswith(x + " ")), None)
                if lab is None:
                    continue
                rest = own[len(lab):].strip(" :")
            if not rest and el.tag not in ("dt", "th") and len(el):
                # <span>Kód: <span>1434</span></span>: the value is a child of the label element
                full = clean_ws(el.text_content())
                if len(own) < len(full) <= 120 and full.lower().startswith(own.lower()):
                    rest = full[len(own):].strip(" :")
            target = None
            if rest and el.tag not in ("dt", "th"):
                v = _clean_value(kind, rest)
                if v is not None:
                    out.append({"value": v, "context": f"{lab}: {rest[:60]}", "locator": locator_for(el)})
                    continue
            target = el.getnext()
            if target is None and el.getparent() is not None:
                target = el.getparent().getnext()
            if target is not None and isinstance(target.tag, str):
                v = _clean_value(kind, target.text_content())
                if v is not None:
                    out.append({"value": v, "context": f"{lab}: {clean_ws(target.text_content())[:60]}", "locator": locator_for(target)})
    return out


def dom_candidates(page, field, limit=15):
    kind = field["kind"]
    if kind in ("image", "text") or field["name"] == "original_price":
        import product_finders as pf  # main image, description, struck-through price (product_finders.py)
        if kind == "image":
            return pf.image_candidates(page, limit=min(limit, 12))
        if kind == "text":
            return pf.description_candidates(page, limit=min(limit, 8))
        return dedupe(pf.strike_prices(page) + _dom_candidates(page, field, limit=limit))[:limit]
    hinted = hint_candidates(page, kind)
    base = _dom_candidates(page, field, limit=limit)
    if kind == "title":
        # a home or business page's title is often just the site's name
        return dedupe(base + site_names(page))[:limit]
    if kind in ("org", "person"):
        # the site's own name is the brand of a single-brand store and the author of an unsigned news story: keep a slot for it
        return dedupe(hinted[: limit - 4] + site_names(page) + base)[:limit]
    return dedupe(hinted + base)[:limit]


def _dom_candidates(page, field, limit=12):
    kind = field["kind"]
    if kind == "title":
        out = []
        for i, el in enumerate(page.doc.xpath("//h1")[:3]):
            t = clean_ws(el.text_content())
            if t:
                out.append({"value": t[:300], "context": "h1", "locator": locator_for(el)})
        if page.title_tag:
            out.append({"value": re.split(r"\s[|\-–—:]\s", page.title_tag)[0], "context": "<title>", "locator": "title"})
        return dedupe(out)[:limit]
    pre = []
    if kind == "rating":
        # elements named rating/star first, then every short text with a rating phrase ("IMDb-score 8.1 / 10")
        for el in page.doc.xpath("//*[contains(@class,'rating') or contains(@class,'star')]")[:30]:
            v = parse_rating((el.get("class") or "") + " " + clean_ws(el.text_content())[:80] + " " + (el.get("aria-label") or "") + " " + (el.get("title") or ""))
            if v is not None and 0 < v <= 10:
                pre.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
    parser = PARSERS.get(kind)
    if not parser:
        return []
    out, seen_el = [], set()
    for el, txt in small_elements(page):
        v = parser(txt)
        if v is None or (kind == "rating" and not 0 < v <= 10):
            continue
        # keep the deepest element carrying the match
        if any(parser(clean_ws(c.text_content())) == v for c in el if isinstance(c.tag, str)):
            continue
        if id(el) in seen_el:
            continue
        seen_el.add(id(el))
        out.append({"value": v, "context": context_of(el), "locator": locator_for(el)})
        if len(out) >= 60:
            break
    return dedupe(pre + out)[:limit]


def dedupe(cands):
    seen, out = set(), []
    for c in cands:
        k = json.dumps(c["value"], sort_keys=True)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def replay(page, field, locator):
    """Read a field from a saved locator. Returns value or None."""
    kind = field["kind"]
    if locator.startswith("ld:"):
        _, t, path = locator.split(":", 2)
        for node in page.ld:
            if isinstance(node, dict) and ld_type(node) == t:
                v = norm_value(kind, ld_get(node, path))
                if v is not None:
                    return v
        return None
    if locator.startswith("meta:"):
        return norm_value(kind, page.meta.get(locator[5:]))
    if locator.startswith("itemprop:"):
        return itemprop_value(page, locator[9:], kind)
    if locator == "title":
        return re.split(r"\s[|\-–—:]\s", page.title_tag)[0] if page.title_tag else None
    if locator == "section:ingredients":
        return section_list(page, ING_WORDS)
    if locator == "section:steps":
        return section_list(page, STEP_WORDS)
    if locator == "title:suffix" or locator.startswith("site:"):
        return next((c["value"] for c in site_names(page) if c["locator"] == locator), None)
    try:
        els = page.doc.xpath(locator)
    except Exception:
        return None
    if not els:
        return None
    txt = clean_ws(els[0].text_content())
    if kind == "title":
        return txt[:300] or None
    if kind == "rating":
        return parse_rating((els[0].get("class") or "") + " " + txt[:80] + " " + (els[0].get("aria-label") or ""))
    p = PARSERS.get(kind)
    return p(txt) if p else (txt or None)


# ---------- listing items ----------

JUNK_NAME = re.compile(r"^(skip to|learn more|see more|view all|shop now|saving|loading|sponsored|advertisement|icon image|featured property image|read more|sign in|log in)\b", re.I)


def _abs(url, base):
    from urllib.parse import urljoin
    return urljoin(base, url) if url else None


def _item_from_ld(item, base):
    rec = {"name": item.get("name"), "url": _abs(item.get("url"), base),
           "price": norm_value("price", ld_get(item, "offers.price") or ld_get(item, "offers.lowPrice")),
           "currency": ld_get(item, "offers.priceCurrency"),
           "image": norm_value("image", item.get("image")),
           "rating": norm_value("rating", ld_get(item, "aggregateRating.ratingValue")),
           "review_count": norm_value("count", ld_get(item, "aggregateRating.reviewCount"))}
    return {k: v for k, v in rec.items() if v not in (None, "", [])}


def _item_from_dom(el, base):
    links = el.xpath(".//a[@href]")
    name = ""
    for h in el.xpath(".//h1|.//h2|.//h3|.//h4|.//*[contains(@class,'title') or contains(@class,'name')]|.//a[@title]|.//img[@alt]"):
        name = h.get("title") or h.get("alt") if h.tag in ("a", "img") else clean_ws(h.text_content())
        name = clean_ws(name or "")
        if len(name) > 2:
            break
    if not name and links:
        name = max((clean_ws(a.text_content()) for a in links), key=len, default="")
    txt = clean_ws(el.text_content())
    pr = parse_price(txt)
    img = None
    for i in el.xpath(".//img"):
        for a in ("data-src", "data-lazy-src", "data-original", "src", "srcset", "data-srcset"):
            v = (i.get(a) or "").split(",")[0].split(" ")[0]
            if v.startswith(("http", "/")) and not re.search(r"1x1|blank|placeholder|spacer|data:image", v, re.I):
                img = v
                break
        if img:
            break
    rating = parse_rating((" ".join(c.get("class") or "" for c in el.xpath(".//*[contains(@class,'rating') or contains(@class,'star')]"))) + " " + txt[:300])
    cnt = parse_count(txt)
    rec = {"name": name[:200] or None, "url": _abs(links[0].get("href"), base) if links else None,
           "price": pr["value"] if pr else None, "currency": pr["currency"] if pr else None,
           "image": _abs(img, base), "rating": rating if rating and 0 < rating <= 10 else None, "review_count": cnt}
    return {k: v for k, v in rec.items() if v not in (None, "", [])}


def items(page, limit=100):
    """Every repeated item on a listing/category/search page (computed once per page)."""
    if page._items is None:
        page._items = _items(page, limit)
    return page._items


def _items(page, limit=100):
    base = page.url
    best_ld = []
    for node in page.ld:
        if isinstance(node, dict) and ld_type(node) == "ItemList":
            out = []
            for it in node.get("itemListElement", [])[:limit]:
                item = it.get("item", it) if isinstance(it, dict) else {}
                if isinstance(item, dict):
                    rec = _item_from_ld(item, base)
                    if rec.get("name"):
                        out.append(rec)
            if len(out) > len(best_ld):
                best_ld = out
    # repeated blocks: the class signature that repeats most, with links, text, and ideally prices/images
    groups = {}
    for el in page.doc.xpath("//body//*[@class]"):
        cls = stable_classes(el)
        if cls:
            groups.setdefault(el.tag + "." + ".".join(cls), []).append(el)
    best = None
    for sig, els in groups.items():
        if len(els) < 4 or len(els) > 400:
            continue
        step = max(1, len(els) // 12)  # stats from a sample of ~12 blocks
        sample = els[::step][:12]
        if not all(e.xpath(".//a[@href]") or e.tag == "a" for e in sample[:3]):
            continue
        txts = [clean_ws(e.text_content()) for e in sample]
        avg = sum(len(t) for t in txts) / len(sample)
        if not (12 < avg < 800):
            continue
        price_frac = sum(1 for t in txts if PRICE_RE.search(t)) / len(sample)
        img_frac = sum(1 for e in sample if e.xpath(".//img")) / len(sample)
        links = sum(len(e.xpath(".//a[@href]")) for e in sample) / len(sample)
        score = len(els) * min(avg, 150) * (1 + 3 * price_frac + 0.5 * img_frac)
        if links > 6:
            score *= 0.2  # menus and footers: many links per block
        if re.search(r"nav|menu|footer|header|breadcrumb", sig, re.I) or els[0].xpath("ancestor::nav|ancestor::header|ancestor::footer"):
            score *= 0.1
        # prefer the outer card over its own inner pieces: penalise groups nested in another group of equal size
        if best is None or score > best[2]:
            best = (sig, els, score)
    if best:
        # climb to the outer card while each block has its own parent and the parent adds an image
        els = best[1]
        for _ in range(3):
            parents = [e.getparent() for e in els]
            if any(p is None for p in parents) or len({id(p) for p in parents}) != len(els):
                break
            if sum(1 for p in parents if p.xpath(".//img")) <= sum(1 for e in els if e.xpath(".//img")):
                break
            els = parents
        best = (best[0], els, best[2])
    dom = [_item_from_dom(e, base) for e in best[1][:limit]] if best else []
    dom = [d for d in dom if (d.get("name") or d.get("url")) and not JUNK_NAME.search(d.get("name") or "")]
    # take whichever source describes more items; LD records borrow price/image/rating from the matching card
    if best_ld and (len(best_ld) >= len(dom) * 0.6 or not dom):
        by_url = {d.get("url", "").split("?")[0].rstrip("/"): d for d in dom if d.get("url")}
        merged = []
        for rec in best_ld:
            card = by_url.get((rec.get("url") or "").split("?")[0].rstrip("/"), {})
            merged.append({"name": rec.get("name"), "url": rec.get("url"), **{k: v for k, v in card.items() if k not in ("name", "url")},
                           **{k: v for k, v in rec.items() if k not in ("name", "url")}})
        return merged, "ld:ItemList" + ("+cards" if by_url else "")
    return dom, (f"repeat:{best[0]}" if best else None)
