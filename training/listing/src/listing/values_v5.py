"""Entry price reader v5 (17 Dec 2026, phase 8, lane M): switch LISTING_READER_V5=1 on top of LISTING_READER_V3=1 (and
V4 when it is on); off by default: with the switch off nothing here is imported and the output equals v3/v4 exactly.

Price forms the working sets (fair sets 1-5) showed v3 reading wrong or not at all. Every rule reads the live card; none
names a site and nothing is learned from training or corpus data.

  old price taken as the price
    - an element marked data-price-type="oldPrice" (Magento and its themes) is old even inside a "final_price" box;
      "finalPrice" / "specialPrice" marks the current price
    - a struck price drawn by the page's own CSS: a <style> rule with line-through ("text-decoration: line-through")
      whose selector matches the element or one of its ancestors in the card (CSS-in-JS classes such as .css-u6zq4a)
    - a class that names the price "initial" ("price__initial" = before the discount)
  a monthly instalment or a fee taken as the price (it goes after every other price, as v3 does for its own words)
    - month words in more languages ("/ luna", "/měs", "měsíčně od", "/mies.", "al mes", "/mês", "/мес", "kuukausi", ...)
    - fee words ("expensas", "gastos comunes", "condominio", "HOA", "service charge", "Nebenkosten", ...)
    - the words in a label right before the amount ("Měsíčně od" + "1 254 Kč")
  no price read at all
    - a plain number next to a currency drawn as an image or icon whose alt, title, label, class or file names the
      currency (<img alt="AED"> 5299, <i class="icon-usd-syb"></i>190,000): read as "AED 5299", "USD 190,000"
    - Nordic shelf prices "399:-", "1 299:-", "299:90" (the first is the price, a larger second one the old price)
    - a price written into a longer text of the card ("QAR 40000, ..."): its first amount with an ISO code or a sign
  currency forms v3 did not know: the ruble "Р.", the som sign, Vietnamese amounts in "tỷ" / "triệu"
"""
import re

import values_v2 as V2
import values_v3 as V3

_MONTH = (r"/\s*(?:luna|lună|lun[aă]|měs\.?|mes\.?|mies\.?|mc|m[eê]s|mese|мес\.?|міс\.?|kk|kuu|mån|md|mdr|mnd|maand|mth|hó|"
          r"mėn\.?|mēn\.?|kuus)(?![^\W\d_])|\bměsíčně\b|\bmesačne\b|\bmiesięcznie\b|\bal\s+mes\b|\bpor\s+mes\b|\bmensais\b|"
          r"\bmensal\b|\bal\s+mese\b|\bв\s+месяц\b|\bна\s+місяць\b|\bkuukaudessa\b|\bper\s+maand\b|\bpro\s+monat\b|\bi\s+måneden\b|"
          r"\bpr\.?\s*md\.?\b|\bom\s+månaden\b|\baylık\b|\bhavonta\b|\bmēnesī\b|\bper\s+mese\b|\bmonthly\s+from\b|\bfrom\b.{0,12}\bmonth\b|"
          r"\binstal+ments?\b|\bfinanc(?:ing|iamiento|iación)\b|\bleasing\b|\bsplátk\w*|\bcuota\b|\braty\b|\brate\b(?=\s*\d)|\bparcel(?:a|as)\b")
_FEE = (r"\bexpensas\b|\bgastos\s+comunes\b|\bgastos\s+de\s+comunidad\b|\bcondom[ií]nio\b|\bcondominio\b|\bcuota\s+de\s+mantenimiento\b|"
        r"\bmantenimiento\b|\bhoa\b|\bservice\s+charges?\b|\bnebenkosten\b|\bbetriebskosten\b|\bhausgeld\b|\bcharges\s+(?:mensuelles|annuelles)\b|"
        r"\bibi\b|\biptu\b|\bspese\s+condominiali\b|\bczynsz\s+administracyjny\b|\bvve\b|\bservicekosten\b|\bfelles\w*\b|\bdeposit\b|\bcaution\b|"
        r"\bkaution\b|\bdep[óo]sito\b|\bgarant[ií]a\b|\bfianza\b")
_NOISE5 = re.compile(_MONTH + "|" + _FEE, re.I)
_OLD_TYPES = {"oldprice", "old-price", "old_price", "regularprice", "regular-price", "wasprice", "listprice"}
_NOW_TYPES = {"finalprice", "final-price", "final_price", "specialprice", "special-price", "saleprice", "minprice", "baseprice"}
_NORDIC = re.compile(r"^\s*(\d{1,3}(?:[  .]\d{3})*)\s*:\s*(-|–|\d{2})\s*$")
_CUR_ICON = re.compile(r"(?<![a-z])(aed|sar|qar|kwd|bhd|omr|usd|eur|gbp|try|tl|rub|uah|kzt|amd|azn|gel|inr|pkr|egp|jod|ils|riyal|rial|"
                       r"dirham|dinar|dollar|euro|lira|ruble|rouble|hryvnia|tenge|dram|manat|lari|rupee|pound|shekel)(?![a-z])", re.I)
