"""Map the raw dicts produced by the per-site parsers onto one target schema.

Target fields (only non-empty ones are emitted):
    title, price, currency, original_price, rating, review_count, brand, sku,
    in_stock, address, bedrooms, bathrooms, area {value, unit}, start_date,
    venue, items [{name, url, price, image, rating}]
"""

import re

SITE_TYPES = {
    "ecommerce_product",
    "ecommerce_listing",
    "real_estate_listing",
    "real_estate_search",
    "event",
}

# Raw key (as the original scraper names it) -> target key.
ALIASES = {
    "title": ["title", "name", "Name", "product_name", "Product Title"],
    "price": ["price", "Price"],
    "currency": ["currency", "priceCurrency"],
    "original_price": ["original_price", "was_price"],
    "rating": ["rating", "Rating", "review_rating"],
    "review_count": ["review_count", "ReviewCount", "reviewCount"],
    "brand": ["brand", "Brand", "shop", "seller_name", "manufacturer"],
    "sku": ["sku", "SKU", "mpn"],
    "in_stock": ["in_stock", "availability", "stock", "qty_available"],
    "address": ["address", "full_address"],
    "bedrooms": ["bedrooms", "Bedrooms", "bedroom_count"],
    "bathrooms": ["bathrooms"],
    "area": ["area", "size_sqft", "square_feet", "square_size", "Square Meters"],
    "start_date": ["start_date", "startDate"],
    "venue": ["venue"],
}

ITEM_ALIASES = {
    "name": ["name", "Name", "title", "product_name", "Product Title", "address", "full_address"],
    "url": ["url", "URL", "link", "Link", "product_link", "product_url"],
    "price": ["price", "Price"],
    "image": ["image", "Image", "image_url", "product_image", "main_image"],
    "rating": ["rating", "Rating", "review_rating"],
}

EMPTY = {"", "n/a", "na", "none", "null", "unknown", "-"}

# Order matters: multi-char symbols before the single-char ones they contain.
CURRENCY_SYMBOLS = [
    ("R$", "BRL"),
    ("US $", "USD"),
    ("US$", "USD"),
    ("CHF", "CHF"),
    ("₩", "KRW"),
    ("£", "GBP"),
    ("€", "EUR"),
    ("$", "USD"),
]
ISO_CODES = {"USD", "GBP", "EUR", "BRL", "CHF", "KRW", "CAD", "AUD", "JPY", "TRY"}
NO_DECIMALS = {"KRW", "JPY"}
COMMA_DECIMAL = {"EUR", "BRL"}


def is_empty(v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip().lower() in EMPTY:
        return True
    if isinstance(v, (list, dict)) and not v:
        return True
    return False


def detect_currency(text):
    if not isinstance(text, str):
        return None
    for sym, code in CURRENCY_SYMBOLS:
        if sym in text:
            return code
    m = re.search(r"\b([A-Z]{3})\b", text)
    if m and m.group(1) in ISO_CODES:
        return m.group(1)
    return None


def _to_number(token, currency=None):
    """'1,234.56' / '1.234,56' / '350.000' / '12,5' -> float."""
    token = token.replace(" ", "").replace(" ", "").replace(" ", "")
    token = token.strip(".,")
    if not token:
        return None
    if "," in token and "." in token:
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "," in token:
        parts = token.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2) and currency not in NO_DECIMALS:
            token = token.replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "." in token:
        parts = token.split(".")
        if len(parts) > 2 or (
            len(parts[1]) == 3 and (currency in COMMA_DECIMAL or currency in NO_DECIMALS)
        ):
            token = token.replace(".", "")
    try:
        return float(token)
    except ValueError:
        return None


def parse_price(value, currency=None):
    """Return (amount: float|None, currency: str|None)."""
    if is_empty(value):
        return None, currency
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value), currency
    text = str(value)
    cur = detect_currency(text) or currency
    m = re.search(r"\d[\d.,\s  ]*", text)
    if not m:
        return None, cur
    return _to_number(m.group(0).strip(), cur), cur


def parse_float(value):
    if is_empty(value):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = re.search(r"\d+(?:[.,]\d+)?", str(value))
    return float(m.group(0).replace(",", ".")) if m else None


def parse_int(value):
    """'3 hab.' / '3 beds' / '(1,234)' / '1.234 reviews' -> int."""
    if is_empty(value):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    m = re.search(r"\d[\d,.]*", str(value))
    if not m:
        return None
    digits = re.sub(r"[,.](?=\d{3}\b)", "", m.group(0))
    try:
        return int(float(digits.replace(",", ".")))
    except ValueError:
        return None


