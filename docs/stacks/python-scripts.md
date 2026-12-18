# Python scripts: requests, httpx, aiohttp, BeautifulSoup, lxml

> **Tested here:** [examples/python/requests_bs4.py](examples/python/requests_bs4.py) and
> [examples/python/httpx_async.py](examples/python/httpx_async.py), end to end against a local service (article model,
> CPU) and the made-up site in [examples/site/](examples/site/). **Not run here:** aiohttp (the same pattern as httpx).

Your script keeps fetching pages and following links. The per-site selectors for titles, prices and dates go away:
each page's HTML goes to extractAI, which reads the fields.

## What this setup looks like

```
 your script ── GET ──────────────────────────────► the site
     │  BeautifulSoup / lxml: find the links (your selectors stay for navigation)
     ├── POST /v1/parse {page_type, url, html} ──► extractAI service (one model per process)
     │◄─────────────────── fields, confidence, source per field
     └── one record per page ─► JSON lines, a table, a queue
```

## Prerequisites

| Need | Detail |
|---|---|
| A running service for your page type | the [5-minute check](README.md#the-5-minute-it-works-check), or [single-server.md](single-server.md) / [docker.md](docker.md) |
| Python 3.9 or newer for the glue | the service itself runs on the repo's Python 3.13 venv |
| Your HTTP and HTML libraries | `requests` + `beautifulsoup4` + `lxml`, or `httpx` + `lxml`, or `aiohttp` |
| The client | copy [examples/scrape_ai_client.py](examples/scrape_ai_client.py) next to your script (standard library only) |

## Steps

1. Start the service for the page type you scrape and check it: `python docs/stacks/examples/check_service.py --page-type news_article`.
2. Copy `scrape_ai_client.py` next to your script; set `SCRAPE_AI_URL` if the service is not on `127.0.0.1:8080`.
3. Where your script read fields with selectors, send the page instead: `ai.parse(html, url, page_type)`.
4. Send the final address of the page (after redirects): it feeds the site's currency and a few readers.
5. Store `record(answer, url)`: one flat dict with `data`, `confidence`, `sources` and `review`.

## Glue code

Before and after, for one post page:

```python
# before: one selector per field, per site
title = soup.select_one("h1.post-title").get_text(strip=True)
author = soup.select_one(".byline .author").get_text(strip=True)
published = soup.select_one("time.published")["datetime"]

# after: the page goes to scrape-ai, the fields come back
answer = ai.parse(html, url, "news_article")
row = record(answer, url)        # row["data"]["title"], row["data"]["author"], row["data"]["published"]
```

The crawl loop of [examples/python/requests_bs4.py](examples/python/requests_bs4.py):

```python
def main(start):
    index = BeautifulSoup(fetch(start), "lxml")
    for a in index.select("a.post-link"):
        url = urljoin(start, a["href"])
        try:
            answer = ai.parse(fetch(url), url, "news_article")
            print(json.dumps(record(answer, url), ensure_ascii=False), flush=True)
        except (requests.RequestException, ScrapeAIError) as e:
            print(json.dumps({"url": url, "error": str(e)}), flush=True)
```

With asyncio ([examples/python/httpx_async.py](examples/python/httpx_async.py)), fetch wide and parse narrow. The
client is synchronous, so it runs in a thread:

```python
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
```

aiohttp works the same way: `html = await resp.text()`, then `await asyncio.to_thread(ai.parse, html, str(resp.url), page_type)`.

**No service at all:** a Python program can load the model in its own process (`serve.apply("news_article")`, then
`engine.parse(html, url, memory={"site_type": page_type})`): [INTEGRATE.md section 1](../INTEGRATE.md#1-python-import-of-the-engine).
One model per process, about 2.3 GB of RAM on a CPU, and the switches must be set before the engine is imported.

## Configuration

| Variable | Default | What |
|---|---|---|
| `SCRAPE_AI_URL`, `SCRAPE_AI_ENDPOINTS`, `SCRAPE_AI_TOKEN`, `SCRAPE_AI_TIMEOUT`, `SCRAPE_AI_RETRIES`, `SCRAPE_AI_MIN_CONF` | see [the client settings](README.md#three-ways-to-use-the-repo) | where the service is and how the client treats it |
| `FETCH_CONCURRENCY` | 16 | httpx example: pages fetched at once |
| `SCRAPE_AI_CONCURRENCY` | 2 | httpx example: calls to extractAI in flight |

## Scaling and cost

| Point | Detail |
|---|---|
| Fetch wide, parse narrow | one service process parses one page at a time; more calls in flight only wait in its queue |
| Page types | one service per model: set `SCRAPE_AI_ENDPOINTS` and the client sends each page type to its own service |
| CPU or GPU | article, event, business, hotel, vehicle, discussion and job pages are fine on a CPU (40-600 ms a page on average); product pages take 4.9 s on a CPU and 0.28 s on a GPU ([sizing](README.md#sizing)) |
| Cost | no per-call AI fee: the cost is the machine the service runs on |

## Failure handling

| Case | What the examples do |
|---|---|
| The fetch fails | `requests.RequestException` / `httpx.HTTPError`: an error record with the URL; the crawl goes on |
| The service is loading, refuses a connection, or a gateway answers 429/502/504 | the client retries (3 times, with backoff) before it raises `ScrapeAIError` |
| 400, 401, 413, 500 | `ScrapeAIError` with `retryable = False`: an error record; fix the cause, then re-run those URLs |
| A field under 0.8 confidence | `record()` names it in `review` (`low:author`): keep the value apart or check it |
| A page of another type | `/v1/parse` reads it as the type you sent: send each model only its pages, or see [the page-type rules](README.md#failure-handling-every-stack) |
| Page types the service does not serve | reviews and the router alone are Python or batch only; list pages are served (`serve.py minimal list-pages`) |

## You know it works when

- `python requests_bs4.py http://127.0.0.1:8777/journal/` against the made-up site prints three JSON lines, one per
  post, with `data.title` filled (start the site with `python -m http.server 8777 -d docs/stacks/examples/site`).
- The post without markup comes back with `"review": ["low:author"]`: the model read the author with less than 0.8
  confidence, and the record says so.
