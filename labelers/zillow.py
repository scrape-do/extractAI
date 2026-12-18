# Ported from scrapedo-scrapers/zillow-scraper/scrapeListingData.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching removed.

import re

from ._util import make_soup, safe

SOURCE = "scrapedo-scrapers/zillow-scraper"
FETCH = {"params": {"super": "true"}}


def parse_homedetails(html, url):
    soup = make_soup(html)
    html_text = soup.get_text()
    out = {}
    out["price"] = safe(lambda: soup.find("span", {"data-testid": "price"}).get_text().strip())
    m = re.search(r"(\d+\s+[^,]+),\s*([^,]+),\s*(\w{2})\s+\d{5}", html_text)
    if m:
        out["address"] = m.group(0).strip()
    m = re.search(r"/(\d+)_zpid", url)
    out["sku"] = m.group(1) if m else None
    if not out["price"] and not out.get("address"):
        return None
    return out


LABELERS = [
    (r"zillow\.com/homedetails/", "real_estate_listing", parse_homedetails),
]
