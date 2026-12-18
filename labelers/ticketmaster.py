# Ported from scrapedo-scrapers/ticketmaster-scraper/scrapeEventDetails.py
# (c) 2025 Scrape.do, BSD 2-Clause License (scrapedo-scrapers/LICENSE).
# Fetching removed.
#
# Mapping: an artist page lists many events in one JSON-LD array. The top-level
# fields (title, start_date, venue, address) describe the first event; every
# event goes into `items` (name, url, price = offers.lowPrice/price).

import json
import re

SOURCE = "scrapedo-scrapers/ticketmaster-scraper"
FETCH = {"params": {"render": "false", "geoCode": "us", "super": "true"}}

EVENT_TYPES = ("Event", "MusicEvent", "SportsEvent", "TheaterEvent", "ComedyEvent", "Festival")


def _is_event(obj):
    t = obj.get("@type")
    t = t if isinstance(t, list) else [t]
    return any(x in EVENT_TYPES for x in t)


def parse_events(html, url):
    # Original: re.search(r'<script type="application/ld\+json">(.*?)</script>') and the first block
    # as a list of events. Ticketmaster now puts id= before type= (the exact regex finds nothing)
    # and the first block holds promoted events of other acts, so: every block, any attribute
    # order, and events matching the artist slug first.
    events = []
    for block in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.DOTALL):
        try:
            data = json.loads(block)
        except Exception:
            continue
        objs = data if isinstance(data, list) else [data]
        events.extend(o for o in objs if isinstance(o, dict) and _is_event(o))
    if not events:
        return None
    m = re.search(r"/([a-z0-9-]+?)-tickets/", url)
    if m:
        words = m.group(1).split("-")
        own = [e for e in events
               if all(w in json.dumps([e.get("name"), e.get("performer")]).lower() for w in words)]
        events = own or events
    first = events[0]
    loc = first.get("location") or {}
    addr = loc.get("address") or {}
    if isinstance(addr, dict):
        address = ", ".join(x for x in (addr.get("streetAddress"), addr.get("addressLocality"),
                                        addr.get("addressRegion")) if x)
    else:
        address = str(addr)
    items = []
    for ev in events:
        offers = ev.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        items.append({
            "name": ev.get("name"),
            "url": ev.get("url"),
            "price": offers.get("lowPrice") or offers.get("price"),
            "currency": offers.get("priceCurrency"),
            "image": ev.get("image") if isinstance(ev.get("image"), str) else None,
        })
    return {
        "title": first.get("name"),
        "start_date": first.get("startDate"),
        "venue": loc.get("name"),
        "address": address,
        "items": items,
    }


LABELERS = [
    (r"ticketmaster\.[a-z.]+/[^?#]*/(?:artist|event)/", "event", parse_events),
]
