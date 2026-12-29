"""Price and old-price rules that run after the engine has answered (both readers reconciled).

Entry point: apply(page, url, data, source, alone, only=None) -> {field: (new_value, source_tag)}
  page    candidates.Page(raw_html, url)
  data    the engine's answer (fields); source: where each value came from
  alone   the model's own picks for the same page (its reading before the markup was reconciled in). It may carry
          "_source": {field: "laya:0.93"}, the model's own source tags; unseen_markup then also asks for a confident pick
  only    optional set of sub-rule names; None runs the default set (every sub-rule but the optional one)

Sub-rules, in the order they run (one function each; each reads only the page and the answer):
  three_decimals   the engine let the model's 199000 beat the markup's 199 ("thousands dot") on a currency whose
                   amounts carry three decimals (199.000 TND is 199 dinars)
  markup_x1000     the markup's price is nowhere on the page, the same number times 1000 is, written with a
                   thousands mark ("170" in the data, "170,000 đồng" on the page)
  toman            Iranian shop: the data's price is in rials and nowhere on the page; a tenth of it (tomans) is
  lost_decimals    the data's price lost its decimal mark ("900015" for the page's "9 000.15")
  unseen_markup    the markup's price is nowhere in the page's text and the model's own pick is: a price a shopper
                   cannot see is not the price the page shows (tax-exclusive data, another variant, stale data).
                   The model must be sure (0.9), or fairly sure (0.8) of a pick within a factor of two
  euro_dual        Bulgarian shop showing "14.32 € / 28.00 лв" (fixed rate 1.95583) whose data still says BGN: the
                   euro amount is the price since the changeover
  struck_price     the page's own display of the returned price (the one nearest the product's heading) is an old price
                   (struck through / named old, was, compare, RRP; named regular / original when the model itself read
                   the lower amount as the price) next to a lower current price, or the block prints a named saving or
                   discount and the amount that is left: the lower one is the price, the returned one the old price
  pay_way_price    the returned price is printed as the price for one way of paying (Pix, bank transfer, debit card)
                   and the model's "old price" is a plain price a little above it: that one is the price
  block_old        the old price that stands in the returned price's own price block (the same marks, or a discount
                   percent / named saving that fits the two numbers) replaces an empty or foreign old price
  unbacked_old     (optional, only when named in `only`) drops an unsure old price that the price's block does not print
After any change the engine's own sanity check is repeated: an old price must be above the price and at most 10x.

Wiring note: the engine's late_fixes() passes alone = dict(data) taken before reconcile(). unseen_markup stays silent
unless that dict also carries the model's source tags: alone = {**data, "_source": dict(source)} at the same line.
"""
import bisect
import functools
import re

from candidates import CUR, CUR_MORE_BOTH, CUR_MORE_POST, CUR_MORE_PRE, NUM_RE, _cur_alt, clean_ws, price_number, structured, to_number
from cand_modes import INSTALMENT
from fields import FIELDS

_PRICE_F = next(f for f in FIELDS["ecommerce_product"] if f["name"] == "price")
_CUR_F = next(f for f in FIELDS["ecommerce_product"] if f["name"] == "currency")
# every amount with a currency in a text (the engine's own readers return the first one only)
_AMOUNT = re.compile(rf"{_cur_alt({**CUR, **CUR_MORE_BOTH, **CUR_MORE_PRE})}\s?{NUM_RE}(?!\d)"
                     rf"|(?<![\d.,]){NUM_RE}\s?{_cur_alt({**CUR, **CUR_MORE_BOTH, **CUR_MORE_POST})}")


def _chars(*spans):
    return "".join(chr(a) if a == b else f"{chr(a)}-{chr(b)}" for a, b in spans)


# marks no shopper sees (zero-width spaces, direction marks), written by code point so this file holds none of them
_UNSEEN = re.compile("[" + _chars((0x200b, 0x200f), (0x202a, 0x202e), (0x2060, 0x2069), (0xfeff, 0xfeff)) + "]")
_SPACES = " " + chr(0xa0) + chr(0x202f)          # space, no-break space, narrow no-break space
_GROUP = _SPACES + ".,'" + chr(0x2019)           # what stands between groups of thousands
_UNIT_AFTER = re.compile(r"\s?(?:ml|cl|l|lt|g|gr|kg|mg|mm|cm|m|oz|lbs?|pcs?|pk|gb|mb|tb|w|v|mah|hz|kw|x)\b|\s?[%\"″']", re.I)
# digits as Persian and Arabic pages print them, with their decimal and thousands marks
_DIGITS = str.maketrans("".join(chr(c) for c in list(range(0x6f0, 0x6fa)) + list(range(0x660, 0x66a))) + chr(0x66b) + chr(0x66c),
                        "0123456789" * 2 + ".,")
_NUM_TOKEN = re.compile(r"\d{1,3}(?:[" + _GROUP + r"]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,3})?")
_GROUPED = re.compile(r"\d[" + _GROUP + r"]\d{3}")
_STRIP = re.compile("[" + _SPACES + "'" + chr(0x2019) + "]")
_PERCENT = re.compile(r"(\d{1,2}(?:[.,]\d{1,2})?)\s?%")

OLD_MAX_RATIO = 10.0  # the engine's own bound: an old price is at most 10x the price
NEAR_PRICE = 40       # elements, in document order: how far an old-price mark may stand from the price's own element
THREE_DECIMAL = {"TND", "KWD", "BHD", "OMR", "JOD", "LYD", "IQD"}  # ISO 4217 currencies with three minor digits
EUR_PER = {"BGN": 1.95583}  # fixed by law; the lev stopped being legal tender in 2026
# unseen_markup: how sure the model must be of its own pick before it replaces a markup price the page does not print
UNSEEN_MIN_CONF = 0.9
UNSEEN_NEAR_CONF = 0.8  # enough when the pick is within a factor of two of the markup price
UNSEEN_TAX_CONF = 0.5   # enough when the two differ by exactly a sales-tax rate
VAT_RATES = (5, 7, 7.7, 8, 8.1, 9, 10, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 25.5, 27)
PAY_WAY_MAX = 1.35      # pay_way_price: the price is at most this much above the price for one way of paying


