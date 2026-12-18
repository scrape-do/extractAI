"""Entry values, reader v2 (16 Dec 2026, lists lane): the title and the price of a list entry, behind the switch
LISTING_READER_V2=1 (off by default; lfields.py installs it at import time only when the switch is on). Every other
field is read exactly as before (lfields.local and lfields.read are wrapped, not replaced). Measured in
<run folder>/training/2026-12-lists-r1/c1/ (tools c1_attrib.py, c1_check.py, c1_e2e.py, c1_dev.py).

Price:
  - currency words in any case (Lei, LEI, Zł) and more ISO codes; the digits may sit in a child element
    ("€ <span>210.000</span>": the smallest element whose whole text is a price with a currency; a lone fraction
    ",90 TL" is not a price); screen-reader price texts count
  - struck or old prices: del/s/strike, line-through, an attribute named *strike* that is set (data-a-strike), and
    old/was/strike/rrp/uvp/msrp/statt/list-price in class, id, itemprop or a test/role attribute (camelCase split:
    oldPrice, strikeThrough) up to 6 levels inside the card, unless the same name says sale/now/discounted; texts
    that start with statt/UVP/was/RRP/önceki/previous, and "lowest price of the last 30 days" reference prices
  - savings ("Save $100"), instalments ("/mo", "x 12") and texts holding two prices give way to another price
  - last resort: a plain number in an element named price or amount (a currency drawn as an icon)
Title:
  - headings and title-named elements (with their own text, as in the rules v1) that name a brand, maker or seller,
    and headings of a modal, dialog or tooltip the card carries, are passed over; image alts with "logo" too; with no
    heading, title-named element, link or image alt: the longest short text of 2+ words
  - inside the chosen element: the one link holding at least half of its text; on article lists the one part named
    title/headline/name when the rest is a kicker or label; a second copy of the title (a later child repeating its
    words) is dropped; hidden parts (sr-only, hide, display:none) and a trailing bracketed spec list are not read
"""
import re

from common import text_of, ws, SKIP_TAGS
import norm

NAME_ATTRS = {"class", "id", "itemprop", "data-testid", "data-test", "data-test-id", "data-qa", "data-cy", "data-selector",
              "data-external-selector", "data-automation", "data-automation-id", "data-role"}
NOW_T = {"discounted", "sale", "current", "final", "now", "special", "offer", "selling", "actual", "promo", "deal", "reduced"}
CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
HEAD = ("h1", "h2", "h3", "h4", "h5", "h6")
TITLE_T = {"title", "name", "headline", "heading", "hdr"}
KICKER_T = {"label", "kicker", "eyebrow", "overline", "category", "topic", "rubric", "section", "tag", "badge", "dachzeile",
            "flag", "marker", "ressort", "prefix", "subject", "genre"}
BRAND_T = {"brand", "manufacturer", "maker", "vendor", "seller", "merchant", "marke", "marka", "marque", "hersteller", "designer"}
STRUCK_T = {"old", "was", "strike", "struck", "strikethrough", "striked", "crossed", "regular", "uvp", "rrp", "msrp", "original",
            "compare", "prev", "previous", "former", "reference", "statt", "vorher", "eski", "barre", "antes", "tachado", "before",
            "listprice"}
SAVE_T = {"save", "saving", "savings", "discount", "rebate", "coupon", "sparen", "ersparnis", "off", "promo", "badge"}
PRICE_T = {"price", "amount", "cost", "fiyat", "preis", "prix", "precio", "prezzo", "cena", "prijs", "selling", "sale", "final", "current"}
HIDDEN = re.compile(r"(?:^|\s)(?:hide|hidden|sr-only|sr_only|visually-hidden|visuallyhidden|screen-reader-text|screenreader|"
                    r"offscreen|d-none|u-hidden|is-hidden|a11y-hidden|invisible)(?:\s|$)", re.I)
