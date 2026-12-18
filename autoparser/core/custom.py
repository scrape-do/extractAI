"""Sites added live during the demo (27 Oct 2026): a viewer names a website, the demo quickly collects about 50 product
or real-estate listing URLs from that domain, adds them to the running test and stars the site so it is easy to
follow.

Flow: POST /v1/custom {input, page_type} -> a site record (starred) -> URLs:
  1 fast path (seconds): the site's sitemaps; URLs grouped by shape (first path segment, depth); the shape that looks like
    the page type is confirmed on up to 3 pages by the pages' own markup (Product / RealEstateListing...)
  2 agent path: when the fast path finds fewer than CUSTOM_MIN_URLS (or CUSTOM_COLLECT = agent), the site waits for the
    coding-agent session running the demo: a watcher on GET /v1/custom/pending wakes it, an agent finds the URLs and posts
    them to POST /v1/custom/{id}/urls. No model API calls.
  3 the URLs join the running demo ahead of its queue (DEMO_ROUNDS passes), or start a run of their own.
Records persist in data/custom/sites.json.
"""
import json
import os
import random
import re
import threading
import time
from urllib.parse import urljoin, urlparse

from . import events, settings

DIR = os.path.join(settings.DATA, "custom")
FILE = os.path.join(DIR, "sites.json")
_lock = threading.Lock()
SITES = {}  # id -> record
TYPES = ("ecommerce_product", "real_estate_listing")
# a URL shape that names the page type (first path segment or the sitemap's own name)
HINTS = {
    "ecommerce_product": re.compile(r"^(products?|produkt\w*|produit\w*|producto\w*|prodott\w*|urun\w*|item\w*|p|shop|store|"
                                    r"artikel|article|goods|dp)$|product|produkt|produit|urun", re.I),
    "real_estate_listing": re.compile(r"^(listings?|propert\w*|homes?|houses?|real-?estate|estate|idx|mls|for-?sale|for-?rent|"
                                      r"rent\w*|sale|buy|apartments?|condos?|imovel\w*|immobili\w*|inmueble\w*|emlak|ilan)$|"
                                      r"listing|propert|real-?estate|idx|mls", re.I),
}
LD_TYPES = {"ecommerce_product": {"ecommerce_product"}, "real_estate_listing": {"real_estate_listing"}}
_LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", re.I)