def _num(v):
    if isinstance(v, dict):
        v = v.get("value")
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _neat(v):
    return int(v) if float(v).is_integer() else v


def same(a, b):
    """The engine's and the scorer's tolerance for two amounts."""
    return a is not None and b is not None and abs(a - b) <= max(0.011, abs(b) * 0.005)


def _conf(alone, field):
    m = re.search(r":(\d(?:\.\d+)?)$", str(((alone or {}).get("_source") or {}).get(field) or ""))
    return float(m.group(1)) if m else None


def markup_price(page):
    """The price the page's own data names (what the engine's markup reader returns), or None."""
    if getattr(page, "_rp_markup", None) is None:
        try:
            v, loc = structured(page, _PRICE_F)
        except Exception:  # noqa: BLE001
            v, loc = None, None
        page._rp_markup = (_num(v), loc)
    return page._rp_markup


def _text(page):
    if getattr(page, "_rp_text", None) is None:
        page._rp_text = _UNSEEN.sub("", page.text(400000)).translate(_DIGITS)
    return page._rp_text


def page_numbers(page):
    """Every number printed in the page's text, read both ways where a mark is ambiguous ("1.299" is 1299 and 1.299),
    sorted; and the subset written with a thousands mark."""
    if getattr(page, "_rp_nums", None) is None:
        allv, grouped = set(), set()
        for tok in set(_NUM_TOKEN.findall(_text(page))):  # each different number once: a page repeats most of them
            vals = _read_both(_STRIP.sub("", tok))
            allv.update(vals)
            if _GROUPED.search(tok):
                grouped.update(vals)
        page._rp_nums = (sorted(allv), sorted(grouped))
    return page._rp_nums


@functools.lru_cache(maxsize=200_000)
def _read_both(s):
    """A number string read both ways (price_number, to_number), as floats."""
    out = []
    for f in (price_number, to_number):
        try:
            v = f(s)
        except Exception:  # noqa: BLE001
            v = None
        if v is not None:
            out.append(float(v))
    return tuple(out)


def _in(sorted_vals, v):
    tol = max(0.011, abs(v) * 0.005)
    i = bisect.bisect_left(sorted_vals, v - tol)
    return i < len(sorted_vals) and sorted_vals[i] <= v + tol


def on_page(page, v):
    """Is this amount printed anywhere in the page's text?"""
    return v is not None and _in(page_numbers(page)[0], float(v))


_ANY_DIGIT = re.compile(r"\d")


def amounts(text):
    """[(value, start, end)] for every amount with a currency in a text."""
    t = text if text.isascii() else text.translate(_DIGITS)
    out = []
    if not _ANY_DIGIT.search(t):
        return out  # most elements of a page hold no number: skip the long currency pattern
    for m in _AMOUNT.finditer(t):
        before, sym, num = m.group(1) is not None, m.group(1) or m.group(4), m.group(2) or m.group(3)
        if before and sym.isascii() and sym.isalpha():
            after = t[m.end(): m.end() + 5]
            if re.match(r"[^\W\d_]", after) or _UNIT_AFTER.match(after):
                continue  # "R134a", "GEL 250 ml"
            if sym == "R" and not (len(re.sub(r"\D", "", num)) >= 3 or re.search(r"[.,]\d{2}$", num)):
                continue
        v = _price_number(num)
        if v:
            out.append((float(v), m.start(), m.end()))
    return out


@functools.lru_cache(maxsize=200_000)
def _price_number(num):
    """candidates.price_number, remembered: the same number strings come back on every page."""
    return price_number(num)


def bare_numbers(text):
    """Numbers of a short text whatever follows them (a currency word the tables do not know: "259.00 dh")."""
    out = []
    t = text if text.isascii() else text.translate(_DIGITS)
    for m in _NUM_TOKEN.finditer(t):
        if t[m.end(): m.end() + 2].strip().startswith("%"):
            continue
        v = _price_number(_STRIP.sub("", m.group(0)))
        if v:
            out.append((float(v), m.start(), m.end()))
    return out


# ---------- three_decimals ----------

def three_decimals(page, url, data, source, alone):
    """reconcile() keeps the model's 62099 over the markup's 62.099 ("thousands dot"). On a currency with three
    decimals the dot is a decimal mark: 199.000 TND is 199."""
    p, (mk, _) = _num(data.get("price")), markup_price(page)
    if p is None or mk is None or not str(source.get("price") or "").startswith("laya"):
        return {}
    cur = str(data.get("currency") or "").upper()
    if cur not in THREE_DECIMAL:
        try:
            cur = str(structured(page, _CUR_F)[0] or "").upper()
        except Exception:  # noqa: BLE001
            cur = ""
    if cur in THREE_DECIMAL and abs(mk * 1000 - p) < 1:
        return {"price": (mk, "structured-3dec:0.90")}
    return {}


# ---------- markup_x1000 / toman / unseen_markup ----------

def _markup_unseen(page, data):
    """The markup's price when the answer is that price and the page's text does not print it."""
    p, (mk, _) = _num(data.get("price")), markup_price(page)
    if p is None or mk is None or not same(p, mk) or on_page(page, mk):
        return None
    return mk


def markup_x1000(page, url, data, source, alone):
    mk = _markup_unseen(page, data)
    if mk is None or not 0 < mk < 1000 or not float(mk).is_integer() or not _in(page_numbers(page)[1], mk * 1000):
        return {}
    t = _text(page)
    for m in _NUM_TOKEN.finditer(t):  # printed as a price: a currency on it, or on the other end of its range
        tok = m.group(0)
        if _GROUPED.search(tok) and same(float(price_number(_STRIP.sub("", tok)) or 0), mk * 1000) and amounts(t[m.start(): m.end() + 25]):
            return {"price": (int(mk * 1000), "structured-x1000:0.80")}
    return {}


