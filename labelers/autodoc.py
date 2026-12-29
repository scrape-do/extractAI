# Ported from scrapedo-scrapers/AUTODOC-scraper/scrapeProducts.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching and CSV writing removed.

from ._util import is_type, ld_json_objects, make_soup

SOURCE = "scrapedo-scrapers/AUTODOC-scraper"
FETCH = {"params": {"super": "true"}}


def parse_product(html, url):
    soup = make_soup(html)
    # Original: first application/ld+json whose @type == "Product".
    data = next((o for o in ld_json_objects(soup) if is_type(o, "Product")), None)
    if not data:
        return None
    offers = data.get("offers", {}) or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    brand = data.get("brand", {})
    return {
        "name": data.get("name"),
        "sku": data.get("sku") or data.get("mpn"),
        "brand": brand.get("name") if isinstance(brand, dict) else brand,
        "price": offers.get("price"),
        "currency": offers.get("priceCurrency", "EUR"),
        "availability": offers.get("availability"),
        "rating": (data.get("aggregateRating") or {}).get("ratingValue"),
        "review_count": (data.get("aggregateRating") or {}).get("reviewCount"),
    }


LABELERS = [
    (r"autodoc\.[a-z.]+/[^?#]*-\d+/?(?:[?#]|$)", "ecommerce_product", parse_product),
]
