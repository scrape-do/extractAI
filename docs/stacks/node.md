# Node.js: fetch, axios or got with cheerio, and Crawlee

> **Tested here:** [examples/node/fetch_cheerio.mjs](examples/node/fetch_cheerio.mjs) (Node 22, built-in fetch,
> cheerio 1.2) and [examples/node/crawlee_cheerio.mjs](examples/node/crawlee_cheerio.mjs) (Crawlee 4, CheerioCrawler),
> both crawling the made-up site in [examples/site/](examples/site/) and calling a local service (article model, CPU).
> **Not run here:** axios and got (the same call with their response text), Crawlee for Python.

The Node client [examples/scrape-ai-client.mjs](examples/scrape-ai-client.mjs) needs Node 18 or newer and no
packages. Your crawler keeps fetching and following links; each page's HTML goes to extractAI.

## What this setup looks like

```
 Node script or Crawlee ── fetch ──► the site
        │ cheerio: find the links            (Crawlee: enqueueLinks, its request queue, its retries)
        ├── POST /v1/parse {page_type, url, html} ──► extractAI service
        │◄────────────── fields, confidence
        └── JSON lines, Crawlee's Dataset, your database
```

## Prerequisites

| Need | Detail |
|---|---|
| Node 18 or newer | built-in `fetch` and `AbortSignal.timeout` |
| A running service | [single-server.md](single-server.md), [docker.md](docker.md) or the [5-minute check](README.md#the-5-minute-it-works-check) |
| Packages | `cheerio` for the script; `crawlee` for the crawler |
| The client | copy `scrape-ai-client.mjs` next to your code |

## Steps

1. `npm install cheerio` (or `crawlee`), and copy `scrape-ai-client.mjs` into the project.
2. Keep the code that finds links; drop the code that reads fields.
3. For each page: `await ai.parse(html, finalUrl, pageType)`, then `record(answer, finalUrl)`.
4. In Crawlee, push the record to the Dataset (or your store) from the request handler.
5. Keep the crawler's concurrency near the number of service processes: each call waits for its parse.

## Glue code

A plain script ([examples/node/fetch_cheerio.mjs](examples/node/fetch_cheerio.mjs)):

```js
const $ = cheerio.load((await fetchText(start)).html);
const links = $("a.post-link").map((_, a) => new URL($(a).attr("href"), start).href).get();
for (const link of links) {             // one at a time: the service parses one page at a time anyway
  try {
    const page = await fetchText(link);
    console.log(JSON.stringify(record(await ai.parse(page.html, page.url, "news_article"), page.url)));
  } catch (e) {
    console.log(JSON.stringify({ url: link, error: e instanceof ScrapeAIError ? e.message : String(e) }));
  }
}
```

With axios: `const html = (await axios.get(url, { responseType: "text" })).data`; with got:
`const { body: html, url: finalUrl } = await got(url)`. Then the same `ai.parse(html, url, pageType)`.

Crawlee ([examples/node/crawlee_cheerio.mjs](examples/node/crawlee_cheerio.mjs)):

```js
const crawler = new CheerioCrawler({
  maxConcurrency: 2,                        // one service process parses one page at a time
  requestHandlerTimeoutSecs: 300,           // a parse can wait behind the ones queued before it
  async requestHandler({ request, body, enqueueLinks, log }) {
    if (request.label !== "POST") {
      await enqueueLinks({ selector: "a.post-link", label: "POST" });
      return;
    }
    try {
      const answer = await ai.parse(body.toString(), request.loadedUrl, "news_article");
      const row = record(answer, request.loadedUrl);
      if (row.review.length) log.info(`review ${request.loadedUrl}: ${row.review.join(", ")}`);
      await Dataset.pushData(row);
    } catch (e) {
      if (!(e instanceof ScrapeAIError) || e.retryable) throw e;   // Crawlee retries the request
      await Dataset.pushData({ url: request.loadedUrl, error: e.message });
    }
  },
});
```

In a `PlaywrightCrawler` or `PuppeteerCrawler`, send `await page.content()` instead of `body`
([headless-browsers.md](headless-browsers.md)). Crawlee for Python has the same handler shape: use the Python client.

## Configuration

| Variable | Default | What |
|---|---|---|
| `SCRAPE_AI_URL`, `SCRAPE_AI_ENDPOINTS`, `SCRAPE_AI_TOKEN`, `SCRAPE_AI_TIMEOUT`, `SCRAPE_AI_RETRIES`, `SCRAPE_AI_MIN_CONF` | [client settings](README.md#three-ways-to-use-the-repo) | the same names as the Python client |
| `maxConcurrency` (Crawlee) | 2 in the example | about one or two per service process behind the URL |
| `requestHandlerTimeoutSecs` (Crawlee) | 300 in the example | Crawlee's default (60 s) can end a handler that waits in the service's queue |
| `CRAWLEE_STORAGE_DIR` | `./storage` | where Crawlee keeps its queue and Dataset |

## Scaling and cost

| Point | Detail |
|---|---|
| The handler waits for the parse | Crawlee's `maxConcurrency` bounds both fetching and parsing; raise it only with more service processes |
| Mixed page types | one service per model behind `SCRAPE_AI_ENDPOINTS`; label requests by type when you enqueue them |
| CPU or GPU | article to job pages: a CPU is fine (40-600 ms a page); product and list pages want a GPU ([sizing](README.md#sizing)) |

## Failure handling

| Case | What the examples do |
|---|---|
| The fetch fails | the script writes an error record; Crawlee retries the request (its `maxRequestRetries`) |
| The service is loading, refuses, or a gateway is busy | the client retries 3 times; after that, the Crawlee example throws so Crawlee retries the request later |
| 400 / 413 / 500 (`retryable` false) | an error record in the Dataset; no retry, the same page gives the same answer |
| `review` not empty | low-confidence fields (`low:author`) or a page-type mismatch: log it, keep it apart |
| Page types the HTTP service does not serve | reviews and the router alone: batch or Python only; list pages are served (`serve.py minimal list-pages`) |

## You know it works when

```
python -m http.server 8777 -d docs/stacks/examples/site            # the made-up site, from the repo root
# in a scratch folder (the examples import ../scrape-ai-client.mjs):
npm install crawlee
cp -r <repo>/docs/stacks/examples/node <repo>/docs/stacks/examples/scrape-ai-client.mjs .
node node/crawlee_cheerio.mjs http://127.0.0.1:8777/journal/
```

Crawlee ends with `Finished! Total 4 requests: 4 succeeded, 0 failed.`, `storage/datasets/default/` holds three
records with `data.title` filled, and the log shows one `review ...: low:author` line.