def parse_rooms(value):
    """Bedrooms/bathrooms: int when whole, float for '2.5 baths'."""
    f = parse_float(value)
    if f is None:
        return None
    return int(f) if f == int(f) else f


def parse_bool_stock(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    t = str(value).strip().lower()
    if not t:
        return None
    if any(k in t for k in ("outofstock", "out of stock", "out-of-stock", "soldout", "sold out",
                            "discontinued", "unavailable", "agotado")):
        return False
    if any(k in t for k in ("instock", "in stock", "in-stock", "available", "limitedavailability",
                            "preorder", "onlineonly", "disponible")):
        n = parse_int(t)
        return n > 0 if n is not None and ("in-stock:" in t or "in stock:" in t) else True
    n = parse_int(t)
    if n is not None:
        return n > 0
    return None


AREA_UNITS = [
    (r"m²|m2|sq\.?\s*m|square met", "m2"),
    (r"sq\.?\s*ft|sqft|ft²|square f", "sqft"),
    (r"acre", "acre"),
]


def parse_area(value, default_unit=None):
    if is_empty(value):
        return None
    if isinstance(value, dict) and "value" in value:
        return value
    if isinstance(value, (int, float)):
        return {"value": float(value), "unit": default_unit}
    text = str(value)
    unit = default_unit
    for pat, u in AREA_UNITS:
        if re.search(pat, text, re.I):
            unit = u
            break
    m = re.search(r"\d[\d,.]*", text)
    if not m:
        return None
    num = m.group(0)
    if unit == "m2":  # Spanish/European formatting: '1.200 m²'
        num = re.sub(r"\.(?=\d{3}\b)", "", num).replace(",", ".")
    else:
        num = num.replace(",", "")
    try:
        return {"value": float(num), "unit": unit}
    except ValueError:
        return None


def _first(raw, keys):
    for k in keys:
        if k in raw and not is_empty(raw[k]):
            return raw[k]
    return None


def _clean_str(v):
    if is_empty(v):
        return None
    return re.sub(r"\s+", " ", str(v)).strip() or None


def normalize_item(raw, currency=None):
    price, cur = parse_price(_first(raw, ITEM_ALIASES["price"]), raw.get("currency") or currency)
    return {
        "name": _clean_str(_first(raw, ITEM_ALIASES["name"])),
        "url": _clean_str(_first(raw, ITEM_ALIASES["url"])),
        "price": price,
        "image": _clean_str(_first(raw, ITEM_ALIASES["image"])),
        "rating": parse_float(_first(raw, ITEM_ALIASES["rating"])),
    }, cur


def normalize(raw, site_type, area_unit=None):
    if site_type not in SITE_TYPES:
        raise ValueError(f"bad site_type {site_type!r}")
    out = {}
    currency = _first(raw, ALIASES["currency"])
    if currency is not None:
        currency = detect_currency(str(currency)) or str(currency).strip().upper()

    price, currency = parse_price(_first(raw, ALIASES["price"]), currency)
    orig, cur2 = parse_price(_first(raw, ALIASES["original_price"]), currency)
    currency = currency or cur2

    out["title"] = _clean_str(_first(raw, ALIASES["title"]))
    out["price"] = price
    out["original_price"] = orig
    out["rating"] = parse_float(_first(raw, ALIASES["rating"]))
    out["review_count"] = parse_int(_first(raw, ALIASES["review_count"]))
    out["brand"] = _clean_str(_first(raw, ALIASES["brand"]))
    out["sku"] = _clean_str(_first(raw, ALIASES["sku"]))
    out["in_stock"] = parse_bool_stock(_first(raw, ALIASES["in_stock"]))
    out["address"] = _clean_str(_first(raw, ALIASES["address"]))
    out["bedrooms"] = parse_rooms(_first(raw, ALIASES["bedrooms"]))
    out["bathrooms"] = parse_rooms(_first(raw, ALIASES["bathrooms"]))
    out["area"] = parse_area(_first(raw, ALIASES["area"]), area_unit)
    out["start_date"] = _clean_str(_first(raw, ALIASES["start_date"]))
    out["venue"] = _clean_str(_first(raw, ALIASES["venue"]))

    items_raw = raw.get("items") or []
    items = []
    for it in items_raw:
        norm, cur = normalize_item(it, currency)
        currency = currency or cur
        if any(v is not None for v in norm.values()):
            items.append(norm)
    if items:
        out["items"] = items
    out["currency"] = currency if (price is not None or orig is not None or items) else None

    return {k: v for k, v in out.items() if v is not None}