def _save():
    os.makedirs(DIR, exist_ok=True)
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(list(SITES.values()), f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            for r in json.load(f):
                if r.get("status") in ("collecting", "agent_working"):
                    r["status"], r["note"] = "needs_agent", "interrupted by a restart: waiting for the agent"
                SITES[r["id"]] = r
    except (FileNotFoundError, json.JSONDecodeError):
        pass


def host_of(text):
    t = (text or "").strip()
    if not re.match(r"^https?://", t, re.I):
        t = "https://" + t
    h = (urlparse(t).hostname or "").lower().removeprefix("www.")
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", h) or h in ("localhost",) or re.fullmatch(r"[\d.]+", h):
        raise ValueError("enter a public domain or a URL of the site, e.g. shop.example.com")
    return h, t


def public(r):
    return {k: r[k] for k in ("id", "host", "page_type", "status", "note", "starred", "by", "added_ts", "n_urls", "origin", "sample")
            if k in r}


def starred_hosts():
    return {r["host"] for r in SITES.values() if r.get("starred")}


def set_status(r, status, note="", **extra):
    with _lock:
        r.update(status=status, note=note, updated_ts=time.time(), **extra)
        _save()
    events.emit("custom." + status, site=public(r), host=r["host"], page_type=r["page_type"], note=note)


def add(text, page_type):
    if page_type not in TYPES:
        raise ValueError(f"page_type must be one of {list(TYPES)}")
    host, given = host_of(text)
    rid = f"{host}__{page_type}"
    with _lock:
        r = SITES.get(rid)
        if r and r.get("status") in ("collecting", "agent_working", "needs_agent"):
            return r, False  # already on its way
        r = {"id": rid, "host": host, "page_type": page_type, "input": text.strip(), "origin": f"https://{urlparse(given).netloc}",
             "sample": given if urlparse(given).path not in ("", "/") else None, "starred": True,
             "added_ts": time.time(), "status": "collecting", "note": "reading the site's sitemaps", "urls": [], "n_urls": 0}
        SITES[rid] = r
        _save()
    events.emit("custom.added", site=public(r), host=host, page_type=page_type)
    return r, True


def star(host, on=True):
    with _lock:
        hit = False
        for r in SITES.values():
            if r["host"] == host:
                r["starred"], hit = on, True
        if not hit and on:  # a demo site starred from its card
            rid = f"{host}__starred"
            SITES[rid] = {"id": rid, "host": host, "page_type": None, "starred": True, "status": "starred", "note": "",
                          "added_ts": time.time(), "urls": [], "n_urls": 0}
        _save()
    events.emit("custom.starred", host=host, on=on)


# ---------------------------------------------------------------- fast path: sitemaps + shape + markup check

def _shape(u):
    p = [x for x in urlparse(u).path.split("/") if x]
    return (p[0].lower() if len(p) > 1 else "", len(p))


def sitemap_pages(origin, fetch_text, max_files=15, want=400):
    """Page URLs on the site's own host from robots.txt sitemaps and the usual sitemap paths. -> [(url, sitemap name)]"""
    host = (urlparse(origin).hostname or "").removeprefix("www.")

    def own(u):
        h = (urlparse(u).hostname or "").lower().removeprefix("www.")
        return urlparse(u).scheme in ("http", "https") and (h == host or h.endswith("." + host))
    queue = [m.strip() for m in re.findall(r"(?im)^\s*sitemap:\s*(\S+)", fetch_text(origin + "/robots.txt") or "") if own(m.strip())]
    queue += [origin + p for p in ("/sitemap.xml", "/sitemap_index.xml", "/sitemap_products_1.xml", "/product-sitemap.xml",
                                   "/wp-sitemap.xml", "/listing-sitemap.xml", "/property-sitemap.xml", "/sitemap-listings.xml")]
    seen, pages, files = set(), [], 0
    queue = list(dict.fromkeys(queue))
    while queue and files < max_files and len(pages) < want * 4:
        sm = queue.pop(0)
        if sm in seen:
            continue
        seen.add(sm)
        files += 1
        xml = fetch_text(sm) or ""
        found = [urljoin(sm, x) for x in _LOC.findall(xml)]
        kids = [u for u in found if re.search(r"\.xml(\.gz)?($|\?)|sitemap", u, re.I) and own(u) and not u.endswith(".gz")]
        if kids:
            kids.sort(key=lambda u: 0 if re.search(r"product|listing|propert|item|ilan|urun", u, re.I) else 1)
            queue = kids[:8] + queue
        name = sm.rsplit("/", 1)[-1]
        pages += [(u, name) for u in found if u not in kids and own(u)]
    return pages


def rank_shapes(pages, page_type, sample=None):
    """Shapes (first segment, depth) ordered by how much they look like the page type: [(shape, urls)]."""
    hint = HINTS[page_type]
    by = {}
    for u, name in pages:
        by.setdefault(_shape(u), {"urls": [], "named": 0})
        by[_shape(u)]["urls"].append(u)
        by[_shape(u)]["named"] += bool(hint.search(name))
    want = _shape(sample) if sample else None

    def score(item):
        (seg, depth), v = item
        s = len(v["urls"]) ** 0.5
        if seg and hint.search(seg):
            s *= 6
        if v["named"] >= len(v["urls"]) * 0.5:
            s *= 4
        if (seg, depth) == want:
            s *= 10
        if depth <= 1 and not seg:
            s *= 0.3  # /something: categories and pages as often as products
        return s
    return [(k, list(dict.fromkeys(v["urls"]))) for k, v in sorted(by.items(), key=score, reverse=True)]


def collect_fast(r, fetch_text, page_type_of, s=None):
    """-> (urls, note). page_type_of(url) -> the page type the page declares (None when it declares none)."""
    s = s or settings.get()
    want = s["CUSTOM_URLS"]
    pages = sitemap_pages(r["origin"], fetch_text)
    if not pages:
        return [], "no sitemap found"
    shapes = rank_shapes(pages, r["page_type"], r.get("sample"))
    for (seg, depth), urls in shapes[:3]:
        probe = random.Random(r["host"]).sample(urls, min(3, len(urls)))
        verdicts = [page_type_of(u) for u in probe]
        ok = sum(1 for v in verdicts if v in LD_TYPES[r["page_type"]])
        declared = sum(1 for v in verdicts if v)
        strong = bool(seg and HINTS[r["page_type"]].search(seg))
        if ok >= 2 or (ok >= 1 and declared == ok) or (declared == 0 and strong and len(urls) >= 10):
            picked = random.Random(r["host"] + "x").sample(urls, min(want, len(urls)))
            how = "markup confirmed" if ok else "URL pattern"
            return picked, f"{len(picked)} URLs from the sitemap, pattern /{seg or '*'}/ (depth {depth}), {how} on {ok}/{len(probe)} pages"
    return [], f"{len(pages)} sitemap URLs, but no URL pattern confirmed as {r['page_type'].replace('_', ' ')}"


def deliver(rid, urls, by="agent"):
    """URLs from the agent (or the fast path). Keeps the site's own pages, dedupes, caps. -> record"""
    s = settings.get()
    r = SITES.get(rid)
    if r is None:
        raise KeyError(rid)
    keep = []
    for u in urls or []:
        h = (urlparse(str(u)).hostname or "").lower().removeprefix("www.")
        if urlparse(str(u)).scheme in ("http", "https") and (h == r["host"] or h.endswith("." + r["host"])) and u not in keep:
            keep.append(str(u))
    keep = keep[: s["CUSTOM_URLS"]]
    if len(keep) < s["CUSTOM_MIN_URLS"]:
        raise ValueError(f"{len(keep)} usable URLs on {r['host']} (need {s['CUSTOM_MIN_URLS']})")
    with _lock:
        r.update(urls=keep, n_urls=len(keep), by=by)
        _save()
    return r
