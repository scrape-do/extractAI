"""Sitemap URL collection + polite page fetch for the candidate shops.
  python flywheel/collect.py sitemaps            -> data/sitemap_urls.json  {host: [urls]}
  python flywheel/collect.py fetch --hosts a,b   -> <run folder>/flywheel/html/<host>/*.html.gz + data/pages.jsonl
Direct HTTP first; Scrape.do only when the direct answer looks blocked (credits logged, hard cap in fwlib).
One host is fetched sequentially with a pause; a few hosts run in parallel.
"""
import argparse
import gzip
import io
import json
import os
import random
import re
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402

PAUSE = 0.6
PROD_SEG = re.compile(r"^(products?|produkte?|produits?|produit|producto|productos|produto|prodotto|prodotti|product-page|"
                      r"urun|item|items|p|shop|store|tienda|catalog|katalog)$", re.I)
HINT = re.compile(r"product|produkt|produit|producto|prodotti|urun|item|catalog|store-products|sitemap_products", re.I)
SKIP = re.compile(r"\.(jpe?g|png|gif|webp|pdf|svg)(\?|$)|/(blog|news|tag|category|categorie|kategorie|collections?|pages?|"
                  r"author|cart|account|search)/", re.I)


def locs(data):
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.GzipFile(fileobj=io.BytesIO(data)).read()
        except Exception:
            return []
    return re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", data.decode("utf-8", "replace"))


def shape(url):
    p = urllib.parse.urlparse(url).path.rstrip("/")
    segs = [s for s in p.split("/") if s]
    seg = next((s.lower() for s in segs[:-1] if PROD_SEG.match(s)), None)
    ext = os.path.splitext(segs[-1])[1].lower() if segs else ""
    return seg, len(segs), ext


def same_shape(u, want):
    s = shape(u)
    if want[0]:  # a product segment: must contain it
        return s[0] == want[0]
    return s[1] == want[1] and s[2] == want[2]


def sitemaps_for(c, cap=80):
    host, sample = c["host"], c["url"]
    pr = urllib.parse.urlparse(sample)
    root = f"{pr.scheme}://{pr.netloc}"
    maps = []
    budget = [5]  # Scrape.do requests this host may use for sitemaps

    def get(u):
        st, body, via = fwlib.get(u, allow_scrapedo=budget[0] > 0)
        if via == "scrapedo":
            budget[0] -= 1
        return st, body, via
    st, body, via = get(root + "/robots.txt")
    time.sleep(PAUSE)
    if st == 200:
        maps += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", body.decode("utf-8", "replace"))
    maps += [root + p for p in ("/sitemap.xml", "/sitemap_index.xml", "/product-sitemap.xml", "/sitemap_products_1.xml",
                                "/wp-sitemap.xml", "/store-products-sitemap.xml")]
    want = shape(sample)
    seen, pages, queue = set(), [], list(dict.fromkeys(maps))
    vias = set()
    while queue and len(seen) < 10 and len(pages) < cap * 4:
        m = queue.pop(0)
        if m in seen:
            continue
        seen.add(m)
        st, body, via = get(m)
        vias.add(via)
        time.sleep(PAUSE)
        if st != 200 or not body:
            continue
        found = locs(body)
        kids = [u for u in found if re.search(r"\.xml(\.gz)?($|\?)", u)]
        if kids:
            kids.sort(key=lambda u: 0 if HINT.search(u) else 1)
            queue = kids[:5] + queue
            continue
        pages += [u for u in found if fwlib.host_of(u) == host.removeprefix("www.") and not SKIP.search(u)]
    pages = list(dict.fromkeys(pages))
    shaped = [u for u in pages if same_shape(u, want) and u.rstrip("/") != sample.rstrip("/")]
    random.Random(host).shuffle(shaped)
    return host, ([sample] + shaped)[:cap], {"sitemaps_read": len(seen), "in_maps": len(pages), "via": sorted(vias)}


def is_product(html, url):
    from candidates import Page
    import engine
    try:
        page = Page(html, url)
        st, why = engine.structured_type(page, url)
    except Exception:
        return False, None
    if st == "ecommerce_product":
        return True, why
    low = html.lower()
    if re.search(r"og:type[\"'][^>]*content=[\"'](og:)?product", low) or re.search(r"content=[\"'](og:)?product[\"'][^>]*og:type", low):
        return True, "og:product"
    return False, st


def fetch_host(host, urls, want=20, tries=32):
    out = []
    for u in urls[:tries]:
        if len([r for r in out if r["product"]]) >= want:
            break
        st, body, via = fwlib.get(u)
        time.sleep(PAUSE)
        rec = {"host": host, "url": u, "status": st, "via": via, "bytes": len(body or b"")}
        if st == 200 and body and not fwlib.blocked(st, body):
            html = body.decode("utf-8", "replace")
            ok, why = is_product(html, u)
            rec.update(product=ok, why=why, file=os.path.relpath(fwlib.save_html(host, u, body), fwlib.HTML_DIR))
        else:
            rec.update(product=False, why=f"status {st}")
        out.append(rec)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["sitemaps", "fetch"])
    ap.add_argument("--hosts", default="")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--want", type=int, default=20)
    a = ap.parse_args()
    cands = fwlib.jload(os.path.join(fwlib.OUT, "candidates.json"))
    smap_path = os.path.join(fwlib.OUT, "sitemap_urls.json")
    if a.cmd == "sitemaps":
        res = fwlib.jload(smap_path, {})
        todo = [c for c in cands if c["host"] not in res and (not a.hosts or c["host"] in a.hosts.split(","))]
        with ThreadPoolExecutor(a.threads) as ex:
            for host, urls, info in ex.map(sitemaps_for, todo):
                res[host] = {"urls": urls, **info}
                print(f"{host:36} {len(urls):>3} shaped urls  maps={info['sitemaps_read']} in_maps={info['in_maps']} via={info['via']}", flush=True)
                fwlib.jdump(res, smap_path)
        print(f"credits used so far: {fwlib.credits_used()}")
    else:
        smap = fwlib.jload(smap_path, {})
        hosts = a.hosts.split(",")
        pages_path = os.path.join(fwlib.OUT, "pages.jsonl")
        done = set()
        if os.path.exists(pages_path):
            done = {json.loads(l)["host"] for l in open(pages_path, encoding="utf-8")}
        jobs = [(h, smap[h]["urls"]) for h in hosts if h in smap and h not in done]
        with ThreadPoolExecutor(a.threads) as ex:
            for recs in ex.map(lambda j: fetch_host(j[0], j[1], a.want), jobs):
                with open(pages_path, "a", encoding="utf-8") as f:
                    for r in recs:
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
                h = recs[0]["host"] if recs else "?"
                print(f"{h:36} fetched {len(recs):>3}  product {sum(r['product'] for r in recs):>3}  "
                      f"scrapedo {sum(r['via'] == 'scrapedo' for r in recs)}", flush=True)
        print(f"credits used so far: {fwlib.credits_used()}")


if __name__ == "__main__":
    main()
