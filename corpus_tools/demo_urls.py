"""Collect >= N detail-page URLs per site from its sitemaps, for the autoparser demo (25 Oct 2026).
Direct HTTP first; Scrape.do only when the site blocks (token from the environment or this repo's .env, never printed).
Keeps URLs shaped like the site's known detail page (same first path segment and depth, or the same last-segment style).
  python corpus_tools/demo_urls.py --candidates cands.json --page-type ecommerce_product --want 40 --sites 30 --out urls.json
cands.json: [{"host": "...", "url": "<a known detail page>"}, ...]
"""
import argparse
import gzip
import io
import json
import os
import pathlib
import random
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
ENV = pathlib.Path(__file__).resolve().parents[1] / ".env"
# the token: SCRAPE_DO_TOKEN from the environment (on a pod), else from this repo's .env
_tok = os.environ.get("SCRAPE_DO_TOKEN") or re.search(r"^SCRAPE_DO_TOKEN=(.*)$", ENV.read_text(encoding="utf-8"), re.M).group(1).strip().strip("'\"")
credits = 0


def get(url, timeout=25):
    """(status, bytes): direct first, Scrape.do when blocked or failing."""
    global credits
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 404, b""
    except Exception:
        pass
    try:
        api = "https://api.scrape.do/?" + urllib.parse.urlencode({"token": _tok, "url": url})
        with urllib.request.urlopen(api, timeout=60) as r:
            credits += 1
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        credits += 1
        return e.code, b""
    except Exception:
        return 0, b""


def locs(data):
    if data[:2] == b"\x1f\x8b":
        data = gzip.GzipFile(fileobj=io.BytesIO(data)).read()
    return re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", data.decode("utf-8", "replace"))


def shape(url):
    p = urllib.parse.urlparse(url).path.rstrip("/")
    segs = [s for s in p.split("/") if s]
    return (segs[0] if len(segs) > 1 else "", len(segs))


HINT = re.compile(r"product|produkt|produit|producto|prodotti|urun|item|listing|property|propert|home|house|real|estate|p-|sitemap_products", re.I)


def collect(c, want):
    host, sample = c["host"], c["url"]
    root = f"{urllib.parse.urlparse(sample).scheme}://{urllib.parse.urlparse(sample).netloc}"
    maps = []
    st, body = get(root + "/robots.txt")
    if st == 200:
        maps += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", body.decode("utf-8", "replace"))
    maps += [root + p for p in ("/sitemap.xml", "/sitemap_index.xml", "/sitemap_products_1.xml", "/product-sitemap.xml", "/wp-sitemap.xml")]
    seen_maps, pages = set(), []
    want_shape = shape(sample)
    queue = list(dict.fromkeys(maps))
    while queue and len(seen_maps) < 12 and len(pages) < want * 6:
        m = queue.pop(0)
        if m in seen_maps:
            continue
        seen_maps.add(m)
        st, body = get(m)
        if st != 200 or not body:
            continue
        found = locs(body)
        children = [u for u in found if re.search(r"\.xml(\.gz)?($|\?)", u)]
        if children:  # a sitemap index: product-like children first
            children.sort(key=lambda u: 0 if HINT.search(u) else 1)
            queue = children[:6] + queue
            continue
        pages += [u for u in found if (urllib.parse.urlparse(u).hostname or "").removeprefix("www.") == host]
    same = [u for u in dict.fromkeys(pages) if shape(u) == want_shape and u.rstrip("/") != sample.rstrip("/")]
    random.Random(host).shuffle(same)
    return host, ([sample] + same)[:want]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--page-type", required=True)
    ap.add_argument("--want", type=int, default=40)
    ap.add_argument("--min", type=int, default=25)
    ap.add_argument("--sites", type=int, default=30)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    cands = json.load(open(a.candidates, encoding="utf-8"))
    ok = {}
    with ThreadPoolExecutor(a.threads) as ex:
        for host, urls in ex.map(lambda c: collect(c, a.want), cands):
            print(f"{host:40} {len(urls):>3} urls", flush=True)
            if len(urls) >= a.min and len(ok) < a.sites:
                ok[host] = urls
    json.dump({a.page_type: ok}, open(a.out, "w", encoding="utf-8"), indent=1)
    print(f"{len(ok)} sites with >= {a.min} urls -> {a.out}; Scrape.do requests used: {credits}", file=sys.stderr)


if __name__ == "__main__":
    main()