_IRAN = re.compile("تومان|ریال|[" + chr(0x6f0) + "-" + chr(0x6f9) + "]{2}")


def toman(page, url, data, source, alone):
    mk = _markup_unseen(page, data)
    if mk is None or mk < 1000:
        return {}
    cur = str(data.get("currency") or "").upper()
    host = re.sub(r"^https?://", "", url or "").split("/")[0].lower()
    if not (cur in ("IRR", "IRT") or host.endswith(".ir")) or not _IRAN.search(page.text(60000)):
        return {}
    if _in(page_numbers(page)[1], mk / 10):
        return {"price": (_neat(mk / 10), "structured-toman:0.80")}
    return {}


def unseen_markup(page, url, data, source, alone):
    """Both readers disagree, the markup won, and its price is printed nowhere on the page while the model's pick is."""
    mk = _markup_unseen(page, data)
    a = _num((alone or {}).get("price"))
    if mk is None or a is None or same(a, mk) or a <= 0 or mk <= 0 or not on_page(page, a):
        return {}
    if int(a) == int(mk) or same(a, round(mk)):
        return {}  # the model read the whole units and the cents sit in another element: the markup is the full amount
    # A page can also print no price at all for its product (login to see it, sold out, drawn by a script): the pick is
    # then a quantity, a threshold or another product's price, and the model is unsure of it. Only a sure pick counts;
    # a fairly sure one (0.8) counts when the two numbers are within a factor of two (tax, another variant).
    cf = _conf(alone, "price")
    if cf is None:
        return {}
    r = max(a, mk) / min(a, mk)
    taxed = any(abs(r - (1 + x / 100)) <= 0.0035 for x in VAT_RATES)  # the data without tax, the page with it (or the reverse)
    if cf >= UNSEEN_MIN_CONF or (cf >= UNSEEN_NEAR_CONF and r <= 2) or (cf >= UNSEEN_TAX_CONF and taxed):
        return {"price": (a, "laya-unseen-markup:0.70")}
    return {}


def lost_decimals(page, url, data, source, alone):
    """The data's price lost its decimal mark ("900015" for the page's "9 000.15"): the same digits, printed on the
    page as an amount with cents, and the data's number printed nowhere."""
    mk = _markup_unseen(page, data)
    if mk is None:
        # "2000" in the data, "20,00 €" on the page, and 2000 happens to be printed somewhere too: the model's own sure
        # pick is exactly a hundredth of the data's price and is printed with its cents
        p, (m0, _) = _num(data.get("price")), markup_price(page)
        a, cf = _num((alone or {}).get("price")), _conf(alone, "price")
        if (p is None or m0 is None or a is None or not same(p, m0) or m0 < 1000 or not float(m0).is_integer()
                or abs(a * 100 - m0) >= 0.5 or cf is None or cf < UNSEEN_MIN_CONF):
            return {}
        t = _text(page)
        for v, s, e in amounts(t):
            if abs(v - a) < 0.005 and re.search(r"[.,]\d{2}(?!\d)", t[s:e]):
                return {"price": (a, "structured-decimals:0.80")}
        return {}
    if mk < 1000 or not float(mk).is_integer():
        return {}
    t = _text(page)
    for v, s, e in amounts(t):
        m = re.search(r"\d[\d" + _GROUP + r"]*[.,](\d{2})(?!\d)", t[s:e])
        if m and m.group(1) != "00" and abs(v * 100 - mk) < 0.5:
            return {"price": (v, "structured-decimals:0.80")}
    return {}


# ---------- euro_dual ----------

_EURO = re.compile(rf"(?:€|EUR|eur|евро)\s?{NUM_RE}(?!\d)|(?<![\d.,]){NUM_RE}\s?(?:€|EUR|eur|евро)")


def _euro_amounts(page):
    if getattr(page, "_rp_euro", None) is None:
        out = []
        for m in _EURO.finditer(_text(page)):
            v = price_number(m.group(1) or m.group(2))
            if v:
                out.append(float(v))
        page._rp_euro = out
    return page._rp_euro


def _as_euro(page, v, rate):
    e = v / rate
    return next((x for x in _euro_amounts(page) if abs(x - e) <= 0.0051 + e * 0.0005), None)


def euro_dual(page, url, data, source, alone):
    cur = str(data.get("currency") or "").upper()
    p = _num(data.get("price"))
    if p is None or cur not in EUR_PER:
        return {}
    hit = _as_euro(page, p, EUR_PER[cur])
    if hit is None:
        return {}
    out = {"price": (hit, "page-euro-dual:0.85"), "currency": ("EUR", "page-euro-dual:0.85")}
    op = _num(data.get("original_price"))
    if op is not None:
        oh = _as_euro(page, op, EUR_PER[cur])
        out["original_price"] = (oh, "page-euro-dual:0.85" if oh is not None else "dropped: other currency")
    return out


# ---------- old-price marks and price blocks (struck_price, block_old) ----------

_OLD_TAGS = {"del", "s", "strike"}
# Names a page gives the element of an old price (class or id, split into words).
# _OLD_SURE: says "struck through" or "old price" by itself.
# _OLD_WORD: an old price only when the same element (or its parent) is named a price: "prev_price", "price old";
#            "single-nav__prev-item" is the link to the previous product.
# _OLD_SOFT: the same, and an old price only next to a lower one ("regular-price" is the current price of a product
#            that is not on sale): block_old may use it, struck_price may not.
_OLD_SURE = {"oldprice", "priceold", "wasprice", "compareat", "strike", "striked", "striken", "stricken", "strikethrough",
             "strikeout", "crossed", "crossout", "linethrough", "rrp", "uvp", "msrp"}
