# Ported from scrapedo-scrapers/ebay-scraper/basicListing.py and
# scrapedo-scrapers/ebay-scraper/searchResults.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching, pagination and CSV writing removed.

import re

from ._util import make_soup, safe

SOURCE = "scrapedo-scrapers/ebay-scraper"
FETCH = {"params": {"geocode": "us", "super": "true"}}
FETCH_SEARCH = {"params": {"geocode": "us", "super": "true", "render": "true"}}


def parse_item(html, url):
    soup = make_soup(html)
    out = {}
    out["title"] = safe(lambda: soup.find("h1", class_="x-item-title__mainTitle").get_text(strip=True))
    out["price"] = safe(lambda: soup.find("div", class_="x-price-primary").get_text(strip=True))
    m = re.search(r"/itm/(?:[^/]+/)?(\d+)", url)
    out["sku"] = m.group(1) if m else None
    if not out["title"] and not out["price"]:
        return None
    return out


def parse_search(html, url):
    soup = make_soup(html)
    if soup.select("li.s-card"):
        items, layout = soup.select("li.s-card"), "s-card"
    elif soup.select("li.s-item"):
        items, layout = soup.select("li.s-item"), "s-item"
    else:
        return None
    out = []
    for item in items:
        title = safe(lambda: item.select_one(".s-card__title" if layout == "s-card" else ".s-item__title").get_text(strip=True))
        price_spans = item.select(".s-card__price" if layout == "s-card" else ".s-item__price")
        price = price_spans[0].get_text(strip=True) if price_spans else None
        image_url = safe(lambda: item.select_one(".s-card__image" if layout == "s-card" else ".s-item__image-img")["src"])
        link = safe(lambda: item.select_one("a.su-link" if layout == "s-card" else "a.s-item__link")["href"])
        if title == "Shop on eBay":  # eBay's template placeholder card, not a listing
            continue
        out.append({"name": title, "price": price, "image": image_url,
                    "url": link.split("?")[0] if link else None})
    return {"items": out} if out else None


LABELERS = [
    (r"ebay\.[a-z.]+/itm/", "ecommerce_product", parse_item),
    (r"ebay\.[a-z.]+/(?:sch|b)/", "ecommerce_listing", parse_search),
]
