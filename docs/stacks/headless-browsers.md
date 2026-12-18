# Browsers: Playwright, Puppeteer and Selenium, in Python and Node

> **Tested here:** Puppeteer ([examples/browsers/puppeteer.mjs](examples/browsers/puppeteer.mjs), puppeteer-core with
> an installed Chrome), Playwright for Node ([playwright.mjs](examples/browsers/playwright.mjs), playwright-core) and
> for Python ([playwright_sync.py](examples/browsers/playwright_sync.py)), each rendering a made-up page and sending it
> to a local service (article model, CPU). Selenium: the glue function
> ([selenium_source.py](examples/browsers/selenium_source.py)) with a stand-in driver. **Not run here:** a real
> Selenium WebDriver session, browser pools at scale.

The browser renders the page as before. Instead of reading fields with locators, you send the rendered DOM
(`page.content()`, `driver.page_source`) to extractAI.

## What this setup looks like

```
 your code ── launch ──► browser ── goto(url), wait ──► rendered DOM
                                                              │ page.content() / driver.page_source
                                                              ▼
                              POST /v1/parse {page_type, url: the page's final address, html}
                                                              │
                                              extractAI service ──► fields, confidence
```

## Prerequisites

| Need | Detail |
|---|---|
| A running service | [single-server.md](single-server.md), [docker.md](docker.md) or the [5-minute check](README.md#the-5-minute-it-works-check) |
| Your browser library | Python: `playwright` or `selenium`; Node: `puppeteer` / `puppeteer-core` or `playwright` / `playwright-core` |
| The client | [scrape_ai_client.py](examples/scrape_ai_client.py) or [scrape-ai-client.mjs](examples/scrape-ai-client.mjs) next to your code |

## Steps

1. Keep your launch, navigation and waiting code as it is.
2. After the page is ready, take the rendered HTML and the page's final address.
3. Send both with the page type: `ai.parse(html, url, page_type)`.
4. Close the page before or after the parse: the parse needs only the HTML string, not the browser.
5. Store `record(answer, url)`.

## Glue code

Playwright, Python ([examples/browsers/playwright_sync.py](examples/browsers/playwright_sync.py)):

```python
def main(url, page_type):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL") or None)
        page = browser.new_page()
        page.goto(url, wait_until="networkidle", timeout=60_000)
        html, final_url = page.content(), page.url     # the DOM after scripts ran, and the address after redirects
        browser.close()
    print(json.dumps(record(ai.parse(html, final_url, page_type), final_url), ensure_ascii=False))
```

Puppeteer, Node ([examples/browsers/puppeteer.mjs](examples/browsers/puppeteer.mjs)):

```js
const browser = await puppeteer.launch({ executablePath: process.env.CHROME_PATH, headless: true });
try {
  const page = await browser.newPage();
  await page.goto(url, { waitUntil: "networkidle0", timeout: 60_000 });
  const html = await page.content();            // the DOM after scripts ran
  const answer = await ai.parse(html, page.url(), pageType);
  console.log(JSON.stringify(record(answer, page.url())));
} finally {
  await browser.close();
}
```

Playwright for Node is the same with `chromium.launch()` and `waitUntil: "networkidle"`
([playwright.mjs](examples/browsers/playwright.mjs)).

Selenium, Python ([examples/browsers/selenium_source.py](examples/browsers/selenium_source.py)):

```python
def parse_current_page(driver, page_type):
    """The rendered DOM of the driver's current page, read by scrape-ai. -> one record (scrape_ai_client.record)."""
    html, url = driver.page_source, driver.current_url
    return record(ai.parse(html, url, page_type), url)
```

In Crawlee's PlaywrightCrawler or PuppeteerCrawler, the request handler does the same with `await page.content()`
([node.md](node.md)); in Scrapy with scrapy-playwright, `response.text` already holds the rendered page
([scrapy.md](scrapy.md)).

## Configuration

| Variable | Default | What |
|---|---|---|
| `BROWSER_CHANNEL` | empty | Playwright examples: `chrome` uses an installed Chrome instead of Playwright's own Chromium |
| `CHROME_PATH` | empty | Puppeteer example with `puppeteer-core`: the browser to launch |
| `SCRAPE_AI_URL` and the other client settings | [client settings](README.md#three-ways-to-use-the-repo) | where the service is |

## Scaling and cost

| Point | Detail |
|---|---|
| Browsers and models on different machines | a browser wants CPU and memory per tab; a model process wants about 2.3 GB of RAM and its cores (or a GPU). Run them apart when they compete |
| Free the browser early | the parse needs only the HTML: close the page, then send. A browser slot is not held while a parse waits in the queue |
| Throughput | the slower of the two sets the pace: N tabs feed N pages, a CPU model process takes 0.04-4.9 s a page by type ([sizing](README.md#sizing)); add service processes until they keep up |
| Fewer browsers | many pages carry their data in the first HTML: try a plain HTTP fetch first ([python-scripts.md](python-scripts.md), [node.md](node.md)) and keep the browser for the pages that need it |

## Failure handling

| Case | What to do |
|---|---|
| Navigation times out | your browser library's error: retry or skip the URL as before; nothing reached extractAI |
| The DOM is not ready (an empty shell) | wait for the element that carries the content (`wait_for_selector`) before `page.content()`; an empty page gives empty fields |
| The service is loading or busy | the clients retry connection errors, 429, 502, 504 and 503-while-loading |
| 400 / 413 / 500 | an error record with the URL; 413 means the DOM is over `SDOAI_MAX_BODY_MB` (20 MB) |
| `review` lists `low:<field>` | the value is under 0.8 confidence: check it or leave it empty |
| A page of another type | `/v1/parse` reads it as the type you sent: send each model only its pages ([page-type rules](README.md#failure-handling-every-stack)) |

## You know it works when

```
python -m http.server 8777 -d docs/stacks/examples/site            # the made-up site, from the repo root
# in a scratch folder: the example keeps its ../scrape-ai-client.mjs import
npm install puppeteer-core
cp -r <repo>/docs/stacks/examples/browsers <repo>/docs/stacks/examples/scrape-ai-client.mjs .
CHROME_PATH=/usr/bin/google-chrome node browsers/puppeteer.mjs http://127.0.0.1:8777/journal/winter-running.html news_article
```

One JSON line comes back with `data.title` = "Winter running: layers that keep you warm and dry" and an empty `review`.
