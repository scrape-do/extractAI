# Ported from scrapedo-scrapers/bestbuy-scraper/bestBuyScrapeDoScraper.py
# (the BeautifulSoup version, not the Selenium one)
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching (render + playWithBrowser scroll), retries, pagination and CSV writing removed.

import json

from ._util import make_soup

SOURCE = "scrapedo-scrapers/bestbuy-scraper"

PLAY_WITH_BROWSER = [
    {"action": "WaitSelector", "timeout": 30000, "waitSelector": "[data-testid='price-block-customer-price']"},
    {"action": "Execute", "execute": (
        "(async()=>{let h=document.body.scrollHeight,step=400,pos=0;"
        "while(pos<h){window.scrollTo(0,pos);pos+=step;await new Promise(r=>setTimeout(r,500));"
        "h=document.body.scrollHeight;}window.scrollTo(0,h);})();")},
    {"action": "Wait", "timeout": 3000},
    {"action": "Execute", "execute": (
        "(async()=>{for(let i=0;i<20;i++){if(!document.querySelector('.skeleton-product-grid-view'))break;"
        "await new Promise(r=>setTimeout(r,500));}})();")},
    {"action": "Wait", "timeout": 1000},
]
FETCH = {"params": {"super": "true", "render": "true", "playWithBrowser": json.dumps(PLAY_WITH_BROWSER),
                    "blockResources": "false", "setCookies": "locDestZip=04785; locStoreId=463",
                    "geoCode": "us", "waitUntil": "load", "timeout": "120000"}}


def parse_category(html, url):
    soup = make_soup(html)
    products = []
    for item in soup.select("li.product-list-item"):
        if item.select_one(".skeleton-product-grid-view"):
            continue
        brand = product_title = None
        title_tag = item.select_one(".product-title")
        if title_tag:
            brand_span = title_tag.find("span", class_="first-title")
            if brand_span:
                brand = brand_span.get_text(strip=True)
            full_title = title_tag.get("title") or title_tag.get_text(strip=True)
            # Keep the full title (brand included) as the item name.
            product_title = full_title
        img = item.select_one('img[data-testid="product-image"]') or item.select_one("div.product-image img")
        price_el = item.select_one('[data-testid="price-block-customer-price"] span')
        rating_el = item.select_one(".c-ratings-reviews p.visually-hidden")
        product_url = None
        link = item.select_one("a.product-list-item-link")
        if link:
            href = link.get("href", "")
            product_url = "https://www.bestbuy.com" + href if href.startswith("/") else href
        if not product_title:  # lazy-render placeholder tile (the original retries until >=18 are filled)
            continue
        products.append({
            "name": product_title,
            "image": img.get("src") if img else None,
            "price": price_el.get_text(strip=True) if price_el else None,
            "rating": rating_el.get_text(strip=True) if rating_el else None,
            "url": product_url,
        })
    return {"items": products} if products else None


LABELERS = [
    (r"bestbuy\.com/site/(?:searchpage\.jsp|[^?#]+/pcmcat\d+\.c|[^?#]+\.c\?)", "ecommerce_listing", parse_category),
]
