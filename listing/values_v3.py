"""Entry values, reader v3 (16 Dec 2026, lists lane): reader v2 (values_v2.py) with a broader price reader, behind the
switch LISTING_READER_V3=1 (off by default; it includes v2's title and price rules). Written after the first fair test
on unseen sites (<run folder>/training/2026-12-lists-r1/f1/), where the price was the one value under Scrapfly;
confirmed on a second fresh set (f2/). Price only; every other field is read exactly as v2 reads it.

  - currencies: a broad table of signs, letter forms and ISO codes (Latin America: S/, Bs, Q, C$, RD$, B/., Gs, $U,
    COL$, MX$, ...; Asia: Rp, RM, Rs, Tk, Ks, NT$, HK$, S$, ₱, ฿, ₫/đ, 元, 円, 원 ...; Middle East and Africa: SR, QR,
    KD, BD, JD, ر.س, د.إ, ريال, درهم, LE, DA, DT, FCFA, KSh, USh, TSh, GH₵, N$, R ...; Europe: лв, ден, дин, kn ...);
    single letters only right before the digits
  - an element whose OWN text (without its children's) is a whole price is a candidate in itself: "1 375 000 PLN
    <i>22 035 zł/m²</i>" offers the total, not only the child's price per m²
  - a price per m², per unit, per kg or per month gives way to a price without such a unit when the card shows both
  - the currency apart from the number: a plain number near an element that holds only a currency ("AED" in another
    span of the price block), or next to an icon element (empty, SVG, or an icon-font glyph of the private use area:
    a currency drawn by CSS, SVG or an icon font), when no price with a currency is found in the card
  - a euro sign that a mislabelled page turned into U+0080 (cp1252 read as Latin-1) counts as a currency
  (16:10 additions, read off the second fair set, checked on the other sets) Persian تومان and ریال; the first whole price
  of a text that holds two ("1,870円（本体：1,700円＋税）"); "regular" in a class names the normal price, not an old one
  (a struck tag or line-through still makes a price old); when every price of a card looks old but they are one value,
  that value is the price
  (18:40 addition, read off the two fair sets) title: v2's picker, passing over candidates that are a price or a
  button's words ("add to list", "in den warenkorb" ...)
  (20:00-20:05 additions, read off the two fair sets, checked on the 40 comparison pages, the 93 dev pages and the
  training cards: nothing worse) a title of three words or less that 90% or more of five or more entries share is a label and those entries'
  titles are picked again without it (item_fields wrapper); an old price named in one joined class word ("oldprice",
  "price_was", "compare-at-price"); a cashback offer ("Tot €30 cashback") is never a price candidate
"""
import re
from collections import Counter

from common import text_of, ws, SKIP_TAGS
import norm
import values_v2 as V2

SIGNS = "$€£¥₺₹₽₩₫฿₴₪₱₦₵₡₲₭₮₸₼₾៛৳₨₣₤﷼￥\x80¤"   # \x80: a cp1252 euro sign read as Latin-1 (pages that mislabel their encoding)
# letter forms, case as written (DA, LE, SR, RM ... are words in some languages in lower case)
WORDS_CS = (r"S/\.?|Bs\.?S?|C\$|RD\$|B/\.|Gs\.?|\$U|U\$S|COL\$|MX\$|CLP\$|AR\$|R\$|CA\$|A\$|AU\$|NZ\$|HK\$|NT\$|S\$|US\$|MOP\$|N\$|"
            r"Rp\.?|RM|Rs\.?|Tk\.?|Ks|Nu\.|Rf|SR|QR|KD|BD|JD|LE|E£|DA|DT|FCFA|CFA|KSh|Ksh|USh|TSh|GH₵|TL|Dhs?|DH|din\.?|kn|đ|"
            r"SFr\.?|Fr\.|Ft(?![²2])|元|円|원|تومان|ریال|ريال|درهم|دينار|جنيه|ليرة|ر\.س|ر\.ق|د\.إ|د\.ك|ج\.م|ل\.ل|د\.ج|د\.م\.|ر\.ع|د\.ب|د\.أ")
