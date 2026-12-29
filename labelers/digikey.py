# Ported from scrapedo-scrapers/digikey-scraper/scrapeDigikeyProduct.py and
# scrapedo-scrapers/digikey-scraper/scrapeDigikeyCategory.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching, LZ-String pagination cursor and JSON/CSV writing removed.

import re
import urllib.parse

from ._util import make_soup

SOURCE = "scrapedo-scrapers/digikey-scraper"
FETCH = {"params": {"super": "true"}}


def get_text(el, prefix=""):
    if not el:
        return ""
    text = el.get_text(" ", strip=True)
    return text.removeprefix(prefix).strip() if prefix else text


def parse_product(html, url):
    soup = make_soup(html)
    mpn = get_text(soup.select_one('[data-testid="mfr-number"]'))
    manufacturer = get_text(soup.select_one('[data-testid="overview-manufacturer"]'), "Manufacturer")
    qty_available = get_text(soup.select_one('[data-testid="title-messages"]'), "In-Stock:")
    pricing_tiers = []
    for tr in soup.select('[data-testid="pricing-table-container"] tr'):
        cells = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
        # Original skips the header by cells[0] == "Quantity"; cut-to-length parts now head it
        # "Length", so also skip any row whose first cell is not a number.
        if len(cells) < 3 or cells[0].lower() == "quantity" or not cells[0].replace(",", "").isdigit():
            continue
        pricing_tiers.append({"break_qty": cells[0], "unit_price": cells[1], "ext_price": cells[2]})
    if not mpn and not manufacturer:
        return None
    return {
        "title": mpn,  # DigiKey's H1 is the manufacturer part number
        "sku": mpn,
        "manufacturer": manufacturer,
        "qty_available": qty_available,
        # Target `price` = unit price of the first (lowest-quantity) tier.
        "price": pricing_tiers[0]["unit_price"] if pricing_tiers else None,
    }


def parse_category(html, url):
    soup = make_soup(html)
    table = soup.select_one('table:has(td[data-testid="draggable-cell--100"])')
    if not table:
        return None
    items = []
    for tr in table.select("tbody tr"):
        part_cell = tr.select_one('td[data-testid="draggable-cell--100"]')
        if not part_cell:
            continue
        link = part_cell.select_one('a[href*="/en/products/detail/"]')
        if not link or not link.get("href"):
            continue
        href = urllib.parse.urljoin("https://www.digikey.com", link["href"])
        serial = link.get_text(strip=True)
        name = part_cell.get_text(" ", strip=True)
        if serial and name.startswith(serial):
            name = name[len(serial):].strip()
        price_cell = tr.select_one('td[data-testid="draggable-cell--101"]')
        price_raw = price_cell.get_text(" ", strip=True) if price_cell else ""
        dollar = re.search(r"\$[\d,.]+", price_raw)
        img = part_cell.select_one("img")
        items.append({
            "name": name,  # original "name" (cell text); "serial" is empty when the first link is the image
            "url": href,
            "price": dollar.group(0) if dollar else None,
            "image": img.get("src") if img else None,
        })
    return {"items": items} if items else None


LABELERS = [
    (r"digikey\.[a-z.]+/[a-z]{2}/products/detail/", "ecommerce_product", parse_product),
    (r"digikey\.[a-z.]+/[a-z]{2}/products/filter/", "ecommerce_listing", parse_category),
]