_OLD_WORD = {"old", "was", "prev", "previous", "before", "compare"}
_OLD_SOFT = {"regular", "original", "retail", "former", "list", "listprice", "originalprice",
             # the same in other languages, as shop themes name them ("PrisORD", "precio-anterior", "stara-cena")
             "ord", "ordinarie", "ordinary", "antes", "anterior", "eski", "vorher", "statt", "ancien", "tachado", "riscado",
             "streichpreis", "stara", "stary"}
_OLD_SURE_PAIRS = re.compile(r"line[-_]through|compare[-_]?at")
# a cheap first look: one of the words above somewhere in the names, before they are split into words
_OLD_HINT = re.compile(r"old|was|prev|before|compare|strike|stricken|crossed|crossout|through|rrp|uvp|msrp|regular|original|retail|former|list|"
                       r"ord|antes|anterior|eski|vorher|statt|ancien|tachado|riscado|streich|stara|stary", re.I)
_PRICE_TOKENS = {"price", "prices", "preis", "prix", "precio", "prezzo", "preco", "cena", "ceny", "cijena", "fiyat", "prijs", "pris",
                 "hinta", "amount", "cost"}
_NOT_OLD = {"tax", "taxes", "vat", "shipping", "delivery", "total", "subtotal", "cart", "installment", "installments", "instalment"}
_LINE_THROUGH = re.compile(r"text-decoration(?:-line)?\s*:\s*[^;]*line-through", re.I)
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
# a saving, never a price: the words right before the amount
# ("discount" words are left out on purpose: "Descuento: $20" is a saving, "Precio con descuento: $80" is the price)
_SAVE = re.compile(r"(?:you\s+save|save|saving|savings|sparen|sie\s+sparen|ersparnis|gespart|économi\w+|economi\w+|ahorr\w+|risparmi\w*|"
                   r"poup\w+|bespaar\w*|besparing|spar|spara|besparelse|säästä\w*|экономия|выгода|економія|вигода|oszczędz\w+|"
                   r"ušetř\w+|ušetr\w+|megtakarítás|tasarruf|kazanç|kazancınız|დანაზოგი|节省|節省)\W{0,6}$", re.I)
# a saving or a discount by name: used only where the numbers add up (price + this amount = the old price), where
# the discount words are safe
_CUT = re.compile(r"(?:you\s+save|save|saving|savings|sparen|ersparnis|gespart|économi\w+|economi\w+|ahorr\w+|risparmi\w*|poup\w+|"
                  r"bespaar\w*|besparing|spar|spara|besparelse|säästä\w*|экономия|выгода|економія|вигода|oszczędz\w+|ušetř\w+|"
                  r"ušetr\w+|megtakarítás|tasarruf|kazanç|დანაზოგი|节省|節省|discount|rabatt|rabat|korting|descuento|desconto|sconto|"
                  r"remise|réduction|reduction|скидка|знижка|отстъпка|indirim|zniżka|znizka|sleva|zľava|zlava|popust|kedvezmény|"
                  r"alennus|할인|割引|折扣|优惠|優惠|ส่วนลด)\W{0,6}$", re.I)
_CUT_ANY = re.compile(_CUT.pattern[:-len(r"\W{0,6}$")], re.I)  # the same words anywhere in a text: a cheap first look
_PER_UNIT_AFTER = re.compile(r"\s*(?:/|per\b|je\b|pro\b|por\b|par\b|za\b|x\s*\d)", re.I)
# tax words: a percent next to one is a tax rate, an amount next to one is the price without (or with) tax
_TAX = re.compile(r"vat\b|mwst|ust\b|tva\b|iva\b|btw\b|ддс|ндс|пдв|pdv\b|dph\b|kdv\b|áfa|moms|\balv\b|\bmva\b|gst\b|tax|steuer|"
                  r"impuesto|imposto|taxe|netto|brutto|\bnet\b|\bht\b|\bttc\b", re.I)


_ROLE_ATTRS = ("class", "id", "data-hook", "data-testid", "data-test", "data-qa", "data-price-type")


def _names(el):
    """What an element is named with, as one string: class, id, the test / role attributes shop builders set
    (data-hook="product-price-before-discount", data-price-type="oldPrice") and the names of data attributes that
    name a price (data-original-price="33.00")."""
    return " ".join(x for x in [el.get(a) for a in _ROLE_ATTRS] + [k for k in el.keys() if k.startswith("data-") and "price" in k] if x)


def _tokens(el, raw=None):
    raw = _names(el) if raw is None else raw
    return raw.lower(), {t.lower() for t in re.split(r"[^A-Za-z0-9]+", _CAMEL.sub(" ", raw)) if t}


def _txt(el):
    """An element's text without the marks no shopper sees (zero-width joiners around a number)."""
    return clean_ws(_UNSEEN.sub("", el.text_content()))


def _hidden(el):
    cur = el
    for _ in range(3):
        if cur is None or not isinstance(cur.tag, str):
            break
        if _HIDDEN.search(cur.get("style") or "") or cur.get("hidden") is not None:
            return True
        cur = cur.getparent()
    return False


def _names_price(toks):
    return bool(toks & _PRICE_TOKENS) or any("price" in t or "preis" in t for t in toks)


def old_marked(el):
    """How a page marks this element as an old price: 2 struck through or named an old / was / compare price or RRP,
    1 named a regular / original / list price, 0 not at all."""
    if el.tag in _OLD_TAGS:
        return 2
    keys = el.keys()
    if not keys:
        return 0  # no attribute at all: about half the elements of a page
    if "style" in keys and _LINE_THROUGH.search(el.get("style") or ""):
        return 2
    # the same string _names() builds, reading only the attributes this element has
    names = " ".join(x for x in [el.get(a) for a in _ROLE_ATTRS if a in keys] + [k for k in keys if k.startswith("data-") and "price" in k] if x)
    level = _names_level(names)  # the same class strings come back on every card and every page: read each once
    if level >= 0:
        return level
    p = el.getparent()  # an old-price word without a price word: the parent must name the price
    if p is None or not isinstance(p.tag, str) or not _names_price(_tokens(p)[1]):
        return 0
    return -level


