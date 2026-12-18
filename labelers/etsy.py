# Ported from scrapedo-scrapers/etsy-scraper/singleProduct.py and
# scrapedo-scrapers/etsy-scraper/categoryScraping.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching, pagination and CSV writing removed.

import json
import re

from ._util import make_soup

SOURCE = "scrapedo-scrapers/etsy-scraper"
FETCH = {"params": {"geoCode": "us", "super": "true", "extraHeaders": "true"},
         "headers": {"sd-x-detected-locale": "USD|en-US|US"}}


def parse_product(html, url):
    soup = make_soup(html)
    product = {"url": url}
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string)
            objs = data if isinstance(data, list) else [data]
            for obj in objs:
                product_type = obj.get("@type")
                if product_type == "Product" or (isinstance(product_type, list) and "Product" in product_type):
                    product["name"] = obj.get("name")
                    brand = obj.get("brand")
                    if isinstance(brand, dict):
                        product["shop"] = brand.get("name")
                    elif isinstance(brand, str):
                        product["shop"] = brand
                    offers = obj.get("offers")
                    if isinstance(offers, list):
                        offers = offers[0] if offers else {}
                    price = (offers or {}).get("price") or (offers or {}).get("lowPrice")
                    product["price"] = float(price) if price else None
                    product["currency"] = (offers or {}).get("priceCurrency")
                    avail = (offers or {}).get("availability") or ""
                    if "/" in avail:
                        product["availability"] = avail.split("/")[-1]
                    elif avail:
                        product["availability"] = avail
                    agg = obj.get("aggregateRating") or {}
                    product["rating"] = agg.get("ratingValue")
                    product["review_count"] = agg.get("reviewCount")
                    m = re.search(r"/listing/(\d+)", url)
                    product["sku"] = m.group(1) if m else None
                    return product
        except Exception:
            continue
    return None


def parse_category(html, url):
    soup = make_soup(html)
    items, seen = [], set()
    currency = None
    for a_tag in soup.select('a[href*="/listing/"]'):
        try:
            link = a_tag.get("href") or ""
            if link.startswith("/"):
                link = "https://www.etsy.com" + link
            listing_match = re.search(r"/listing/(\d+)", link)
            listing_id = listing_match.group(1) if listing_match else None
            if not listing_id or listing_id in seen:
                continue
            seen.add(listing_id)

            card = a_tag
            for _ in range(3):
                if card.parent:
                    card = card.parent
            text = card.get_text(" ", strip=True)

            name = a_tag.get("title") or a_tag.get_text(" ", strip=True) or None

            image_url = None
            img = card.select_one("img")
            if img:
                image_url = img.get("src") or img.get("data-src") or img.get("data-srcset")
                if image_url and " " in image_url and "http" in image_url:
                    image_url = [p for p in image_url.split() if p.startswith("http")][0]

            current_price = None
            currency_elem = card.select_one("span.currency-symbol")
            if currency_elem and not currency:
                currency = currency_elem.get_text(strip=True)
            price_elem = card.select_one("p.wt-text-title-01.lc-price span.currency-value")
            if price_elem:
                price_text = price_elem.get_text().replace("$", "").replace(",", "").strip()
                current_price = float(price_text) if price_text else None

            rating = None
            aria_elem = card.select_one('[aria-label*="out of 5"]')
            if aria_elem:
                rating_match = re.search(r"([\d.]+)\s*out of 5", aria_elem.get("aria-label", ""))
                if rating_match:
                    rating = float(rating_match.group(1))

            items.append({"name": name, "url": link.split("?")[0], "price": current_price,
                          "image": image_url, "rating": rating})
        except Exception:
            continue
    if not items:
        return None
    return {"items": items, "currency": currency}


LABELERS = [
    (r"etsy\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?listing/\d+", "ecommerce_product", parse_product),
    (r"etsy\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?(?:c|search|market)(?:/|\?)", "ecommerce_listing", parse_category),
]
