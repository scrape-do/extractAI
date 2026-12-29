"""Fetch one example page per labeler through Scrape.do, cache it under
fixtures/, run label() on it and print the fields.

    python -m labelers.test_labelers            # fetch missing fixtures, then label
    python -m labelers.test_labelers --offline  # label cached fixtures only
    python -m labelers.test_labelers --refetch etsy_product walmart_category
    python -m pytest labelers/test_labelers.py  # offline: normalize unit tests + cached fixtures

The token (SCRAPE_DO_TOKEN) is read from the environment or the repo's .env
and never printed. Scrape.do parameters mirror the original scrapers.
"""

import json
import os
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from labelers import find_labeler, label, label_raw  # noqa: E402
from labelers import (amazon, autodoc, bestbuy, digikey, ebay, etsy, idealista,  # noqa: E402
                      redfin, rightmove, ticketmaster, walmart, wayfair, zillow)
from labelers.normalize import parse_area, parse_bool_stock, parse_int, parse_price  # noqa: E402

FIXTURES = HERE / "fixtures"
ENV_FILE = HERE.parent / ".env"  # the repo's own .env

RM_SEARCH = ("https://www.rightmove.co.uk/property-for-sale/find.html?searchLocation=Central+London"
             "&useLocationIdentifier=true&locationIdentifier=REGION%5E92824&sortType=2&channel=BUY"
             "&transactionType=BUY&index=0")
BESTBUY_CAT = ("https://www.bestbuy.com/site/searchpage.jsp?browsedCategory=pcmcat311200050005&cp=1"
               "&id=pcat17071&st=categoryid%24pcmcat311200050005")

# (case id, example URL from the scraper's README/code, fetch spec, fallback case)
# A fallback re-fetches the first item URL of a search fixture when the README's
# example listing has gone (delisted homes are routine).
CASES = [
    ("etsy_product", "https://www.etsy.com/listing/468670752/a-man-a-dog-the-original-original-wood", etsy.FETCH, None),
    ("etsy_category", "https://www.etsy.com/c/jewelry", etsy.FETCH, None),
    ("wayfair_product", "https://www.wayfair.com/decor-pillows/pdp/mercer41-dronfield-accent-mirror-w100133415.html", wayfair.FETCH, "wayfair_category"),
    ("wayfair_category", "https://www.wayfair.com/decor-pillows/sb0/full-length-mirrors-c1860918.html", wayfair.FETCH, None),
    ("walmart_product", "https://www.walmart.com/ip/17221971947", walmart.FETCH, "walmart_category"),
    ("walmart_category", "https://www.walmart.com/browse/food/shop-all-deli-sliced-meats-cheeses/976759_976789_5428795_9084734", walmart.FETCH_CATEGORY, None),
    ("amazon_product", "https://www.amazon.com/dp/B0BLRJ4R8F", amazon.FETCH, None),
    ("amazon_search", "https://www.amazon.com/s?k=laptop+stands&page=1", amazon.FETCH, None),
    ("rightmove_property", "https://www.rightmove.co.uk/properties/171185315", rightmove.FETCH, None),
    ("rightmove_search", RM_SEARCH, rightmove.FETCH, None),
    ("redfin_property", "https://www.redfin.com/TX/Austin/7646-Elkhorn-Mountain-Trl-78729/home/32851263", redfin.FETCH, "redfin_search"),
    ("redfin_search", "https://www.redfin.com/city/30749/NY/New-York/page-1", redfin.FETCH, None),
    ("idealista_listing", "https://www.idealista.com/inmueble/107795847/", idealista.FETCH, "idealista_search"),
    ("idealista_search", "https://www.idealista.com/venta-viviendas/madrid-madrid/", idealista.FETCH, None),
    ("autodoc_product", "https://www.autodoc.de/reifen/hankook-8808563543369-1029031", autodoc.FETCH, None),
    ("digikey_product", "https://www.digikey.com/en/products/detail/industrial-fiber-optics/GH4001/1855656", digikey.FETCH, None),
    ("digikey_category", "https://www.digikey.com/en/products/filter/fiber-optic-cables/471", digikey.FETCH, None),
    ("ebay_item", "https://www.ebay.com/itm/125575167955", ebay.FETCH, "ebay_search"),
    ("ebay_search", "https://www.ebay.com/sch/i.html?_nkw=mechanical+keyboard", ebay.FETCH_SEARCH, None),
    ("bestbuy_category", BESTBUY_CAT, bestbuy.FETCH, None),
    ("zillow_homedetails", "https://www.zillow.com/homedetails/8926-Silver-City-San-Antonio-TX-78254/124393863_zpid/", zillow.FETCH, None),
    ("ticketmaster_artist", "https://www.ticketmaster.com/post-malone-tickets/artist/2119390", ticketmaster.FETCH, None),
]


