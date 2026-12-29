# Ported from scrapedo-scrapers/redfin-scraper/scrapePropertyDetails.py and
# scrapedo-scrapers/redfin-scraper/scrapeSearchResults.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching, pagination and CSV writing removed. Agent/broker personal info is not extracted
# (the original comments it out too).

from ._util import make_soup, safe

SOURCE = "scrapedo-scrapers/redfin-scraper"
FETCH = {"params": {}}
AREA_UNIT = "sqft"


def parse_property(html, url):
    soup = make_soup(html)
    out = {}
    out["full_address"] = safe(lambda: soup.find("h1", class_="full-address addressBannerRevamp street-address")
                                  .get_text(" ", strip=True).replace(" ,", ","))
    out["price"] = safe(lambda: soup.find("div", class_="statsValue price").get_text(strip=True))
    out["sku"] = safe(lambda: url.split("/home/")[1].strip("/"))
    out["square_feet"] = safe(lambda: soup.find("span", class_="statsValue").get_text(strip=True) + " sq ft")
    if not out["full_address"] and not out["price"]:
        return None
    return out


def parse_search(html, url):
    soup = make_soup(html)
    items = []
    for card in soup.find_all("div", class_="bp-Homecard"):
        price_elem = card.find("span", class_="bp-Homecard__Price--value")
        address_elem = card.find("a", class_="bp-Homecard__Address")
        if not price_elem or not address_elem:
            continue
        img_elem = card.find("img", class_="bp-Homecard__Photo--image")
        items.append({
            "name": address_elem.get_text(strip=True),
            "price": price_elem.get_text(strip=True),
            "url": "https://www.redfin.com" + address_elem.get("href", ""),
            "image": img_elem.get("src", "") if img_elem else None,
        })
    return {"items": items} if items else None


LABELERS = [
    (r"redfin\.com/.*/home/\d+", "real_estate_listing", parse_property),
    (r"redfin\.com/(?:city|zipcode|neighborhood|county|school)/", "real_estate_search", parse_search),
]
