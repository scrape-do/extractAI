"""RE_BED2=1 (17 Dec 2026, real-estate lane, phase 7 extension; off by default; only together with RE_FORMS, RE_LANG and
RE_FINDERS): the reading of RE_BATH2 (ai/re_bath2.py) for bedrooms and the floor area. The listing templates that print a
bathroom count as a bare number labelled only by its icon or class print the bedroom count the same way, and the text
blocks of 161-300 characters are read by no reader for any field (Page.small keeps the length of its first call, 160).
Added after the reader's own options, flagged in their context, at most 4:

  beds: a bare number whose element or icon is labelled as bedrooms (not bathrooms); a count inside a title, aria-label
        or alt attribute; the relaxed "2 bedroom/1 bathroom" form; text blocks of 161-300 characters
  area: text blocks of 161-300 characters (the area parser of the line in use)

cand_modes.element_candidates calls options(); nothing else changes.
"""
import json as _json
import os
import re

import re_bath2 as B

RE_BED2 = os.environ.get("RE_BED2", "0") == "1"


def options(page, units, kind, out, context_of, locator_for, parse, card_flag=None, k_extra=4):
    if kind not in ("beds", "area"):
        return out
    seen = {_json.dumps(c["value"], sort_keys=True, default=str) for c in out}
    extra = []

    def add(v, ctx, el=None):
        if v is None or len(extra) >= k_extra:
            return
        if kind == "beds":
            try:
                if not (0 < float(v) <= 30):
                    return
            except (TypeError, ValueError):
                return
        elif not (isinstance(v, dict) and v.get("value")):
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
        f = float(s.replace(",", "."))
        return int(f) if f.is_integer() else f

    if kind == "beds":
        for el, txt, _ in units:   # 1. a bare number labelled by its element or icon as bedrooms
            if len(extra) >= k_extra:
                break
            m = B._BARE.match(txt)
            if not m:
                continue
            lab = B._label_of(el)
            if lab and B._BED_ATTR.search(lab) and not B._BATH_ATTR.search(lab):
                add(num(m.group(1)), "[labelled by its icon: bedrooms] " + context_of(el), el)
        if len(extra) < k_extra:   # 2. the count inside an attribute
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
        if len(extra) < k_extra:   # 3. the relaxed forms in short elements
            for el, txt, _ in units:
                if len(extra) >= k_extra:
                    break
                r = B._relaxed(txt)
                if r != txt and parse(txt) is None:
                    v = parse(r)
                    if v is not None:
                        add(v, context_of(el), el)
    if len(extra) < k_extra:   # 4. text blocks of 161-300 characters
        for line in page.text(400000).split("\n"):
            if not 160 < len(line) <= 300:
                continue
            for sent in re.split(r"(?<=[.!?;])\s+", line):
                v = parse(B._relaxed(sent))
                if v is not None:
                    add(v, "[description] " + " ".join(sent.split())[:140])
            if len(extra) >= k_extra:
                break
    return out + extra
