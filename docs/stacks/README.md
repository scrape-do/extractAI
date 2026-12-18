# Setup guides: extractAI in the scraping stack you already run

Your scrapers keep fetching pages; extractAI turns each page's HTML into fields. Pick one guide from each of the
three tables below (where your scrapers run, where the models run, where the data goes), then do the 5-minute check.

## Find your setup

**1. Where your scrapers run**

| You fetch pages with | Read |
|---|---|
| Python scripts: requests, httpx, aiohttp, BeautifulSoup, lxml | [python-scripts.md](python-scripts.md) |
| Scrapy spiders | [scrapy.md](scrapy.md) |
| A browser: Playwright, Puppeteer or Selenium (Python or Node) | [headless-browsers.md](headless-browsers.md) |
| Node.js: fetch, axios or got with cheerio, or Crawlee | [node.md](node.md) |
| A scraping API that returns the page (Scrape.do or any other) | [scraping-api.md](scraping-api.md) |
| Jobs on a schedule: Airflow, Prefect, Dagster, cron | [orchestrators.md](orchestrators.md), [single-server.md](single-server.md) |
| Queue workers: Celery, RQ, BullMQ | [task-queues.md](task-queues.md) |
| Event streams: Kafka, RabbitMQ, SQS | [streaming.md](streaming.md) |
| AI agents: LLM function calling, MCP clients | [llm-tools-and-mcp.md](llm-tools-and-mcp.md) |
| Low-code tools: n8n, Make, Zapier and other HTTP-node tools | [low-code.md](low-code.md) |

**2. Where the models run**

| The models run on | Read |
|---|---|
| One Linux server or VM, CPU or GPU, on-prem or rented (systemd, cron) | [single-server.md](single-server.md) |
| Docker or Docker Compose | [docker.md](docker.md) |
| Kubernetes, CPU or GPU nodes (any cloud or on-prem) | [kubernetes.md](kubernetes.md) |
| AWS: ECS on Fargate, ECS or EC2 with a GPU, Lambda | [aws.md](aws.md) |
| Google Cloud: Cloud Run (CPU or L4 GPU), GKE | [google-cloud.md](google-cloud.md) |
| Azure: Container Apps (CPU or serverless GPU), AKS | [azure.md](azure.md) |
| Any platform that runs a GPU container on demand | [serverless-gpu.md](serverless-gpu.md) |

**3. Where the data goes**

| Pages and results are stored in | Read |
|---|---|
| Object storage: raw HTML in S3, GCS or Azure Blob, parsed in batches; Parquet files | [object-storage.md](object-storage.md) |
| PostgreSQL or MySQL | [sql-databases.md](sql-databases.md) |
| MongoDB, Elasticsearch or OpenSearch | [mongodb-and-search.md](mongodb-and-search.md) |
| A warehouse: BigQuery, Snowflake, Redshift, ClickHouse | [warehouses.md](warehouses.md) |

**Typical teams, and the guides they read in order**

| A team that ... | Reads |
|---|---|
| runs Scrapy on its own servers and keeps results in PostgreSQL | [scrapy](scrapy.md) → [single-server](single-server.md) or [docker](docker.md) → [sql-databases](sql-databases.md) |
| renders pages in browsers on Kubernetes and searches them in Elasticsearch | [headless-browsers](headless-browsers.md) → [kubernetes](kubernetes.md) → [mongodb-and-search](mongodb-and-search.md) |
| crawls with Node or Crawlee on AWS, keeps the HTML in S3, reports from Redshift | [node](node.md) → [aws](aws.md) → [object-storage](object-storage.md) → [warehouses](warehouses.md) |
| fetches through a scraping API and loads BigQuery from Airflow | [scraping-api](scraping-api.md) → [orchestrators](orchestrators.md) → [google-cloud](google-cloud.md) → [warehouses](warehouses.md) |
| feeds pages through Celery or Kafka workers | [task-queues](task-queues.md) or [streaming](streaming.md) → [docker](docker.md) or [kubernetes](kubernetes.md) |
| gives an AI agent the facts of a page | [llm-tools-and-mcp](llm-tools-and-mcp.md) → [docker](docker.md) |

