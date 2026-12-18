"""Finders for the product fields Laya never had candidates for (24 Oct 2026): main image, description, original price.
They read only the visible page (markup is hidden from Laya), so they work on pages without structured data.
  image_candidates(page)        img / picture / zoom links, ranked as the main product photo
  description_candidates(page)  long text blocks named like a description, or the longest paragraphs after the title
  strike_prices(page)           prices shown struck through or labelled as the old / list / regular price
  norm_image(url)               one form per photo: no query, no size suffix, so a page's and a label's URL compare equal
"""
import re
from urllib.parse import urljoin, urlparse, urlunparse

from candidates import _clean_value, clean_ws, context_of, locator_for

IMG_ATTRS = ("data-zoom-image", "data-large_image", "data-large", "data-full", "data-original", "data-src", "data-lazy-src",
             "data-srcset", "srcset", "src")
IMG_GOOD = ("product", "gallery", "main", "zoom", "primary", "featured", "slide", "hero", "image", "photo", "carousel", "media",
            "produkt", "produit", "producto", "urun", "galeri", "bild", "foto")
IMG_BAD = ("logo", "icon", "flag", "payment", "sprite", "avatar", "banner", "badge", "rating", "star", "social", "placeholder",
           "loader", "spinner", "pixel", "tracking", "visa", "mastercard", "paypal", "cart", "close", "arrow")
SIZE_SUFFIX = re.compile(r"(?:[-_](?:\d{2,4}x\d{2,4}|\d{2,4}x|x\d{2,4}|small|medium|large|thumb(?:nail)?|grande|compact|master|"
                         r"big|zoom|full)|@\dx)(?=\.\w{3,4}$)", re.I)


def norm_image(url):
    """https://cdn.x.com/a/shoe_800x800.jpg?v=3 -> https://cdn.x.com/a/shoe.jpg"""
    if not url or not isinstance(url, str):
        return None
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        return None
    path = SIZE_SUFFIX.sub("", u.path)
    return urlunparse((u.scheme.lower(), u.netloc.lower(), path, "", "", ""))


def image_key(url):
    """The photo's own file name without size suffix or extension, when distinctive enough to identify it across sizes,
    schemes and CDN folders (cdn.shopify.com/s/files/1/../products/shoe_800x.jpg = shop.com/cdn/shop/products/shoe.jpg)."""
    n = norm_image(url)
    if not n:
        return None
    stem = n.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    stem = re.sub(r"[-_](?:\d{2,4}x\d{0,4}|x\d{2,4}|\d{2,4}w|scaled|e\d{10,})$", "", stem)
    if len(stem) < 8 or stem in ("placeholder", "default-image", "no-image", "noimage") or not re.search(r"[a-z]", stem) and len(stem) < 10:
        return None
    return stem


def _best_src(el, base):
    for a in IMG_ATTRS:
        v = el.get(a)
        if not v:
            continue
        if "srcset" in a:  # "a.jpg 400w, b.jpg 1200w": the widest
            parts = [p.strip().split(" ") for p in v.split(",") if p.strip()]
            parts = [(p[0], int(re.sub(r"\D", "", p[1]) or 0) if len(p) > 1 else 0) for p in parts if p and p[0]]
            if parts:
                v = max(parts, key=lambda x: x[1])[0]
        if v.startswith("data:"):
            continue
        return urljoin(base, v)
    return None


def _num(v):
    try:
        return int(re.sub(r"\D", "", str(v)) or 0)
    except ValueError:
        return 0


