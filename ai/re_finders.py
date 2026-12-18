"""Bedrooms, bathrooms and area in the forms listing portals print (RE_FINDERS=1, off by default; 16 Dec 2026).

The three patterns in candidates.PARSERS want the number right before the word ("3 beds", "2 baths", "1,500 sq ft").
On the 8 portals of the competitor run (28 Oct 2026, part B) the live model was never asked for the bathrooms on 30 of
125 pages and for the area on 24 of 132, because those pages print another form:

  "2 Full Baths" beside "1 Partial Bath"      "Total Bathrooms: 3"        "Full Bathrooms 2"
  "Bathrooms (1 Full 1 Partial)"              "Bedrooms: 4"               "Total Bedrooms 4"
  "Square Feet: 1,021"   "1,021 square ft"    "1.676 sq ft" (a dot groups thousands)
  "0.41 Acres"           "Lot Size 10.48 Acre(s)"   (land has no floor area; the settled truth takes the lot)

With the switch on, candidates.PARSERS takes these three parsers instead of its own. Only the kinds beds, baths and
area change, and only real-estate listing fields have those kinds. A model must be trained with the switch: the
options its questions offer change.

Each parser reads one short text (an element's text, a label and its value) and returns the number (beds, baths) or
{"value", "unit"} (area), else None.
"""
import re

_Q = r"(?:full|total|half|partial|three[- ]quarter|3/4|1/2)"
_BED_W = r"(?:bd|bds|br|brs|beds?|bedrooms?)"
_BATH_W = r"(?:ba|bas|baths?|bathrooms?)"
_N = r"(\d{1,2}(?:\.\d)?)"

# a number that already belongs to the label in front of it ("Bedrooms 4 Bathrooms 3": the 4 is not "4 Bathrooms")
_OWNED = re.compile(r"(?:bedrooms?|beds?|bathrooms?|baths?|rooms?|garage|stories|floors?|levels?)\s*[:\-–(]?\s*$", re.I)
# a number that is followed by another field's word is not this label's value ("Baths 3 Beds": the 3 is "3 Beds")
_NEXT_WORD = rf"(?!\s*(?:{_BED_W}|{_BATH_W}|{_Q}|sq|square|acres?|car|stor(?:y|ies))\b)"
_ANY_WORD = re.compile(rf"\b(?:{_BED_W}|{_BATH_W})\b", re.I)

_BED_NUM = re.compile(rf"(?<![\d.,/$€£])\b{_N}\s*[- ]?\s*(?:total\s+)?{_BED_W}\b(?!\s*\+)", re.I)
_BED_LAB_SRC = rf"\b(?:total\s+|number\s+of\s+|#\s*of\s+)?(?:bedrooms?|beds?)\s*[:\-–]?\s*{_N}(?![\d+/]|\.\d|\s*\+)"
_BED_LAB = re.compile(_BED_LAB_SRC, re.I)                    # the text starts with a label: values follow their labels
_BED_LAB_G = re.compile(_BED_LAB_SRC + _NEXT_WORD, re.I)     # the text starts with a number: a label's value only when no word follows it

_BATH_NUM = re.compile(rf"(?<![\d.,/$€£])\b{_N}\s*[- ]?\s*({_Q})?\s*{_BATH_W}\b(?!\s*\+)", re.I)
_BATH_LAB_SRC = rf"\b({_Q})?\s*(?:number\s+of\s+|#\s*of\s+)?(?:bathrooms?|baths?)\s*[:\-–]?\s*{_N}(?![\d+/]|\.\d|\s*\+)"
_BATH_LAB = re.compile(_BATH_LAB_SRC, re.I)
_BATH_LAB_G = re.compile(_BATH_LAB_SRC + _NEXT_WORD, re.I)
# the parts after the label: "Bathrooms (1 Full 1 Partial)", "Bathrooms 2 Full", "Bathrooms: 1 Full1 Partial"
# (not "2 Full Baths 1 Partial Bath", where each part carries its own word)
_BATH_PARTS = re.compile(rf"\b(?:bathrooms?|baths?)\s*[:\-–]?\s*\(?\s*((?:\d{{1,2}}\s*{_Q}\s*[,/&+]?\s*)+)\)?(?!\s*{_BATH_W}\b)", re.I)

_NUM_A = r"(\d{1,3}(?:[,.  ]\d{3})+|\d+(?:[.,]\d+)?)"
_FT = r"(?:sq\.?\s?ft\.?|sqft|sq\.?\s?feet|square\s+f(?:ee|oo)?t|square\s+ft\.?|ft²|ft2|sf)"
_M = r"(?:m²|m2|sq\.?\s?m\.?|sqm|square\s+met(?:er|re)s?)"
_AREA_NUM = re.compile(rf"(?<![\d.,/$€£])\b{_NUM_A}\s*({_FT}|{_M})(?![a-z0-9])", re.I)
_AREA_LAB = re.compile(r"\b(?:total\s+|approx(?:imate|\.)?\s+)?(?:square\s+f(?:ee|oo)t(?:age)?|sq\.?\s?ft\.?|sqft|living\s+area|floor\s+area|"
                       r"interior(?:\s+size)?|building\s+size|living\s+space|floor\s+size)\s*[:\-–]?\s*" + _NUM_A + r"(?![\d/]|\s*(?:acres?|%))", re.I)
_ACRE_NUM = re.compile(r"(?<![\d.,/$€£])(\d{1,5}(?:[.,]\d{1,3})?)\s*acres?\b(?:\(s\))?", re.I)
_ACRE_LAB = re.compile(r"\b(?:lot\s+size\s+)?acres?(?:\(s\))?\s*[:\-–]?\s*(\d{1,5}(?:[.,]\d{1,3})?)(?![\d/])", re.I)


def _num(s):
    s = s.strip()
    try:
        f = float(s)
    except ValueError:
        return None
    return int(f) if f.is_integer() else f


def _free(text, m):
    """The number of a number-first match is not the value of a label right in front of it."""
    return not _OWNED.search(text[max(0, m.start() - 24): m.start()])


def _label_first(text):
    """Does the text name a field before it shows a number ("Bedrooms 4 Bathrooms 3", not "4 Bedrooms 3 Bathrooms")?"""
    w, d = _ANY_WORD.search(text), re.search(r"\d", text)
    return bool(w) and (d is None or w.start() < d.start())


def parse_beds(text):
    text = text or ""
    if _label_first(text):
        m = _BED_LAB.search(text)
        if m:
            return _num(m.group(1))
    lab_first = _label_first(text)
    for m in _BED_NUM.finditer(text):
        if not lab_first or _free(text, m):   # "4 Bedrooms 3 Bathrooms": every number carries the word after it
            return _num(m.group(1))
    m = _BED_LAB_G.search(text)
    return _num(m.group(1)) if m else None


