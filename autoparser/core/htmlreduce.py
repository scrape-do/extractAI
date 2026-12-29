"""Reduce a page's HTML for the writer's prompt: scripts/styles/svg/comments stripped, whitespace collapsed, capped.

Kept: <title>, <meta>, the body's elements with a short attribute whitelist. When the result is over the cap,
windows around the values Laya extracted are kept (plus the start of the body), joined by cut markers, so the
regions that hold the fields survive however long the page is.
"""
import re

from lxml import etree
from lxml import html as lhtml

DROP_TAGS = ("script", "style", "noscript", "svg", "template", "iframe", "link", "canvas", "video", "audio", "picture/source", "object")
KEEP_ATTRS = {"id", "class", "itemprop", "itemtype", "itemscope", "href", "src", "content", "property", "name", "type", "value",
              "datetime", "alt", "title", "aria-label", "role", "rel", "for", "data-testid", "data-test", "data-qa", "data-price",
              "data-product-id", "data-sku", "data-id", "data-component", "data-section-type", "data-qa-id", "lang"}
CUT = "\n<!-- ... cut ... -->\n"


def _clean_tree(doc):
    for bad in doc.xpath("//script|//style|//noscript|//svg|//template|//iframe|//link|//canvas|//video|//audio|//object"):
        bad.drop_tree()
    for c in doc.xpath("//comment()"):
        p = c.getparent()
        if p is not None:
            p.remove(c)
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        for a in list(el.attrib):
            if a not in KEEP_ATTRS and not (a.startswith("data-") and len(el.attrib[a]) <= 40 and a not in ("data-src", "data-srcset")):
                del el.attrib[a]
            elif a in ("href", "src", "content") and len(el.attrib[a]) > 160:
                el.attrib[a] = el.attrib[a][:160] + "..."
            elif a == "class" and len(el.attrib[a]) > 120:
                el.attrib[a] = el.attrib[a][:120]


def reduce_html(raw, values=(), cap=30000):
    """-> reduced HTML string (<= cap chars + markers)."""
    try:
        doc = lhtml.fromstring(raw or "<html></html>")
    except (etree.ParserError, ValueError):
        return (raw or "")[:cap]
    _clean_tree(doc)
    head_bits = []
    t = doc.xpath("//title")
    if t:
        head_bits.append(f"<title>{t[0].text_content().strip()[:200]}</title>")
    for m in doc.xpath("//head//meta[@content]")[:40]:
        head_bits.append(etree.tostring(m, encoding="unicode", method="html").strip())
    body = doc.find("body")
    body_html = etree.tostring(body if body is not None else doc, encoding="unicode", method="html")
    body_html = re.sub(r">\s+<", "> <", body_html)
    body_html = re.sub(r"\s{2,}", " ", body_html)
    head = "\n".join(head_bits)[:4000]
    budget = cap - len(head)
    if len(body_html) <= budget:
        return head + "\n" + body_html
    return head + "\n" + _windows(body_html, values, budget)


def _forms(v):
    """Strings to look for in the HTML for one extracted value."""
    out = []
    if isinstance(v, bool) or v is None:
        return out
    if isinstance(v, dict):
        v = v.get("value") or v.get("text")
    if isinstance(v, list):
        return [str(x)[:60] for x in v[:4] if x]
    if isinstance(v, (int, float)):
        f = float(v)
        out += [f"{f:,.2f}", f"{f:.2f}"]
        if f.is_integer():
            out += [f"{int(f):,}", str(int(f))]
        else:
            out.append(str(v))
        return out
    s = str(v).strip()
    if len(s) >= 2:
        out.append(s[:60])
        if len(s) > 25:
            out.append(s[:25])
    return out


def _windows(body, values, budget):
    low = body.lower()
    hits = []
    for v in values:
        for f in _forms(v):
            f = f.lower()
            start = 0
            for _ in range(3):  # first few occurrences of each value
                i = low.find(f, start)
                if i < 0:
                    break
                hits.append(i)
                start = i + len(f)
    i = low.find("<h1")
    if i >= 0:
        hits.append(i)
    if not hits:
        return body[:budget]
    hits = sorted(set(hits))
    half = max(800, min(6000, budget // (2 * max(1, len(hits)))))
    spans = []
    for h in hits:
        a, b = max(0, h - half), min(len(body), h + half)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    out, used = [], 0
    for a, b in spans:
        if used >= budget:
            break
        piece = body[a:min(b, a + budget - used)]
        lt = piece.find("<")
        if a > 0 and 0 <= lt < 200:
            piece = piece[lt:]  # start at a tag boundary
        out.append(piece)
        used += len(piece)
    return CUT.join(out)
