"""Structured-data sources of a page: JSON-LD paths, <meta> tags and microdata (itemprop), read from Laya's Page().

A parser spec field can list these before or after its DOM selectors (parser_runtime). Everything here is declarative:
a JSON-LD source is a dotted path into the page's own JSON-LD, never code.

  {"type": "jsonld", "ld_type": "Product", "path": "offers.price"}   offers.0.price, brand.name, image.*.url
  {"type": "meta", "name": "og:image"}                                property / name / itemprop of a <meta>
  {"type": "itemprop", "name": "sku", "attr": null}                   first [itemprop=sku]: content attr, else text

Path rules: "." between keys; a digit indexes a list; "*" maps over a list (the value is then a list); a list met on a
plain key gives its first element (like the engine's ld_get). ld_type: one type or several joined by "|"; nodes of
that type are searched at any depth (a Product inside a WebPage's mainEntity counts); without ld_type the engine's
main-entity ranking is used.
"""
import html as htmllib
import json
import re

from . import laya  # noqa: F401  (puts minimal/engine on sys.path)
from candidates import CUR, clean_ws, ld_nodes, ld_type, norm_value  # noqa: E402

SKIP_TYPES = {"BreadcrumbList", "WebSite", "SearchAction", "Organization", "ItemList", "ImageObject", "SiteNavigationElement"}
_TAG = re.compile(r"<[^>]+>")
UNITS = {"FTK": "sqft", "SQF": "sqft", "MTK": "m2", "SQM": "m2"}


def _types(node):
    t = node.get("@type")
    return set(t) if isinstance(t, list) else ({t} if t else set())


def typed_nodes(page, ld_type_=None, max_depth=4):
    """JSON-LD nodes of the given type(s) in document order (any depth), or the main-entity nodes when ld_type_ is None."""
    if not ld_type_:
        return [n for n in ld_nodes(page) if not (_types(n) & SKIP_TYPES)]
    want = {t.strip() for t in str(ld_type_).split("|") if t.strip()}
    out, seen = [], set()

    def walk(x, d):
        if d > max_depth:
            return
        if isinstance(x, list):
            for y in x:
                walk(y, d + 1)
        elif isinstance(x, dict):
            if _types(x) & want and id(x) not in seen:
                seen.add(id(x))
                out.append(x)
            for k, v in x.items():
                if isinstance(v, (dict, list)) and k != "@context":
                    walk(v, d + 1)
    for n in page.ld:
        walk(n, 0)
    return out


def ld_path(node, path):
    """Value at a dotted path (see the module docstring); None when absent."""
    cur, multi = [node], False
    for seg in str(path).split("."):
        nxt = []
        for c in cur:
            if seg == "*":
                if isinstance(c, list):
                    nxt.extend(c)
                elif c is not None:
                    nxt.append(c)
                multi = True
                continue
            if isinstance(c, list):
                if seg.isdigit():
                    if int(seg) < len(c):
                        nxt.append(c[int(seg)])
                    continue
                c = c[0] if c else None
            if isinstance(c, dict) and seg in c:
                nxt.append(c[seg])
        cur = nxt
        if not cur:
            return None
    if multi:
        return [x for x in cur if x not in (None, "", [], {})] or None
    return cur[0]


def _strip_html(s):
    return clean_ws(htmllib.unescape(_TAG.sub(" ", str(s))))