def _bath_labels(rx, text):
    labs = [((m.group(1) or "").lower(), m.group(2)) for m in rx.finditer(text)]
    if not labs:
        return None
    total = [n for q, n in labs if q == "total"]
    plain = [n for q, n in labs if not q]
    full = [n for q, n in labs if q == "full"]
    part = [n for q, n in labs if q and q not in ("full", "total")]
    if total:
        return _num(total[0])
    if plain:
        return _num(plain[0])
    if full and part:   # "Full Bathrooms: 2 Half Bathrooms: 1" in one short text
        return _num(full[0]) + sum(_num(n) for n in part)
    return _num(labs[0][1])


def parse_baths(text):
    text = text or ""
    lab_first = _label_first(text)
    m = _BATH_PARTS.search(text)
    if m:   # "1 Full 1 Partial": the count of bathrooms, as the pages' own "Total Bathrooms" line counts them
        parts = [int(x) for x in re.findall(r"\d{1,2}", m.group(1))]
        if parts:
            return sum(parts)
    if lab_first:
        v = _bath_labels(_BATH_LAB, text)
        if v is not None:
            return v
    found = [(m.group(1), (m.group(2) or "").lower()) for m in _BATH_NUM.finditer(text) if not lab_first or _free(text, m)]
    if found:
        total = [n for n, q in found if q == "total"]
        if total:
            return _num(total[0])
        full = [n for n, q in found if q == "full"]
        part = [n for n, q in found if q and q not in ("full", "total")]
        if full and part:   # "2 Full Baths 1 Partial Bath" in one short text
            return _num(full[0]) + sum(_num(n) for n in part)
        return _num(found[0][0])
    return _bath_labels(_BATH_LAB_G, text)


def _area_number(s, metric=False):
    s = s.strip().replace(" ", " ")
    if re.fullmatch(r"\d{1,3}(?:[., ]\d{3})+", s):   # 1,021 / 1.676 / 2 640: the mark groups thousands
        return int(re.sub(r"[., ]", "", s))
    s = s.replace(",", ".") if re.search(r",\d{1,2}$", s) else s.replace(",", "")
    return _num(s)


def parse_area(text):
    text = text or ""
    m = _AREA_NUM.search(text)
    if m:
        v = _area_number(m.group(1))
        if v:
            return {"value": v, "unit": re.sub(r"\s+", " ", m.group(2).lower())}
    m = _AREA_LAB.search(text)
    if m:
        v = _area_number(m.group(1))
        if v and v >= 20:   # a labelled floor area is never a one-digit number ("Interior 3 fireplaces")
            return {"value": v, "unit": "sq ft"}
    m = _ACRE_NUM.search(text) or _ACRE_LAB.search(text)
    if m:
        v = _num(m.group(1).replace(",", "."))
        if v:
            return {"value": v, "unit": "acres"}
    return None


PARSERS = {"beds": parse_beds, "baths": parse_baths, "area": parse_area}


# ---------------------------------------------------------------------------------------------------------------------
# RE_RENT=1 (16 Dec 2026, off by default): the listing's own rent as a price option, first.
# On the rental portal of the 8 (competitor run, part B) the rent printed under the listing's heading ("$4,800/mo") was
# not an option on 4 pages and not chosen on 3 more: cand_modes drops every per-month amount as an instalment (a product
# rule: "ab 9,99 € / Monat"), and other listings' sale prices fill the options. With the switch on, on real-estate pages
# (cand_modes.element_candidates calls rent_first), the first amount with a rent period printed within 30 elements after
# the heading goes first among the price options. Never a payment estimate, a fee, a charge, a deposit or a price per
# area; a page without such an amount near its heading keeps its options as they were.
import os as _os  # noqa: E402

RE_RENT = _os.environ.get("RE_RENT", "0") == "1"
_RENT_PERIOD = re.compile(
    r"^\s*(?:[A-Z]{3}\b\s*)?(?:/\s*(?:mo|mth|month|week|wk|yr|year|mes|mois|monat|maand|mese|m-c)\b|"
    r"per\s+(?:calendar\s+)?(?:month|week|year|annum)\b|a\s+month\b|pcm\b|p\.\s?c\.\s?m\.?|p/m\b|pw\b|p\.\s?w\.?|p\.\s?a\.?|"
    r"monthly\b|weekly\b|mensual|mensuel|monatlich|mtl\.?|al\s+mes\b|por\s+mes\b|par\s+mois\b|pro\s+monat\b|per\s+maand\b|"
    r"al\s+mese\b|aylık|miesięcznie)", re.I)
_NOT_RENT = re.compile(r"\best\b|estimat|payment|mortgage|loan|hoa\b|tax|fee|charge|maintenance|insurance|deposit|utilit|"
                       r"service|common|parking|storage|bond|kaution|nebenkosten|caution|frais|cuota|expensas|"
                       r"/\s*(?:sq|m²|m2|ft)|per\s+(?:sq|square)", re.I)
_RENT_NEAR = 30


def rent_option(units, h1):
    """(value, element, text) of the first amount with a rent period within _RENT_NEAR elements after the heading, or
    None. units: cand_modes._page_units(page); h1: the heading's index there (-1: none)."""
    from candidates import PRICE_RE, parse_price
    if h1 < 0:
        return None
    for el, txt, _ in units[h1 + 1: h1 + 1 + _RENT_NEAR]:
        m = PRICE_RE.search(txt)
        if not m or not _RENT_PERIOD.match(txt[m.end(): m.end() + 30]):
            continue
        if _NOT_RENT.search(txt[:m.start()]) or _NOT_RENT.search(txt[m.end(): m.end() + 30]):
            continue
        p = el.getparent()
        if p is not None:   # the words just before the amount in the parent ("Est. payment" in a sibling)
            ptxt = " ".join((p.text_content() or "").split())
            i = ptxt.find(txt[:20])
            if i > 0 and _NOT_RENT.search(ptxt[max(0, i - 40):i]):
                continue
        v = parse_price(txt[m.start():])
        if v and v.get("value"):
            return v, el, txt
    return None


def rent_first(page, units, h1, out, context_of, locator_for):
    """The price options with the listing's rent in front (once); unchanged when the page shows no rent near its
    heading."""
    found = rent_option(units, h1)
    if not found:
        return out
    v, el, _ = found
    key = (v.get("value"), v.get("currency"))
    rest = [c for c in out if not (isinstance(c.get("value"), dict)
                                   and (c["value"].get("value"), c["value"].get("currency")) == key)]
    return [{"value": v, "context": context_of(el), "locator": locator_for(el)}] + rest


