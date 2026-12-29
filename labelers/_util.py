"""Small helpers shared by the site labelers (no network, no file I/O)."""

import json

from bs4 import BeautifulSoup


def make_soup(html):
    # The original scrapers all use the stdlib parser; keep it for parity.
    return BeautifulSoup(html, "html.parser")


def safe(fn, default=None):
    """Run one field extractor; a missing element yields `default`, not a crash.

    The original scripts crash on the first missing element. As labelers we
    want partial output so a drifted selector shows up as a missing field.
    """
    try:
        v = fn()
        return default if v is None else v
    except Exception:
        return default


def ld_json_objects(soup):
    """Every JSON-LD object on the page, flattened (lists and @graph)."""
    out = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        for obj in stack:
            if isinstance(obj, dict):
                out.append(obj)
                if isinstance(obj.get("@graph"), list):
                    out.extend(o for o in obj["@graph"] if isinstance(o, dict))
    return out


def is_type(obj, name):
    t = obj.get("@type")
    return t == name or (isinstance(t, list) and name in t)
