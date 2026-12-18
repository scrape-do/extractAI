"""RE_AREA3=1 and RE_BATH4=1 (17 Dec 2026, phase 8 lane M; both off by default; only with RE_FINDERS=1): area and
bathroom forms that the real-estate readers never offered, or offered with the wrong number, on the working sets
(gates 1-8). Nothing here names a portal and nothing is read from training or corpus data: every option comes from the
live page, and the model still chooses among the options.

RE_AREA3 (area options)
  1. A number BEFORE its square-feet label, with up to three qualifier words between them: "3,964 Square Footage",
     (only when no number in the text carries its unit right after it, the older parser's first form, which stays),
     "3,394 Living Square Footage 4,288 Total Square Footage", "2,108 Heated Sq Ft". The older parser wanted the label
     first or the unit right after the number, so it gave no option for these, or gave the number that FOLLOWS a label
     (the total of the next column) instead of the living area in front of it. A number under 50 is never taken this
     way ("Beds 3 Square Feet: 1,021": the 3 belongs to the beds).
  2. Acres with up to four decimals ("Lot Size 0.1147 acres"; the older parser stopped at three) and hectares
     ("2,5 ha", "1.2 hectares"): land pages, where the judges' rule 5 takes the lot area when the page gives no other.
  3. Floor tables of commercial pages: a table column whose header names an area ("Sq Ft", "Size (sq ft)", "m²",
     "NIA", "Surface") and no money ("Rent (psf)", "£", "price"). The total row's cell is offered first; up to two other
     rows' cells are offered after the reader's own options. A bare number in a table cell was never an area option.

RE_BATH4 (bathroom options)
  "5.1 Bathrooms", "Baths: 3.2" (US listing notation: full baths . half baths): the full count (5, 3), which the
  judges' rule 4 counts right; the older parser offered 5.1. ".5" stays a half bath ("2.5 Baths" = 2.5).

re_finders.py wraps its final PARSERS with wrap() when either switch is on; cand_modes.element_candidates calls
table_options() for the area kind when RE_AREA3 is on (real-estate pages only). A model should be trained with the
switches on: the options its questions offer change.
"""
import os
import re

RE_AREA3 = os.environ.get("RE_AREA3", "0") == "1"
RE_BATH4 = os.environ.get("RE_BATH4", "0") == "1"

_NUM_A = r"(\d{1,3}(?:[,.  ]\d{3})+|\d+(?:[.,]\d+)?)"
_QUAL = (r"(?:(?:living|total|heated|finished|interior|internal|approx\.?|approximately|gross|net|usable|building|bldg\.?|"
         r"floor|livable|liveable|conditioned|above\s+grade|under\s+(?:air|roof)|liv\.?|est\.?|estimated)\s+){0,3}")
_SQFT_W = r"(?:square\s+footage|sq\.?\s*footage|square\s+f(?:ee|oo)t|sq\.?\s*f(?:ee|oo)?t\.?|sqft|sq\s*ft)"
_SQFT_NUMFIRST = re.compile(r"(?<![\d.,/$€£])\b" + _NUM_A + r"\s*" + _QUAL + _SQFT_W + r"(?![a-z])", re.I)
# the older parser's first form (re_finders._AREA_NUM): a number with its square-feet or square-metre unit right after it
_FT_OLD = r"(?:sq\.?\s?ft\.?|sqft|sq\.?\s?feet|square\s+f(?:ee|oo)?t|square\s+ft\.?|ft²|ft2|sf)"
_M_OLD = r"(?:m²|m2|sq\.?\s?m\.?|sqm|square\s+met(?:er|re)s?)"
_UNIT_AFTER = re.compile(r"(?<![\d.,/$€£])\b(?:\d{1,3}(?:[,.  ]\d{3})+|\d+(?:[.,]\d+)?)\s*(?:" + _FT_OLD + "|" + _M_OLD + r")(?![a-z0-9])", re.I)
_ACRE_NUM4 = re.compile(r"(?<![\d.,/$€£])\b(\d{1,5}(?:[.,]\d{1,4})?)\s*acres?\b(?:\(s\))?", re.I)
_ACRE_LAB4 = re.compile(r"\b(?:lot\s+size|lot\s+area|acreage|acres?)(?:\(s\))?\s*[:\-–]?\s*(\d{1,5}(?:[.,]\d{1,4})?)(?![\d/]|\s*%)", re.I)
_HA_NUM = re.compile(r"(?<![\d.,/$€£])\b(\d{1,4}(?:[.,]\d{1,4})?)\s*(?:ha|hectares?|hect[áa]reas?|ettari|hektar(?:en)?)\b", re.I)
_BATH_US = re.compile(r"(?<![\d.,/$€£])\b(\d{1,2})\.([1-4])\s*(?:ba|bas|baths?|bathrooms?)\b(?!\s*\+)", re.I)
_BATH_US_LAB = re.compile(r"\b(?:total\s+)?(?:bathrooms?|baths?|ba)\s*[:\-–]?\s*(\d{1,2})\.([1-4])(?![\d/])", re.I)


def _area_number(s):
    s = s.strip().replace(" ", " ")
    if re.fullmatch(r"\d{1,3}(?:[., ]\d{3})+", s):   # 1,021 / 1.676 / 2 640: the mark groups thousands
        return int(re.sub(r"[., ]", "", s))
    s = s.replace(",", ".") if re.search(r",\d{1,2}$", s) else s.replace(",", "")
    try:
        f = float(s)
    except ValueError:
        return None
    return int(f) if f.is_integer() else f


def _small_num(s):
    try:
        f = float(s.replace(",", "."))
    except ValueError:
        return None
    return int(f) if f.is_integer() else f