CUR = re.compile(r"[$€£¥₺₹₽₩₫฿₴₪₱]|\b(?:TL|zł|zl|kr|R\$|CHF|Kč|lei|Ft|грн|руб|Dhs?|DH)\b|"
                 r"(?<![A-Za-z])(?:EUR|USD|GBP|TRY|PLN|JPY|INR|SEK|NOK|DKK|CZK|BRL|MXN|AUD|CAD|AED|SAR|QAR|KWD|ZAR|HUF|RON|EGP|"
                 r"MAD|NGN|KES|CLP|COP|PEN|ARS|NZD|SGD|HKD|TWD|CNY|RMB|KRW|THB|IDR|MYR|PHP|VND|UAH|ILS|BGN|RSD|ISK)(?![A-Za-z])|"
                 r"円|元|원", re.I)
OLD_TXT = re.compile(r"^\s*(?:statt|uvp|rrp|msrp|was|vorher|normalpreis|listenpreis|eski fiyat|prix barré|antes|before|"
                     r"reg\.?|regular|list price|compare at|originally|önceki|previous|précédent|anterior|precedente|poprzednia|vorheriger)\b|30[- ]?(?:tage|day|jours|días|giorni|dni|gün)|bestpreis|"
                     r"lowest price|niedrigste|prix le plus bas|precio más bajo|prezzo più basso|najniższa cena|en düşük fiyat", re.I)
SAVE_TXT = re.compile(r"^\s*(?:save|you save|spare|sparen|sie sparen|économisez|ahorra|ahorras|risparmi|risparmia|oszczędzasz|"
                      r"oszczędź|kazancınız|bespaar|du sparst)\b|^\s*-\s?\d+\s?%|\d\s?%\s*(?:off|rabatt|indirim|de descuento|di sconto)", re.I)
INSTAL = re.compile(r"/\s*(?:mo|mon|month|mes|mois|monat|mth|ay)\b|\bper month\b|\bmonthly\b|\bmonatlich\b|\bmensuel|"
                    r"\b\d+\s?x\s|\bx\s?\d+\b|taksit|\bcuotas?\b|\brate da\b", re.I)
LISTPRICE = re.compile(r"list[-_]?price", re.I)
PLAIN_NUM = re.compile(r"\s*\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?\s*")


def tokens(e):
    """Words of class, id, itemprop and the test/role attributes of NAME_ATTRS (camelCase split), lower-cased."""
    out = set()
    for k, v in e.attrib.items():
        if not v or len(v) > 120 or k not in NAME_ATTRS:
            continue
        if "http" in v or "{" in v or "/" in v:
            continue
        for t in re.split(r"[^A-Za-z]+", CAMEL.sub(" ", v)):
            if len(t) > 1:
                out.add(t.lower())
    return out


def hidden(e):
    if e.get("hidden") is not None:   # aria-hidden is NOT hidden on screen (shops draw the visible price with it)
        return True
    st = (e.get("style") or "").replace(" ", "").lower()
    if "display:none" in st or "visibility:hidden" in st:
        return True
    return bool(HIDDEN.search(e.get("class") or ""))


def gone(e):
    """Not on screen and not read aloud either: display:none, visibility:hidden or the hidden attribute (a
    screen-reader-only price text stays: it is often the cleanest copy of the price)."""
    if e.get("hidden") is not None:
        return True
    st = (e.get("style") or "").replace(" ", "").lower()
    return "display:none" in st or "visibility:hidden" in st


def vis_text(el, limit=2000):
    """Text without script/style subtrees and without hidden parts; a trailing child that is only a bracketed list
    ("[in-ear, Bluetooth 5.3]") after a longer text is left out."""
    parts = []
    kids = [k for k in el if isinstance(k.tag, str)]
    last = kids[-1] if kids else None

    def walk(e, top):
        if not isinstance(e.tag, str):
            if e.tail and not top:
                parts.append(e.tail)
            return
        if e.tag in SKIP_TAGS or (not top and hidden(e)):
            if e.tail and not top:
                parts.append(e.tail)
            return
        if not top and e is last and e.getparent() is el:
            t = ws("".join(e.itertext()))
            if re.fullmatch(r"[\[(].{3,}[\])]", t) and len(ws(" ".join(parts))) >= 10:
                if e.tail:
                    parts.append(e.tail)
                return
        if e.text:
            parts.append(e.text)
        for c in e:
            walk(c, False)
        if e.tail and not top:
            parts.append(e.tail)
    walk(el, True)
    return ws(" ".join(parts))[:limit]


def in_svg(e, item):
    for x in e.iterancestors():
        if x is item:
            return False
        if x.tag == "svg":
            return True
    return False