Every guide has the same parts: the setup in a diagram, prerequisites, steps, the glue code, configuration, scaling
and cost, failure handling, and how you know it works. Its first line says what was run and what was not.

## Three ways to use the repo

| Way | What runs where | Best for | Docs |
|---|---|---|---|
| **The HTTP service** (`minimal/`) | one model per process, behind a port; your scrapers send `POST /v1/parse {page_type, url, html}` | most stacks: scrapers in any language, models on their own machines | [INTEGRATE.md section 2](../INTEGRATE.md#2-the-http-service-minimal), [minimal/README.md](../../minimal/README.md) |
| **Python import** | the model inside your Python process (`serve.apply`, `engine.parse`) | one Python program, one page type, no extra service | [INTEGRATE.md section 1](../INTEGRATE.md#1-python-import-of-the-engine) |
| **Batch over stored HTML** | `python scripts/serve.py parse <model> --list pages.tsv --out results.jsonl` loads the model and reads a list of files; or [examples/batch.py](examples/batch.py) sends a list to the HTTP service | nightly jobs, back-fills, pages already in storage | [USE.md section 6](../USE.md#6-parse-many-pages) |

The guides use the HTTP service unless they say otherwise. Two small clients carry the shared glue (timeouts,
retries, one service per page type, a flat record per page): [examples/scrape_ai_client.py](examples/scrape_ai_client.py)
(Python, standard library only) and [examples/scrape-ai-client.mjs](examples/scrape-ai-client.mjs) (Node 18 or newer,
no packages). Copy the one you need next to your code.

```python
from scrape_ai_client import Client, record
ai = Client()                                        # SCRAPE_AI_URL, default http://127.0.0.1:8080
answer = ai.parse(html, url, "news_article")         # POST /v1/parse
row = record(answer, url)                            # url, page_type, model, data, confidence, sources, review, ms
```

| Client setting | Default | What it does |
|---|---|---|
| `SCRAPE_AI_URL` | `http://127.0.0.1:8080` | the service; with `SCRAPE_AI_ENDPOINTS`, the one for page types not listed there |
| `SCRAPE_AI_ENDPOINTS` | empty | one service per model: `news_article=http://article:8080,event=http://event:8080` |
| `SCRAPE_AI_TOKEN` | empty | the service's `SDOAI_API_TOKEN`, sent as `Authorization: Bearer ...` |
| `SCRAPE_AI_TIMEOUT` | 300 s | per request; a request also waits for the parses queued before it |
| `SCRAPE_AI_RETRIES` | 3 | extra tries on connection errors, 429, 502, 504 and 503 while the models load |
| `SCRAPE_AI_MIN_CONF` | 0.8 | `record()` lists fields under this confidence in `review` (the service's own bar for a confident value) |

## Sizing

**One process serves one model and parses one page at a time** (one lock per process). Calls that arrive together
wait in its queue: four calls sent at once come back one parse time apart, the last after four. Throughput grows
with processes (or machines), not with calls in flight; keep about one or two calls in flight per process.

| Per process | Measured |
|---|---|
| Memory, CPU | under 2.3 GB with one field model loaded |
| Memory, GPU | 1.31 GB of GPU memory per model; 1.9-2.3 GB of RAM while serving |
| A hot reload (`POST /v1/admin/reload`) | loads the new model next to the old one: one more model's memory until the swap (3.8-3.9 GB RAM peak in a GPU process) |
| Model load at start | 5-6 s from the file cache, 17-23 s on a first read from a slow disk; `/healthz` answers 503 until then |
| List pages | `rules` engine alone: 0.26 GB, CPU; `rules+laya` on a CPU: 1.9 GB resident, up to 4.8 GB on large pages |

Time per page, from HTML in memory to values, one process at a time (Ryzen 7 5700X with 8 threads; RTX 3060), and
the pages per second one process gives (1,000 / mean):

| Model | CPU mean | CPU pages/s | RTX 3060 mean | GPU pages/s |
|---|---:|---:|---:|---:|
| Product | 4,866 ms | 0.2 | 279 ms | 3.6 |
| Real-estate listing | 1,608 ms | 0.6 | 195 ms | 5.1 |
| Job posting | 597 ms | 1.7 | 55 ms | 18 |
| Discussion | 472 ms | 2.1 | 40 ms | 25 |
| Hotel or stay | 388 ms | 2.6 | 44 ms | 23 |
| Business or place | 362 ms | 2.8 | 37 ms | 27 |
| Vehicle ad | 334 ms | 3.0 | 45 ms | 22 |
| Event | 216 ms | 4.6 | 33 ms | 30 |
| Article | 40 ms | 25 | 14 ms | 71 |
| List pages (rules + Laya-listing) | 12,755 ms | 0.08 | 1,544 ms | 0.65 |
| Page-type router | 976 ms | 1.0 | 45 ms | 22 |
| A per-site parser, once written (one CPU core) | 12.0 ms | 83 | – | – |

- Pages whose own structured data carries the fields (38% of the measured pages) take 13.4 ms on average with no
  model call; pages that need the model take 1.6 s on the CPU and 127 ms on the GPU.
- **CPU is enough** for article, event, business, hotel, vehicle, discussion and job pages. Product and list pages
  want a GPU when a client is waiting: an L4, T4 or RTX 3060 class card, where each model process takes 1.31 GB.
- `SPEED=1` on a CPU makes product 1.24x and real estate 1.31x faster with every value the same; 8 threads is the
  sweet spot on an 8-core CPU (`SDOAI_TORCH_THREADS`).
- Source of every number: [LAYA-SERVING.md](../LAYA-SERVING.md) and [minimal/README.md](../../minimal/README.md#sizing).

## The 5-minute "it works" check

With the model packs installed ([USE.md](../USE.md), sections 3 and 4):

```
python scripts/serve.py check                                            # every model pack: ok
python scripts/serve.py minimal news_article --port 8080 --device cpu --tier1-only
# in a second terminal:
python docs/stacks/examples/check_service.py --url http://127.0.0.1:8080 --page-type news_article
```

`check_service.py` waits for `/healthz`, sends a made-up article page and checks two of its fields. It ends with
`OK`; any other ending says what failed. For other page types it uses the made-up pages in `minimal/smoke/`
(`ecommerce_product`, `real_estate_listing`, `listing_page`) or a page you pass with `--page` and `--page-url`.

## Failure handling, every stack

| What comes back | What it means | What to do |
|---|---|---|
| 503 "models are still loading" | the process is loading its model | wait: the clients retry it |
| 503 "no model serves X here" | this process does not serve page type X | send X to the process that does (`SCRAPE_AI_ENDPOINTS`) |
| 400 "unknown page_type" | not a page type of the manifest | fix the page type; for unknown pages use the router (`page_type: "auto"` on `/v1/scrape`) |
| 401 | missing or wrong token | `SCRAPE_AI_TOKEN` = the service's `SDOAI_API_TOKEN` |
| 413 | body over `SDOAI_MAX_BODY_MB` (20 MB) | skip the page, or raise the limit on the service |
| 500 | the engine failed on this page | store the error with the URL; a retry gives the same answer |
| 502 | the service had to fetch the page (no `html`) and the fetch failed | send the HTML your scraper fetched, or check `SCRAPE_DO_TOKEN` on the service |
| 404 on `/v1/scrape` | the autoparser tier is off in that process (`SDOAI_AUTOPARSER=0`, `--tier1-only`) | use `/v1/parse`, or turn the tier on |
| 422 on `/v1/scrape` with `"auto"` | the router says the page is none of the 11 types (a home page, a login page) | drop it: no model reads it |
| 503 "the page looks like X, and no model for X is installed here" | `"auto"`: the router named type X, and this service's manifest has no model for X | send it to a service of type X (`metadata.looks_like`), or install X's pack; not retried by the clients |
| 503 "the page looks like X, and no model serves X here" | `"auto"` resolved to a type this process does not load | send it to the service of type X (`metadata.looks_like`) |
| a timeout | too many calls queued in front of one process | fewer calls in flight per process, more processes |
| `review: ["low:price"]` | a value under 0.8 confidence | keep it apart, check it, or leave the field empty |
| `review: ["page_type_mismatch"]` | `/v1/scrape` found the page is another type (by the router, the site's URL words or its structure); the answer came from the model with the type you sent, never from a per-site parser | send it again with the type in `page_type_mismatch.looks_like`, to a service that has a model for it (null only when the page is none of the types), or with `"auto"` |
| `review: ["list_flagged"]` | a list page whose answer failed two or more of its seven checks | do not trust the list as it is; a per-site parser is the fix ([minimal/README.md](../../minimal/README.md#the-page-confidence-and-what-to-do-with-it)) |

- **`/v1/parse` trusts the page type you send.** A model reads any page as its type (the product model on a list
  page returns some item's values). Send each model pages of its type; for mixed pages use `/v1/scrape` with
  `"auto"` (needs the router in that process) or the batch `auto` mode.
- **Page types the HTTP service does not serve yet.** Reviews (use them from Python or the batch CLI) and the router
  on its own (it runs inside `/v1/scrape` with `"auto"` when `ROUTER_MODEL` and `ROUTER_STATE` from
  `serve.py env router` are in that process's environment; it loads at the start, after the models, and `/healthz`
  answers 200 only once it has: `"router": "ready"`, or `"error"` when its load failed and `"auto"` goes on without
  it). List pages are in the manifest that `serve.py manifest` and `serve.py minimal` write when their pack is
  installed, and `serve.py minimal list-pages` serves them. Pages of none of the 11 types (a home page, a login page,
  a PDF) have no model: the router names them `none`.
- **Error bodies** carry the message under both `error` and `detail`, on `/v1/parse` and `/v1/scrape` alike.

## The examples

Runnable glue code for every guide lives in [examples/](examples/), with a made-up shop journal in
[examples/site/](examples/site/) to crawl locally (`python -m http.server 8777 -d docs/stacks/examples/site`).

## Why these stacks

The list covers what in-house scraping teams report using, checked against download counts and developer surveys:

- 71.7% of web scraping professionals use Python and 17% JavaScript; 46.7% run only in-house code and 41.7% mix it
  with external services; the most used frameworks are Selenium, Puppeteer, Playwright and Scrapy (Apify and The
  Web Scraping Club, State of Web Scraping Report 2026, a vendor survey run in December 2025).
- Of the scraping teams that use AI, 32.7% use it to extract data from pages, 30.9% call LLM APIs directly and 14.2%
  connect through MCP; n8n is the most cited automation tool (same report).
- BeautifulSoup (34%) and Requests (33%) lead the Python libraries used for scraping, Scrapy 12%; 23-28% of Python
  developers use Python for web scraping (JetBrains / PSF Python Developers Survey 2024).
- Monthly downloads, fetched 18 Dec 2026: requests 1.50 billion, httpx 927 million, lxml 449 million,
  beautifulsoup4 345 million, Scrapy 2.5 million (pypistats.org); Playwright 814 million and Puppeteer-core 155 million
  on npm (npm registry, 17 Nov to 16 Dec 2026); Celery 57.5 million, Prefect and Dagster 10.8 million each, Airflow
  5.3 million; the MCP SDKs 389 million (PyPI) and 416 million (npm).
- Developers use Docker 59.1%, AWS 41.8%, Kubernetes 26.0%, Azure 25.1% and Google Cloud 24.5%; PostgreSQL 57.9%,
  MySQL 35.1%, MongoDB 19.0%, Elasticsearch 14.8%, BigQuery 6.7%, Snowflake 4.5%, ClickHouse 3.6% (Stack Overflow
  Developer Survey 2026).
- 82% of container users run Kubernetes in production, and 66% of organisations that host generative-AI models run
  inference on it (CNCF Annual Cloud Native Survey 2025, published January 2026).

Merged because each alone would be thin: Crawlee into the Node guide; Airflow, Prefect and Dagster into one; cron,
systemd, one CPU box and on-prem GPUs into the single-server guide; Parquet into object storage.