def norm_structured(kind, v, url=""):
    """A raw JSON-LD value -> the field's shape, as the runtime's DOM path would give it."""
    from urllib.parse import urljoin
    if v in (None, "", [], {}):
        return None
    if kind in ("breadcrumbs", "list", "steps"):
        items = v if isinstance(v, list) else [v]
        out = []
        for x in items:
            if isinstance(x, dict):
                item = x.get("item")
                x = x.get("name") or (item.get("name") if isinstance(item, dict) else None)
            if isinstance(x, str) and clean_ws(x):
                out.append(clean_ws(x))
        return out or None
    if kind == "currency":
        s = str(v.get("priceCurrency") if isinstance(v, dict) else v).strip()
        if re.fullmatch(r"[A-Za-z]{3}", s):
            return s.upper()
        return CUR.get(s)
    if kind == "area":
        unit = None
        if isinstance(v, dict):
            unit = UNITS.get(str(v.get("unitCode") or "").upper()) or v.get("unitText")
            v = v.get("value")
        n = norm_value("area", v)
        return {"value": n, "unit": unit} if n is not None else None
    if kind == "text":
        if isinstance(v, list):
            v = v[0] if v else None
        return (_strip_html(v)[:1000] or None) if isinstance(v, str) else None
    if kind == "image":
        u = norm_value("image", v)
        return urljoin(url, u) if isinstance(u, str) and u else None
    if kind == "code":
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = str(int(v)) if float(v).is_integer() else str(v)
        if isinstance(v, list):
            v = v[0] if v else None
        s = clean_ws(str(v)) if v is not None else ""
        return s if 0 < len(s) <= 80 else None
    if kind in ("title", "org", "address"):
        out = norm_value(kind, v)
        return _strip_html(out) if isinstance(out, str) and out else out
    return norm_value(kind, v)


def jsonld_value(page, src, kind, url=""):
    """-> normalised value of a jsonld source, or None."""
    for node in typed_nodes(page, src.get("ld_type")):
        raw = ld_path(node, src.get("path") or "")
        if raw in (None, "", [], {}):
            continue
        if src.get("regex") and isinstance(raw, (str, int, float)):
            m = re.search(src["regex"], str(raw), re.I | re.S)
            if not m:
                continue
            raw = next((g for g in m.groups() if g is not None), None) if m.groups() else m.group(0)
        v = norm_structured(kind, raw, url)
        if v not in (None, "", [], {}):
            return v
    return None


def meta_raw(page, name):
    """Raw content of a <meta> by property / name / itemprop (exact, then case-insensitive)."""
    if not name:
        return None
    v = page.meta.get(name)
    if v is None:
        low = name.lower()
        v = next((x for k, x in page.meta.items() if k.lower() == low), None)
    return v or None


def itemprop_raw(page, name, attr=None):
    """Raw value of the first element with itemprop=name: the attr, else content / href / src, else its text."""
    for el in page.itemprops.get(name, []):
        if attr:
            v = el.get(attr)
        else:
            v = el.get("content") or (el.get("href") if el.tag == "link" else None) or (el.get("src") if el.tag == "img" else None)
            if v is None and el.tag != "meta":
                v = el.text_content()
        v = clean_ws(v or "")
        if v:
            return v
    return None


# ---------------------------------------------------------------- for the writer's prompt

def flatten(node, prefix="", out=None, max_items=3, depth=0):
    """[(path, value)] leaves of a JSON-LD node, lists cut to their first items."""
    out = [] if out is None else out
    if depth > 6 or len(out) > 400:
        return out
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("@context",):
                continue
            flatten(v, f"{prefix}.{k}" if prefix else k, out, max_items, depth + 1)
    elif isinstance(node, list):
        for i, v in enumerate(node[:max_items]):
            flatten(v, f"{prefix}.{i}", out, max_items, depth + 1)
        if len(node) > max_items:
            out.append((f"{prefix}.*", f"({len(node)} items)"))
    else:
        out.append((prefix, node))
    return out


def ld_summary(page, cap=3500):
    """The page's JSON-LD as flat `path = value` lines per typed node (top-level nodes; breadcrumbs kept)."""
    lines = []
    for n in page.ld:
        if not isinstance(n, dict) or not _types(n) or _types(n) & {"WebSite", "SearchAction", "SiteNavigationElement"}:
            continue
        lines.append(f"[JSON-LD @type={ld_type(n)}]")
        for p, v in flatten(n):
            if p in ("@type",):
                continue
            s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
            s = _strip_html(s) if isinstance(v, str) and "<" in v else s
            lines.append(f"  {p} = {s[:90]}{'...' if len(s) > 90 else ''}")
    text = "\n".join(lines)
    return text[:cap] + ("\n  ... (cut)" if len(text) > cap else "")