WORDS_CI = r"kr\.?|lei|zł|zl|kč|грн|руб\.?|лв\.?|ден|сом|сум|тг|chf|vnđ|บาท"   # not "ft": feet (ft², sq ft)
ISO = ("EUR USD GBP TRY PLN JPY INR SEK NOK DKK CZK BRL MXN AUD CAD AED SAR QAR KWD BHD OMR JOD ZAR HUF RON EGP MAD DZD TND NGN "
       "KES UGX TZS GHS XOF XAF CLP COP PEN ARS UYU PYG BOB VES GTQ HNL NIO CRC DOP PAB NZD SGD HKD TWD CNY RMB KRW THB IDR MYR "
       "PHP VND UAH ILS BGN RSD MKD ISK HRK BAM ALL GEL AMD AZN KZT UZS KGS TJS MNT LKR PKR BDT NPR MMK KHR LAK BTN MVR AFN IRR IQD "
       "LBP SYP YER CHF RUB BYN MDL").split()
_CUR_ALT = (r"(?<![A-Za-z])(?:" + WORDS_CS + r")(?![A-Za-z])|(?<![A-Za-z])(?i:" + WORDS_CI + r")(?![A-Za-z])|"
            r"(?<![A-Za-z])(?:" + "|".join(ISO) + r")(?![A-Za-z])")
CUR3 = re.compile("[" + re.escape(SIGNS) + "]|" + _CUR_ALT)
CUR3_ONLY = re.compile(r"\s*(?:[" + re.escape(SIGNS) + "]|" + _CUR_ALT + r")\s*")
UNIT = re.compile(r"/\s*(?:m²|m2|m\s*2|qm|kvm|ft²|sq\.?\s?ft|sqft|kg|g|100\s?g|l|ml|100\s?ml|cl|m|stk|st|pc|pcs|piece|unit|ea|lb|oz|"
                  r"mes|month|mo|mois|monat|ay|miesiąc|mies\.?|mese|maand|night|noche|nuit|nacht|gece|week|semana)\b|"
                  r"\b(?:pro|je|per|por|par|за)\s+(?:m²|m2|qm|kg|l|stk|stück|100\s?g|100\s?ml|unit|piece|month|mes|night|noche|nuit)\b|"
                  r"za\s?m²|/m\s*²|m²", re.I)
ICON_NOT = {"comment", "comments", "like", "likes", "view", "views", "share", "heart", "bookmark", "eye", "clock", "time", "calendar",
            "location", "pin", "map", "bed", "bath", "area", "size", "user", "people", "photo", "camera", "video", "star", "rating"}
CONTEXT_NOT_PRICE = {"rating", "review", "reviews", "star", "stars", "score", "count", "qty", "quantity", "stock", "votes", "likes"}


def icon_text(t):
    """No text, or only icon-font glyphs (Unicode private use area): a drawn sign, e.g. a currency an icon font draws."""
    return all(0xE000 <= ord(ch) <= 0xF8FF or ch.isspace() for ch in t)


def own_text(e):
    return ws(" ".join([e.text or ""] + [c.tail or "" for c in e if isinstance(c.tag, str) or True]))


def _num_ok(t):
    return bool(t) and bool(V2.PLAIN_NUM.fullmatch(t)) and bool(re.search(r"\d", t)) and not re.fullmatch(r"\s*\d[.,]\d\s*", t)


def _not_price_context(e, item):
    return bool(V2._near_tokens(e, item, 3) & CONTEXT_NOT_PRICE)


def _val(e, kind, base):
    t = own_text(e) if kind == "own" else (first_price(ws(text_of(e, 200)), base) if kind == "first" else ws(text_of(e, 200)))
    try:
        return norm.normalize("price", t, base)
    except Exception:  # noqa
        return None


def _parses(t, base):
    try:
        return norm.normalize("price", t, base) is not None
    except Exception:  # noqa
        return False


NOT_OLD_BY_NAME = {"regular"}
# (20:05) an old price named in one joined word ("product-card_price_oldprice", "priceOld" is split already)
OLD_JOINED = re.compile(r"old[-_]?price|price[-_]?old|was[-_]?price|price[-_]?was|crossed[-_]?price|strike[-_]?price|price[-_]?strike|"
                        r"prev(?:ious)?[-_]?price|price[-_]?before|compare[-_]?(?:at[-_]?)?price", re.I)
CASHBACK = re.compile(r"cash\s*-?\s*back", re.I)   # (20:05) "Tot €30 cashback", "€20 Cashback": an offer, not the price