# ---------------------------------------------------------------------------------------------------------------------
# RE_LANG=1 (16 Dec 2026, phase 3, off by default; with RE_FINDERS=1): bedrooms, bathrooms and floor area in the forms
# of the other languages listing portals use. On the first real-estate gate (10 unseen portals) the bathrooms were never
# asked on 27 pages (Danish, Dutch, Romanian, ... forms), and 17 bedroom values were the page's room count. With the
# switch the three parsers also read these forms, the element scores know their words (cand_modes), and the markup
# reader never takes numberOfRooms as bedrooms (candidates.structured). A room count is never a bedroom count:
# "Zimmer", "pièces", "kamers", "værelser", "rum", "rom", "pokoje", "camere", "locali", "divisões", "ambientes" stay out.
RE_LANG = _os.environ.get("RE_LANG", "0") == "1"
_BED_ML_W = (r"(?:schlafzimmer|chambres?(?!\s+d['’]h[oô]te)|dormitorios?|habitaciones|camere\s+da\s+letto|camera\s+da\s+letto|"
             r"slaapkamers?|quartos?|sypialni[aei]?|sypialnie|soveværelser|soveværelse|sovevaerelser|sovrum|soverom|"
             r"makuuhuonetta|makuuhuone(?:et)?|dormitoare|dormitor|yatak\s+odas[ıi]|ložnic[ea]?|spálne|hálószoba)")
_BATH_ML_W = (r"(?:badezimmer|bäder|badkamers?|badeværelser|badeværelse|badevaerelser|badrum|bagni|bagno|baños?|banos|"
              r"banheiros?|casas?\s+de\s+banho|łazienk[aiy]|łazienek|lazienki|băi|bai|salles?\s+de\s+bains?|salles?\s+d['’]eau|"
              r"banyo|kylpyhuonetta|kylpyhuone(?:et)?|koupeln[ay]|kúpeľne|fürdőszoba)")
_ML_NUM_FIRST = r"(?<![\d.,/$€£])\b(\d{1,2})\s*[- ]?\s*"
_BED_ML_NUM = re.compile(_ML_NUM_FIRST + _BED_ML_W + r"\b", re.I)
_BED_ML_LAB = re.compile(r"\b(?:anzahl\s+(?:der\s+)?|nombre\s+de\s+|n[uú]mero\s+de\s+|numero\s+di\s+|aantal\s+|antal\s+|liczba\s+|"
                         r"număr\s+(?:de\s+)?)?" + _BED_ML_W + r"\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)", re.I)
_BATH_ML_NUM = re.compile(_ML_NUM_FIRST + _BATH_ML_W + r"\b", re.I)
_BATH_ML_LAB = re.compile(r"\b(?:anzahl\s+(?:der\s+)?|nombre\s+de\s+|n[uú]mero\s+de\s+|numero\s+di\s+|aantal\s+|antal\s+|liczba\s+|"
                          r"număr\s+(?:de\s+)?)?" + _BATH_ML_W + r"\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)", re.I)
_M_ML = r"(?:m²|m2|m\^2|qm|kvm|m\.?q\.?|mq|sq\.?\s?m\.?|sqm|square\s+met(?:er|re)s?|metros?\s+cuadrados|mètres?\s+carrés|vierkante\s+meters?|metri\s+quadri|metros?\s+quadrados)"
_AREA_ML_NUM = re.compile(rf"(?<![\d.,/$€£])\b{_NUM_A}\s*({_M_ML})(?![a-z0-9])", re.I)
_AREA_ML_LAB = re.compile(r"\b(?:wohnfl[äa]che|nutzfl[äa]che|surface\s+habitable|surface|superficie\s+(?:construida|útil|util|"
                          r"utile|commerciale)?|woonoppervlakte|woonoppervlak|gebruiksoppervlakte|[áa]rea\s+(?:útil|util|bruta|"
                          r"constru[ií]da)?|powierzchnia(?:\s+u[żz]ytkowa)?|boligareal|boareal|boyta|boarea|bruksareal|"
                          r"suprafa[țţt][ăa]\s+(?:util[ăa]|construit[ăa])?|asuinpinta-ala)\s*[:\-–]?\s*" + _NUM_A + r"(?![\d/]|\s*%)", re.I)


def _ml_first(rx_num, rx_lab, text):
    m = rx_lab.search(text)
    n = rx_num.search(text)
    if m and (not n or m.start() <= n.start()):
        return _num(m.group(1))
    return _num(n.group(1)) if n else None


def parse_beds_any(text):
    v = parse_beds(text)
    return v if v is not None else _ml_first(_BED_ML_NUM, _BED_ML_LAB, text or "")


def parse_baths_any(text):
    v = parse_baths(text)
    return v if v is not None else _ml_first(_BATH_ML_NUM, _BATH_ML_LAB, text or "")


def parse_area_any(text):
    v = parse_area(text)
    if v is not None:
        return v
    text = text or ""
    m = _AREA_ML_NUM.search(text)
    if m:
        n = _area_number(m.group(1))
        if n:
            return {"value": n, "unit": "m²"}
    m = _AREA_ML_LAB.search(text)
    if m:
        n = _area_number(m.group(1))
        if n and n >= 10:
            return {"value": n, "unit": "m²"}
    return None


# words of the element scores (cand_modes._score) for these kinds, with the switch on
ML_KEYWORDS = {
    "beds": ["schlafzimmer", "chambre", "dormitorio", "habitaciones", "camere da letto", "slaapkamer", "quarto", "sypialn",
             "soveværelse", "sovevaerelse", "sovrum", "soverom", "makuuhuone", "dormitor", "yatak"],
    "baths": ["badezimmer", "bäder", "salle de bain", "salle d'eau", "baño", "bagn", "badkamer", "banheiro", "casa de banho",
              "łazienk", "badeværelse", "badrum", "băi", "banyo", "kylpyhuone"],
    "area": ["wohnfläche", "fläche", "surface", "superficie", "woonoppervlakte", "oppervlakte", "área", "powierzchnia",
             "boligareal", "boareal", "boyta", "boarea", "suprafa", "asuinpinta"],
}

if RE_LANG:
    PARSERS = {"beds": parse_beds_any, "baths": parse_baths_any, "area": parse_area_any}