def read_token():
    if os.environ.get("SCRAPE_DO_TOKEN"):
        return os.environ["SCRAPE_DO_TOKEN"]
    for line in (ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else "").splitlines():
        line = line.strip()
        if line.startswith("SCRAPE_DO_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("SCRAPE_DO_TOKEN not found in .env")


def fetch(url, spec, token):
    import requests
    endpoint = spec.get("endpoint", "https://api.scrape.do/")
    params = {"token": token, "url": url, **spec.get("params", {})}
    headers = dict(spec.get("headers", {}))
    if spec.get("referer_self"):
        headers["sd-Referer"] = url
    api_url = endpoint + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    t0 = time.time()
    r = requests.get(api_url, headers=headers, timeout=240)
    meta = {"status": r.status_code, "seconds": round(time.time() - t0, 1), "bytes": len(r.content),
            "cost": r.headers.get("Scrape.do-Request-Cost"),
            "final_url": r.headers.get("Scrape.do-Resolved-Url")}
    return r.text, meta


def meta_path():
    return FIXTURES / "_meta.json"


def load_meta():
    try:
        return json.loads(meta_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_fixture(case_id, url, html, meta):
    FIXTURES.mkdir(exist_ok=True)
    (FIXTURES / f"{case_id}.html").write_text(html, encoding="utf-8", newline="\n")
    m = load_meta()
    m[case_id] = {"url": url, **meta}
    meta_path().write_text(json.dumps(m, indent=2), encoding="utf-8", newline="\n")


def fixture(case_id):
    p = FIXTURES / f"{case_id}.html"
    return p.read_text(encoding="utf-8") if p.exists() else None


def run(offline=False, refetch=()):
    token = None if offline else read_token()
    todo = [c for c in CASES if not offline and (c[0] in refetch or fixture(c[0]) is None)]
    if todo:
        print(f"Fetching {len(todo)} page(s) through Scrape.do ...")

        def job(case):
            cid, url, spec, _ = case
            try:
                html, meta = fetch(url, spec, token)
            except Exception as e:  # network errors only; never echo the request URL (holds the token)
                html, meta = "", {"status": None, "error": type(e).__name__}
            save_fixture(cid, url, html, meta)
            return cid, meta

        with ThreadPoolExecutor(max_workers=4) as ex:
            for cid, meta in ex.map(job, todo):
                print(f"  {cid}: HTTP {meta.get('status')} {meta.get('bytes', 0)} bytes {meta.get('seconds', '')}s")

    results = {}
    meta = load_meta()
    # Search pages first, so a delisted example page can fall back to their first item.
    for cid, url, spec, fallback in sorted(CASES, key=lambda c: c[3] is not None):
        html = fixture(cid)
        if html is None:
            results[cid] = None
            continue
        url_used = meta.get(cid, {}).get("url", url)
        out = label(html, url_used)
        # Delisted example page: retry once with the first item from the search fixture.
        if out is None and fallback and not offline and not meta.get(cid, {}).get("fallback_used"):
            search = results.get(fallback)
            first = next((it["url"] for it in (search or {}).get("fields", {}).get("items", []) if it.get("url")), None)
            if first and find_labeler(first) and find_labeler(first)[1] != find_labeler(url)[1]:
                first = None
            if first:
                print(f"  {cid}: example page gave no label; retrying with {first}")
                try:
                    html, m = fetch(first, spec, token)
                except Exception as e:  # never let a traceback echo the token-bearing URL
                    html, m = "", {"status": None, "error": type(e).__name__}
                save_fixture(cid, first, html, {**m, "fallback_used": True, "original_url": url})
                url_used = first
                out = label(html, first)
        results[cid] = out
    return results


def report(results):
    meta = load_meta()
    for cid, url, _, _ in CASES:
        m = meta.get(cid, {})
        print("=" * 100)
        print(f"{cid}  HTTP {m.get('status')}  {m.get('bytes')} bytes  url={m.get('url', url)}")
        out = results.get(cid)
        if out is None:
            raw = None
            html = fixture(cid)
            if html:
                try:
                    raw = label_raw(html, m.get("url", url))
                except Exception as e:
                    raw = f"parser raised {type(e).__name__}: {e}"
            print(f"  -> None (raw parser output: {str(raw)[:200]})")
            continue
        fields = dict(out["fields"])
        items = fields.pop("items", None)
        print(f"  site_type={out['site_type']}  source={out['source']}")
        print("  fields:", json.dumps(fields, ensure_ascii=False))
        if items is not None:
            filled = {k: sum(1 for it in items if it.get(k) is not None) for k in ("name", "url", "price", "image", "rating")}
            print(f"  items: {len(items)}  non-null per key: {filled}")
            for it in items[:2]:
                print("   ", json.dumps(it, ensure_ascii=False)[:300])


# ---------------- offline pytest checks ----------------

def test_normalize_prices():
    assert parse_price("$1,234.56") == (1234.56, "USD")
    assert parse_price("£450,000") == (450000.0, "GBP")
    assert parse_price("350.000 €") == (350000.0, "EUR")
    assert parse_price("1.234,56 €") == (1234.56, "EUR")
    assert parse_price("R$ 1.299,90") == (1299.90, "BRL")
    assert parse_price("CHF 12.50") == (12.5, "CHF")
    assert parse_price("₩12,000") == (12000.0, "KRW")
    assert parse_price("US $24.99") == (24.99, "USD")
    assert parse_price("N/A") == (None, None)


def test_normalize_misc():
    assert parse_int("3 hab.") == 3 and parse_int("3 beds") == 3 and parse_int("(1,234)") == 1234
    assert parse_bool_stock("https://schema.org/InStock") is True
    assert parse_bool_stock("Out of stock") is False
    assert parse_bool_stock("12,345 In Stock") is True
    assert parse_area("120 m²") == {"value": 120.0, "unit": "m2"}
    assert parse_area("1,450 sq ft") == {"value": 1450.0, "unit": "sqft"}


def test_cached_fixtures_do_not_crash():
    for cid, url, _, _ in CASES:
        html = fixture(cid)
        if html is None:
            continue
        out = label(html, load_meta().get(cid, {}).get("url", url))
        assert out is None or set(out) == {"site_type", "fields", "source"}


def test_routing():
    for cid, url, _, _ in CASES:
        assert find_labeler(url), cid


if __name__ == "__main__":
    args = sys.argv[1:]
    offline = "--offline" in args
    refetch = set(a for a in args if not a.startswith("--"))
    if "--refetch" in args and not refetch:
        refetch = {c[0] for c in CASES}
    report(run(offline=offline, refetch=refetch))
