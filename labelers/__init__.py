"""Label functions for HTML-to-JSON training/eval data.

Each site module ports the BeautifulSoup parsing logic of one of Scrape.do's
open-source scrapers (scrapedo-scrapers, BSD-2-Clause; amazon-scraper, MIT)
with all fetching, file writing and pagination removed.

    from labelers import label
    label(html, url) -> {"site_type", "fields", "source"} | None

Pure function of (html, url): no network, no disk.
"""

import re

from . import (amazon, autodoc, bestbuy, digikey, ebay, etsy, idealista, redfin,
               rightmove, ticketmaster, walmart, wayfair, zillow)
from .normalize import SITE_TYPES, normalize

MODULES = [etsy, wayfair, walmart, amazon, rightmove, redfin, idealista, autodoc,
           digikey, ebay, bestbuy, zillow, ticketmaster]

# (compiled MATCH, site_type, parse_fn, module) in priority order.
REGISTRY = []
for _m in MODULES:
    for _entry in _m.LABELERS:
        _pattern, _site_type, _fn = _entry[:3]
        assert _site_type in SITE_TYPES, (_m.__name__, _site_type)
        REGISTRY.append((re.compile(_pattern, re.I), _site_type, _fn, _m))


def find_labeler(url):
    for pattern, site_type, fn, module in REGISTRY:
        if pattern.search(url or ""):
            return pattern, site_type, fn, module
    return None


def label(html, url):
    try:
        hit = find_labeler(url)
        if not hit:
            return None
        _, site_type, fn, module = hit
        raw = fn(html, url)
        if not raw:
            return None
        fields = normalize(raw, site_type, getattr(module, "AREA_UNIT", None))
        if not fields:
            return None
        return {"site_type": site_type, "fields": fields, "source": module.SOURCE}
    except Exception:
        return None


def label_raw(html, url):
    """Debug helper: the un-normalized dict the ported parser produced."""
    hit = find_labeler(url)
    if not hit:
        return None
    return hit[2](html, url)


__all__ = ["label", "label_raw", "find_labeler", "REGISTRY"]