# ---------------------------------------------------------------------------------------------------------------------
# RE_PRICE_STRICT=1 (16 Dec 2026, phase 3, off by default): on the first real-estate gate the model gave a price on 48
# pages that show none (price on request, sold, not for sale), every time a bare number the element reader had offered
# as a price ("10", "24", "2": photo and room counts). With the switch, on real-estate pages a price option without a
# currency is kept only when its element or its context names a price. cand_modes.element_candidates calls price_strict.
RE_PRICE_STRICT = _os.environ.get("RE_PRICE_STRICT", "0") == "1"
PRICE_WORDS = re.compile(
    r"price|prijs|preis|prix|precio|prezzo|pre[çc]o|cena|cijena|fiyat|pris|hinta|ár\b|pre[țţt]|цена|kaufpreis|vraagprijs|"
    r"asking|rent\b|rental|huur|miete|loyer|alquiler|affitto|aluguel|czynsz|leje|hyra|husleie|vuokra|chiri|kira|"
    r"monthly|per\s+month|/\s*mo\b|pcm\b|guide|offers\s+(?:over|in\s+excess)", re.I)


def price_strict(options):
    """The price options of a real-estate page without the currency-less ones whose element and context name no price."""
    out = []
    for c in options:
        v = c.get("value")
        cur = v.get("currency") if isinstance(v, dict) else None
        if cur or PRICE_WORDS.search(f"{c.get('context') or ''} {c.get('locator') or ''}"):
            out.append(c)
    return out


# ---------------------------------------------------------------------------------------------------------------------
# For the training rows (re_split6.py): wording that says the page shows no price for this listing, in the languages of
# the training and gate portals. A page whose own data gives a price but whose visible text says one of these, and does
# not show that price, is taught "none" for the price (the model was only ever asked where a price was shown).
NO_PRICE = re.compile(
    r"price\s+(?:up)?on\s+(?:request|application|call)|\bpoa\b|p\.o\.a\.|contact\s+(?:us\s+)?for\s+(?:the\s+)?price|"
    r"call\s+for\s+price|price\s+on\s+call|\bsold\b|sold\s+stc|under\s+offer|let\s+agreed|not\s+for\s+sale|off[- ]market|"
    r"prijs\s+op\s+aanvraag|\bverkocht\b|\bverhuurd\b|niet\s+te\s+koop|onder\s+bod|preis\s+auf\s+anfrage|\bverkauft\b|"
    r"\bvermietet\b|prix\s+sur\s+demande|\bvendu\b|\bvendue\b|sous\s+compromis|precio\s+a\s+consultar|consultar\s+precio|"
    r"\bvendido\b|\bvendida\b|\balquilado\b|prezzo\s+su\s+richiesta|trattativa\s+riservata|\bvenduto\b|pre[çc]o\s+sob\s+consulta|"
    r"sob\s+consulta|zapytaj\s+o\s+cen[ęe]|\bsprzedan[ey]\b|\bsolgt\b|\budlejet\b|\bsåld\b|pris\s+på\s+begäran|"
    r"pre[țţt]\s+la\s+cerere|\bv[âa]ndut\b|fiyat\s+sorunuz|\bsatıldı\b", re.I)


# ---------------------------------------------------------------------------------------------------------------------
# RE_FORMS=1 (16 Dec 2026, round 3, off by default; with RE_FINDERS=1 and RE_LANG=1): the forms the two real-estate
# gates still missed, by form class (gates 1 and 2 are working sets; nothing here names a portal):
#   numbers written as words ("twee badkamers", "three bedrooms")
#   counts in the description, outside the short elements the reader scans ("offers over 2,000 sq ft of ...")
#   a list of room names with no count ("Salón Cocina Dormitorio Baño": one bathroom)
#   rooms minus living rooms ("Værelser 5 Heraf stuer 1": four bedrooms)
#   a size label with a local unit or none ("Size 10 Marla", "Property Size 482")
#   words that count rooms on some portals and bedrooms on others ("2 Habitacion/es", "3 Zimmer", "4 værelser"):
#     offered as a bedroom option flagged with the word, never read as bedrooms directly; the model decides from labels
#   options inside a grid of other listings' cards are flagged ("[one of many cards]")
#   prices in more currencies on listing pages (UGX "USh", ...: candidates.PRICE_CUR_EXT's table)
RE_FORMS = _os.environ.get("RE_FORMS", "0") == "1"
_NUM_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "een": 1, "twee": 2, "drie": 3, "vijf": 5, "zes": 6, "zeven": 7,
    "ein": 1, "eine": 1, "einem": 1, "zwei": 2, "drei": 3, "fünf": 5, "sechs": 6,
    "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
    "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    "due": 2, "quattro": 4, "cinque": 5,
    "dois": 2, "duas": 2, "três": 3, "quatro": 4,
    "två": 2, "fyra": 4, "fire": 4, "fem": 5,
    "dwie": 2, "dwa": 2, "trzy": 3, "cztery": 4,
    "două": 2, "doua": 2, "trei": 3, "patru": 4,
    "iki": 2, "üç": 3, "dört": 4,
    "vier": 4, "tre": 3,
}
_NUMW = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _NUM_WORDS), key=len, reverse=True)) + r")\b(\s+(?:\w+\s+)?)(?=" +
                   r"(?:bed|bedroom|bathroom|bath|schlafzimmer|badezimmer|bäder|chambre|salle|dormitorio|baño|bano|camer|bagn|slaapkamer|"
                   r"badkamer|quarto|banheiro|casa|sovev|badev|sovrum|badrum|soverom|sypialn|łazienk|dormitoare|dormitor|băi|yatak|banyo))", re.I)
_BED_FORMS_W = _BED_ML_W.replace("habitaciones|", "")
_BED_FORMS_NUM = re.compile(_ML_NUM_FIRST + _BED_FORMS_W + r"\b", re.I)
_BED_FORMS_LAB = re.compile(r"\b(?:anzahl\s+(?:der\s+)?|nombre\s+de\s+|n[uú]mero\s+de\s+|numero\s+di\s+|aantal\s+|antal\s+|liczba\s+|"
                            r"număr\s+(?:de\s+)?)?" + _BED_FORMS_W + r"\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)", re.I)
_ROOMS_W = (r"(habitaci[oó]n(?:es)?|habitacion/es|camere|camera|zimmer|pi[eè]ces?|kamers?|v[æa]relser|v[æa]relse|rum|rom|"
            r"pokoj[ea]?|pokoi|locali|ambientes|divis[õo]es|rooms?)")