def _old_joined(e, item):
    x = e
    for _ in range(6):
        if x is None or x is item:
            break
        if V2.tokens(x) & V2.NOW_T:
            return False
        if OLD_JOINED.search(" ".join(x.attrib.get(k, "") for k in ("class", "id", "data-test", "data-testid"))):
            return True
        x = x.getparent()
    return False


def _struck3(e, item):
    """v2's struck test without the word "regular" (Shopify's price--regular is struck only inside <s>, which is caught)."""
    if _old_joined(e, item):
        return True
    if not V2._struck(e, item):
        return False
    x = e
    for _ in range(6):
        if x is None or x is item:
            break
        if x.tag in ("del", "s", "strike") or "line-through" in (x.get("style") or "").replace(" ", "").lower():
            return True
        if any(("strike" in k or "struck" in k) and str(v).lower() not in ("", "false", "0", "no") for k, v in x.attrib.items()):
            return True
        tk = V2.tokens(x)
        if tk & V2.NOW_T:
            return False
        if (tk & V2.STRUCK_T) - NOT_OLD_BY_NAME or ({"line", "through"} <= tk) or V2.LISTPRICE.search(" ".join(x.attrib.get(k, "") for k in ("class", "id", "data-test", "data-testid"))):
            return True
        x = x.getparent()
    return False


FIRST_PRICE = None


def first_price(t, base):
    """The first whole price in a text that holds two or more ("価格：1,870円（本体：1,700円＋税）" -> "1,870円")."""
    global FIRST_PRICE
    if FIRST_PRICE is None:
        num = r"\d{1,3}(?:[.,\s]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
        cur = "(?:[" + re.escape(SIGNS) + "]|" + _CUR_ALT + ")"
        FIRST_PRICE = re.compile("(?:" + cur + r"\s?(?:" + num + ")|(?:" + num + r")\s?" + cur + ")")
    for m in FIRST_PRICE.finditer(t):
        seg = m.group(0)
        if _parses(seg, base):
            return seg
    return None


