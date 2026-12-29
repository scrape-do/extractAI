# Scrapy

Your spider finds and downloads the pages, extractAI reads them. There are no selectors to write for the pages themselves,
only for the links you follow.

This spider reads articles. Add their model, then start the [service](../http-api.md):

```bash
extractai models add article
extractai serve
```

Save this as `blog.py`:

```python
import scrapy
from scrapy.http import JsonRequest


class BlogSpider(scrapy.Spider):
    name = "blog"
    start_urls = ["https://blog.python.org/"]
    custom_settings = {"CLOSESPIDER_ITEMCOUNT": 5}      # stops after 5 pages, for a first try

    def parse(self, response):
        yield from response.follow_all(css="main a[href*='/20']", callback=self.read)

    def read(self, response):
        yield JsonRequest(
            "http://127.0.0.1:8080/v1/parse",
            data={"url": response.url, "html": response.text, "type": "article"},
            callback=self.save,
            dont_filter=True,       # the service is not one of the spider's allowed domains
        )

    def save(self, response):
        page = response.json()
        yield {"url": page["url"], **page["data"]}
```

```bash
scrapy runspider blog.py -o articles.csv
```

The request to extractAI goes through Scrapy like any other, so nothing blocks and retries work as usual.

If your spider downloads pages through [Scrape.do](../scrape-do.md), nothing changes: `response.text` is the page either way.
Set `url` to the address of the page itself then, not to the address of the API.