_ROOMS_NUM = re.compile(r"(?<![\d.,/$€£])\b(\d{1,2}(?:[.,]5)?)\s*" + _ROOMS_W + r"\b", re.I)
_ROOMS_LAB = re.compile(r"\b" + _ROOMS_W + r"\s*[:\-–]?\s*(\d{1,2}(?:[.,]5)?)(?![\d+/])", re.I)
_DK_ROOMS = re.compile(r"v[æa]relser\s*:?\s*(\d{1,2})\D{0,12}?heraf\s+stuer\s*:?\s*(\d{1,2})", re.I)
_SIZE_LAB = re.compile(r"\b(property\s+size|unit\s+size|plot\s+size|lot\s+size|built\s+area|total\s+area|size)\s*[:\-–]?\s*"
                       r"(\d{1,3}(?:[,.]\d{3})+|\d+(?:[.,]\d+)?)\s*(marla|kanal|sq\.?\s?yds?|square\s+yards?|sqyd|ping|tsubo|pyeong|rai|"
                       r"sqw|guntha|bigha)?\b(?!\s*(?:%|x\b|×))", re.I)
_ROOM_NAMES = re.compile(r"\b(kitchen|living\s+room|dining\s+room|bedroom|bathroom|toilet|hallway|balcony|cocina|sal[oó]n|"
                         r"dormitorio|baño|bano|aseo|comedor|terraza|küche|wohnzimmer|schlafzimmer|badezimmer|flur|keuken|woonkamer|"
                         r"slaapkamer|badkamer|cuisine|séjour|chambre|salle\s+de\s+bains?|cucina|soggiorno|camera\s+da\s+letto|bagno|"
                         r"cozinha|sala|quarto|banheiro|køkken|stue|soveværelse|badeværelse|kök|vardagsrum|sovrum|badrum)\b", re.I)
_BATH_NAMES = re.compile(r"\b(bathroom|baño|bano|badezimmer|badkamer|salle\s+de\s+bains?|bagno|banheiro|badeværelse|badrum)\b", re.I)
_BED_NAMES = re.compile(r"\b(bedroom|dormitorio|schlafzimmer|slaapkamer|chambre|camera\s+da\s+letto|quarto|soveværelse|sovrum)\b", re.I)


def _numwords(text):
    return _NUMW.sub(lambda m: f"{_NUM_WORDS[m.group(1).lower()]} ", text or "")   # "drie ruime slaapkamers" -> "3 slaapkamers"


def parse_beds_forms(text):
    v = parse_beds(text)
    if v is not None:
        return v
    t = _numwords(text)
    return _ml_first(_BED_FORMS_NUM, _BED_FORMS_LAB, t) if t else None


def parse_baths_forms(text):
    v = parse_baths_any(text)
    if v is not None:
        return v
    t = _numwords(text)
    return parse_baths_any(t) if t != (text or "") else None


def card_flag(el):
    """"[one of many cards] " when the element sits in a grid of three or more look-alike siblings (other listings)."""
    a = el
    for _ in range(7):
        p = a.getparent()
        if p is None:
            return ""
        cls = a.get("class")
        if cls:
            same = sum(1 for s in p if isinstance(s.tag, str) and s.tag == a.tag and s.get("class") == cls)
            if same >= 3:
                return "[one of many cards] "
        a = p
    return ""


def forms_options(page, units, kind, out, context_of, locator_for, k_extra=4):
    """The options of beds, baths or area with the forms above added (flagged in their context), after the reader's."""
    seen = {json_key(c["value"]) for c in out}
    extra = []

    def add(v, ctx, el=None):
        k = json_key(v)
        if v is None or k in seen or len(extra) >= k_extra:
            return
        seen.add(k)
        c = {"value": v, "context": ctx[:160]}
        if el is not None:
            c["locator"] = locator_for(el)
        extra.append(c)

    for el, txt, _ in units:
        if len(extra) >= k_extra:
            break
        if kind == "beds":
            m = _DK_ROOMS.search(txt)
            if m and int(m.group(1)) > int(m.group(2)):
                add(int(m.group(1)) - int(m.group(2)), "[rooms minus living rooms] " + context_of(el), el)
            m = _ROOMS_NUM.search(txt) or _ROOMS_LAB.search(txt)
            if m:
                num = m.group(1) if m.re is _ROOMS_NUM else m.group(2)
                word = m.group(2) if m.re is _ROOMS_NUM else m.group(1)
                add(_num(num.replace(",", ".")), f"[counts: {word.lower()}] " + context_of(el), el)
        if kind in ("beds", "baths") and not re.search(r"\d", txt) and len(set(x.lower() for x in _ROOM_NAMES.findall(txt))) >= 3:
            n = len((_BATH_NAMES if kind == "baths" else _BED_NAMES).findall(txt))
            if n:
                add(n, "[room list] " + context_of(el), el)
        if kind == "area":
            m = _SIZE_LAB.search(txt)
            if m:
                n = _area_number(m.group(2))
                if n and (m.group(3) or (n >= 10 and m.group(1).lower() != "size")):
                    add({"value": n, "unit": (m.group(3) or "").lower() or None}, "[size] " + context_of(el), el)
    if len(extra) < k_extra:   # the description: long blocks the short-element scan never reads
        parse = {"beds": parse_beds_forms, "baths": parse_baths_forms, "area": parse_area_any}[kind]
        for line in page.text(400000).split("\n"):
            if len(line) <= 300:
                continue
            for sent in re.split(r"(?<=[.!?;])\s+", line):
                v = parse(sent)
                if v is not None:
                    flag = ""
                    if kind == "area" and _os.environ.get("RE_KIND") == "1":   # round 4: which area the sentence names
                        flag = ("[plot area] " if _PLOT_W.search(sent) and not _FLOOR_W.search(sent)
                                else "[floor area] " if _FLOOR_W.search(sent) else "")
                    add(v, flag + "[description] " + " ".join(sent.split())[:140])
                if len(extra) >= k_extra:
                    break
            if len(extra) >= k_extra:
                break
    return out + extra


def json_key(v):
    import json as _json
    return _json.dumps(v, sort_keys=True, default=str)


if RE_FORMS and RE_LANG:
    PARSERS = {"beds": parse_beds_forms, "baths": parse_baths_forms, "area": parse_area_any}


