"""Run a declarative parser spec on a page (DOM-only). Copied on 25 Oct 2026 from autoparser/core/parser_runtime.py
(format-1 version, before that file gained jsonld/meta/endpoint sources); Laya is never imported.

Spec (one entry per field):
  {"xpath": [...], "css": [...], "attr": null|"content"|"href"|"src"|..., "regex": null|"...",
   "kind": "title|price|code|org|text|image|bool|currency|...", "bool_mode": null|"exists"|"match"}
Order: xpath selectors, then css selectors; the first selector that yields a value wins. A value is the attribute
when `attr` is set, else the element's text (XPath may also select attributes or text() directly). `regex` keeps
group 1 (or the whole match) of the first value it matches. Values are normalised with Laya's own per-kind cleaners
(candidates._clean_value). Post-processing as in the engine: price {value, currency} -> price + currency, an old
price not above the price is dropped. The DOM is Laya's Page() (scripts/styles/svg dropped): JSON-LD is not readable.
"""
import os
import re
import sys
import threading
import time
from urllib.parse import urljoin

from lxml.cssselect import CSSSelector

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ai"))
from candidates import CUR, CUR_RE, Page, _clean_value, clean_ws, norm_value, to_number  # noqa: E402

NUMERIC = {"price", "rating", "count"}
_css_cache = {}
_css_lock = threading.Lock()


class SpecError(ValueError):
    pass


def _css(sel):
    with _css_lock:
        if sel not in _css_cache:
            _css_cache[sel] = CSSSelector(sel)
        return _css_cache[sel]


def _values_of(results, attr):
    out = []
    for r in results if isinstance(results, list) else [results]:
        if isinstance(r, str):
            s = str(r)
        elif hasattr(r, "tag"):
            s = r.get(attr) if attr else r.text_content()
        else:
            s = str(r)
        if s is not None:
            s = clean_ws(s)
            if s:
                out.append(s)
    return out


def select(doc, rule):
    """-> (values, selector, matched_any_element). First selector with a non-empty value wins."""
    matched = False
    for x in rule.get("xpath") or []:
        try:
            res = doc.xpath(x)
        except Exception:
            continue
        if isinstance(res, list) and res:
            matched = True
        vals = _values_of(res, rule.get("attr"))
        if vals:
            return vals, "xpath:" + x, True
    for c in rule.get("css") or []:
        try:
            res = _css(c)(doc)
        except Exception:
            continue
        if res:
            matched = True
        vals = _values_of(res, rule.get("attr"))
        if vals:
            return vals, "css:" + c, True
    return [], None, matched


def _apply_regex(vals, rx):
    if not rx:
        return vals
    try:
        r = re.compile(rx, re.I | re.S)
    except re.error:
        return []
    out = []
    for v in vals:
        m = r.search(v)
        if m:
            g = next((x for x in m.groups() if x is not None), None) if m.groups() else None
            out.append(clean_ws(g if g is not None else m.group(0)))
    return [v for v in out if v]


_CUR_RX = re.compile(CUR_RE)


def currency_of(text):
    t = (text or "").strip()
    if re.fullmatch(r"[A-Za-z]{3}", t) and t.upper() in set(CUR.values()):
        return t.upper()
    m = _CUR_RX.search(t)
    return CUR.get(m.group(1), m.group(1)) if m else None


def convert(kind, vals, rule, url, matched):
    if kind == "bool":
        mode = rule.get("bool_mode")
        if mode == "exists":
            return bool(matched)
        if mode == "match":
            if not vals and not matched:
                return None
            return bool(vals) if rule.get("regex") else bool(matched)
        return norm_value("bool", vals[0]) if vals else None
    if not vals:
        return None
    v = vals[0]
    if kind == "image":
        return urljoin(url, v) if v else None
    if kind == "text":
        return v[:1000]
    if kind == "title":
        return v[:300] if len(v) >= 2 else None
    if kind == "currency":
        return currency_of(v)
    out = _clean_value(kind, v)
    if out is None and kind in NUMERIC:
        n = to_number(v) if re.search(r"\d", v) else None
        if n is not None:
            out = {"value": n, "currency": None} if kind == "price" else n
    return out


def run(spec, html, url, page=None):
    """-> {"data": {field: value}, "used": {field: selector|None}, "ms": int}."""
    fields = spec.get("fields")
    if not isinstance(fields, dict):
        raise SpecError("spec.fields must be an object")
    t0 = time.time()
    page = page or Page(html, url)
    data, used = {}, {}
    cur_from_price = None
    for name, rule in fields.items():
        kind = rule.get("kind") or "text"
        vals, sel, matched = select(page.doc, rule)
        if kind != "bool" or rule.get("bool_mode") == "match":
            vals = _apply_regex(vals, rule.get("regex"))
        v = convert(kind, vals, rule, url, matched)
        if isinstance(v, dict) and "value" in v and "currency" in v:
            if name == "price" and v.get("currency"):
                cur_from_price = cur_from_price or v["currency"]
            v = v["value"]
        data[name] = v
        used[name] = sel
    if data.get("currency") is None and cur_from_price:
        data["currency"] = cur_from_price
        used["currency"] = used.get("currency") or "from:price"
    op, pr = data.get("original_price"), data.get("price")
    if op is not None and (not isinstance(op, (int, float)) or not isinstance(pr, (int, float)) or op <= pr):
        data["original_price"] = None
    return {"data": data, "used": used, "ms": int((time.time() - t0) * 1000)}


def validate_spec_shape(spec, field_names):
    fields = spec.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise SpecError("no fields")
    from lxml import etree
    for n, r in fields.items():
        if n not in field_names:
            raise SpecError(f"unknown field {n}")
        if not (r.get("xpath") or r.get("css")):
            raise SpecError(f"field {n}: no selector")
        for x in r.get("xpath") or []:
            try:
                etree.XPath(x)
            except Exception as e:
                raise SpecError(f"field {n}: bad xpath {x!r}: {e}")
        for c in r.get("css") or []:
            try:
                _css(c)
            except Exception as e:
                raise SpecError(f"field {n}: bad css {c!r}: {e}")
        if r.get("regex"):
            try:
                re.compile(r["regex"])
            except re.error as e:
                raise SpecError(f"field {n}: bad regex: {e}")
    return list(fields)
