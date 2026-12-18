# Scrapy: an item pipeline that sends each page to extractAI

> **Tested here:** [examples/scrapy/](examples/scrapy/) (Scrapy 2.20, asyncio reactor), a spider over the made-up site
> in [examples/site/](examples/site/), the pipeline calling a local service (article model, CPU).
> **Not run here:** scrapy-playwright (its responses go through the same pipeline).

Spiders keep crawling and following links. Callbacks stop parsing fields: they yield the page's HTML, and an item
pipeline swaps it for the fields extractAI reads.

## What this setup looks like

```
 spider ── requests ──► downloader ──► callback: yield {"url", "html", "page_type"}
                                              │
                                   item pipeline (ScrapeAIPipeline)
                                              │ POST /v1/parse, at most SCRAPE_AI_CONCURRENCY at a time
                                              ▼
                                  extractAI service ──► fields, confidence
                                              │
                         item = record (data, confidence, review) ──► feed exports, your pipelines, a database
```

## Prerequisites

| Need | Detail |
|---|---|
| Scrapy 2.13 or newer | the asyncio reactor is the default from 2.13; the pipeline's `process_item` is a coroutine |
| A running service for each page type you yield | [single-server.md](single-server.md), [docker.md](docker.md) or the [5-minute check](README.md#the-5-minute-it-works-check) |
| The files | [scrape_ai_client.py](examples/scrape_ai_client.py) and [scrapy/scrape_ai_pipeline.py](examples/scrapy/scrape_ai_pipeline.py) in your project package |

## Steps

1. Copy `scrape_ai_client.py` and `scrape_ai_pipeline.py` into your project (next to `pipelines.py`).
2. In `settings.py`: `ITEM_PIPELINES = {"myproject.scrape_ai_pipeline.ScrapeAIPipeline": 300}`,
   `SCRAPE_AI_CONCURRENCY = 2`, `DOWNLOAD_MAXSIZE = 16 * 1024 * 1024`.
3. In the callbacks that parsed fields, yield `{"url": response.url, "html": response.text, "page_type": "news_article"}`.
4. Run the spider: items now carry `data`, `confidence`, `sources` and `review` instead of `html`.
5. Put your own pipelines (cleaning, storage) after it: a higher number than 300.

## Glue code

The pipeline ([examples/scrapy/scrape_ai_pipeline.py](examples/scrapy/scrape_ai_pipeline.py)):

```python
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
```

The spider's side ([examples/scrapy/journal_spider.py](examples/scrapy/journal_spider.py)):

```python
    def parse(self, response):
        for href in response.css("a.post-link::attr(href)").getall():
            yield response.follow(href, callback=self.parse_post)

    def parse_post(self, response):
        yield {"url": response.url, "html": response.text, "page_type": "news_article"}
```

Mixed sites: yield `"page_type": "auto"` and the pipeline calls `/v1/scrape`, where the router names the type (the
router must be loaded in that service: `ROUTER_MODEL` and `ROUTER_STATE` from `python scripts/serve.py env router`).

## Configuration

| Setting | Where | Default | What |
|---|---|---|---|
| `SCRAPE_AI_CONCURRENCY` | `settings.py` | 2 | calls to extractAI in flight, for the whole crawl |
| `DOWNLOAD_MAXSIZE` | `settings.py` | Scrapy's 1 GiB | keep it under the service's `SDOAI_MAX_BODY_MB` (20 MB), or such pages come back 413 |
| `CONCURRENT_REQUESTS` | `settings.py` | 16 | unchanged: fetching stays as wide as before |
| `SCRAPE_AI_URL`, `SCRAPE_AI_ENDPOINTS`, `SCRAPE_AI_TOKEN`, `SCRAPE_AI_TIMEOUT` | environment | [client settings](README.md#three-ways-to-use-the-repo) | where the services are |

## Scaling and cost

| Point | Detail |
|---|---|
| The pipeline is the throttle | the crawl fetches at `CONCURRENT_REQUESTS`; items wait in the pipeline for a free slot. Set `SCRAPE_AI_CONCURRENCY` to about one or two per service process behind the URL |
| Memory | an item holds its HTML until the pipeline has sent it: with a slow model and a fast crawl, items pile up. Lower `CONCURRENT_REQUESTS` or add service processes |
| Several spiders or Scrapyd jobs | each has its own pipeline limit; the service processes see the sum |
| Speed | a product page takes 4.9 s on a CPU and 0.28 s on a GPU; an article page 40 ms on a CPU ([sizing](README.md#sizing)) |

## Failure handling

| Case | What happens |
|---|---|
| The service is loading or a gateway is busy | the client retries 3 times with backoff, then the item gets `error` |
| 400 / 413 / 500 | the item keeps its `url` and gets `error`; the log says why. Re-run those URLs after fixing the cause |
| Low-confidence fields | `item["review"]` lists them (`low:author`); route such items to a review table in your next pipeline |
| `page_type_mismatch` (with `"auto"` or `/v1/scrape`) | `review` holds `page_type_mismatch`; the answer came from the model with the type sent, never from a per-site parser |
| Page types not served over HTTP | reviews and the router alone: run them in batch ([USE.md](../USE.md#6-parse-many-pages)); list pages are served (`serve.py minimal list-pages`) |
| A timeout | more items in flight than the service processes can parse in `SCRAPE_AI_TIMEOUT`: lower `SCRAPE_AI_CONCURRENCY` |

## You know it works when

```
python -m http.server 8777 -d docs/stacks/examples/site          # the made-up site, in another terminal
cd docs/stacks/examples/scrapy
PYTHONPATH=..:. scrapy runspider journal_spider.py -O items.jsonl  # Windows PowerShell: $env:PYTHONPATH = "..;."
```

`items.jsonl` holds three items with `data.title` filled and no `html`, and the log shows one `review ...: low:author`
line for the post without markup.
