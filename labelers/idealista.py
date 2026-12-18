# Ported from scrapedo-scrapers/idealista-scraper/listingData.py and
# scrapedo-scrapers/idealista-scraper/regionSearch.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching, pagination and CSV writing removed. phoneNumbers.py is deliberately not ported;
# the advertiser name is not extracted either.

from ._util import make_soup, safe

SOURCE = "scrapedo-scrapers/idealista-scraper"
FETCH = {"params": {"geoCode": "es", "render": "true", "super": "true"}}
AREA_UNIT = "m2"


def parse_listing(html, url):
    soup = make_soup(html)
    out = {}
    out["title"] = safe(lambda: soup.find("span", class_="main-info__title-main").text.strip())
    out["price"] = safe(lambda: soup.find("span", class_="info-data-price").text.strip())
    info_features = soup.find("div", class_="info-features")
    if info_features:
        feature_spans = info_features.find_all("span", recursive=False)
        out["square_size"] = feature_spans[0].text.strip() if len(feature_spans) > 0 else None
        out["bedroom_count"] = feature_spans[1].text.strip() if len(feature_spans) > 1 else None
    full_address = None
    ubicacion_h2 = soup.find("h2", class_="ide-box-detail-h2", string="Ubicación")
    if ubicacion_h2:
        ul_element = ubicacion_h2.find_next("ul")
        if ul_element:
            parts = [li.text.strip() for li in ul_element.find_all("li", class_="header-map-list")]
            full_address = ", ".join(parts) or None
    if not full_address:
        # The original also reads the title-minor "neighborhood, city" line.
        full_address = safe(lambda: soup.find("span", class_="main-info__title-minor").text.strip())
    out["address"] = full_address
    if not out["title"] and not out["price"]:
        return None
    return out


def parse_search(html, url):
    soup = make_soup(html)
    items = []
    for listing in soup.find_all("article", class_="item"):
        price_element = listing.find("span", class_="item-price")
        title_element = listing.find("a", class_="item-link")
        if not title_element:
            continue
        img = listing.find("img")
        items.append({
            "name": title_element.text.strip(),
            "price": price_element.text.strip() if price_element else None,
            "url": "https://www.idealista.com" + title_element.get("href", ""),
            "image": img.get("src") if img else None,
        })
    return {"items": items, "currency": "EUR"} if items else None


LABELERS = [
    (r"idealista\.(?:com|pt|it)/(?:en/)?(?:inmueble|imovel|immobile)/\d+", "real_estate_listing", parse_listing),
    (r"idealista\.(?:com|pt|it)/(?:en/)?(?:venta|alquiler|comprar|arrendar|vendita|affitto)-", "real_estate_search", parse_search),
]