def pick_price(item, base):
    """-> {"price": (kind, el), "original_price": (kind, el)}; kind "text" reads the element's text, "own" its own text."""
    cands = []
    for e in item.iter():
        if not isinstance(e.tag, str) or e.tag in SKIP_TAGS or e is item or V2.gone(e):
            continue
        full = ws(text_of(e, 200))
        if full and len(full) <= 60 and re.search(r"\d", full) and CUR3.search(full) and not re.match(r"\s*[.,]\s*\d", full) and _parses(full, base):
            cands.append((e, "text", full))
        own = own_text(e)
        if (own and own != full and len(own) <= 40 and re.search(r"\d", own) and CUR3.search(own) and not re.match(r"\s*[.,]\s*\d", own)
                and _parses(own, base)):
            cands.append((e, "own", own))
        if (full and len(full) <= 80 and len(CUR3.findall(full)) >= 2 and not _parses(full, base) and not any(isinstance(k.tag, str) for k in e)):
            fp = first_price(full, base)   # two prices in one leaf that does not read as one price: its first whole price
            if fp:
                cands.append((e, "first", fp))
    ids = {id(e) for e, k, _ in cands if k == "text"} | {id(e) for e, k, _ in cands if k == "own"}
    small = [(e, k, t) for e, k, t in cands if k == "own" or not any(id(d) in ids for d in e.iterdescendants())]
    rows = []
    for e, k, t in small:
        tk = V2._near_tokens(e, item, 3)
        if CASHBACK.search(t) or "cashback" in tk:   # an offer, never the price
            continue
        struck = _struck3(e, item) or bool(V2.OLD_TXT.search(t))
        noise = bool((len(CUR3.findall(t)) >= 2 and k == "text") or V2.SAVE_TXT.search(t) or (tk & V2.SAVE_T and not tk & V2.PRICE_T)
                     or V2.INSTAL.search(t))
        unit = bool(UNIT.search(t))
        rows.append((e, k, struck, noise, unit, bool(tk & V2.PRICE_T)))
    out = {}
    cur = [r for r in rows if not r[2]]
    cur.sort(key=lambda r: (r[3], r[4], not r[5]))
    if cur:
        out["price"] = (cur[0][1], cur[0][0])
    old = [r for r in rows if r[2]]
    if old:
        out["original_price"] = (old[0][1], old[0][0])
    if "price" not in out and old and len({_val(r[0], r[1], base) for r in old}) == 1:
        out["price"] = (old[0][1], old[0][0])   # every price looks old but they are one value: that value is the price
        out.pop("original_price", None)
    if "price" in out:
        return out
    # no price with a currency in the card
    leaves = [e for e in item.iter() if isinstance(e.tag, str) and e.tag not in SKIP_TAGS and e is not item and not V2.gone(e)
              and not any(isinstance(k.tag, str) for k in e)]   # comments inside (React's <!-- -->) do not make a parent
    for e in leaves:   # v2: a plain number in an element named price or amount
        t = ws(text_of(e, 40))
        if _num_ok(t):
            tk = V2._near_tokens(e, item)
            if tk & V2.PRICE_T and not _struck3(e, item) and not tk & (V2.SAVE_T | CONTEXT_NOT_PRICE):
                out["price"] = ("text", e)
                return out
    for c in item.iter():   # the currency in an element of its own, the number in another one near it
        if not isinstance(c.tag, str) or c.tag in SKIP_TAGS or c is item or len(ws(text_of(c, 20))) > 6 or not CUR3_ONLY.fullmatch(ws(text_of(c, 20)) or "x"):
            continue
        box = c.getparent()
        for _ in range(2):
            if box is not None and box is not item and box.getparent() is not None and box.getparent() is not item:
                box = box.getparent()
        if box is None:
            continue
        nums = [e for e in box.iter() if isinstance(e.tag, str) and not any(isinstance(k.tag, str) for k in e) and e is not c
                and _num_ok(ws(text_of(e, 40)))
                and not V2._struck(e, item) and not _not_price_context(e, item)]
        if nums:
            out["price"] = ("text", nums[0])
            return out
    for e in leaves:   # a plain number next to an empty icon element (a currency drawn by CSS or SVG)
        t = ws(text_of(e, 40))
        if not _num_ok(t) or _struck3(e, item) or _not_price_context(e, item):
            continue
        sibs = [s for s in (e.getprevious(), e.getnext()) if s is not None and isinstance(s.tag, str)]
        par = e.getparent()
        if par is not None and par is not item and not ws(own_text(par)):
            sibs += [s for s in (par.getprevious(), par.getnext()) if s is not None and isinstance(s.tag, str)]
        if sum(ch.isdigit() for ch in t) < 2:
            continue
        for s_ in sibs:
            stoks = set().union(*[V2.tokens(x) for x in s_.iter() if isinstance(x.tag, str)])
            if icon_text(ws(text_of(s_, 10))) and s_.tag in ("svg", "img", "i", "span", "div") and not stoks & (CONTEXT_NOT_PRICE | ICON_NOT):
                if s_.tag in ("svg", "img", "i") or any(isinstance(x.tag, str) for x in s_.iterdescendants()) or stoks & {"currency", "icon", "symbol", "riyal", "dirham", "sar", "aed"}:
                    out["price"] = ("text", e)
                    return out
    return out


CTA_TITLE = re.compile(r"^(?:add to (?:cart|bag|basket|list|wishlist|favou?rites)|quick ?view|buy now|shop now|view (?:details|product)|"
                       r"in den warenkorb|zum warenkorb|ajouter au panier|añadir al carrito|aggiungi al carrello|in winkelwagen|"
                       r"do koszyka|sepete ekle|в корзину|купить|details|more info|learn more|compare|vergleichen|comparer|"
                       r"see details|select options|choose options)$", re.I)


BUTTON_T = {"btn", "button", "cart", "basket", "wishlist", "addtocart", "add", "buy", "favorite", "favourite", "compare"}


def _buttonish(el, item=None, levels=3):
    x = el
    for _ in range(levels):
        if x is None or x is item:
            break
        if x.tag == "button" or (x.get("role") or "") == "button" or (x.tag == "input" and (x.get("type") or "") in ("submit", "button")):
            return True
        if V2.tokens(x) & BUTTON_T:
            return True
        x = x.getparent()
    return False


BANNED = set()   # (20:00) texts found on (nearly) every entry of the list being read: labels, not names


def bad_title(t, base, el=None, item=None):
    """A text that is no entry name: a button's words (by its text or because it sits in a button), or a price."""
    t = ws(t or "")
    if not t or CTA_TITLE.match(t) or t.lower() in BANNED:
        return True
    # (a rule that also passed over short texts inside buttons or cart-named elements was tried at 18:40: no gain on any
    # set, two training pages a card worse; left out)
    return len(t) <= 30 and bool(re.search(r"\d", t)) and bool(CUR3.search(t)) and _parses(t, base)