# ---------------------------------------------------------------------------------------------------------------------
# RE_KIND=1 (16 Dec 2026, round 4, off by default): two things the three real-estate gates showed.
# 1. The page's kind, read from the page itself and shown to the model with every question (engine.summary_state adds
#    a "page" line): a results page, a shop page or a plan catalogue that carries listing markup answered values on all
#    three gates where the judges said the page shows none. The line counts the grids of priced cards, says whether the
#    page has a cart button and a results count; rows teach "none" on such pages (re_split8: list pages of crawled sites).
# 2. The area option names the label the page gave it: "[plot area]" (plot, lot, land, Grundstück, terrain, parcela ...)
#    or "[floor area]" (living, floor, interior, Wohnfläche, habitable, woon ...), so the model can learn from the labels
#    which one the listing's own area is (gate 3: 15 house-and-land offers answered the plot).
RE_KIND = _os.environ.get("RE_KIND", "0") == "1"
_PLOT_W = re.compile(r"\b(?:plot|lot|land|grounds?|acreage|site\s+area|grundst[üu]ck|grundfl[äa]che|grundareal|terrain|parcelle|"
                     r"parcela|solar|terreno|perceel|kavel|grund|tomt|tomta|działk|teren|arsa|teren|lote)\b", re.I)
_FLOOR_W = re.compile(r"\b(?:living|floor|interior|internal|built|habitable|liveable|livable|accommodation|wohnfl[äa]che|nutzfl[äa]che|"
                      r"wohnraum|woon\w*|gebruiksoppervlak\w*|bolig\w*|boareal|boyta|boarea|construid[ao]|[úu]til|utile|"
                      r"u[żz]ytkow\w*|suprafa[țţt][ăa]\s+util[ăa]|asuin\w*|sq\.?\s?ft\.?\s+of)\b", re.I)
_CART_W = re.compile(r"add\s+to\s+(?:cart|basket|bag)|in\s+den\s+warenkorb|ajouter\s+au\s+panier|añadir\s+al\s+carrito|"
                     r"aggiungi\s+al\s+carrello|in\s+winkelwagen|lägg\s+i\s+varukorg|dodaj\s+do\s+koszyka|sepete\s+ekle|"
                     r"adicionar\s+ao\s+carrinho|læg\s+i\s+kurv", re.I)
_RESULTS_W = re.compile(r"\b\d[\d.,\s]*\s+(?:results?|properties|listings|homes|objekte|ergebnisse|immobilien|r[ée]sultats|annonces|"
                        r"biens|resultados|inmuebles|propiedades|woningen|resultaten|objecten|risultati|annunci|bostäder|boliger|"
                        r"ogłosze\w*|ilan)\b(?:\s+(?:found|gefunden|trouv[ée]s|encontrad\w+|gevonden|trovati|hittade|fundet))?", re.I)


def area_flag(el, txt):
    """"[plot area] " or "[floor area] " from the words of the element and the label just before it, else ""."""
    p = el.getparent()
    near = txt
    if p is not None:
        ptxt = " ".join((p.text_content() or "").split())
        i = ptxt.find(txt[:20])
        near = (ptxt[max(0, i - 40):i] if i > 0 else "") + " " + txt
    if _PLOT_W.search(near) and not _FLOOR_W.search(near):
        return "[plot area] "
    if _FLOOR_W.search(near):
        return "[floor area] "
    return ""


def page_kind(page):
    """One line on what kind of page this is, from the page itself: the largest grid of cards that hold a price, a cart
    button, a results count, the number of top headings."""
    from candidates import PRICE_RE
    body = page.doc.find("body")
    root = body if body is not None else page.doc
    best = 0
    for p in root.iter():
        if not isinstance(p.tag, str) or len(p) < 3:
            continue
        groups = {}
        for c in p:
            if isinstance(c.tag, str) and c.get("class"):
                groups.setdefault((c.tag, c.get("class")), []).append(c)
        for kids in groups.values():
            if len(kids) >= 3:
                priced = sum(1 for k in kids[:40] if PRICE_RE.search(" ".join((k.text_content() or "").split())[:400]))
                best = max(best, priced)
    text = page.text(20000)
    h1 = len(page.doc.xpath("//h1"))
    return (f"cards with a price: {best}; cart button: {'yes' if _CART_W.search(text) else 'no'}; "
            f"results count: {'yes' if _RESULTS_W.search(text[:3000]) else 'no'}; top headings: {h1}")


# ---------------------------------------------------------------------------------------------------------------------
# RE_FORMS2=1 (16 Dec 2026, phase 6, off by default; only together with RE_FORMS and RE_LANG): bedroom and bathroom
# forms that live portal pages print and the readers above never offer (the open vision model's labels on the phase-6
# harvest: 14% of its bedroom and 19% of its bathroom counts were not among the options): a label with "(s)" before the
# number ("Bed(s) 3", "Bath(s) 2.5", US listing templates) and Portuguese "3 dormitórios" / "3 dorm." / "Dormitórios: 3"
# (the accent and the short form). A room count is still never a bedroom count; suites are not counted.
RE_FORMS2 = _os.environ.get("RE_FORMS2", "0") == "1"
_S_BED = re.compile(r"\b(?:bed(?:room)?)\s*\(s\)\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)", re.I)
_S_BATH = re.compile(r"\b(?:bath(?:room)?)\s*\(s\)\s*[:\-–]?\s*(\d{1,2}(?:\.5)?)(?![\d+/])", re.I)
_PT_BED_NUM = re.compile(r"(?<![\d.,/$€£])\b(\d{1,2})\s*[- ]?\s*(?:dormit[óo]rios?\b|dorms?\.)", re.I)
_PT_BED_LAB = re.compile(r"\b(?:dormit[óo]rios?|dorms?\.)\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)", re.I)
_parse_beds_forms1, _parse_baths_forms1 = parse_beds_forms, parse_baths_forms


def parse_beds_forms2(text):
    t = text or ""
    m = _S_BED.search(t)   # "Bed(s) 4 Bath(s) 5": the label's own value first (the number before "Bath(s)" is the beds')
    if m:
        return _num(m.group(1))
    v = _parse_beds_forms1(text)
    if v is not None:
        return v
    return _ml_first(_PT_BED_NUM, _PT_BED_LAB, _numwords(t)) if t else None


def parse_baths_forms2(text):
    m = _S_BATH.search(text or "")
    if m:
        return _num(m.group(1))
    return _parse_baths_forms1(text)


if RE_FORMS2 and RE_FORMS and RE_LANG:
    parse_beds_forms, parse_baths_forms = parse_beds_forms2, parse_baths_forms2   # forms_options' description scan too
    PARSERS = {"beds": parse_beds_forms2, "baths": parse_baths_forms2, "area": parse_area_any}
    ML_KEYWORDS["beds"] = ML_KEYWORDS["beds"] + ["dormitório", "dorm."]


