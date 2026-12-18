"""Collect product/listing URLs from a site's sitemap through Scrape.do, into demo_urls.json.

  python tools/collect_urls.py --type ecommerce_product --sitemap https://www.allbirds.com/sitemap.xml \
      --match "/products/[^/]+$" --n 25 [--child-match products] [--out demo_urls.json]

Walks a sitemap index (child sitemaps whose URL matches --child-match, at most --max-children), keeps <loc> URLs
whose path matches --match, and picks --n of them spread evenly over the list. Sitemaps are saved under
data/sitemaps/. One Scrape.do credit per sitemap file (plain request, no escalation). The token is never printed.
"""
import argparse
import gzip
import json
import os
import re
import sys
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import fetcher, settings  # noqa: E402
from core.urlkey import host_of  # noqa: E402

LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)\s*(?:\]\]>)?\s*</loc>", re.I)


def get_xml(url):
    os.makedirs(os.path.join(settings.DATA, "sitemaps"), exist_ok=True)
    path = os.path.join(settings.DATA, "sitemaps", re.sub(r"[^\w.-]+", "_", url)[:150] + ".xml.gz")
    if os.path.exists(path):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return f.read(), 0
    status, body, cost = fetcher.scrapedo_get(url)
    if status != 200:
        raise SystemExit(f"sitemap {url}: HTTP {status}")
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(body)
    return body, cost


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--type", required=True)
    ap.add_argument("--sitemap", required=True)
    ap.add_argument("--match", required=True, help="regex on the URL path")
    ap.add_argument("--child-match", default="", help="regex on child sitemap URLs to follow")
    ap.add_argument("--max-children", type=int, default=2)
    ap.add_argument("--n", type=int, default=25)
    ap.add_argument("--out", default=os.path.join(settings.HERE, "demo_urls.json"))
    a = ap.parse_args()

    spent = 0
    body, c = get_xml(a.sitemap)
    spent += c
    locs = LOC.findall(body)
    if "<sitemapindex" in body[:2000].lower() or all(l.endswith((".xml", ".xml.gz")) or "sitemap" in l for l in locs[:5]):
        children = [l for l in locs if re.search(a.child_match, l)][: a.max_children]
        locs = []
        for ch in children:
            b, c = get_xml(ch.replace("&amp;", "&"))
            spent += c
            locs += LOC.findall(b)
    rx = re.compile(a.match)
    urls = list(dict.fromkeys(u.replace("&amp;", "&") for u in locs if rx.search(urlparse(u).path)))
    if not urls:
        raise SystemExit(f"no URL matched {a.match!r} ({len(locs)} locs)")
    step = max(1, len(urls) // a.n)
    pick = urls[::step][: a.n]
    try:
        with open(a.out, encoding="utf-8") as f:
            out = json.load(f)
    except FileNotFoundError:
        out = {}
    out.setdefault(a.type, {})[host_of(pick[0])] = pick
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print(f"{host_of(pick[0])}: {len(urls)} matching, picked {len(pick)}; credits spent {spent}; -> {a.out}")


if __name__ == "__main__":
    main()
