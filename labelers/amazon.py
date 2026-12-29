# Ported from amazon-scraper/python/singleProduct.py and
# amazon-scraper/python/searchResults.py
# (c) 2025 Scrape.do, MIT License (amazon-scraper/LICENSE).
# Fetching (Scrape.do Amazon plugin), pagination and CSV writing removed.

import re

from ._util import make_soup, safe

SOURCE = "amazon-scraper/python"
FETCH = {"endpoint": "https://api.scrape.do/plugin/amazon/",
         "params": {"geocode": "us", "zipcode": "10001", "output": "html"}}


def parse_product(html, url):
    soup = make_soup(html)
    name = safe(lambda: soup.find(id="productTitle").text.strip())
    if not name:
        return None
    out = {"name": name}
    if soup.find("div", id="outOfStockBuyBox_feature_div"):
        out["stock"] = "Out of Stock"
    else:
        whole = soup.find(class_="a-price-whole")
        fraction = soup.find(class_="a-price-fraction")
        if whole and fraction:
            out["price"] = f"${whole.text}{fraction.text}"
    rating_elem = soup.find(class_="AverageCustomerReviews")
    out["rating"] = rating_elem.text.strip().split(" out of")[0] if rating_elem else None
    m = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", url)
    out["sku"] = m.group(1) if m else None
    return out


def parse_search(html, url):
    soup = make_soup(html)
    items = []
    for product in soup.find_all("div", {"class": "s-result-item"}):
        try:
            name = product.select_one("h2 span").text
            try:
                price = str(product.select("span.a-price")).split('a-offscreen">')[1].split("</span>")[0]
            except Exception:
                price = None
            link = product.select_one(".a-link-normal").get("href")
            image = product.select_one("img").get("src")
            if link and link.startswith("/"):
                link = "https://www.amazon.com" + link
            if name:
                items.append({"name": name, "price": price, "url": link, "image": image})
        except Exception:
            continue
    return {"items": items} if items else None


LABELERS = [
    (r"amazon\.[a-z.]+/(?:.*/)?(?:dp|gp/product)/[A-Z0-9]{10}", "ecommerce_product", parse_product),
    (r"amazon\.[a-z.]+/s\?", "ecommerce_listing", parse_search),
]
