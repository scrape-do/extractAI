"""An example spider for the made-up shop journal in ../site/ (serve it with `python -m http.server 8777 -d ../site`).

    scrapy runspider journal_spider.py -O items.jsonl -s START_URL=http://127.0.0.1:8777/journal/

The spider only fetches and follows links; scrape-ai reads the fields (see scrape_ai_pipeline.py).
"""
import scrapy


class JournalSpider(scrapy.Spider):
    name = "journal"
    custom_settings = {
        "ITEM_PIPELINES": {"scrape_ai_pipeline.ScrapeAIPipeline": 300},
        "SCRAPE_AI_CONCURRENCY": 2,
        "DOWNLOAD_MAXSIZE": 16 * 1024 * 1024,
        "TWISTED_REACTOR": "twisted.internet.asyncioreactor.AsyncioSelectorReactor",
    }

    async def start(self):
        yield scrapy.Request(self.settings.get("START_URL", "http://127.0.0.1:8777/journal/"))

    def parse(self, response):
        for href in response.css("a.post-link::attr(href)").getall():
            yield response.follow(href, callback=self.parse_post)

    def parse_post(self, response):
        yield {"url": response.url, "html": response.text, "page_type": "news_article"}
