# Ported from scrapedo-scrapers/wayfair-scraper/singleScraper.py and
# scrapedo-scrapers/wayfair-scraper/categoryScraper.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching, pagination and JSON writing removed.

from ._util import make_soup, safe

SOURCE = "scrapedo-scrapers/wayfair-scraper"
FETCH = {"params": {"super": "true", "render": "true"}}


def parse_product(html, url):
    soup = make_soup(html)
    out = {}
    out["product_name"] = safe(lambda: soup.find("h1").get_text(strip=True))
    out["sku"] = safe(lambda: soup.find(attrs={"data-test-id": "breadcrumbs-crumb-1"})
                      .get_text(strip=True).replace("SKU:", "").strip())
    out["seller_name"] = safe(lambda: soup.find(attrs={"data-rtl-id": "listingManufacturerName"})
                              .get_text(strip=True).replace("By", "").strip())
    out["price"] = safe(lambda: soup.find(attrs={"data-test-id": "PriceDisplay"}).get_text(strip=True))
    out["currency"] = "USD" if out["price"] else None
    prev = soup.find(attrs={"data-test-id": "StandardPricingPrice-PREVIOUS"})
    if prev:
        out["original_price"] = safe(lambda: prev.find(attrs={"data-test-id": "PriceDisplay"}).get_text(strip=True))
    out["review_rating"] = safe(lambda: soup.find(attrs={"data-rtl-id": "reviewsHeaderReviewsAverage"}).get_text(strip=True))
    out["review_count"] = safe(lambda: soup.find(attrs={"data-rtl-id": "reviewsHeaderReviewsLink"}).get_text(strip=True).split()[0])
    return out


def parse_category(html, url):
    soup = make_soup(html)
    items, seen = [], set()
    for card in soup.find_all(attrs={"data-test-id": "ListingCard"}):
        name_elem = card.find(attrs={"data-name-id": "ListingCardName"})
        if not name_elem:
            continue
        price_elem = card.find(attrs={"data-test-id": "PriceDisplay"})
        img_elem = card.find(attrs={"data-test-id": "ListingCard-ListingCardImageCarousel-LeadImage"})
        product_link = None
        for link in card.find_all("a"):
            href = link.get("href", "")
            if "/pdp/" in href:
                product_link = "https://www.wayfair.com" + href.split("?")[0] if href.startswith("/") else href.split("?")[0]
                break
        review_rating = None
        review_label = card.find(attrs={"data-name-id": "ListingCardReviewStars-a11yLabel"})
        if review_label:
            label_text = review_label.get_text(strip=True)
            if "Rated " in label_text and " out of" in label_text:
                review_rating = label_text.split("Rated ")[1].split(" out of")[0]
        if product_link and product_link not in seen:
            seen.add(product_link)
            items.append({
                "name": name_elem.get_text(strip=True),
                "price": price_elem.get_text(strip=True) if price_elem else None,
                "image": img_elem.get("src") if img_elem else None,
                "url": product_link,
                "rating": review_rating,
            })
    return {"items": items} if items else None


LABELERS = [
    (r"wayfair\.[a-z.]+/.*/pdp/", "ecommerce_product", parse_product),
    (r"wayfair\.[a-z.]+/.*(?:/sb\d/|-c\d+\.html|/keyword\.php)", "ecommerce_listing", parse_category),
]
