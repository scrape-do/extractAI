"""Scrapy item pipeline: send each item's HTML to scrape-ai and store the fields instead of the HTML.

settings.py:
    ITEM_PIPELINES = {"myproject.scrape_ai_pipeline.ScrapeAIPipeline": 300}
    SCRAPE_AI_CONCURRENCY = 2      # calls in flight per service process (it parses one page at a time)
    DOWNLOAD_MAXSIZE = 16 * 1024 * 1024   # the service refuses bodies over SDOAI_MAX_BODY_MB (20 MB)

An item needs "url", "html" and "page_type" (a page type the service serves, or "auto" with the router loaded).
Needs scrape_ai_client.py on the import path, and Scrapy's asyncio reactor (the default since Scrapy 2.13).
"""
import asyncio

from scrape_ai_client import Client, ScrapeAIError, record


class ScrapeAIPipeline:
    def __init__(self, crawler):
        self.crawler = crawler
        self.ai = Client()
        self.limit = asyncio.Semaphore(crawler.settings.getint("SCRAPE_AI_CONCURRENCY", 2))

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    async def process_item(self, item, spider=None):   # newer Scrapy no longer passes the spider
        log = self.crawler.spider.logger
        html, url, page_type = item.pop("html"), item["url"], item.get("page_type", "auto")
        async with self.limit:
            try:
                if page_type == "auto":
                    answer = await asyncio.to_thread(self.ai.scrape, html, url, "auto")
                else:
                    answer = await asyncio.to_thread(self.ai.parse, html, url, page_type)
            except ScrapeAIError as e:          # kept, not dropped: a later run can retry the pages with an error
                log.warning("scrape-ai failed for %s: %s", url, e)
                item["error"] = str(e)
                return item
        item.update(record(answer, url))
        if item["review"]:
            log.info("review %s: %s", url, ", ".join(item["review"]))
        return item
