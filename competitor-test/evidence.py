"""Where does a value appear in a saved page? Visible text, JSON-LD, <meta>, or nowhere (with short context snippets).

Used to settle disagreements against the saved HTML: our same-minute Scrape.do page first, and the provider's own page
when it returned one (Zyte browserHtml, Scrapfly content, ZenRows html, Firecrawl rawHtml).
"""
import functools
import json
import os
import re

from lxml import html as lhtml

import ctlib
from normalize import norm_tokens, parse_num


@functools.lru_cache(maxsize=64)
def page_parts(path):
    """-> (visible_text, jsonld_text, meta_text) of a saved HTML file, or None."""
    if not path or not os.path.exists(path):
        return None
    raw = ctlib.read_text(path)
    if not raw.strip():
        return None
    try:
        doc = lhtml.fromstring(raw)
    except Exception:
        return None
    ld = []
    for s in doc.xpath("//script[@type='application/ld+json']"):
        ld.append(s.text_content() or "")
    meta = []
    for m in doc.xpath("//meta[@content]"):
        meta.append(f"{m.get('property') or m.get('name') or m.get('itemprop') or ''}={m.get('content')}")
    for el in doc.xpath("//script|//style|//noscript|//template|//svg"):
        p = el.getparent()
        if p is not None:
            p.remove(el)
    vis = re.sub(r"\s+", " ", doc.text_content() or "")
    return vis, re.sub(r"\s+", " ", " ".join(ld)), " | ".join(meta)


def _num_patterns(n):
    """Text forms a number can take on a page."""
    out = set()
    if n is None:
        return out
    i = int(round(n))
    if abs(n - i) < 1e-9:
        out |= {f"{i}", f"{i:,}", f"{i:,}".replace(",", "."), f"{i:,}".replace(",", " "), f"{i:,}".replace(",", " ")}
        out |= {f"{i:,}.00", f"{i:,}".replace(",", ".") + ",00", f"{i}.00", f"{i},00"}
    else:
        s2 = f"{n:.2f}"
        out |= {s2, s2.replace(".", ","), f"{n:,.2f}", f"{n:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                f"{n:g}", f"{n:g}".replace(".", ",")}
    return {x for x in out if x}


def find(path, field, value, ctx=60, limit=3):
    """-> {"visible": [snippets], "jsonld": [...], "meta": [...]} or None when the page is missing."""
    parts = page_parts(path)
    if parts is None:
        return None
    res = {"visible": [], "jsonld": [], "meta": []}
    if value is None:
        return res
    if isinstance(value, bool):
        return res
    pats = []
    if isinstance(value, (int, float)):
        for p in sorted(_num_patterns(value), key=len, reverse=True):
            pats.append(re.compile(r"(?<![\d.,])" + re.escape(p) + r"(?![\d])"))
    elif isinstance(value, list):
        return res
    else:
        toks = norm_tokens(str(value))
        if not toks:
            return res
        s = str(value).strip()
        pats.append(re.compile(re.escape(s[:80]), re.I))
    for name, text in zip(("visible", "jsonld", "meta"), parts):
        for rx in pats:
            for m in rx.finditer(text):
                a, b = max(0, m.start() - ctx), min(len(text), m.end() + ctx)
                res[name].append(text[a:b])
                if len(res[name]) >= limit:
                    break
            if res[name]:
                break
    return res


FACT_RX = {
    "in_stock": [r'"availability"\s*:\s*"[^"]{0,60}"', r"product:availability=[^|]{0,40}",
                 r"(?i)(out of stock|sold out|in stock|available|unavailable|agotado|sin stock|en stock|disponible|"
                 r"stokta|tükendi|tukendi|niedostępn|dostępn|op voorraad|uitverkocht|niet leverbaar|nu este in stoc|"
                 r"în stoc|in stoc|нет в наличии|в наличии|немає в наявності|в наявності|slutsåld|i lager|"
                 r"add to cart|add to bag|sepete ekle|añadir al carrito|in winkelwagen|dodaj do koszyka|adaugă în coș|"
                 r"купить|в корзину|kupi|köp|notify me|avísame)"],
    "sku": [r'"sku"\s*:\s*"[^"]{0,60}"', r'"mpn"\s*:\s*"[^"]{0,60}"', r'"gtin\d*"\s*:\s*"[^"]{0,40}"',
            r"retailer_item_id=[^|]{0,40}", r"(?i)(sku|ref\.?|referencia|art\.?-?nr|artikelnummer|kod|cod|model|"
            r"item|ürün kodu|stok kodu|артикул|код)\s*[:#]?\s*[A-Z0-9][\w\-./]{2,30}"],
    "brand": [r'"brand"\s*:\s*\{[^}]{0,80}\}', r'"brand"\s*:\s*"[^"]{0,40}"', r"product:brand=[^|]{0,40}"],
    "price": [r'"price"\s*:\s*"?[\d.,]+"?', r'"lowPrice"\s*:\s*"?[\d.,]+', r"product:price:amount=[^|]{0,20}"],
    "original_price": [r'"price"\s*:\s*"?[\d.,]+"?', r'"highPrice"\s*:\s*"?[\d.,]+', r"(?i)(was|list price|regular|"
                       r"antes|precio anterior|eski fiyat|stara cena|preț recomandat|старая цена|van|før)\s*:?\s*[^\s]{0,3}\s*[\d.,]+"],
    "currency": [r'"priceCurrency"\s*:\s*"[^"]{0,5}"', r"product:price:currency=[^|]{0,6}"],
    "rating": [r'"ratingValue"\s*:\s*"?[\d.,]+', r"(?i)[\d.,]+\s*(out of|/)\s*5"],
    "review_count": [r'"(reviewCount|ratingCount)"\s*:\s*"?\d+', r"(?i)\d[\d.,]*\s*(reviews|ratings|avis|reseñas|"
                     r"değerlendirme|yorum|opinii|recenzj|beoordelingen|отзыв|відгук|recensioner)"],
    "title": [r"(?i)og:title=[^|]{0,120}"],
    "bedrooms": [r"(?i)\d+(\.\d)?\s*(bed|bd|br\b|bedroom)s?"],
    "bathrooms": [r"(?i)\d+(\.\d+)?\s*(bath|ba\b|bathroom)s?|(full|half|partial)\s*bath[^|]{0,30}"],
    "area": [r"(?i)[\d,.]+\s*(sq\.?\s*ft|sqft|square feet|sf\b|m2|m²)"],
    "address": [r'"streetAddress"\s*:\s*"[^"]{0,80}"'],
}


def facts(path, field, limit=4):
    """Short snippets that tell what the page says about a field (JSON-LD keys, meta, visible phrases)."""
    parts = page_parts(path)
    if parts is None:
        return []
    out = []
    for rx in FACT_RX.get(field, []):
        for name, text in zip(("visible", "jsonld", "meta"), parts):
            for m in re.finditer(rx, text):
                a, b = max(0, m.start() - 40), min(len(text), m.end() + 30)
                s = f"{name}: {text[a:b]}"
                if s not in out:
                    out.append(s)
                if len(out) >= limit:
                    return out
    return out


def found(ev):
    return bool(ev) and any(ev.get(k) for k in ("visible", "jsonld", "meta"))


def provider_html(provider, uid):
    p = ctlib.html_path(uid, provider)
    return p if os.path.exists(p) else None
