# Ported from scrapedo-scrapers/rightmove-scraper/scrapePropertyDetails.py and
# scrapedo-scrapers/rightmove-scraper/scrapeListings.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching, pagination and CSV writing removed. Agent phone numbers are not extracted.

import json
import re

from ._util import make_soup

SOURCE = "scrapedo-scrapers/rightmove-scraper"
FETCH = {"params": {}}
AREA_UNIT = "sqft"


def _page_model(soup):
    for script in soup.find_all("script"):
        text = script.string or ""
        if "window.PAGE_MODEL" not in text:
            continue
        start = text.find("window.PAGE_MODEL = ") + len("window.PAGE_MODEL = ")
        depth = 0
        i = start
        while i < len(text):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            if depth == 0:
                break
            i += 1
        return json.loads(text[start: i + 1])
    return None


def parse_property(html, url):
    soup = make_soup(html)
    page_model = _page_model(soup)
    if not page_model:
        return None
    pd = page_model["propertyData"]
    price_info = pd.get("prices", {}) or {}
    address_info = pd.get("address", {}) or {}
    sqft = ""
    for s in pd.get("sizings", []) or []:
        if s.get("unit") == "sqft":
            sqft = s.get("minimumSize", "")
    return {
        "sku": str(pd.get("id", "")),
        "address": address_info.get("displayAddress", ""),
        "price": price_info.get("primaryPrice", ""),
        "currency": "GBP",
        "bedrooms": pd.get("bedrooms", ""),
        "bathrooms": pd.get("bathrooms", ""),
        "size_sqft": sqft,
    }


def parse_listings(html, url):
    soup = make_soup(html)
    items, seen = [], set()
    for card in soup.select("[data-testid^='propertyCard-']"):
        link_el = card.select_one("a[href*='properties']")
        if not link_el:
            continue
        prop_url = f"https://www.rightmove.co.uk{link_el['href']}"
        if prop_url in seen:
            continue
        seen.add(prop_url)
        address_el = card.select_one("address")
        price_el = card.select_one("[class*='Price']")
        price_text = price_el.get_text(strip=True) if price_el else ""
        price_text = re.sub(r"(FEATURED[A-Z\s\-]*|PREMIUM LISTING|Premium Listing|Guide Price|NEW HOME)", "", price_text).strip()
        # Not in the original (it has no image column): first photo, skipping SVG icons.
        img = next((i for i in card.select("img") if ".svg" not in (i.get("src") or "")), None)
        items.append({
            "name": address_el.get_text(strip=True) if address_el else None,
            "price": price_text,
            "url": prop_url.split("#")[0],
            "image": img.get("src") if img else None,
        })
    return {"items": items, "currency": "GBP"} if items else None


LABELERS = [
    (r"rightmove\.co\.uk/properties/\d+", "real_estate_listing", parse_property),
    (r"rightmove\.co\.uk/(?:property-for-sale|property-to-rent|new-homes-for-sale)/", "real_estate_search", parse_listings),
]