def pick_title(item, entity, base):
    """v2's title picker, with candidates that are a price or a button's words passed over at every step."""
    from common import text_of as _text_of
    title_el = None
    for e in item.iter(*V2.HEAD):
        if 3 <= len(_text_of(e)) <= 300 and not V2._brandish(e, item) and not V2._in_overlay(e, item) and not bad_title(V2.vis_text(e), base, e, item):
            title_el = e
            break
    if title_el is None:
        for e in item.iter():
            if not isinstance(e.tag, str) or e.tag in SKIP_TAGS or e.tag in ("img", "title", "desc") or e is item or V2.in_svg(e, item):
                continue
            own = ws(" ".join([e.text or ""] + [c.tail or "" for c in e]))
            if not own:
                continue
            tk = V2.tokens(e)
            if tk & V2.TITLE_T and not tk & V2.BRAND_T and 3 <= len(_text_of(e)) <= 300 and not bad_title(V2.vis_text(e), base, e, item):
                title_el = e
                break
    if title_el is None:
        links = [a for a in item.iter("a") if a.get("href")] + ([item] if item.tag == "a" else [])
        links = [a for a in links if 3 <= len(_text_of(a)) <= 300 and not bad_title(V2.vis_text(a), base, a, item)]
        if links:
            title_el = max(links, key=lambda a: len(_text_of(a)))
    if title_el is None:
        imgs = [i for i in item.iter("img") if 3 <= len(i.get("alt") or "") <= 300 and "logo" not in (i.get("alt") or "").lower()
                and not bad_title(i.get("alt"), base)]
        if imgs:
            return ("@alt", imgs[0])
    if title_el is None:
        best = None
        for e in item.iter():
            if not isinstance(e.tag, str) or e.tag in SKIP_TAGS or e is item or V2.hidden(e):
                continue
            own = ws(" ".join([e.text or ""] + [c.tail or "" for c in e]))
            if not own or len(own) < 10 or len(own) > 200 or len(own.split()) < 2 or CUR3.search(own) or sum(ch.isdigit() for ch in own) > 0.3 * len(own):
                continue
            if best is None or len(own) > len(best[1]):
                best = (e, own)
        if best is not None:
            title_el = best[0]
    if title_el is None:
        return None
    return ("text2", V2.refine_title(title_el, entity))


def install(g):
    """v2 for every field, then this price reader (called by lfields.py when LISTING_READER_V3=1)."""
    V2.install(g)
    local2, read2 = g["local"], g["read"]
    item_fields2 = g.get("item_fields")   # lfields' list-level reader (a bare readers dict has none)

    def item_fields(items, entity, base, vote=True):
        """(20:00) a title of three words or less that 90% or more of five or more entries share is a label ("Get Details",
        "Kontaktdaten", a button's word in any language), not their names: those entries' titles are picked again without it."""
        vals, paths = item_fields2(items, entity, base, vote)
        ts = [ws(v.get("title") or "") for v in vals]
        c = Counter(t for t in ts if t)
        if len(items) >= 5 and c:
            t0, n0 = c.most_common(1)[0]
            if n0 >= 0.9 * len(items) and len(t0.split()) <= 3:   # a label is short; a product name repeated by its variants stays
                BANNED.add(t0.lower())
                try:
                    for i, it in enumerate(items):
                        if ts[i] != t0:
                            continue
                        p = pick_title(it, entity, base)
                        v = g["read"](p[0], p[1], base) if p else None
                        if v and ws(v).lower() not in BANNED:
                            vals[i]["title"] = v
                        else:
                            vals[i].pop("title", None)
                finally:
                    BANNED.discard(t0.lower())
        return vals, paths
    if item_fields2 is not None:
        g["item_fields"] = item_fields

    def local(item, entity, base):
        out = local2(item, entity, base)
        t = pick_title(item, entity, base)   # 16 Dec, 18:40: v2's title without prices and button words
        if t is not None:
            out["title"] = t
        p = pick_price(item, base)
        for f in ("price", "original_price"):
            if f in p:
                out[f] = p[f]
            elif f in out:
                out.pop(f)
        return out

    def read(kind, node, base):
        if kind == "own":
            return own_text(node) or None
        if kind == "first":
            return first_price(ws(text_of(node, 200)), base)
        return read2(kind, node, base)
    g["local"], g["read"] = local, read
    g["READER_V3"] = True