def image_candidates(page, limit=12):
    base, title = page.url, (page.title_tag or "").lower()
    title_words = {w for w in re.findall(r"\w{3,}", title)}
    seen, scored = set(), []
    els = page.doc.xpath("//body//img | //body//source[@srcset] | //body//a[contains(@href,'.jpg') or contains(@href,'.jpeg') or contains(@href,'.png') or contains(@href,'.webp')]")
    for i, el in enumerate(els[:400]):
        src = urljoin(base, el.get("href")) if el.tag == "a" else _best_src(el, base)
        u = norm_image(src)
        if not u or u in seen or u.lower().endswith((".svg", ".gif")):
            continue
        seen.add(u)
        p = el.getparent()
        hay = " ".join(x for x in (el.get("class"), el.get("id"), el.get("alt"), p.get("class") if p is not None else "",
                                    p.get("id") if p is not None else "", u.rsplit("/", 1)[-1]) if x).lower()
        if any(b in hay for b in IMG_BAD):
            continue
        w, h = _num(el.get("width")), _num(el.get("height"))
        if (w and w < 120) or (h and h < 120):
            continue
        alt = (el.get("alt") or "").lower()
        score = 3 * sum(k in hay for k in IMG_GOOD) + 2 * len(title_words & set(re.findall(r"\w{3,}", alt))) + (2 if max(w, h) >= 400 else 0)
        score += 1.0 - i / max(len(els), 1)
        ctx = clean_ws(f"alt: {el.get('alt') or ''} [{(el.get('class') or '')[:60]}] {u.rsplit('/', 1)[-1][:60]}")
        scored.append((score, {"value": u, "context": ctx, "locator": locator_for(el)}))
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored[:limit]]


DESC_WORDS = ("description", "desc", "details", "product-info", "productinfo", "overview", "about", "beschreibung", "descripcion",
              "descrizione", "opis", "aciklama", "açıklama", "omschrijving", "beskrivning", "описание", "tab-content", "summary")


def description_candidates(page, limit=8):
    out, seen = [], set()
    els = page.doc.xpath("//body//*[self::div or self::section or self::article or self::p or self::span or self::td]")
    n = max(len(els), 1)
    scored = []
    for i, el in enumerate(els):
        if el.tag in ("script", "style") or len(el) > 40:
            continue
        txt = clean_ws(el.text_content())
        if not 60 <= len(txt) <= 6000:
            continue
        hay = " ".join(x for x in (el.get("class"), el.get("id")) if x).lower()
        named = sum(k in hay for k in DESC_WORDS)
        if not named and (el.tag != "p" or len(txt) < 120):
            continue
        key = txt[:120]
        if key in seen:
            continue
        seen.add(key)
        score = 4 * named + min(len(txt), 1500) / 500 + (1.0 - i / n)
        scored.append((score, {"value": txt[:1000], "context": f"[{hay[:50]}] {len(txt)} chars", "locator": locator_for(el)}))
    scored.sort(key=lambda x: -x[0])
    for _, c in scored:
        out.append(c)
        if len(out) >= limit:
            break
    return out


OLD_PRICE = re.compile(r"old|was|regular|compare|list|before|strike|crossed|rrp|uvp|msrp|antes|barr|eski|vorher|statt|"
                       r"original|retail|normal|prev|former|price--del|price-del", re.I)


def strike_prices(page, limit=8):
    """Prices shown as struck through (<del>, <s>, <strike>) or in elements named old/was/regular/compare/list price."""
    out, seen = [], set()
    els = page.doc.xpath("//body//del | //body//s | //body//strike | //body//*[@class or @id]")
    for el in els:
        if not isinstance(el.tag, str):
            continue
        named = el.tag in ("del", "s", "strike") or bool(OLD_PRICE.search((el.get("class") or "") + " " + (el.get("id") or "")))
        if not named:
            continue
        txt = clean_ws(el.text_content())
        if not txt or len(txt) > 60:
            continue
        v = _clean_value("price", txt)
        if not v or not isinstance(v, dict) or not v.get("value"):
            continue
        if v["value"] in seen:
            continue
        seen.add(v["value"])
        out.append({"value": v, "context": context_of(el) + " [struck/old price]", "locator": locator_for(el)})
        if len(out) >= limit:
            break
    return out
