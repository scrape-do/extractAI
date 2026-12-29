"""The site's own backend as a referee: public JSON endpoints built from the page URL (backend_probe/FINDINGS.md).

During a build: fingerprint the platform from the samples' HTML (free), build the platform's endpoint URL for 2-3
sample URLs, fetch them through the fetcher (Scrape.do plain, 1 credit each; replay mode reads the endpoint cache
only), and map the JSON to the page type's fields. The values referee the parser's checks (price, sku, stock ...).
Public, unauthenticated GETs only: no cookies, no tokens or keys found in pages. Mappers and recipes are ported from
backend_probe/probe.py (map_shopify_js, map_woo_store, map_usm).

  recipe = recipe_for(samples, page_type)  -> {"platform", "name", "template", ...} or None
  endpoint_url(recipe, url, html)          -> the endpoint URL for one page (None when the URL has no id)
  check(samples, page_type, s, urls)       -> {"platform", "recipe", "checked": [...], "values": {url: {field: v}}, ...}
"""
import html as htmllib
import re
import time
import urllib.parse as up

from . import fetcher

FINGERPRINTS = [
    ("shopify", r"cdn\.shopify\.com|Shopify\.theme"),
    ("union_street_media", r"usmre\.com|unionstreetmedia"),
    ("woocommerce", r"/wp-content/plugins/woocommerce|woocommerce-"),
    ("prestashop", r"var prestashop\s*=|prestashop\.com"),
    ("opencart", r"catalog/view/(?:theme|javascript)"),
    ("salesforce_cc", r"/on/demandware\.(?:static|store)"),
    ("insales", r"insales-shop\.ru|cdn\.insales"),
    ("nextjs", r'id="__NEXT_DATA__"'),
    ("magento", r"Magento_|mage/cookies"),
    ("bigcommerce", r"cdn\d*\.bigcommerce\.com"),
    ("wordpress", r"/wp-content/|/wp-json/"),
]
# fields where the endpoint is a trusted referee (formats of title/address/description differ from the page's)
REFEREE_FIELDS = {"ecommerce_product": ("price", "original_price", "currency", "in_stock", "sku", "brand"),
                  "real_estate_listing": ("price", "bedrooms", "bathrooms", "area")}
USM_STATUSES = "Active,Active Under Contract,Pending,Coming Soon,Closed"


def platform_of(html):
    for name, pat in FINGERPRINTS:
        if re.search(pat, html or "", re.I):
            return name
    return "custom"


# ---------------------------------------------------------------- helpers (as in backend_probe/probe.py)

def _text(s, n=None):
    if s is None:
        return None
    s = re.sub(r"<[^>]+>", " ", str(s))
    s = re.sub(r"\s+", " ", htmllib.unescape(s)).strip()
    return (s[:n] if n else s) or None