@functools.lru_cache(maxsize=200_000)
def _names_level(names):
    """What an element's names alone say: 0 no old price, 1 or 2 as in old_marked(), -1 or -2 the same level but only
    if the parent's names name a price."""
    if not names or not _OLD_HINT.search(names):
        return 0  # no old-price word anywhere in its names: nearly every element of a page
    raw, toks = _tokens(None, names)
    if not toks or toks & _NOT_OLD:
        return 0
    if toks & _OLD_SURE or _OLD_SURE_PAIRS.search(raw):
        return 2
    word, soft = toks & _OLD_WORD, toks & _OLD_SOFT
    if not (word or soft):
        return 0
    level = 2 if word else 1
    return level if _names_price(toks) else -level


def _el_amounts(el, maxlen=90):
    txt = _txt(el)
    if not txt or len(txt) > maxlen:
        return []
    a = amounts(txt)
    if not a:
        b = bare_numbers(txt)
        a = b if len(b) == 1 and len(txt) <= 30 else []
    return a


def _index(page):
    """Once per page: every element (kept, so each keeps its identity), its place in document order, the first h1's
    place, and the old-price marks: [(amount, element, place, strict)] for the outermost marked element that holds
    exactly one amount."""
    if getattr(page, "_rp_index", None) is not None:
        return page._rp_index
    body = page.doc.find("body")
    els = [el for el in (body if body is not None else page.doc).iter() if isinstance(el.tag, str)]
    order = {id(el): i for i, el in enumerate(els)}
    # the product's heading: the h1-h4 that prints the answer's title (apply() notes it on the page), else the first h1
    want = re.sub(r"[\W_]+", " ", str(getattr(page, "_rp_title", None) or "")).strip().lower()
    h1 = next((i for i, el in enumerate(els) if el.tag in ("h1", "h2", "h3", "h4") and want
               and re.sub(r"[\W_]+", " ", el.text_content()).strip().lower() == want), None)
    if h1 is None:
        h1 = next((i for i, el in enumerate(els) if el.tag == "h1"), None)
    marks, inside = [], set()
    for i, el in enumerate(els):
        if inside:  # nothing to look up before the first mark
            p = el.getparent()
            if p is not None and id(p) in inside:
                inside.add(id(el))  # inside a mark already taken: the same amount, not a second mark
                continue
        if el.tag in ("option", "select"):
            continue
        level = old_marked(el)
        if not level or _hidden(el):
            continue
        a = _el_amounts(el)
        if len({round(v, 2) for v, _, _ in a}) != 1:
            continue  # a wrapper around the old and the new price, or a label: look at its children
        if level == 1 and any(old_marked(d) == 2 for d in el.iter() if d is not el):
            level = 2
        marks.append((a[0][0], el, i, level == 2))
        inside.add(id(el))
    page._rp_index = (els, order, h1, marks)
    return page._rp_index


def _mark_map(marks):
    return {id(el): (v, strict) for v, el, _, strict in marks}


def _blocks(el, old, mark_map, spaced=False, maxlen=420, levels=4):
    """The price blocks an old-price element stands in, nearest first: each ancestor (at most 4 up, short text) that
    also holds an amount which is not an old price, as (ancestor, text, [(value, start, end)] of those amounts).
    The nearest one can hold only the saving ("List price 10520, you save 120"); the price is one level up.
    A "regular-price" element with a LOWER amount than this old price is the current price, not a second old one.
    spaced: also read the block with a space between its elements ("95.00 NT$" glued to a hidden label); the amounts
    that only this reading finds carry no place in the text (start = end = -1)."""
    cur = el.getparent()
    for _ in range(levels):
        if cur is None or not isinstance(cur.tag, str) or cur.tag in ("body", "html"):
            return
        txt = _txt(cur)
        if len(txt) > maxlen:
            return
        allv = amounts(txt)
        if not allv and len(txt) <= 60:
            allv = bare_numbers(txt)
        if spaced:
            seen = {round(v, 2) for v, _, _ in allv}
            allv = allv + [(v, -1, -1) for v, _, _ in amounts(clean_ws(_UNSEEN.sub("", " ".join(cur.itertext())))) if round(v, 2) not in seen]
        marked = [round(v, 2) for v, strict in (mark_map[id(d)] for d in cur.iter() if id(d) in mark_map)
                  if strict or v >= old or same(v, old)]
        others = []
        for v, s, e in allv:
            if round(v, 2) in marked:
                if s >= 0:
                    marked.remove(round(v, 2))
                continue
            others.append((v, s, e))
        if others:
            yield cur, txt, others
        cur = cur.getparent()


# the price for one way of paying (Pix, bank transfer, cash in advance): a discount on the price, not the price
_PAY_WAY = re.compile(r"\bpix\b|boleto|[àa]\s+vista|havale|\beft\b|transfer[eê]ncia|virement|überweisung|vorkasse|vorauskasse|"
                      r"bank\s*transfer|wire\s+transfer|przelew|efectivo|contado|nakit|peşin|\bcash\b|предоплат|перевод|"
                      r"pagando\s+con|d[ée]bito", re.I)


# pay_way_price overrules the price, so it reads only the ways of paying that mean a discount: "cash on delivery"
# next to a price is no discount (tuning set: "1 cap AED 79 · Pay cash on delivery" beside a bundle at AED 89)
_PAY_WAY_SURE = re.compile(r"\bpix\b|boleto|havale|\beft\b|transfer[eê]ncia|virement|überweisung|vorkasse|vorauskasse|bank\s*transfer|"
                           r"wire\s+transfer|przelew|предоплат|перевод|pagando\s+con|d[ée]bito", re.I)