_CODE = {"riyal": "SAR", "rial": "SAR", "dirham": "AED", "dinar": "KWD", "dollar": "USD", "euro": "EUR", "lira": "TRY", "tl": "TRY",
         "ruble": "RUB", "rouble": "RUB", "hryvnia": "UAH", "tenge": "KZT", "dram": "AMD", "manat": "AZN", "lari": "GEL",
         "rupee": "INR", "pound": "GBP", "shekel": "ILS"}
_CUR_MORE = r"|(?<![^\W\d_])[Рр]\.(?![^\W\d_])|\u20c0|(?<![^\W\d_])(?i:tỷ|triệu)(?![^\W\d_])"
_PLAIN = re.compile(r"\s*(?:\d{1,3}(?:[.,\s]\d{3})+|\d{1,9})(?:[.,]\d{1,2})?\s*")   # v2's plain number, and 4-9 digits without a separator ("5299")
_OFFER = re.compile(r"%|\b(?:korting|rabatt|remise|descuento|sconto|indirim|zniżka|sleva|off|save|saving|spar\w*|bonus|gift|voucher|coupon|"
                    r"kupon|gutschein|cashback)\b", re.I)
_EMBED = None
_STRUCK_CSS = {}   # id(document root) -> set of id(element) that a line-through rule of the page matches


def _root(e):
    r = e
    while r.getparent() is not None:
        r = r.getparent()
    return r


def _css_struck(e):
    root = _root(e)
    k = id(root)
    if k not in _STRUCK_CSS:
        if len(_STRUCK_CSS) > 64:
            _STRUCK_CSS.clear()
        ids = set()
        try:
            from lxml.cssselect import CSSSelector
            css = " ".join((s.text or "") for s in root.iter("style"))
            for sel, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", css):
                if "line-through" not in body.replace(" ", "").lower():
                    continue
                for one in sel.split(","):
                    one = one.strip()
                    if not one or re.search(r"[:\[#+~*]", one) or len(one) > 120:
                        continue
                    try:
                        for x in CSSSelector(one)(root):
                            ids.add(id(x))
                    except Exception:   # noqa: BLE001 - a selector cssselect cannot read is skipped
                        continue
        except Exception:   # noqa: BLE001
            ids = set()
        _STRUCK_CSS[k] = ids
    ids = _STRUCK_CSS[k]
    if not ids:
        return False
    x = e
    for _ in range(4):
        if x is None:
            break
        if id(x) in ids:
            return True
        x = x.getparent()
    return False


def _price_type(e, item):
    x = e
    for _ in range(6):
        if x is None or x is item:
            break
        t = (x.get("data-price-type") or "").strip().lower()
        if t in _OLD_TYPES:
            return "old"
        if t in _NOW_TYPES:
            return "now"
        x = x.getparent()
    return None


def _initial(e, item):
    x = e
    for _ in range(4):
        if x is None or x is item:
            break
        c = (x.get("class") or "").lower()
        if "initial" in c and "price" in c:
            return True
        x = x.getparent()
    return False


def _label_before(e):
    """the short text of the element right before (a label such as "Měsíčně od", "Expensas")"""
    p = e.getprevious()
    while p is not None and not isinstance(p.tag, str):
        p = p.getprevious()
    t = V3.ws(V3.text_of(p, 40)) if p is not None else ""
    return t if len(t) <= 30 else ""


def _icon_code(s):
    if s is None or not isinstance(s.tag, str):
        return None
    if V3.ws(V3.text_of(s, 10)) and s.tag not in ("img", "svg", "i"):
        return None
    hay = " ".join([s.get("alt") or "", s.get("title") or "", s.get("aria-label") or "", s.get("class") or "",
                    (s.get("src") or "").rsplit("/", 1)[-1]] + [(x.get("class") or "") for x in s.iter() if isinstance(x.tag, str)])
    m = _CUR_ICON.search(hay)
    if not m:
        return None
    w = m.group(1).lower()
    return _CODE.get(w, w.upper())


