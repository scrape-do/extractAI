"""Run a declarative parser spec on a page. No generated code is executed: only selectors, paths, attributes, regexes.

Spec (one entry per field), format 2: an ordered list of sources, each a fallback for the one before:
  {"kind": "title|price|rating|count|code|org|text|image|bool|breadcrumbs|beds|baths|area|address|currency|...",
   "fallback": "laya"|null,
   "sources": [{"type": "jsonld", "ld_type": "Product", "path": "offers.price"},
               {"type": "dom", "xpath": [...], "css": [...], "attr": null|"content"|..., "regex": null|"...",
                "bool_mode": null|"exists"|"match"},
               {"type": "meta", "name": "product:price:amount"}, {"type": "itemprop", "name": "sku"},
               {"type": "endpoint"}]}
Format 1 (xpath/css/attr/regex/bool_mode at the top of the field) is read as one DOM source.
Per source: jsonld/meta/itemprop as in core/sources.py; dom = xpath selectors, then css selectors, the first that yields
a value wins (for a list kind such as breadcrumbs: every element it matches), the value is the attribute when `attr`
is set, else the element's text (XPath may also select attributes or text() directly); `regex` keeps group 1 (or the
whole match); endpoint = the field's value from the site's backend recipe (only when the service passes it). Text
values are normalised with Laya's own per-kind cleaners (candidates._clean_value), so the parser's output and Laya's
compare like for like. The first source with a value serves the field; `used` names it. `fallback: "laya"` tells the
service to take Laya's value when every source is empty (on check requests; otherwise the field is listed as missing).
Post-processing as in the engine: price {value, currency} -> price + currency, an old price not above the price is
dropped. The DOM is built by Laya's Page() (scripts/styles/svg dropped, line breaks around blocks), the same tree
Laya reads; JSON-LD and <meta> come from the same Page().
"""
import re
import threading
import time
from urllib.parse import urljoin

from lxml.cssselect import CSSSelector

from . import laya  # noqa: F401  (puts minimal/engine on sys.path)
from . import sources as structured
from candidates import CUR, CUR_RE, Page, _clean_value, clean_ws, norm_value, to_number  # noqa: E402

NUMERIC = {"price", "rating", "count", "beds", "baths", "area", "mileage", "year", "servings", "percent", "calories"}
LIST_KINDS = {"breadcrumbs", "list", "steps"}
SOURCE_TYPES = ("jsonld", "meta", "itemprop", "dom", "endpoint")
_css_cache = {}
_css_lock = threading.Lock()


def empty(v):
    return v is None or v == "" or v == [] or v == {}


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
        if isinstance(r, str):  # attribute or text() result (lxml smart strings)
            s = str(r)
        elif hasattr(r, "tag"):
            if attr:
                s = r.get(attr)
            else:
                s = r.text_content()
        else:  # number or boolean from an XPath function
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
    """ISO code from a currency text: an ISO code itself, or the symbol/code in a price text ("$4,936/mo" -> USD)."""
    t = (text or "").strip()
    m = re.fullmatch(r"[A-Za-z]{3}", t)
    if m and t.upper() in set(CUR.values()):
        return t.upper()
    m = _CUR_RX.search(t)
    return CUR.get(m.group(1), m.group(1)) if m else None


def convert(kind, vals, rule, url, matched):
    """Raw selected strings -> one field value, normalised like Laya's candidates."""
    if kind == "bool":
        mode = rule.get("bool_mode")
        if mode == "exists":
            return bool(matched)
        if mode == "match":
            if not vals and not matched:
                return None
            rx = rule.get("regex")
            return bool(vals) if rx else bool(matched)
        return norm_value("bool", vals[0]) if vals else None
    if not vals:
        return None
    if kind in LIST_KINDS:
        out = []
        for v in vals:
            if not out or out[-1] != v:
                out.append(v)
        return out or None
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


def sources_of(rule):
    """The field's ordered sources; a format-1 rule (selectors at the top of the field) is one DOM source."""
    src = rule.get("sources")
    if src:
        return src
    return [{"type": "dom", **{k: rule.get(k) for k in ("xpath", "css", "attr", "regex", "bool_mode")}}]


def source_label(src):
    """Short, stable name of a source: jsonld:Product:offers.price, meta:og:image, itemprop:sku, dom, endpoint."""
    t = src.get("type") or "dom"
    if t == "jsonld":
        return "jsonld:" + (f"{src['ld_type']}:" if src.get("ld_type") else "") + str(src.get("path"))
    if t in ("meta", "itemprop"):
        return f"{t}:{src.get('name')}"
    return t


