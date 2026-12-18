"""Fetch each site's homepage through Scrape.do, then K varied inner pages linked from it.
Same storage as fetch_bulk.py (slim gzipped HTML + manifest.jsonl), source="crux". Hard credit cap. Resumable.
Only 200-with-HTML pages are kept as corpus; scrape failures are recorded (ok=false) and never scored.
  SCRAPE_DO_TOKEN=... python corpus_tools/crawl_sites.py --sites sites.jsonl --out bigcorpus2 --per-site 5 --max-credits 300000
"""
import argparse
import asyncio
import gzip
import hashlib
import json
import os
import random
import re
import sys
import time
from urllib.parse import urljoin, urlparse

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_bulk import BLOCKED, slim  # noqa: E402

SKIP = re.compile(r"login|signin|sign-in|signup|register|account|cart|checkout|basket|privacy|terms|cookie|contact|about|help|faq|"
                  r"careers|legal|imprint|impressum|password|logout|wishlist|subscribe|newsletter|\.(?:pdf|jpg|png|gif|zip|mp4|xml|rss)$", re.I)
HINT = re.compile(r"product|item|/p/|/dp/|/ip/|article|news|blog|story|recipe|job|event|hotel|property|listing|category|collection|"
                  r"shop|store|/c/|search|catalog|review|movie|book|game|course|car|vehicle|\d{4,}", re.I)


def pick_links(html, base, k, rnd):
    host = (urlparse(base).hostname or "").removeprefix("www.")
    links = set()
    for m in re.finditer(r'href\s*=\s*["\']([^"\'#]+)["\']', html, re.I):
        try:  # pages carry malformed links ("http://[url_boton]") that make urllib raise
            u = urljoin(base, m.group(1).replace("&amp;", "&"))
            p = urlparse(u)
            p.hostname
        except ValueError:
            continue
        if p.scheme not in ("http", "https") or (p.hostname or "").removeprefix("www.") != host:
            continue
        if len(p.path) < 2 or SKIP.search(p.path):
            continue
        links.add(u.split("#")[0])
    # prefer content-looking and deeper paths; keep variety across first path segments
    scored = sorted(links, key=lambda u: (-(bool(HINT.search(u))), -urlparse(u).path.count("/"), rnd.random()))
    out, firsts = [], set()
    for u in scored:
        first = urlparse(u).path.strip("/").split("/")[0]
        if first in firsts and len(firsts) < k:
            continue
        firsts.add(first)
        out.append(u)
        if len(out) >= k:
            break
    return out


async def fetch(session, token, url, stats, cap):
    for params in ({}, {"super": "true"}):
        if stats["credits"] >= cap:
            return None, 0, "cap"
        try:
            async with session.get("https://api.scrape.do/", params={"token": token, "url": url, **params},
                                   timeout=aiohttp.ClientTimeout(total=120)) as r:
                body = await r.text(errors="replace")
                cost = int(r.headers.get("scrape.do-request-cost", "0") or 0)
                status = r.status
        except Exception:
            body, cost, status = "", 0, 0
        stats["credits"] += cost
        if status in (404, 410, 500, 502, 504, 0) and not BLOCKED.search(body or ""):
            return None, status, "dead"
        if status == 200 and len(body) > 2000 and not (len(body) < 60000 and BLOCKED.search(body)):
            return body, status, ["plain", "super"][bool(params)]
        if status == 429:
            await asyncio.sleep(5)
    return None, status, "blocked"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sites", required=True)
    ap.add_argument("--out", default="bigcorpus2")
    ap.add_argument("--per-site", type=int, default=5)
    ap.add_argument("--concurrency", type=int, default=60)
    ap.add_argument("--max-credits", type=int, default=300000)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    token = os.environ.get("SCRAPE_DO_TOKEN") or sys.exit("SCRAPE_DO_TOKEN is not set")
    os.makedirs(os.path.join(a.out, "html"), exist_ok=True)
    man = os.path.join(a.out, "manifest.jsonl")
    done_hosts = set()
    if os.path.exists(man):
        for l in open(man, encoding="utf-8"):
            done_hosts.add(json.loads(l).get("host"))
    sites = [json.loads(l) for l in open(a.sites, encoding="utf-8")]
    sites = [s for s in sites if s["host"] not in done_hosts][: a.limit or None]
    stats = {"credits": 0, "pages": 0, "ok": 0, "sites": 0}
    lock = asyncio.Lock()
    q = asyncio.Queue()
    for s in sites:
        q.put_nowait(s)
    t0 = time.time()

    async def save(out, rec, html):
        if html:
            s = slim(html)
            name = hashlib.sha1(rec["url"].encode()).hexdigest() + ".html.gz"
            with gzip.open(os.path.join(a.out, "html", name), "wt", encoding="utf-8") as f:
                f.write(s)
            rec.update(file=name, bytes=len(html), slim_bytes=len(s), has_ld="application/ld+json" in s or "itemprop" in s, ok=True)
        else:
            rec["ok"] = False
        async with lock:
            out.write(json.dumps(rec) + "\n")
            out.flush()
            stats["pages"] += 1
            stats["ok"] += rec["ok"]

    with open(man, "a", encoding="utf-8") as out:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=a.concurrency)) as session:
            async def worker():
                rnd = random.Random()
                while not q.empty() and stats["credits"] < a.max_credits:
                    s = q.get_nowait()
                    try:
                        await one_site(s, rnd)
                    except Exception as e:  # one bad site must never stop the crawl
                        print(f"site error {s.get('host')}: {type(e).__name__}: {str(e)[:120]}", flush=True)

            async def one_site(s, rnd):
                base = {"host": s["host"], "country": s["country"], "crux_rank": s["rank"], "source": "crux"}
                html, status, level = await fetch(session, token, s["origin"], stats, a.max_credits)
                await save(out, {**base, "url": s["origin"], "kind": "home", "status": status, "level": level}, html)
                stats["sites"] += 1
                if not html:
                    return
                for u in pick_links(html, s["origin"], a.per_site, rnd):
                    h2, st2, lv2 = await fetch(session, token, u, stats, a.max_credits)
                    await save(out, {**base, "url": u, "kind": "inner", "status": st2, "level": lv2}, h2)

            async def report():
                while not q.empty():
                    await asyncio.sleep(60)
                    print(f"{stats['sites']}/{len(sites)} sites, {stats['pages']} pages, {stats['ok']} ok, {stats['credits']} credits, "
                          f"{stats['pages'] / (time.time() - t0):.1f} pages/s", flush=True)

            rep = asyncio.create_task(report())
            await asyncio.gather(*[worker() for _ in range(a.concurrency)])
            rep.cancel()
    print(f"finished: {stats['sites']} sites, {stats['pages']} pages, {stats['ok']} ok, {stats['credits']} credits")


if __name__ == "__main__":
    asyncio.run(main())
