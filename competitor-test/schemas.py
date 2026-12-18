"""Our schema (scrape-ai/ai/fields.py FIELDS), as one JSON Schema + prompt that every LLM-based provider gets verbatim.

Scored fields (headline): product = title, price, currency, original_price, in_stock, brand, sku, rating, review_count;
real estate = title, price, currency, address, bedrooms, bathrooms, area. image and breadcrumbs are secondary.
description is left out of the LLM schemas (long output text would add cost and latency and it is not scored).
"""

SCORED = {
    "ecommerce_product": ["title", "price", "currency", "original_price", "in_stock", "brand", "sku", "rating",
                          "review_count"],
    "real_estate_listing": ["title", "price", "currency", "address", "bedrooms", "bathrooms", "area"],
}
SECONDARY = {"ecommerce_product": ["image", "breadcrumbs"], "real_estate_listing": ["image"]}

PRODUCT_PROPS = {
    "title": {"type": "string", "description": "Main title (name) of the product on this page"},
    "price": {"type": "number", "description": "Current selling price of the main product, as a number"},
    "currency": {"type": "string", "description": "ISO 4217 code of the price currency, e.g. USD, EUR, TRY"},
    "original_price": {"type": "number",
                       "description": "Old or list price before a discount, only when the page shows a discount"},
    "in_stock": {"type": "boolean", "description": "Whether the main product is in stock and can be bought"},
    "brand": {"type": "string", "description": "Brand or manufacturer of the product"},
    "sku": {"type": "string", "description": "Product code shown for the product: SKU, model number, MPN, EAN/UPC or ASIN"},
    "rating": {"type": "number", "description": "Average star rating of the product"},
    "review_count": {"type": "integer", "description": "Number of reviews or ratings of the product"},
    "image": {"type": "string", "description": "URL of the main product photo"},
    "breadcrumbs": {"type": "array", "items": {"type": "string"}, "description": "Breadcrumb category path, in order"},
}

LISTING_PROPS = {
    "title": {"type": "string", "description": "Main title of the property listing page"},
    "price": {"type": "number", "description": "Asking price (or rent) of the property, as a number"},
    "currency": {"type": "string", "description": "ISO 4217 code of the price currency, e.g. USD"},
    "address": {"type": "string",
                "description": "Full address of the property: street, city, state or region, postal code"},
    "bedrooms": {"type": "number", "description": "Number of bedrooms"},
    "bathrooms": {"type": "number", "description": "Number of bathrooms (total)"},
    "area": {"type": "number", "description": "Floor (living) area of the property, as a number"},
    "area_unit": {"type": "string", "description": "Unit of the floor area, e.g. sqft or m2"},
    "image": {"type": "string", "description": "URL of the main photo of the property"},
}

PROPS = {"ecommerce_product": PRODUCT_PROPS, "real_estate_listing": LISTING_PROPS}

PROMPT = {
    "ecommerce_product": ("Extract the main product on this product page. Return only values shown on the page; "
                          "leave a field null when the page does not show it. Do not guess."),
    "real_estate_listing": ("Extract the property on this real-estate listing page. Return only values shown on the "
                            "page; leave a field null when the page does not show it. Do not guess."),
}


def json_schema(page_type):
    return {"type": "object", "properties": PROPS[page_type]}


def field_list_text(page_type):
    """Plain-language field list for providers that take free text (ScrapingAnt, Apify)."""
    parts = []
    for k, v in PROPS[page_type].items():
        t = v["type"] if v["type"] != "array" else "list"
        parts.append(f"{k} ({t}: {v['description']})")
    return ", ".join(parts)
