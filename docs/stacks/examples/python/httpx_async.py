"""An asyncio scraper (httpx) that fetches many pages at once and keeps scrape-ai's queue short.

    python httpx_async.py http://127.0.0.1:8777/journal/ > posts.jsonl

Fetching runs wide (FETCH_CONCURRENCY); calls to scrape-ai run narrow (SCRAPE_AI_CONCURRENCY), because one service
process parses one page at a time and extra calls only wait in its queue. Needs httpx, lxml and scrape_ai_client.py.
"""
import asyncio
import json
import os
import sys

import httpx
import lxml.html

from scrape_ai_client import Client, ScrapeAIError, record

ai = Client()
fetch_slots = asyncio.Semaphore(int(os.environ.get("FETCH_CONCURRENCY", 16)))
parse_slots = asyncio.Semaphore(int(os.environ.get("SCRAPE_AI_CONCURRENCY", 2)))


async def one(http, url, page_type):
    try:
        async with fetch_slots:
            r = await http.get(url)
            r.raise_for_status()
        async with parse_slots:
            answer = await asyncio.to_thread(ai.parse, r.text, str(r.url), page_type)
        return record(answer, str(r.url))
    except (httpx.HTTPError, ScrapeAIError) as e:
        return {"url": url, "error": str(e)}


async def main(start):
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as http:
        index = (await http.get(start)).text
        links = [str(httpx.URL(start).join(h)) for h in lxml.html.fromstring(index).xpath('//a[@class="post-link"]/@href')]
        for row in await asyncio.gather(*(one(http, u, "news_article") for u in links)):
            print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
