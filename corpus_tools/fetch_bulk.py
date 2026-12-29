"""Fetch a URL list through Scrape.do at scale, with a hard credit cap.

  python corpus_tools/fetch_bulk.py --urls urls.jsonl --out bigcorpus --concurrency 40 --max-credits 600000

- escalates per URL only when blocked: plain (1 credit) -> super (10) -> super+render (25)
- stores slim HTML (scripts/styles/svg/comments removed, JSON-LD kept), gzipped: bigcorpus/html/<sha1>.html.gz
- bigcorpus/manifest.jsonl: one row per URL {url, host, type, status, level, cost, bytes, file, has_ld}
- resumable: URLs already in the manifest are skipped
Token: SCRAPE_DO_TOKEN env var (never printed).
"""
import argparse
import asyncio
import gzip
import hashlib
import json
import os
import re
import sys
import time

import aiohttp

LEVELS = [{}, {"super": "true"}]  # render rescued 25 of 142 blocked pages at 25 credits each: not worth it here
BLOCKED = re.compile(r"captcha|access denied|robot check|are you a (?:human|robot)|px-captcha|cf-chl|verify you are human|unusual traffic|request unsuccessful", re.I)
SLIM = [
    (re.compile(r"<script(?![^>]*application/ld\+json)[^>]*>.*?</script>", re.I | re.S), ""),
    (re.compile(r"<(style|svg|noscript|template)\b.*?</\1>", re.I | re.S), ""),
    (re.compile(r"<!--.*?-->", re.S), ""),
    (re.compile(r"\s{2,}"), " "),
]


def slim(html):
    for rx, rep in SLIM:
        html = rx.sub(rep, html)
    return html


async def fetch_one(session, token, row, stats, args, lock, out):
    url = row["url"]
    for lvl, params in enumerate(LEVELS):
        if stats["credits"] >= args.max_credits:
            return
        q = {"token": token, "url": url, **params}
        try:
            async with session.get("https://api.scrape.do/", params=q, timeout=aiohttp.ClientTimeout(total=150)) as r:
                body = await r.text(errors="replace")
                cost = int(r.headers.get("scrape.do-request-cost", "0") or 0)
                status = r.status
        except Exception as e:
            body, cost, status = "", 0, 0
        stats["credits"] += cost
        if status == 429:
            await asyncio.sleep(5)
        if status in (404, 410, 500, 502, 504, 0) and not BLOCKED.search(body or ""):
            break  # dead or unreachable page: escalating would only burn credits
        blocked = status != 200 or len(body) < 3000 or (len(body) < 60000 and BLOCKED.search(body))
        if not blocked:
            s = slim(body)
            name = hashlib.sha1(url.encode()).hexdigest() + ".html.gz"
            with gzip.open(os.path.join(args.out, "html", name), "wt", encoding="utf-8") as f:
                f.write(s)
            rec = {**row, "status": status, "level": ["plain", "super", "super+render"][lvl], "cost": cost,
                   "bytes": len(body), "slim_bytes": len(s), "file": name, "has_ld": "application/ld+json" in s or "itemprop" in s, "ok": True}
            break
    else:
        rec = {**row, "status": status, "level": "all", "ok": False}
    if "rec" not in locals():
        rec = {**row, "status": status, "ok": False}
    async with lock:
        out.write(json.dumps(rec) + "\n")
        out.flush()
        stats["done"] += 1
        stats["ok"] += rec.get("ok", False)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", required=True)
    ap.add_argument("--out", default="bigcorpus")
    ap.add_argument("--concurrency", type=int, default=40)
    ap.add_argument("--max-credits", type=int, default=600000)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    token = os.environ.get("SCRAPE_DO_TOKEN")
    if not token:
        sys.exit("SCRAPE_DO_TOKEN is not set")
    os.makedirs(os.path.join(args.out, "html"), exist_ok=True)
    man = os.path.join(args.out, "manifest.jsonl")
    seen = set()
    if os.path.exists(man):
        with open(man, encoding="utf-8") as f:
            seen = {json.loads(l)["url"] for l in f if l.strip()}
    rows = [json.loads(l) for l in open(args.urls, encoding="utf-8") if l.strip()]
    rows = [r for r in rows if r["url"] not in seen]
    if args.limit:
        rows = rows[: args.limit]
    stats = {"credits": 0, "done": 0, "ok": 0}
    lock = asyncio.Lock()
    queue = asyncio.Queue()
    for r in rows:
        queue.put_nowait(r)
    t0 = time.time()
    with open(man, "a", encoding="utf-8") as out:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=args.concurrency)) as session:
            async def worker():
                while not queue.empty() and stats["credits"] < args.max_credits:
                    await fetch_one(session, token, queue.get_nowait(), stats, args, lock, out)

            async def report():
                while not queue.empty():
                    await asyncio.sleep(30)
                    el = time.time() - t0
                    print(f"{stats['done']}/{len(rows)} done, {stats['ok']} ok, {stats['credits']} credits, {stats['done'] / el:.1f} pages/s", flush=True)

            rep = asyncio.create_task(report())
            await asyncio.gather(*[worker() for _ in range(args.concurrency)])
            rep.cancel()
    print(f"finished: {stats['done']} pages, {stats['ok']} ok, {stats['credits']} credits, {time.time() - t0:.0f}s"
          + (" (credit cap reached)" if stats["credits"] >= args.max_credits else ""))


if __name__ == "__main__":
    asyncio.run(main())