def _num(v):
    """'1.234,56' / '$450,000' / 1234 -> float (None when not a number)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d.,\-]", "", str(v))
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        s = s.replace(",", "") if len(parts[-1]) == 3 and len(parts) > 1 else s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _first(*vals):
    for v in vals:
        if v not in (None, "", [], {}):
            return v
    return None


def _dig(o, *path):
    for p in path:
        if isinstance(o, dict):
            o = o.get(p)
        elif isinstance(o, list) and isinstance(p, int) and len(o) > p:
            o = o[p]
        else:
            return None
    return o


# ---------------------------------------------------------------- mappers: endpoint JSON -> field values

def map_shopify_js(j, vid=None, currency=None):
    vs = j.get("variants") or []
    v = next((x for x in vs if str(x.get("id")) == str(vid)), None) if vid else None
    v = v or next((x for x in vs if x.get("available")), None) or (vs[0] if vs else {})
    price = v.get("price", j.get("price"))
    cap = v.get("compare_at_price") or j.get("compare_at_price")
    img = j.get("featured_image") or (j.get("images") or [None])[0]
    if img and img.startswith("//"):
        img = "https:" + img
    price = price / 100 if isinstance(price, (int, float)) else _num(price)
    cap = (cap / 100 if isinstance(cap, (int, float)) else _num(cap)) if cap else None
    return {"title": j.get("title"), "price": price, "original_price": cap if cap and price and cap > price else None,
            "currency": currency, "in_stock": v.get("available", j.get("available")), "brand": j.get("vendor"),
            "sku": v.get("sku") or None, "gtin": v.get("barcode") or None, "description": _text(j.get("description"), 300),
            "image": img, "_variants": len(vs)}


def map_woo_store(lst):
    if not lst:
        return {}
    p = lst[0] if isinstance(lst, list) else lst
    if not isinstance(p, dict):
        return {}
    pr = p.get("prices") or {}
    mu = int(pr.get("currency_minor_unit") or 0)

    def mon(x):
        return int(x) / (10 ** mu) if x not in (None, "") and str(x).lstrip("-").isdigit() else _num(x)
    price, reg = mon(pr.get("price")), mon(pr.get("regular_price"))
    rng = pr.get("price_range") or {}
    if rng and not price:
        price = mon(rng.get("min_amount"))
    brands = [b.get("name") for b in p.get("brands") or [] if isinstance(b, dict)]
    return {"title": _text(p.get("name")), "price": price, "original_price": reg if reg and price and reg > price else None,
            "currency": pr.get("currency_code"), "in_stock": p.get("is_in_stock"),
            "rating": _num(p.get("average_rating")) or None, "review_count": p.get("review_count") or None,
            "brand": _first(*brands) if brands else None, "sku": p.get("sku") or None,
            "description": _text(_first(p.get("short_description"), p.get("description")), 300),
            "image": _dig(p, "images", 0, "src"), "breadcrumbs": [c.get("name") for c in p.get("categories") or []] or None}


def map_usm(j):
    L = (j or {}).get("listings") or []
    if not L:
        return {}
    x = L[0]
    a = x.get("address") or {}
    baths = x.get("bathroomsTotalInteger")
    if x.get("bathroomsFull") is not None or x.get("bathroomsHalf"):
        baths = (x.get("bathroomsFull") or 0) + 0.5 * (x.get("bathroomsHalf") or 0) if baths is None else baths
    area = _num(x.get("buildingAreaTotal"))
    return {"title": ", ".join(y for y in [a.get("display"), " ".join(z for z in [a.get("city"), a.get("stateOrProvince")] if z)] if y),
            "price": _num(x.get("listPrice")), "currency": "USD" if x.get("listPrice") not in (None, "") else None,
            "bedrooms": x.get("bedroomsTotal"), "bathrooms": baths, "area": {"value": area, "unit": "sqft"} if area else None,
            "address": a.get("display"), "description": _text(x.get("publicRemarks"), 300), "image": x.get("thumbnail")}


# ---------------------------------------------------------------- recipes: page URL -> endpoint URL

def _shopify_url(url, html, market=None):
    s = up.urlsplit(url)
    m = re.search(r"/products/([^/?#]+)", s.path)
    if not m:
        return None, {}
    pre = s.path[:m.start()]  # keeps a locale prefix like /en
    # Shopify Markets: price and currency follow the requester's country; pin the market the page was served in
    # (or, without a page, the market stored with the recipe)
    cc = re.search(r'Shopify\.country\s*=\s*"([A-Z]{2})"', html or "")
    cur = re.search(r'Shopify\.currency\s*=\s*\{"active":"([A-Z]{3})"', html or "")
    cc = cc.group(1) if cc else (market or {}).get("country")
    cur = cur.group(1) if cur else (market or {}).get("currency")
    vid = (up.parse_qs(s.query).get("variant") or [None])[0]
    q = f"?country={cc}" if cc else ""
    return f"{s.scheme}://{s.netloc}{pre}/products/{m.group(1)}.js{q}", {"vid": vid, "currency": cur, "country": cc}


def _woo_url(url, html, market=None):
    s = up.urlsplit(url)
    segs = [p for p in s.path.split("/") if p]
    if not segs:
        return None, {}
    return f"{s.scheme}://{s.netloc}/wp-json/wc/store/v1/products?slug={up.quote(segs[-1])}", {}


def _usm_url(url, html, market=None):
    s = up.urlsplit(url)
    m = re.search(r"/listing/([^/]+)/", s.path)
    if not m:
        return None, {}
    return (f"{s.scheme}://{s.netloc}/api/listings/?listingId={up.quote(m.group(1))}&standardStatus={up.quote(USM_STATUSES)}", {})


RECIPES = {
    "shopify": {"name": "shopify_product_js", "page_type": "ecommerce_product",
                "template": "{origin}/products/{handle}.js?country={market}", "build": _shopify_url,
                "map": lambda j, ctx: map_shopify_js(j, ctx.get("vid"), ctx.get("currency"))},
    "woocommerce": {"name": "woo_store_api", "page_type": "ecommerce_product",
                    "template": "{origin}/wp-json/wc/store/v1/products?slug={slug}", "build": _woo_url,
                    "map": lambda j, ctx: map_woo_store(j)},
    "union_street_media": {"name": "usm_api_listings_by_id", "page_type": "real_estate_listing",
                           "template": "{origin}/api/listings/?listingId={listing_id}&standardStatus=" + USM_STATUSES,
                           "build": _usm_url, "map": lambda j, ctx: map_usm(j)},
}


def recipe_for(samples, page_type):
    """The platform (majority over the samples' HTML) and its recipe when one exists for the page type."""
    votes = {}
    for smp in samples[:12]:
        p = platform_of(smp.get("html") or "")
        votes[p] = votes.get(p, 0) + 1
    platform = max(votes, key=votes.get) if votes else "custom"
    r = RECIPES.get(platform)
    if r and r["page_type"] == page_type:
        return platform, r
    return platform, None


def _clean(values):
    return {k: v for k, v in (values or {}).items() if not k.startswith("_") and v not in (None, "", [], {})}


def check(samples, page_type, s, urls=None, log=None):
    """Fetch the endpoint for up to 3 sample pages (urls first) and map it. Never raises.
    -> {"platform", "recipe": {name, template}|None, "checked": [{url, endpoint, status, ok, source, cost, fields}],
        "values": {page url: {field: value}}, "credits", "requests", "mode", "note"}"""
    log = log or (lambda *a, **k: None)
    platform, rec = recipe_for(samples, page_type)
    out = {"platform": platform, "recipe": None, "checked": [], "values": {}, "credits": 0, "requests": 0,
           "mode": s.get("BACKEND_CHECK", "auto"), "note": ""}
    if s.get("BACKEND_CHECK") == "off":
        out["note"] = "backend check off"
        return out
    if not rec:
        out["note"] = f"no endpoint recipe for platform {platform}"
        return out
    out["recipe"] = {"name": rec["name"], "template": rec["template"]}
    live = s.get("BACKEND_CHECK") == "live" or (s.get("BACKEND_CHECK") == "auto" and s.get("MODE") != "replay")
    by_url = {x["url"]: x for x in samples}
    order = [u for u in (urls or []) if u in by_url] + [x["url"] for x in samples if x["url"] not in (urls or [])]
    budget = int(s.get("BACKEND_MAX_REQUESTS", 6))
    for u in order:
        if len([c for c in out["checked"] if c["ok"]]) >= 3 or out["requests"] >= budget:
            break
        ep, ctx = rec["build"](u, by_url[u].get("html") or "")
        if not ep:
            continue
        t0 = time.time()
        r = fetcher.fetch_endpoint(ep, live=live)
        out["requests"] += 1 if r.get("source") == "live" else 0
        out["credits"] += r.get("cost", 0)
        vals = {}
        if r.get("json") is not None:
            try:
                vals = _clean(rec["map"](r["json"], ctx))
            except Exception as e:  # an unexpected JSON shape: no values
                r["error"] = f"map: {type(e).__name__}"
        ok = len(vals) >= 3
        out["checked"].append({"url": u, "endpoint": ep, "status": r.get("status"), "source": r.get("source"),
                               "cost": r.get("cost", 0), "ok": ok, "fields": sorted(vals), "error": r.get("error"),
                               "ms": int((time.time() - t0) * 1000), "country": ctx.get("country"),
                               "currency": ctx.get("currency")})
        if ok:
            out["values"][u] = vals
        log("backend.fetched", url=u, ok=ok, status=r.get("status"), source=r.get("source"))
        if not live and r.get("source") == "miss" and not out["values"]:
            out["note"] = "replay mode: endpoint not in the cache (record mode fetches it)"
    return out


def market_of(checked):
    """The market most of the checked pages were served in (Shopify country + currency), stored with the recipe."""
    votes = {}
    for c in checked or []:
        if c.get("ok") and c.get("country"):
            m = (c["country"], c.get("currency"))
            votes[m] = votes.get(m, 0) + 1
    if not votes:
        return None
    cc, cur = max(votes, key=votes.get)
    return {"country": cc, "currency": cur}


def fetch_values(ep, url, live=True):
    """ENDPOINT_FIRST: one page's field values from a stored, validated recipe (no page HTML). None on any failure."""
    rec = RECIPES.get(ep.get("platform"))
    if not rec:
        return None
    u, ctx = rec["build"](url, "", ep.get("market"))
    if not u:
        return None
    r = fetcher.fetch_endpoint(u, live=live)
    if r.get("json") is None:
        return None
    try:
        vals = _clean(rec["map"](r["json"], ctx))
    except Exception:
        return None
    return vals or None