def install(g):
    """Wraps v3's struck test, noise words and the card reader (called by lfields.py when LISTING_READER_V5=1)."""
    struck3 = V3._struck3

    def struck5(e, item):
        t = _price_type(e, item)
        if t == "old":
            return True
        if t == "now":
            return False
        if _initial(e, item) or _css_struck(e):
            return True
        return struck3(e, item)
    V3._struck3 = struck5
    V2.INSTAL = re.compile(V2.INSTAL.pattern + "|" + _MONTH + "|" + _FEE, re.I)
    V3.CUR3 = re.compile(V3.CUR3.pattern + _CUR_MORE)   # "30 000 Р.", the som sign, Vietnamese "2,2 tỷ" / "850 triệu"
    pick3 = V3.pick_price

    def pick5(item, base):
        out = pick3(item, base)
        if "price" in out:
            k, el = out["price"]
            lab = _label_before(el) if hasattr(el, "getprevious") else ""
            if lab and not re.search(r"\d", lab) and _NOISE5.search(lab):   # a label without digits, "Měsíčně od" before "1 254 Kč": another price of the card
                alt = _other_price(item, base, el)
                if alt is not None:
                    out["price"] = alt
            return out
        v = _fallback(item, base)
        if v:
            out.update(v)
        return out
    V3.pick_price = pick5
    read3 = g["read"]

    def read(kind, node, base):
        if kind == "v5":
            return node
        return read3(kind, node, base)
    g["read"] = read
    path3 = g.get("_node_path")

    def node_path(kind, node, item):
        return None if kind == "v5" else path3(kind, node, item)   # a value read from icons or text runs has no element path
    if path3 is not None:
        g["_node_path"] = node_path
    g["READER_V5"] = True


def _other_price(item, base, not_el):
    for e in item.iter():
        if not isinstance(e.tag, str) or e is not_el or e.tag in V3.SKIP_TAGS or V2.gone(e):
            continue
        if any(isinstance(k.tag, str) for k in e):
            continue
        t = V3.ws(V3.text_of(e, 60))
        if t and len(t) <= 40 and re.search(r"\d", t) and V3.CUR3.search(t) and V3._parses(t, base) and not V3._struck3(e, item):
            lab = _label_before(e)
            if not (lab and not re.search(r"\d", lab) and _NOISE5.search(lab)) and not _NOISE5.search(t) and not V3.UNIT.search(t):
                return ("text", e)
    return None


def _fallback(item, base):
    global _EMBED
    leaves = [e for e in item.iter() if isinstance(e.tag, str) and e.tag not in V3.SKIP_TAGS and e is not item and not V2.gone(e)]
    # 1. a plain number next to a currency drawn as an image or icon
    for e in leaves:
        own = V3.ws(" ".join([e.text or ""] + [c.tail or "" for c in e]))
        if not own or not _PLAIN.fullmatch(own) or sum(ch.isdigit() for ch in own) < 2 or V3._struck3(e, item):
            continue
        near = [e.getprevious(), e.getnext()] + [c for c in e if isinstance(c.tag, str)][:2]
        par = e.getparent()
        if par is not None and par is not item and not V3.ws(par.text or ""):
            near += [par.getprevious(), par.getnext()]
        for s in near:
            code = _icon_code(s)
            if code:
                return {"price": ("v5", f"{code} {own}")}
    # 2. Nordic shelf prices
    found = []
    for e in leaves:
        if any(isinstance(k.tag, str) for k in e):
            continue
        t = V3.ws(V3.text_of(e, 30))
        m = _NORDIC.match(t or "")
        if m:
            found.append((e, t, float(re.sub(r"[  .]", "", m.group(1)) + ("." + m.group(2) if m.group(2).isdigit() else ""))))
    if found:
        out = {"price": ("v5", found[0][1])}
        bigger = [f for f in found[1:] if f[2] > found[0][2]]
        if bigger:
            out["original_price"] = ("v5", bigger[0][1])
        return out
    # 3. a price written into a longer text: the first amount with an ISO code or a sign
    if _EMBED is None:
        num = r"\d{1,3}(?:[.,\s]\d{3})+(?:[.,]\d{1,2})?|\d{2,}(?:[.,]\d{1,2})?"
        cur = r"(?:[" + re.escape(V3.SIGNS) + r"]|\b(?:" + "|".join(V3.ISO if isinstance(V3.ISO, (list, tuple, set)) else str(V3.ISO).split()) + r")\b)"
        _EMBED = re.compile(r"(" + cur + r"\s?(?:" + num + r")|(?:" + num + r")\s?" + cur + r")")
    txt = V3.ws(V3.text_of(item, 600))
    m = _EMBED.search(txt or "")
    ctx = txt[max(0, m.start() - 25):m.end() + 15] if m else ""
    if (m and V3._parses(m.group(1), base) and not _NOISE5.search(ctx) and not V3.CASHBACK.search(ctx)
            and not _OFFER.search(ctx)):   # "Tot €30 cashback", "€20 korting": an offer, not the price
        return {"price": ("v5", m.group(1))}
    return None
