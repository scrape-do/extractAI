"""RE_BATH2=1 (17 Dec 2026, reader path of the real-estate lane, phase 7; off by default; only together with RE_FORMS,
RE_LANG and RE_FINDERS): bathroom counts that gates 1-7 (working sets) and the training portals print in forms no reader
offered. On gates 1-7 the served line left 110 bathroom values empty with no option at all; by form class (nothing here
names a portal):
  a bare number labelled by its element or its icon, not by text: <span class="...__baths">1</span>,
    <img alt="bathrooms"><span>2</span>, <i class="icon-bath"></i> 2 (icon feature rows of listing templates)
  the count inside an attribute: <span class="icon bathrooms" title="1 bathroom">
  text blocks of 161-300 characters: longer than the short elements the reader scans (160, the page's first scan
    sets it) and shorter than the description lines forms_options reads (over 300), so no reader saw them
  "2 bedroom/1 bathroom" and "1 Bathroom + Bonus Room": the slash before and the plus after blocked the count
  RE_BATH3=1 only: a bathroom named without a count ("ein Badezimmer", "De badkamer", "Une salle d'eau", "kupaonice",
    "nje banjo"): offered as 1 (or the number of times a/one bathroom is named), flagged, only when nothing else is
    offered. On gates 1-7 it offers the right count on 47 pages and a count on 67 pages whose truth is "none shown".
The meta description was tried and dropped (its counts were wrong more often than right on gates 1-7).
Every option carries a flag in its context, so the model decides from the label; a count is never taken unasked.
"""
import os
import re

RE_BATH2 = os.environ.get("RE_BATH2", "0") == "1"
RE_BATH3 = os.environ.get("RE_BATH3", "0") == "1"   # form 6 only (see the list above); measured on its own

_BARE = re.compile(r"^\(?\s*(\d{1,2}(?:[.,]5)?)\s*\)?$")
_BATH_ATTR = re.compile(r"bath|ba[ñn]o|bagn[oi]|badezimmer|badkamer|badev|badrum|baderom|(?<![a-z])bad(?![a-z])|"
                        r"salle.?de.?bain|salle.?d.?eau|salle.?de.?douche|banheir|[łl]azienk|banyo|kupaon|koupeln|"
                        r"f[üu]rd[őo]szob|shower.?room|douche", re.I)
_BED_ATTR = re.compile(r"(?<![a-z])beds?(?![a-z])|bedroom|chambre|dormitor|schlaf|slaap|sypial|quarto|yatak|sovev|sovrum|"
                       r"soverom|spava|habitacion", re.I)
_ATTRS = ("class", "id", "title", "aria-label", "alt", "itemprop", "data-testid", "data-test", "data-label", "data-icon",
          "data-original-title", "name", "src", "href", "{http://www.w3.org/1999/xlink}href")


def _attr_text(el):
    if not isinstance(getattr(el, "tag", None), str):
        return ""
    return " ".join(str(el.get(a)) for a in _ATTRS if el.get(a))


def _icon_text(el):
    """Attributes of el and of its text-less descendants (icons: img, i, svg, use, span without text)."""
    parts = [_attr_text(el)]
    for d in el.iterdescendants():
        if isinstance(d.tag, str) and not (d.text or "").strip():
            parts.append(_attr_text(d))
        if len(parts) > 12:
            break
    return " ".join(p for p in parts if p)


def _label_of(el):
    """The non-text label of a bare number: its own attributes, its nearest preceding sibling when that is an icon
    (no text), and its parent when the parent holds nothing else that reads as a number."""
    own = _icon_text(el)
    near = ""
    prev = el.getprevious()
    if prev is not None and isinstance(prev.tag, str) and not re.search(r"\d", prev.text_content() or ""):
        near = _icon_text(prev) + " " + (prev.text_content() or "")[:40]
    par = el.getparent()
    up = ""
    if par is not None and re.sub(r"\D", "", par.text_content() or "") == re.sub(r"\D", "", el.text_content() or ""):
        up = _attr_text(par) + " " + " ".join(_icon_text(c) for c in par if c is not el and isinstance(c.tag, str))
    return " ".join(x for x in (own, near, up) if x.strip())


def _relaxed(text):
    """'2 bedroom/1 bathroom' -> '2 bedroom / 1 bathroom'; '1 Bathroom + Bonus Room' -> '1 Bathroom and Bonus Room'."""
    t = re.sub(r"(?<=[^\W\d_])/(?=\d)", " / ", text or "")
    return re.sub(r"\+\s*(?=[^\W\d_])", "and ", t)