def _usable_current(txt, s, e):
    """An amount of a price block that can be the current price: not a saving, an instalment, a per-unit price, the
    price without tax or the price for one way of paying."""
    before = txt[max(0, s - 40): s]
    nums = list(re.finditer(r"\d[\d.,]*", before))
    since = before[nums[-1].end():] if nums else before  # the words since the previous number
    after = re.split(r"\d", txt[e: e + 40])[0]            # the words up to the next number
    if _SAVE.search(since) or _SAVE.search(since.rstrip() + " "):
        return False
    if INSTALMENT.search(since) or INSTALMENT.search(after) or re.search(r"\d{1,2}\s*[x×]\s*(?:de\s*)?\D{0,4}$", before):
        return False
    if _TAX.search(since) or _TAX.search(after[:18]) or _PAY_WAY.search(since) or _PAY_WAY.search(after):
        return False
    if _TIER_AFTER.match(after):
        return False  # "50 ₴ from 3000 ₴": the price once the cart reaches an amount
    return not _PER_UNIT_AFTER.match(after)


_TIER_AFTER = re.compile(r"\W*(?:від|от|from|ab|od|desde|dès|vanaf|à partir de|a partir de|a partire da)\s*$", re.I)


def heading_pair(page, url, data, source, alone):
    """Right under the product's heading the page prints a struck-through old price with one lower price beside it,
    and the returned price is neither of the two: it is the data's price that the page does not print, the model's
    own pick, or a price the model read as this pair's lower one; and it is displayed farther from the heading than
    the pair (a variant's price further down, another product's, a rating) or not at all."""
    p = _num(data.get("price"))
    if p is None or p <= 0:
        return {}
    _, order, h1, marks = _index(page)
    if h1 is None:
        return {}
    mark_map = _mark_map(marks)
    for v, el, i, strict in marks:  # in document order
        if not strict or i < h1:
            continue
        if i - h1 > NEAR_PRICE:
            break
        vals = []
        for k, (_, txt, others) in enumerate(_blocks(el, v, mark_map)):
            vals = sorted({round(x, 2) for x, s, e in others if 0 < x < v and not same(x, v) and x * OLD_MAX_RATIO >= v and _usable_current(txt, s, e)})
            if vals or k >= 1:
                break
        if len(vals) != 1 or same(p, vals[0]) or same(p, v):
            return {}  # no clean pair, or the price is already one of the two (struck_price and block_old read those)
        cur = vals[0]
        a = _num((alone or {}).get("price"))
        mk = markup_price(page)[0]
        unseen = mk is not None and same(p, mk) and not on_page(page, mk)
        own = str(source.get("price") or "").startswith("laya")
        main = _main_price_el(page, p)
        if (main is None or _dist(order[id(main)], h1) > _dist(i, h1)) and (unseen or own or (a is not None and same(a, cur))):
            return {"price": (_neat(cur), "page-heading-pair:0.80"), "original_price": (_neat(v), "page-heading-pair:0.80")}
        return {}
    return {}


def _dist(i, h1):
    """Distance to the page's heading in document order; a block before the heading counts as farther."""
    if h1 is None:
        return i
    return (i - h1) if i >= h1 else (h1 - i) * 3 + 100000


def struck_price(page, url, data, source, alone):
    """The answer's price is printed only as an old price, and the block it stands in shows a lower current price."""
    p = _num(data.get("price"))
    if p is None or p <= 0:
        return {}
    _, _, h1, marks = _index(page)
    # the page's own display of this amount: the element nearest the heading that shows it by itself. It must be the
    # old-price mark; the same amount struck through in a card further down belongs to another product, and the same
    # amount repeated for screen readers ("Original price was: 15.00") or in a sticky bar changes nothing.
    main = _main_price_el(page, p)
    mark_map = _mark_map(marks)
    a = _num((alone or {}).get("price"))
    best = None
    for v, el, i, strict in marks:
        if not same(v, p) or (main is not None and not (main is el or _holds(el, main) or _holds(main, el))):
            continue
        vals = []
        for k, (_, txt, others) in enumerate(_blocks(el, v, mark_map)):
            # the nearest block that shows a usable lower amount; one level more when the nearest holds only a saving
            vals = sorted({round(x, 2) for x, s, e in others if 0 < x < p and not same(x, p) and x * OLD_MAX_RATIO >= p and _usable_current(txt, s, e)})
            if vals or k >= 1:
                break
        if not vals:
            continue
        if not strict and not (_tokens(el)[1] & _OLD_SOFT) - {"regular"}:
            continue  # "regular-price" alone is the plain price of a product that is not on sale (lower tier prices beside it)
        if a is not None and any(same(a, x) for x in vals):
            cur, rank = next(x for x in vals if same(a, x)), 0
        elif not strict:
            continue  # "regular price", "original price": the old price only when the model read the lower one as the price
        elif len(vals) == 1:
            cur, rank = vals[0], 1
        else:
            pair = next(((x, y) for x in vals for y in vals if x < y and same(x + y, p)), None)
            if not pair:
                continue
            cur, rank = pair[1], 2  # price + saving = old price and the saving is not named: the larger part
        key = (rank, _dist(i, h1))
        if best is None or key < best[0]:
            best = (key, cur)
    if best is None and main is not None:
        # no mark, but number logic: the block prints a named saving or discount, and the amount that is left
        # ("16,000  35,000  discount 19,000": 35,000 is the old price)
        cur = main.getparent()
        for _ in range(3):
            if cur is None or not isinstance(cur.tag, str) or cur.tag in ("body", "html"):
                break
            t = _txt(cur).translate(_DIGITS)
            if len(t) > 320:
                break
            nums = (amounts(t) or bare_numbers(t)) if _CUT_ANY.search(t) else []  # no such word, nothing to add up
            for sv, ss, _ in nums:
                left = p - sv
                if (0 < sv < p and left * OLD_MAX_RATIO >= p and _CUT.search(t[max(0, ss - 30): ss])
                        and any(same(x, left) and xs != ss for x, xs, _ in nums)):  # printed by itself, not the saving again
                    best = ((3, 0), left)
                    break
            if best:
                break
            cur = cur.getparent()
    if best is None:
        return {}
    return {"price": (_neat(best[1]), "page-struck:0.85"), "original_price": (data.get("price"), "page-struck:0.85")}