# RE_FORMS3=1 (17 Dec 2026, phase 7 extension, off by default; only together with RE_FORMS2, RE_FORMS and RE_LANG):
# Hebrew bedroom, bathroom and floor-area forms ("2 חדרי שינה", "חדרי רחצה: 2", "גודל הנכס: 100 מ"ר"), which no reader
# offered (gate 5, a working set now: a sublet portal's bedrooms, bathrooms and area were never asked on 44 fields), and
# the rent a page labels BEFORE its amount ("price per month: ...", "מחיר לחודש: ₪9800", "Kaltmiete: 850 €"), put first
# among the price options (cand_modes.element_candidates calls monthly_first): a page that gives a nightly rate for its
# card and the monthly rent in its details is answered with the monthly rent (judges' rule 2). A room count stays out.
RE_FORMS3 = _os.environ.get("RE_FORMS3", "0") == "1"
_HE_BED_W = r"(?:חדרי\s+שינה|חדר\s+שינה)"
_HE_BATH_W = r"(?:חדרי\s+רחצה|חדר\s+רחצה|חדרי\s+אמבטיה|חדר\s+אמבטיה)"
_HE_NUM_FIRST = r"(?<![\d.,/$€£₪])(\d{1,2})\s*"
_HE_BED_NUM = re.compile(_HE_NUM_FIRST + _HE_BED_W)
_HE_BED_LAB = re.compile(_HE_BED_W + r"\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)")
_HE_BATH_NUM = re.compile(_HE_NUM_FIRST + _HE_BATH_W)
_HE_BATH_LAB = re.compile(_HE_BATH_W + r"\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)")
_HE_M = r"(?:מ\"ר|מ״ר|מ''ר|מטר(?:ים)?\s+רבוע(?:ים)?)"
_HE_AREA_NUM = re.compile(r"(?<![\d.,/$€£₪])" + _NUM_A + r"\s*" + _HE_M)
_HE_AREA_LAB = re.compile(r"(?:גודל\s+הנכס|גודל\s+הדירה|שטח\s+הנכס|שטח\s+הדירה|שטח)\s*[:\-–]?\s*" + _NUM_A + r"(?![\d/]|\s*%)")
_parse_beds_forms2b, _parse_baths_forms2b = parse_beds_forms, parse_baths_forms


def parse_beds_forms3(text):
    v = _parse_beds_forms2b(text)
    return v if v is not None else _ml_first(_HE_BED_NUM, _HE_BED_LAB, text or "")


def parse_baths_forms3(text):
    v = _parse_baths_forms2b(text)
    return v if v is not None else _ml_first(_HE_BATH_NUM, _HE_BATH_LAB, text or "")


def parse_area_forms3(text):
    v = parse_area_any(text)
    if v is not None:
        return v
    t = text or ""
    for rx in (_HE_AREA_NUM, _HE_AREA_LAB):
        m = rx.search(t)
        if m:
            n = _area_number(m.group(1))
            if n and n >= 10:
                return {"value": n, "unit": "m²"}
    return None


_MONTHLY_LAB = re.compile(
    r"(?:price\s+per\s+month|monthly\s+(?:rent|price)|rent\s+per\s+month|rent\s*\(?\s*monthly\s*\)?|מחיר\s+לחודש|"
    r"שכר\s+דירה(?:\s+חודשי)?|monatsmiete|kaltmiete|warmmiete|miete\s+pro\s+monat|loyer\s+mensuel|loyer(?:\s+charges\s+comprises)?|"
    r"alquiler\s+mensual|precio\s+(?:por|al)\s+mes|affitto\s+mensile|canone\s+mensile|huurprijs(?:\s+per\s+maand)?|"
    r"huur\s+per\s+maand|aluguel(?:\s+mensal)?|czynsz(?:\s+miesi[eę]czny)?)\s*[:\-–]?\s*$", re.I)


def monthly_option(units):
    """(value, element) of the first amount the page labels as a monthly rent right before it, or None."""
    from candidates import PRICE_RE, parse_price
    for i, (el, txt, _) in enumerate(units):
        m = PRICE_RE.search(txt)
        if not m:
            continue
        before = txt[:m.start()].strip()
        prev = units[i - 1][1].strip() if i > 0 else ""
        if not (_MONTHLY_LAB.search(before) or (not before and _MONTHLY_LAB.search(prev[-60:]))):
            continue
        v = parse_price(txt[m.start():])
        if v and v.get("value"):
            return v, el
    return None


def monthly_first(page, units, out, context_of, locator_for):
    """The price options with the labelled monthly rent in front (once); unchanged when the page labels none."""
    found = monthly_option(units)
    if not found:
        return out
    v, el = found
    key = (v.get("value"), v.get("currency"))
    rest = [c for c in out if not (isinstance(c.get("value"), dict)
                                   and (c["value"].get("value"), c["value"].get("currency")) == key)]
    return [{"value": v, "context": context_of(el), "locator": locator_for(el)}] + rest


if RE_FORMS3 and RE_FORMS2 and RE_FORMS and RE_LANG:
    parse_beds_forms, parse_baths_forms = parse_beds_forms3, parse_baths_forms3   # forms_options' description scan too
    PARSERS = {"beds": parse_beds_forms3, "baths": parse_baths_forms3, "area": parse_area_forms3}
    ML_KEYWORDS["beds"] = ML_KEYWORDS["beds"] + ["חדרי שינה", "חדר שינה"]
    ML_KEYWORDS["baths"] = ML_KEYWORDS["baths"] + ["חדרי רחצה", "חדר רחצה", "חדרי אמבטיה"]
    ML_KEYWORDS["area"] = ML_KEYWORDS["area"] + ["גודל הנכס", "מ\"ר", "מ״ר", "שטח"]


# RE_FORMS4=1 (17 Dec 2026, phase 7 extension, off by default; only together with RE_FORMS3, RE_FORMS2, RE_FORMS and
# RE_LANG): forms gate 6 (a working set since its read) showed no reader offering. French "1 salle(s) de bain" /
# "salle(s) d'eau"; Turkish "Oda Sayısı 3+1" (bedrooms 3: the "+1" is the living room), "Banyo Sayısı 1", "Toplam m²
# 70m²" / "Kullanılabilir m² 50m²"; Japanese layouts "３ＤＫ" / "2LDK" (the number counts the bedrooms), "建物面積 50.76㎡"
# / "専有面積", and prices in units of 10,000 yen ("1,280万円" = 12,800,000 JPY), offered first among the price options
# (cand_modes.element_candidates calls man_yen_first). Full-width digits are read as digits.
RE_FORMS4 = _os.environ.get("RE_FORMS4", "0") == "1"
_FW = str.maketrans("０１２３４５６７８９．，ＳＬＤＫ", "0123456789.,SLDK")
_FR_BATH_S = re.compile(r"(?<![\d.,/$€£])\b(\d{1,2})\s*salles?\s*\(s\)\s*d['’]?\s*(?:e\s+)?(?:bains?|eau)\b|"
                        r"\bsalles?\s*\(s\)\s*d['’]?\s*(?:e\s+)?(?:bains?|eau)\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)", re.I)
