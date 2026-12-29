"""The page types extractAI reads, under the names people type.

The models carry longer internal names (ecommerce_product, news_article, ...). Everything a person sees, the command
line, the HTTP API and the Python client, uses the short names below. The internal names keep working as aliases.
"""
from __future__ import annotations

from typing import Dict, List, NamedTuple, Optional, Tuple


class PageType(NamedTuple):
    name: str                 # what people type
    title: str                # what people read
    reads: str                # one line: what comes back
    model: str                # the id in models/serving.json
    router_class: str         # what the page-type detector calls it
    fields: Tuple[str, ...]


TYPES: Tuple[PageType, ...] = (
    PageType("product", "Product", "name, price, stock, rating, brand", "product", "ecommerce_product",
             ("title", "price", "original_price", "currency", "in_stock", "rating", "review_count", "brand", "sku",
              "description", "image", "breadcrumbs")),
    PageType("list", "List page", "every item in search results or a category", "list-pages", "list_page",
             ("items",)),
    PageType("article", "Article", "headline, author, date", "news_article", "news_article",
             ("title", "author", "published", "section", "description", "image")),
    PageType("job", "Job ad", "title, company, location, salary", "job_posting", "job_posting",
             ("title", "company", "location", "salary", "currency", "remote", "date_posted", "description")),
    PageType("real-estate", "Home or property", "price, beds, baths, area, address", "real-estate",
             "real_estate_listing",
             ("title", "price", "currency", "bedrooms", "bathrooms", "area", "address", "description", "image")),
    PageType("vehicle", "Vehicle ad", "price, mileage, year", "vehicle_listing", "vehicle_listing",
             ("title", "price", "currency", "mileage", "year", "dealer", "description", "image")),
    PageType("hotel", "Hotel or stay", "price per night, rating, address", "hotel_or_travel", "hotel_or_travel",
             ("title", "price", "currency", "rating", "review_count", "address", "description", "image")),
    PageType("business", "Business or place", "address, phone, rating", "business", "local_business",
             ("title", "rating", "review_count", "address", "phone", "price_range", "description")),
    PageType("event", "Event", "date, venue, ticket price", "event", "event",
             ("title", "start_date", "venue", "price", "currency", "organizer", "description")),
    PageType("discussion", "Discussion", "question, author, replies", "discussion", "discussion",
             ("title", "author", "published", "reply_count", "description")),
    PageType("reviews", "Reviews", "author, rating, date and text of each review", "reviews", "reviews",
             ("reviews",)),
)

ROUTER = "router"             # the model that detects the page type; not a type itself
AUTO = "auto"
NAMES: Tuple[str, ...] = tuple(t.name for t in TYPES)
BY_NAME: Dict[str, PageType] = {t.name: t for t in TYPES}

_ALIASES: Dict[str, str] = {}
for _t in TYPES:
    for _alias in (_t.name, _t.model, _t.router_class, _t.name + "s"):
        _ALIASES.setdefault(_alias.replace("_", "-"), _t.name)
_ALIASES.update({"listing": "list", "listing-page": "list", "listings": "list", "category": "list", "search": "list",
                 "news": "article", "blog": "article", "property": "real-estate", "home": "real-estate",
                 "realestate": "real-estate", "car": "vehicle", "cars": "vehicle", "stay": "hotel", "travel": "hotel",
                 "place": "business", "businesses": "business", "forum": "discussion", "review": "reviews"})


def resolve(name: Optional[str]) -> str:
    """The short name for anything a person may type, or "auto". Raises ValueError with the list of names."""
    key = (name or AUTO).strip().lower().replace("_", "-").replace(" ", "-")
    if key in (AUTO, "detect", ""):
        return AUTO
    if key in _ALIASES:
        return _ALIASES[key]
    raise ValueError("unknown page type %r. Use one of: %s, or auto" % (name, ", ".join(NAMES)))


def resolve_many(names: str) -> List[str]:
    """"product, job" or "all" -> short names, in the order of the table above, each once."""
    parts = [p for p in names.replace(",", " ").split() if p]
    if any(p.lower() == "all" for p in parts):
        return list(NAMES)
    wanted = {resolve(p) for p in parts} - {AUTO}
    return [n for n in NAMES if n in wanted]


def from_router(router_class: Optional[str]) -> Optional[str]:
    """The short name for the detector's answer; None when the page is none of the types."""
    for t in TYPES:
        if t.router_class == router_class:
            return t.name
    return None