# a bathroom named in the singular, no count ("ein Badezimmer", "the family bathroom", "Une salle d'eau", "nje banjo")
_ONE_ART = (r"(?:a|an|one|single|ein|eine|einem|einen|een|één|un|une|una|uno|um|uma|en|et|ett|jedna|jedno|jeden|nje|një|"
            r"bir|o|egy)")
_BATH_ONE = (r"(?:bathroom|shower\s*room|badezimmer|duschbad|wannenbad|tageslichtbad|g[äa]stebad|badkamer|badeværelse|badevaerelse|"
             r"badrum|baderom|salle\s+de\s+bains?|salle\s+d['’]\s?eau|salle\s+de\s+douche|ba[ñn]o|bagno|banheiro|łazienka|"
             r"lazienka|banyo|kupaonic[ae]|kupatilo|banjo|koupelna|fürdőszoba|baie)")
_BATH_ONE_RE = re.compile(r"\b" + _BATH_ONE + r"\b", re.I)
_BATH_DE = re.compile(r"\bBad\b(?!\s+(?:news|idea|credit|weather|luck)\b)")   # the German noun, capitalised
_BATH_ONE_ART = re.compile(r"\b" + _ONE_ART + r"\s+(?:\w+\s+){0,2}?" + _BATH_ONE + r"\b", re.I)


def bath2_options(page, units, kind, out, context_of, locator_for, parse, card_flag=None, k_extra=4):
    """The bathroom options with the forms above added after the reader's (flagged in their context)."""
    if kind != "baths":
        return out
    import json as _json
    seen = {_json.dumps(c["value"], sort_keys=True, default=str) for c in out}
    extra = []

    def add(v, ctx, el=None):
        if v is None or len(extra) >= k_extra:
            return
        try:
            if not (0 < float(v) <= 20):
                return
        except (TypeError, ValueError):
            return
        k = _json.dumps(v, sort_keys=True, default=str)
        if k in seen:
            return
        seen.add(k)
        c = {"value": v, "context": ctx[:160]}
        if el is not None:
            c["locator"] = locator_for(el)
            if card_flag is not None:
                c["context"] = (card_flag(el) + c["context"])[:160]
        extra.append(c)

    def num(s):
        s = s.replace(",", ".")
        f = float(s)
        return int(f) if f.is_integer() else f

    # 1. a bare number labelled by its element or icon
    for el, txt, _ in units:
        if len(extra) >= k_extra:
            break
        m = _BARE.match(txt)
        if not m:
            continue
        lab = _label_of(el)
        if lab and _BATH_ATTR.search(lab) and not _BED_ATTR.search(lab):
            add(num(m.group(1)), "[labelled by its icon: bathrooms] " + context_of(el), el)
    # 2. the count inside an attribute (title, aria-label, alt)
    if len(extra) < k_extra:
        n = 0
        for el in page.doc.iter():
            if not isinstance(el.tag, str):
                continue
            for a in ("title", "aria-label", "alt", "data-original-title"):
                t = el.get(a)
                if t and len(t) <= 80 and re.search(r"\d", t):
                    n += 1
                    v = parse(t)
                    if v is not None:
                        add(v, f"[{a}: {t[:60]}] " + context_of(el), el)
            if n > 400 or len(extra) >= k_extra:
                break
    # 4. short elements in the relaxed forms; 5. text blocks of 161-300 characters
    if len(extra) < k_extra:
        for el, txt, _ in units:
            if len(extra) >= k_extra:
                break
            r = _relaxed(txt)
            if r != txt and parse(txt) is None:
                v = parse(r)
                if v is not None:
                    add(v, context_of(el), el)
    if len(extra) < k_extra:
        for line in page.text(400000).split("\n"):
            if not 160 < len(line) <= 300:
                continue
            for sent in re.split(r"(?<=[.!?;])\s+", line):
                v = parse(_relaxed(sent))
                if v is not None:
                    add(v, "[description] " + " ".join(sent.split())[:140])
            if len(extra) >= k_extra:
                break
    # 6. RE_BATH3=1 (a switch of its own): a bathroom named without a count, only when nothing at all is offered
    if RE_BATH3 and not out and not extra:
        text = page.text(400000)
        named = _BATH_ONE_RE.findall(text) or _BATH_DE.findall(text)
        if named:
            n_one = len(_BATH_ONE_ART.findall(text))
            m = _BATH_ONE_RE.search(text) or _BATH_DE.search(text)
            s = text[max(0, m.start() - 70):m.end() + 50]
            add(min(max(1, n_one), 4), "[a bathroom is named, no count] " + " ".join(s.split())[:140])
    return out + extra