OVERLAY_T = {"modal", "dialog", "popup", "popover", "tooltip", "drawer", "overlay", "lightbox", "flyout"}


def _in_overlay(e, item):
    """A heading of a modal, dialog or tooltip that the card carries (hidden until clicked) is not the entry's title."""
    x = e
    while x is not None and x is not item:
        if x.get("role") in ("dialog", "tooltip") or x.get("aria-modal") == "true" or tokens(x) & OVERLAY_T or gone(x):
            return True
        x = x.getparent()
    return False


def _brandish(e, item):
    x = e
    for _ in range(3):
        if x is None or x is item:
            break
        if tokens(x) & BRAND_T:
            return True
        x = x.getparent()
    return False


def _words(s):
    return re.findall(r"\w+", s.lower())


def refine_title(el, entity="generic"):
    """Inside the chosen title element: the link or the title-named part that holds the title; drop a second copy."""
    full = vis_text(el)
    if not full:
        return el
    if el.tag != "a":
        links = [a for a in el.iter("a") if a.get("href") and len(vis_text(a)) >= 3]
        if len(links) == 1 and len(vis_text(links[0])) >= 0.5 * len(full):
            return refine_title(links[0], entity)
    parts = [d for d in el.iterdescendants() if isinstance(d.tag, str) and d.tag not in SKIP_TAGS and not hidden(d)
             and tokens(d) & TITLE_T and not tokens(d) & BRAND_T and len(vis_text(d)) >= max(3, 0.4 * len(full))]
    if entity == "article" and parts and len(vis_text(parts[0])) < len(full):
        part = parts[0]
        anc = {id(x) for x in part.iterancestors()}
        others = [d for d in el.iterdescendants() if isinstance(d.tag, str) and d is not part and id(d) not in anc
                  and not any(x is part for x in d.iterancestors()) and not hidden(d) and ws("".join(d.itertext()))]
        if others and all(tokens(d) & KICKER_T or any(tokens(x) & KICKER_T for x in d.iterancestors() if id(x) not in anc and x is not el)
                          for d in others):
            return part
    kids = [k for k in el if isinstance(k.tag, str) and k.tag not in SKIP_TAGS and not hidden(k) and vis_text(k)]
    if len(kids) >= 2 and not ws(el.text or ""):
        first = vis_text(kids[0])
        rest = _words(" ".join(vis_text(k) for k in kids[1:]))
        fw = set(_words(first))
        if len(first) >= 0.4 * len(full) and rest and sum(1 for w in rest if w in fw) / len(rest) >= 0.5:
            return kids[0]
    return el


def pick_title(item, entity="generic"):
    """-> (kind, element) as lfields.local returns it, or None."""
    title_el = None
    for e in item.iter(*HEAD):
        if 3 <= len(text_of(e)) <= 300 and not _brandish(e, item) and not _in_overlay(e, item):
            title_el = e
            break
    if title_el is None:   # as the rules v1: an element with its own text whose own names say title (not brand)
        for e in item.iter():
            if not isinstance(e.tag, str) or e.tag in SKIP_TAGS or e.tag in ("img", "title", "desc") or e is item or in_svg(e, item):
                continue
            own = ws(" ".join([e.text or ""] + [c.tail or "" for c in e]))
            if not own:
                continue
            tk = tokens(e)
            if tk & TITLE_T and not tk & BRAND_T and 3 <= len(text_of(e)) <= 300:
                title_el = e
                break
    if title_el is None:
        links = [a for a in item.iter("a") if a.get("href")] + ([item] if item.tag == "a" else [])
        links = [a for a in links if 3 <= len(text_of(a)) <= 300]
        if links:
            title_el = max(links, key=lambda a: len(text_of(a)))
    if title_el is None:
        imgs = [i for i in item.iter("img") if 3 <= len(i.get("alt") or "") <= 300 and "logo" not in (i.get("alt") or "").lower()]
        if imgs:
            return ("@alt", imgs[0])
    if title_el is None:   # no heading, no title-named element, no link text, no image alt: the longest short text
        best = None
        for e in item.iter():
            if not isinstance(e.tag, str) or e.tag in SKIP_TAGS or e is item or hidden(e):
                continue
            own = ws(" ".join([e.text or ""] + [c.tail or "" for c in e]))
            if not own or len(own) < 10 or len(own) > 200 or len(own.split()) < 2 or CUR.search(own) or sum(ch.isdigit() for ch in own) > 0.3 * len(own):
                continue
            if best is None or len(own) > len(best[1]):
                best = (e, own)
        if best is not None:
            title_el = best[0]
    if title_el is None:
        return None
    return ("text2", refine_title(title_el, entity))