def pay_way_price(page, url, data, source, alone):
    """The returned price is printed as the price for one way of paying ("42,94 via Pix", "$40.770 10% OFF pagando con
    débito"), and the amount the model took for the old price is printed as a plain price a little above it: that one
    is the price, and there is no old price."""
    p = _num(data.get("price"))
    o = _num(data.get("original_price"))
    if o is None:
        o = _num((alone or {}).get("original_price"))
    if p is None or o is None or p <= 0 or same(p, o) or not p < o <= p * PAY_WAY_MAX:
        return {}

    def own_box(el, amount):
        """The text of the element and of its ancestors for as long as they print no other amount."""
        out, cur = "", el
        for _ in range(4):
            if cur is None or not isinstance(cur.tag, str) or cur.tag in ("body", "html"):
                break
            t = _txt(cur)
            if len(t) > 200 or any(not same(v, amount) for v, _, _ in amounts(t)):
                break
            out, cur = t, cur.getparent()
        return out

    _, _, _, marks = _index(page)
    mp, mo = _main_price_el(page, p), _main_price_el(page, o)
    if mp is None or mo is None or not _PAY_WAY_SURE.search(own_box(mp, p)) or _PAY_WAY.search(own_box(mo, o)):
        return {}
    if any(strict and same(v, o) and (el is mo or _holds(el, mo) or _holds(mo, el)) for v, el, _, strict in marks):
        return {}  # struck through or named an old price: a real old price
    return {"price": (_neat(o), "page-pay-way:0.75"), "original_price": (None, "dropped: is the price")}


def _main_price_el(page, p):
    """The element that shows amount p as the page's own price: the one nearest the heading (a card of another
    product further down can carry the same amount)."""
    memo = getattr(page, "_rp_main", None)
    if memo is None:
        memo = page._rp_main = {}
    if p in memo:
        return memo[p]  # three sub-rules ask for the same amount
    _, order, h1, _ = _index(page)
    best = None
    for el, txt, bare in _small_numbers(page):
        if id(el) not in order or not any(same(v, p) for v, _, _ in bare):
            continue  # the cheap reading first: nearly no element holds this number
        a = amounts(txt) or (bare if len(txt) <= 30 else [])
        if len({round(v, 2) for v, _, _ in a}) != 1 or not same(a[0][0], p) or _hidden(el):
            continue
        d = _dist(order[id(el)], h1)
        if best is None or d < best[0]:
            best = (d, el)
    memo[p] = best[1] if best else None
    return memo[p]


def _small_numbers(page):
    """Once per page: the short elements that hold a number, with the numbers read: [(element, text, numbers)]."""
    if getattr(page, "_rp_small", None) is None:
        out = []
        for el, txt in page.small(160):
            if len(txt) <= 60 and _ANY_DIGIT.search(txt):
                bare = bare_numbers(txt)
                if bare:
                    out.append((el, txt, bare))
        page._rp_small = out
    return page._rp_small


def _holds(ancestor, el, levels=10):
    cur = el
    for _ in range(levels):
        if cur is None:
            return False
        if cur is ancestor:
            return True
        cur = cur.getparent()
    return False


def _shape(t, s, e):
    """How a number without a known currency is written: its count of decimals and the word after it ("259.00 dh")."""
    m = re.search(r"[.,](\d{1,2})$", t[s:e])
    w = re.match(r"\s?([^\W\d_]{1,5})?", t[e: e + 7])
    return (len(m.group(1)) if m else 0, (w.group(1) or "").lower() if w else "")


