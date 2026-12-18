# Ported from scrapedo-scrapers/walmart-scraper/singleProductScraper.py and
# scrapedo-scrapers/walmart-scraper/categoryScraper.py (parse_products reused as-is)
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching (Scrape.do Walmart store plugin), pagination and CSV writing removed.

import re

from bs4 import BeautifulSoup

from ._util import make_soup, safe

SOURCE = "scrapedo-scrapers/walmart-scraper"
FETCH = {"endpoint": "https://api.scrape.do/plugin/walmart/store",
         "params": {"zipcode": "07094", "storeid": "3520", "super": "true", "geoCode": "us", "render": "true"}}
FETCH_CATEGORY = {"endpoint": "https://api.scrape.do/plugin/walmart/store",
                  "params": {"zipcode": "07094", "storeid": "3520", "super": "true", "geoCode": "us",
                             "extraHeaders": "true", "render": "true", "customWait": "5000",
                             "blockResources": "false"},
                  "headers": {"sd-User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                               "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"},
                  "referer_self": True}


def parse_product(html, url):
    soup = make_soup(html)
    out = {}
    out["name"] = safe(lambda: soup.find("h1", {"itemprop": "name"}).get_text(strip=True))
    brand_tag = soup.find("a", {"class": "prod-brandName"}) or soup.find("a", {"data-seo-id": "brand-name"})
    out["brand"] = brand_tag.get_text(strip=True) if brand_tag else None
    price_tag = soup.find("span", {"data-seo-id": "hero-price"})
    if price_tag:
        price = price_tag.get_text(strip=True)
        if "Now" in price:
            price = "$" + price.split("$")[1]
        out["price"] = price
    if out["brand"]:
        m = re.match(r"Visit the (.+?) Store$", out["brand"])
        out["brand"] = m.group(1) if m else out["brand"]
    # Stock: the original reads a missing add-to-cart button as "Out of stock". That
    # turns selector drift into a false negative, so a label is only emitted when found.
    stock = soup.find("button", {"data-dca-name": "ItemBuyBoxAddToCartButton"})
    if stock:
        out["stock"] = "In stock"
    return out


# Verbatim from categoryScraper.py (including its select_one quirks).
def parse_products(html):
    soup = BeautifulSoup(html, "html.parser")
    products = []

    for tile in soup.select("[data-dca-name='ui_product_tile:vertical_index']"):
        product = {}

        # Name
        name_tag = tile.select_one("span", {"data-automation-id": "product-title"}).get_text(strip=True)
        product["Name"] = name_tag.split("$")[0] if "$" in name_tag else name_tag

        # Link
        link_tag = tile.select_one("a", href=True)
        if link_tag:
            href = link_tag["href"]
            if href.startswith("/"):
                href = "https://www.walmart.com" + href
            product["Link"] = href
        else:
            product["Link"] = ""

        # Image
        img_tag = tile.select_one("img", {"data-testid": "productTileImage"})
        product["Image"] = img_tag["src"] if img_tag and img_tag.has_attr("src") else ""

        # Price
        price_tag = tile.find("div", {"data-automation-id": "product-price"})
        price_section = price_tag.find("span", {"class": "w_iUH7"}) if price_tag else None
        product["Price"] = "$" + price_section.get_text(strip=True).split("$")[1].split(" ")[0] if price_section else ""

        # Reviews & rating
        review_count_tag = tile.select_one('span[data-testid="product-reviews"]')
        product["ReviewCount"] = review_count_tag.get("data-value") if review_count_tag else None

        product["Rating"] = ""
        if review_count_tag:
            next_span = review_count_tag.find_next_sibling("span")
            if next_span:
                product["Rating"] = next_span.get_text(strip=True).split(" ")[0]

        products.append(product)

    return products


def parse_category(html, url):
    items = parse_products(html)
    return {"items": items} if items else None


LABELERS = [
    (r"walmart\.com/ip/", "ecommerce_product", parse_product),
    (r"walmart\.com/(?:browse|search|cp|shop)(?:/|\?)", "ecommerce_listing", parse_category),
]