def eval_source(page, src, kind, url, endpoint=None, name=None):
    """One source on one page -> (value or None, label). A price comes back as {value, currency}."""
    t = src.get("type") or "dom"
    if t == "dom":
        vals, sel, matched = select(page.doc, src)
        if kind != "bool" or src.get("bool_mode") == "match":
            vals = _apply_regex(vals, src.get("regex"))
        return convert(kind, vals, src, url, matched), (sel or "dom")  # "xpath:..." / "css:..." (format-1 labels)
    if t == "jsonld":
        return structured.jsonld_value(page, src, kind, url), source_label(src)
    if t in ("meta", "itemprop"):
        raw = (structured.meta_raw(page, src.get("name")) if t == "meta"
               else structured.itemprop_raw(page, src.get("name"), src.get("attr")))
        vals = _apply_regex([raw] if raw else [], src.get("regex"))
        if kind == "bool":
            return (norm_value("bool", vals[0]) if vals else None), source_label(src)
        return convert(kind, vals, {**src, "bool_mode": None}, url, bool(raw)), source_label(src)
    if t == "endpoint":
        return (endpoint or {}).get(src.get("field") or name), "endpoint"
    raise SpecError(f"unknown source type {t!r}")


def run(spec, html, url, page=None, endpoint=None, all_sources=False):
    """-> {"data": {field: value}, "used": {field: source label|None}, "source": {field: type|None},
           "missing": [fields left empty], "fallback": {field: "laya"} for empty fields that have one, "ms": int,
           "per_source": {field: [{"source", "type", "value"}]} (only with all_sources: every source evaluated)}.
    html=None (endpoint-first): only endpoint sources run. Raises SpecError on a bad spec."""
    fields = spec.get("fields")
    if not isinstance(fields, dict):
        raise SpecError("spec.fields must be an object")
    t0 = time.time()
    if html is not None and page is None:
        page = Page(html, url)
    data, used, kinds, per = {}, {}, {}, {}
    currency_from_price = None
    for name, rule in fields.items():
        if not isinstance(rule, dict):
            raise SpecError(f"field {name}: rule must be an object")
        kind = rule.get("kind") or "text"
        chosen, label, stype = None, None, None
        rows = []
        for src in sources_of(rule):
            t = src.get("type") or "dom"
            if page is None and t != "endpoint":
                continue
            try:
                v, lab = eval_source(page, src, kind, url, endpoint, name)
            except SpecError:
                raise
            except Exception:  # a selector the engine cannot run on this page counts as empty
                v, lab = None, source_label(src)
            cur = None
            if isinstance(v, dict) and "value" in v and "currency" in v:
                cur, v = v.get("currency"), v["value"]
            if all_sources:
                rows.append({"source": lab, "type": t, "value": v})
            if chosen is None and not empty(v):
                chosen, label, stype = v, lab, t
                if name in ("price", "salary") and cur:
                    currency_from_price = currency_from_price or cur
                if not all_sources:
                    break
        data[name], used[name], kinds[name] = chosen, label, stype
        if all_sources:
            per[name] = rows
    if data.get("currency") is None and currency_from_price:
        data["currency"] = currency_from_price
        used["currency"], kinds["currency"] = "from:price", kinds.get("price")
    op, pr = data.get("original_price"), data.get("price")
    if op is not None and (not isinstance(op, (int, float)) or not isinstance(pr, (int, float)) or op <= pr):
        data["original_price"] = None
        used["original_price"] = kinds["original_price"] = None
    missing = [n for n in fields if empty(data.get(n))]
    out = {"data": data, "used": used, "source": kinds, "missing": missing,
           "fallback": {n: fields[n]["fallback"] for n in missing if fields[n].get("fallback")},
           "ms": int((time.time() - t0) * 1000)}
    if all_sources:
        out["per_source"] = per
    return out


def _check_source(n, src):
    from lxml import etree
    t = src.get("type") or "dom"
    if t not in SOURCE_TYPES:
        raise SpecError(f"field {n}: unknown source type {t!r}")
    if t == "dom" and not (src.get("xpath") or src.get("css")):
        raise SpecError(f"field {n}: dom source without a selector")
    if t == "jsonld" and not src.get("path"):
        raise SpecError(f"field {n}: jsonld source without a path")
    if t in ("meta", "itemprop") and not src.get("name"):
        raise SpecError(f"field {n}: {t} source without a name")
    for x in src.get("xpath") or []:
        try:
            etree.XPath(x)
        except Exception as e:
            raise SpecError(f"field {n}: bad xpath {x!r}: {e}")
    for c in src.get("css") or []:
        try:
            _css(c)
        except Exception as e:
            raise SpecError(f"field {n}: bad css {c!r}: {e}")
    if src.get("regex"):
        try:
            re.compile(src["regex"])
        except re.error as e:
            raise SpecError(f"field {n}: bad regex: {e}")


def validate_spec_shape(spec, field_names):
    """Raise SpecError when the spec cannot run; returns the list of fields it covers."""
    fields = spec.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise SpecError("no fields")
    for n, r in fields.items():
        if n not in field_names:
            raise SpecError(f"unknown field {n}")
        srcs = sources_of(r)
        if not srcs:
            raise SpecError(f"field {n}: no source")
        for src in srcs:
            _check_source(n, src)
    return list(fields)