def old_in_block(page, p):
    """The old price printed in the price block of amount p: (old, how) or None."""
    els, order, h1, marks = _index(page)
    # The element that shows p by itself, nearest the heading, is the page's own price. An old-price block must hold
    # it, stand right next to it (a theme that prints the price twice: once plain, once in a hidden "on sale" pair)
    # or stand nearer the heading ("<del>1190</del> 190" has no element for 190). A card further down that pairs the
    # same amount with an old price is another product.
    main = _main_price_el(page, p)
    main_i = order[id(main)] if main is not None else None
    main_d = _dist(main_i, h1) if main is not None else None
    mark_map = _mark_map(marks)
    found = []
    # what _holds(block, main) can be true for: main itself and its nine ancestors (kept, so each keeps its identity)
    main_chain, cur = [], main
    for _ in range(10):
        if cur is None:
            break
        main_chain.append(cur)
        cur = cur.getparent()
    main_ids = {id(x) for x in main_chain}
    for v, el, i, _ in marks:
        if not (v > p and not same(v, p) and v <= p * OLD_MAX_RATIO):
            continue
        if main is not None and not (abs(i - main_i) <= NEAR_PRICE or _dist(i, h1) < main_d):
            # far from the price: only a block that holds the price's element counts, and a block is one of the
            # mark's four nearest ancestors. None of them above the price's element: no need to read the blocks
            up, anc = el.getparent(), []
            for _ in range(4):
                if up is None:
                    break
                anc.append(up)
                up = up.getparent()
            if not any(id(x) in main_ids for x in anc):
                continue
        blk = next((b for b in _blocks(el, v, mark_map, spaced=True) if any(same(x, p) for x, _, _ in b[2])), None)
        if blk and (main is None or _holds(blk[0], main) or abs(i - main_i) <= NEAR_PRICE or _dist(i, h1) < main_d):
            found.append((_dist(i, h1), 0, v, "mark"))
    # number logic: the block of p also prints a discount percent, or a named saving, that fits a higher amount in it
    cur = main.getparent() if main is not None else None
    for _ in range(4):
        if cur is None or not isinstance(cur.tag, str) or cur.tag in ("body", "html"):
            break
        t = _txt(cur).translate(_DIGITS)
        if len(t) > 320:
            break
        if "%" not in t and not _CUT_ANY.search(t):
            cur = cur.getparent()  # no percent and no saving word: nothing here can fit the two numbers
            continue
        bare = bare_numbers(t)
        with_cur = amounts(t)
        if with_cur:
            higher = [v for v, _, _ in with_cur]
        else:  # no currency the tables know: only numbers written the way the price is
            mine = next((_shape(t, s, e) for v, s, e in bare if same(v, p)), None)
            higher = [v for v, s, e in bare if mine is not None and _shape(t, s, e) == mine]
        pcts = [float(m.group(1).replace(",", ".")) for m in _PERCENT.finditer(t)
                if not _TAX.search(t[max(0, m.start() - 14): m.end() + 14])]
        saves = [v for v, s, _ in bare if _CUT.search(t[max(0, s - 30): s])]  # "You save 109", "Экономия 109", "할인 19,000"
        hit = None
        for h in higher:
            if not (h > p and not same(h, p) and h <= p * OLD_MAX_RATIO):
                continue
            off = 100 * (1 - p / h)
            if any(abs(off - d) <= 1.0 and d >= 3 for d in pcts) or any(abs(p + s - h) <= max(0.011, h * 0.002) for s in saves):
                hit = h if hit is None else max(hit, h)
        if hit is not None:
            found.append((main_d, 1, hit, "sum"))
            break
        cur = cur.getparent()
    if not found:
        return None
    found.sort()
    # two old prices by the price ("RRP 3.480 / 2.949,99 / 2.359,99 -20%"): the one the percent or the saving fits
    fit = next((f for f in found if f[3] == "sum"), None)
    if fit is not None and any(f[3] == "mark" and same(f[2], fit[2]) for f in found):
        return fit[2], "mark"
    return found[0][2], found[0][3]


def block_old(page, url, data, source, alone):
    p = _num(data.get("price"))
    if p is None or p <= 0:
        return {}
    hit = old_in_block(page, p)
    if not hit or same(_num(data.get("original_price")), hit[0]):
        return {}
    return {"original_price": (_neat(hit[0]), f"page-old-{hit[1]}:0.85")}


def unbacked_old(page, url, data, source, alone):
    """Not run unless asked for by name. An old price the model picked without being sure (under UNBACKED_KEEP_CONF)
    that the price's own block does not print: on the two design sets 39 of 39 such values stood on pages that show
    no old price (another product's price, a free-shipping threshold). It cost nothing in "shown values right" there
    and is not counted there either; on the tuning set 8 of the 101 values it dropped equal the markup's old price
    (5 of the 6 read by hand are not printed for the product). That is why it stays a switch."""
    op, p = _num(data.get("original_price")), _num(data.get("price"))
    tag = str(source.get("original_price") or "")
    if op is None or p is None or p <= 0 or not tag.startswith("laya"):
        return {}
    m = re.search(r":(\d(?:\.\d+)?)$", tag)
    if m and float(m.group(1)) >= UNBACKED_KEEP_CONF:
        return {}
    if old_in_block(page, p):
        return {}
    return {"original_price": (None, "dropped: not in the price block")}


UNBACKED_KEEP_CONF = 0.9
RULES = [("three_decimals", three_decimals), ("markup_x1000", markup_x1000), ("toman", toman), ("lost_decimals", lost_decimals),
         ("unseen_markup", unseen_markup), ("euro_dual", euro_dual), ("struck_price", struck_price), ("heading_pair", heading_pair),
         ("pay_way_price", pay_way_price), ("block_old", block_old), ("unbacked_old", unbacked_old)]
OPTIONAL = {"unbacked_old"}  # run only when `only` names them
# the source tag each sub-rule writes (before its ":confidence"), for whoever counts by rule
TAG_RULE = {"structured-3dec": "three_decimals", "structured-x1000": "markup_x1000", "structured-toman": "toman",
            "laya-unseen-markup": "unseen_markup", "page-euro-dual": "euro_dual", "dropped: other currency": "euro_dual",
            "page-struck": "struck_price", "page-old-mark": "block_old", "page-old-sum": "block_old",
            "structured-decimals": "lost_decimals", "page-pay-way": "pay_way_price", "dropped: is the price": "pay_way_price",
            "page-heading-pair": "heading_pair",
            "dropped: not in the price block": "unbacked_old"}


def apply(page, url, data, source, alone, only=None):
    """Returns {field: (new_value, source_tag)} for the fields the rules change. data and source are not modified."""
    d, s = dict(data), dict(source)
    out = {}
    if getattr(page, "_rp_index", None) is None:
        page._rp_title = data.get("title")  # where the product's heading stands (see _index)
    for name, fn in RULES:
        if (name in OPTIONAL) if only is None else (name not in only):
            continue
        try:
            ch = fn(page, url, d, s, alone or {})
        except Exception:  # noqa: BLE001  a rule never breaks a parse
            ch = {}
        for f, (v, tag) in ch.items():
            d[f], s[f] = v, tag
            out[f] = (v, tag)
    if out:
        op, pr = _num(d.get("original_price")), _num(d.get("price"))
        if d.get("original_price") is not None and (op is None or pr is None or op <= pr):
            out["original_price"] = (None, "dropped: not above price")
        elif op is not None and op > OLD_MAX_RATIO * pr:
            out["original_price"] = (None, "dropped: over 10x the price")
        if "original_price" in out and out["original_price"][0] is None and data.get("original_price") is None:
            del out["original_price"]
    return out