def _struck(e, item, levels=6):
    x = e
    for _ in range(levels):
        if x is None or x is item:
            break
        if x.tag in ("del", "s", "strike"):
            return True
        st = (x.get("style") or "").replace(" ", "").lower()
        if "line-through" in st:
            return True
        if any(("strike" in k or "struck" in k) and str(v).lower() not in ("", "false", "0", "no") for k, v in x.attrib.items()):
            return True
        tk = tokens(x)
        if tk & NOW_T:
            return False
        if tk & STRUCK_T or ({"line", "through"} <= tk) or LISTPRICE.search(" ".join(x.attrib.get(k, "") for k in ("class", "id", "data-test", "data-testid"))):
            return True
        x = x.getparent()
    return False


def _near_tokens(e, item, levels=2):
    out = set()
    x = e
    for _ in range(levels):
        if x is None or x is item:
            break
        out |= tokens(x)
        x = x.getparent()
    return out


def pick_price(item, base):
    """-> {"price": (kind, el), "original_price": (kind, el)} (either may be missing)."""
    cands = []
    for e in item.iter():
        if not isinstance(e.tag, str) or e.tag in SKIP_TAGS or e is item or gone(e):
            continue
        full = ws(text_of(e, 200))
        if not full or len(full) > 60 or not re.search(r"\d", full) or not CUR.search(full) or re.match(r"\s*[.,]\s*\d", full):
            continue
        try:
            v = norm.normalize("price", full, base)
        except Exception:  # noqa
            v = None
        if v is None:
            continue
        cands.append(e)
    ids = {id(e) for e in cands}
    # the smallest: an element whose child is itself a price with a currency gives way to that child
    small = [e for e in cands if not any(id(d) in ids for d in e.iterdescendants())]
    out = {}
    rows = []
    for e in small:
        t = ws(text_of(e, 200))
        tk = _near_tokens(e, item, 3)
        struck = _struck(e, item) or bool(OLD_TXT.search(t))
        noise = bool(len(CUR.findall(t)) >= 2 or SAVE_TXT.search(t) or tk & SAVE_T and not tk & PRICE_T or INSTAL.search(t))
        rows.append((e, struck, noise, bool(tk & PRICE_T)))
    cur = [r for r in rows if not r[1]]
    cur.sort(key=lambda r: (r[2], not r[3]))
    if cur:
        out["price"] = ("text", cur[0][0])
    old = [r for r in rows if r[1]]
    if old:
        out["original_price"] = ("text", old[0][0])
    if "price" not in out:   # a plain number in an element named price/amount (the currency drawn as an icon)
        for e in item.iter():
            if not isinstance(e.tag, str) or e.tag in SKIP_TAGS or e is item or gone(e) or len(e):
                continue
            t = ws(text_of(e, 40))
            if not t or not PLAIN_NUM.fullmatch(t) or not re.search(r"\d", t):
                continue
            tk = _near_tokens(e, item)
            if tk & PRICE_T and not _struck(e, item) and not tk & (SAVE_T | {"rating", "review", "reviews", "count", "stars", "qty", "quantity"}):
                out["price"] = ("text", e)
                break
    return out


def install(g):
    """Wrap lfields' local() and read() in the module globals g (called by lfields.py when the switch is on)."""
    local1, read1 = g["local"], g["read"]

    def local(item, entity, base):
        out = local1(item, entity, base)
        t = pick_title(item, entity)
        if t is not None:
            out["title"] = t
        elif "title" in out:
            out.pop("title")
        p = pick_price(item, base)
        for f in ("price", "original_price"):
            if f in p:
                out[f] = p[f]
            elif f in out:
                out.pop(f)
        return out

    def read(kind, node, base):
        if kind == "text2":
            return vis_text(node) or None
        return read1(kind, node, base)
    g["local"], g["read"] = local, read
    g["READER_V2"] = True