def area_first(text):
    """RE_AREA3 part 1: the number in front of a square-feet label (qualifiers allowed), 50 or more."""
    for m in _SQFT_NUMFIRST.finditer(text or ""):
        v = _area_number(m.group(1))
        if v and v >= 50:
            return {"value": v, "unit": "sq ft"}
    return None


def area_land(text):
    """RE_AREA3 part 2: acres with up to four decimals, hectares."""
    t = text or ""
    m = _ACRE_NUM4.search(t) or _ACRE_LAB4.search(t)
    if m:
        v = _small_num(m.group(1))
        if v:
            return {"value": v, "unit": "acres"}
    m = _HA_NUM.search(t)
    if m:
        v = _small_num(m.group(1))
        if v:
            return {"value": v, "unit": "ha"}
    return None


def bath_us(text):
    """RE_BATH4: "5.1 Bathrooms" / "Baths: 3.2" -> the full count."""
    t = text or ""
    m = _BATH_US.search(t) or _BATH_US_LAB.search(t)
    return int(m.group(1)) if m else None


def wrap(parsers):
    """The final re_finders.PARSERS with the switches' forms in front of (area) or before (baths) the older ones."""
    out = dict(parsers)
    if RE_AREA3 and "area" in parsers:
        prev_area = parsers["area"]

        def parse_area_p8(text):
            v = prev_area(text)
            if v is not None and _UNIT_AFTER.search(text or ""):
                return v   # a number with its unit right after it ("72 SQ. M. 775 SQ. FT."): the older parser's first choice stays
            f = area_first(text)
            if f is not None:
                return f
            if v is not None:
                return v
            return area_land(text)
        out["area"] = parse_area_p8
    if RE_BATH4 and "baths" in parsers:
        prev_baths = parsers["baths"]

        def parse_baths_p8(text):
            v = bath_us(text)
            return v if v is not None else prev_baths(text)
        out["baths"] = parse_baths_p8
    return out


# --- RE_AREA3 part 3: floor tables -------------------------------------------------------------------------------------
_HEAD_AREA = re.compile(r"sq\.?\s*f(?:ee|oo)?t|sqft|square\s+f(?:ee|oo)t|m²|m2\b|sq\.?\s*m\b|sqm|\bsize\b|\barea\b|surface|superficie|"
                        r"fl[äa]che|oppervlakte|powierzchnia|metraj|\bnia\b|\bgia\b|\bnla\b|\bgla\b|\bsf\b|\bm\s*2\b", re.I)
_HEAD_MONEY = re.compile(r"psf|p\.s\.f|per\s+sq|/\s*sq|/\s*m²|/\s*m2|rent|rates?\b|price|prix|preis|precio|£|\$|€|charge|cost|"
                         r"fee|per\s+annum|\bpa\b|p\.a\.|service|€/|eur\b|usd\b|gbp\b", re.I)
_TOTAL_ROW = re.compile(r"^\s*(?:total|totals|grand\s+total|gesamt|insgesamt|totale|totaal|total\s+area|overall)\b", re.I)
_CELL_NUM = re.compile(r"^\s*~?\s*" + _NUM_A + r"\s*(?:sq\.?\s*f(?:ee|oo)?t\.?|sqft|sf|m²|m2|sqm)?\s*\*?\s*$", re.I)


def _unit_of(head):
    h = head.lower()
    if re.search(r"m²|m2\b|sq\.?\s*m\b|sqm|\bm\s*2\b", h):
        return "m²"
    if re.search(r"sq\.?\s*f|sqft|square\s+f|\bsf\b|\bnia\b|\bgia\b|\bnla\b|\bgla\b", h):
        return "sq ft"
    return None


def _text(el):
    return " ".join((el.text_content() or "").split())


def table_options(page, out, context_of, locator_for, k_extra=3):
    """Total-row options first, then the reader's options, then up to two more rows of the same column."""
    import json as _json
    seen = {_json.dumps(c.get("value"), sort_keys=True, default=str) for c in out}
    first, last = [], []
    body = page.doc.find("body")
    root = body if body is not None else page.doc
    for table in root.iter("table"):
        rows = [tr for tr in table.iter("tr")]
        if len(rows) < 2:
            continue
        head = None
        for i, tr in enumerate(rows[:3]):
            cells = [c for c in tr if isinstance(c.tag, str) and c.tag in ("th", "td")]
            if any(c.tag == "th" for c in cells) or i == 0:
                texts = [_text(c) for c in cells]
                cols = [j for j, t in enumerate(texts) if t and len(t) <= 40 and _HEAD_AREA.search(t) and not _HEAD_MONEY.search(t)]
                if cols:
                    head = (i, cols[0], texts[cols[0]])
                    break
        if head is None:
            continue
        hi, col, htxt = head
        unit = _unit_of(htxt)
        for tr in rows[hi + 1:]:
            cells = [c for c in tr if isinstance(c.tag, str) and c.tag in ("th", "td")]
            if len(cells) <= col:
                continue
            m = _CELL_NUM.match(_text(cells[col]))
            if not m:
                continue
            n = _area_number(m.group(1))
            if not n or n < 10:
                continue
            v = {"value": n, "unit": unit}
            k = _json.dumps(v, sort_keys=True, default=str)
            if k in seen:
                continue
            label = _text(cells[0]) if col != 0 else ""
            total = bool(_TOTAL_ROW.match(label))
            if not total and len(last) >= 2:
                continue
            seen.add(k)
            c = {"value": v, "context": (f"[floor table: {htxt}] {label} {_text(cells[col])}")[:160],
                 "locator": locator_for(cells[col])}
            (first if total else last).append(c)
        if len(first) + len(last) >= k_extra:
            break
    return first[:1] + list(out) + last[:max(0, k_extra - len(first[:1]))]
