"""Part B: draw each site's random URLs from its sitemaps, before any scrape request.

python b_sample.py   (reads data/b/sites_prereg.json, writes data/b/sites.json and data/b/sitemap_pool/<host>.json)
Per site: walk the sitemaps named in the pre-registration (sitemap index -> child sitemaps whose URL matches the site's
child hint), keep URLs matching the site's detail-page regex, then draw with random.Random(seed) 10 cold, 8 held-out and
4 spares (spares are used only when the demo server cannot fetch a cold URL, so its stack can still reach 10 pages).
Sitemaps are fetched directly; Scrape.do only when blocked (counted in the ledger).
"""
import gzip
import os
import random
import re
import sys
from urllib.parse import urlparse

import httpx

import ctlib

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"}
SEED = 20261028


def get(url):
    try:
        r = httpx.get(url, headers=UA, timeout=40, follow_redirects=True)
        body = r.content
        if url.endswith(".gz") or body[:2] == b"\x1f\x8b":
            try:
                body = gzip.decompress(body)
            except OSError:
                pass
        txt = body.decode("utf-8", "ignore")
        if r.status_code == 200 and "<loc>" in txt:
            return txt, "direct"
    except httpx.HTTPError:
        pass
    r = httpx.get("https://api.scrape.do/", params={"token": ctlib.env("SCRAPE_DO_TOKEN"), "url": url}, timeout=90)
    c = int(r.headers.get("scrape.do-request-cost", "0") or 0)
    ctlib.log_call("scrapedo_b", {"uid": "sitemap:" + urlparse(url).netloc, "credits": c, "usd": c * float(os.environ.get("CT_RATE_SCRAPEDO", "") or 0.0),
                                  "status": r.status_code})
    body = r.content
    if body[:2] == b"\x1f\x8b":  # a .xml.gz sitemap passed through as bytes
        try:
            body = gzip.decompress(body)
        except OSError:
            pass
    return body.decode("utf-8", "ignore"), "scrapedo"


def locs(xml):
    return [re.sub(r"&amp;", "&", m.strip()) for m in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", xml, re.S)]


def walk(site):
    pool, seen, queue = [], set(), list(site["sitemaps"])
    child_rx = re.compile(site.get("child_hint") or r"product|listing|propert|home|item", re.I)
    url_rx = re.compile(site["url_regex"])
    fetched = 0
    while queue and fetched < site.get("max_sitemaps", 6) and len(pool) < 20000:
        sm = queue.pop(0)
        if sm in seen:
            continue
        seen.add(sm)
        xml, how = get(sm)
        fetched += 1
        ls = locs(xml)
        if "<sitemapindex" in xml[:2000] or (ls and all(x.endswith((".xml", ".xml.gz")) or "sitemap" in x for x in ls[:20])):
            kids = [x for x in ls if child_rx.search(x)]
            random.Random(SEED).shuffle(kids)
            queue = kids + queue
            continue
        pool += [x for x in ls if url_rx.search(x)]
    return sorted(set(pool)), fetched


def main():
    pre = ctlib.load_json(os.path.join(ctlib.DATA, "b", "sites_prereg.json"))
    out = []
    for i, s in enumerate(pre):
        pool, n = walk(s)
        ctlib.save_json(os.path.join(ctlib.DATA, "b", "sitemap_pool", s["host"] + ".json"), pool)
        rnd = random.Random(f"{SEED}-{s['host']}")
        pick = rnd.sample(pool, min(22, len(pool)))
        site = {**s, "pool_size": len(pool), "sitemaps_fetched": n, "cold": pick[:10], "held": pick[10:18],
                "spares": pick[18:22]}
        out.append(site)
        print(f"{s['host']:<32} {s['page_type'][:4]} pool {len(pool):>6} from {n} sitemaps -> cold {len(site['cold'])} "
              f"held {len(site['held'])} spare {len(site['spares'])}  e.g. {pick[0] if pick else '-'}", flush=True)
    ctlib.save_json(os.path.join(ctlib.DATA, "b", "sites.json"), out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