_TR_BED = re.compile(r"\boda\s+say[ıi]s[ıi]\s*[:\-–]?\s*(\d{1,2})\s*\+\s*\d", re.I)
_TR_BED_NUM = re.compile(r"(?<![\d.,/$€£+])\b(\d{1,2})\s*\+\s*[01]\b(?!\s*(?:kat|yaş))", re.I)
_TR_BATH = re.compile(r"\bbanyo\s+say[ıi]s[ıi]\s*[:\-–]?\s*(\d{1,2})(?![\d+/]|[.,]\d)", re.I)
_TR_AREA = re.compile(r"\b(?:br[üu]t|toplam|net|kullan[ıi]labilir)\s*(?:m²|m2|metrekare)\s*[:\-–]?\s*" + _NUM_A + r"\s*(?:m²|m2)?", re.I)
_JP_LAYOUT = re.compile(r"(?<![\d.])(\d{1,2})\s*S?L?D?K(?![a-zA-Z])")
_JP_AREA = re.compile(r"(?:建物面積|専有面積|延床面積|延べ床面積|床面積)\s*[/:：]?\s*(?:\(\S*?\))?\s*" + _NUM_A + r"\s*(?:㎡|m²|m2|平米)")
_JP_PRICE = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})*|\d+)(?:\.(\d+))?\s*万\s*円")
_parse_beds_f3, _parse_baths_f3, _parse_area_f3 = parse_beds_forms3, parse_baths_forms3, parse_area_forms3


def parse_beds_forms4(text):
    v = _parse_beds_f3(text)
    if v is not None:
        return v
    t = (text or "").translate(_FW)
    for rx in (_TR_BED, _JP_LAYOUT, _TR_BED_NUM):
        m = rx.search(t)
        if m:
            return _num(m.group(1))
    return None


def parse_baths_forms4(text):
    v = _parse_baths_f3(text)
    if v is not None:
        return v
    t = (text or "").translate(_FW)
    m = _FR_BATH_S.search(t)
    if m:
        return _num(m.group(1) or m.group(2))
    m = _TR_BATH.search(t)
    return _num(m.group(1)) if m else None


def parse_area_forms4(text):
    t = (text or "").translate(_FW)
    m = _JP_AREA.search(t)   # a Japanese building / floor area label first: the land area (土地面積) often comes before it
    if m:
        n = _area_number(m.group(1))
        if n and n >= 10:
            return {"value": n, "unit": "m²"}
    v = _parse_area_f3((text or "").replace("㎡", "m²"))
    if v is not None:
        return v
    for rx in (_TR_AREA,):
        m = rx.search(t)
        if m:
            n = _area_number(m.group(1))
            if n and n >= 10:
                return {"value": n, "unit": "m²"}
    return None


def man_yen_option(units):
    """(value, element) of the first price printed in units of 10,000 yen ("1,280万円"), as a full yen amount."""
    for el, txt, _ in units:
        t = (txt or "").translate(_FW)
        m = _JP_PRICE.search(t)
        if not m:
            continue
        whole = int(m.group(1).replace(",", ""))
        frac = m.group(2) or ""
        yen = whole * 10000 + (int(frac.ljust(4, "0")[:4]) if frac else 0)
        if yen >= 100000:
            return {"value": yen, "currency": "JPY"}, el
    return None


def man_yen_first(page, units, out, context_of, locator_for):
    found = man_yen_option(units)
    if not found:
        return out
    v, el = found
    rest = [c for c in out if not (isinstance(c.get("value"), dict) and c["value"].get("value") == v["value"])]
    return [{"value": v, "context": context_of(el), "locator": locator_for(el)}] + rest


if RE_FORMS4 and RE_FORMS3 and RE_FORMS2 and RE_FORMS and RE_LANG:
    parse_beds_forms, parse_baths_forms = parse_beds_forms4, parse_baths_forms4
    PARSERS = {"beds": parse_beds_forms4, "baths": parse_baths_forms4, "area": parse_area_forms4}
    ML_KEYWORDS["beds"] = ML_KEYWORDS["beds"] + ["oda sayısı", "間取り", "LDK", "DK"]
    ML_KEYWORDS["baths"] = ML_KEYWORDS["baths"] + ["salle(s) de bain", "salle(s) d'eau", "banyo sayısı"]
    ML_KEYWORDS["area"] = ML_KEYWORDS["area"] + ["建物面積", "専有面積", "延床面積", "㎡", "toplam m²", "brüt m²", "net m²", "kullanılabilir m²"]


# RE_ADDR_GUARD=1 (17 Dec 2026, phase 7 extension, off by default): an address option must read as a place. Working
# sets showed address options that are coordinates ("51.1525 54.8466 65.2476", filled on 12 pages of one portal) and
# listing reference codes ("IMP-46820W, The Imperial", picked on a portal whose pages show no address). An option with
# fewer than 3 letters, with more than twice as many digits as letters, or that starts with a reference code is dropped
# (cand_modes.element_candidates, address options only; the markup reader's value is not touched).
RE_ADDR_GUARD = _os.environ.get("RE_ADDR_GUARD", "0") == "1"
_REFCODE = re.compile(r"^\s*[A-Z]{2,6}-?\d{2,}[A-Z0-9-]*\b")


def address_ok(v):
    t = v.get("value") if isinstance(v, dict) else v
    t = str(t or "")
    letters = sum(ch.isalpha() for ch in t)
    digits = sum(ch.isdigit() for ch in t)
    return letters >= 3 and digits <= 2 * letters and not _REFCODE.match(t)


# RE_AREA3=1 / RE_BATH4=1 (17 Dec 2026, phase 8 lane M, off by default): area forms (a number before its square-feet
# label, acres with four decimals, hectares) and the US "5.1 Bathrooms" notation, in front of the parsers above
# (ai/re_area3.py; the floor-table options are a hook in cand_modes.element_candidates).
if _os.environ.get("RE_AREA3", "0") == "1" or _os.environ.get("RE_BATH4", "0") == "1":
    import re_area3 as _re_area3
    PARSERS = _re_area3.wrap(PARSERS)
    if _os.environ.get("RE_BATH4", "0") == "1":
        parse_baths_forms = PARSERS["baths"]   # forms_options' description scan too
