# HTTP API

Start the service:

```bash
extractai serve
```

It answers on `http://127.0.0.1:8080`. Open that address in a browser and you can try every request there.

## Read a page

```bash
curl http://127.0.0.1:8080/v1/parse \
  -H "Content-Type: application/json" \
  -d '{"url": "https://aiwebscraping.com/samples/product/"}'
```

In PowerShell on Windows:

```powershell
(irm http://127.0.0.1:8080/v1/parse -Method Post -ContentType application/json `
  -Body '{"url": "https://aiwebscraping.com/samples/product/"}').data
```

The answer:

```json
{
  "url": "https://aiwebscraping.com/samples/product/",
  "type": "product",
  "data": {
    "title": "Halden Desk Lamp",
    "price": 89.95,
    "original_price": 119,
    "currency": "USD",
    "in_stock": true,
    "rating": 4.7,
    "review_count": 212,
    "brand": "Lumavik",
    "sku": "HLD-204-BR",
    "image": "https://aiwebscraping.com/samples/product/lamp.jpg",
    "breadcrumbs": ["Home", "Desk lamps"],
    "description": "A brass desk lamp with a heavy base and an arm that ..."
  },
  "confidence": {
    "title": 0.99, "price": 0.99, "original_price": 0.96, "currency": 0.99, "in_stock": 0.98, "rating": 0.91,
    "review_count": 0.17, "brand": 0.97, "sku": 0.96, "image": 0.75, "breadcrumbs": 1.0, "description": 0.42
  },
  "meta": {
    "fetched_with": "scrape.do",
    "credits": 1,
    "fetch_ms": 912,
    "type_confidence": 0.913,
    "detect_ms": 780,
    "read_ms": 2700
  }
}
```

A field that is not on the page is `null`. For the main fields of products and homes, such as the price, the model gives its
best candidate even when none convinces it, with a low confidence. The fields of each type are in [Page types](page-types.md).

Already have the HTML? Send it, and nothing is downloaded:

```json
{"html": "<!doctype html>...", "url": "https://shop.example.com/products/desk-lamp"}
```

Send the page's real address too. It completes links and pictures, and it helps the detector to recognize the page type.

## What you can send

| Setting | Default | What it does |
|---|---|---|
| `url` | | the page to open. Together with `html`, only where the HTML came from |
| `html` | | the page itself, up to 30 MB |
| `type` | `"auto"` | the [page type](page-types.md), when you know it. `auto` detects it |
| `details` | `false` | also returns `source`: where each value came from |
| `fetch` | `"auto"` | who opens the page: `"scrapedo"`, `"direct"` (this computer), or `"auto"`: Scrape.do when there is a token |
| `render` | `false` | Scrape.do opens the page in a real browser first |
| `country` | | Scrape.do opens the page from this country, for example `"us"` |
| `residential` | | `true`: always use a residential address, `false`: never. Left out: only when a site refuses |

The last three need a [Scrape.do token](scrape-do.md).

## What comes back

| Key | What it is |
|---|---|
| `url` | the address of the page, after redirects |
| `type` | the page type, or `null` when the page is none of the eleven |
| `data` | the values. For a list page `data.items`, for reviews `data.reviews` |
| `confidence` | how sure the model is of each value, 0 to 1. Check values under 0.5. A list has one number for all its items, reviews have none |
| `meta` | how the page was opened, what it cost and how long each step took |
| `meta.warning` | only when something looks off, for example a page that is empty until its JavaScript runs |
| `meta.note` | only when the page is none of the eleven types |
| `source` | only with `"details": true`: where each value came from |

What `source` says:

| Source | The value |
|---|---|
| `page data` | was in the page's own notes for search engines |
| `model` | was picked by the model from what the page shows |
| `both` | was the same in both |
| `rule` | was found without a model, such as the breadcrumbs |
| `guess` | is the best candidate for a main field, and did not convince the model |

## Errors

Every error has the same form: a `code` for your program, and a `message` and a `hint` for you.

```json
{
  "error": {
    "code": "blocked",
    "message": "the site refused a plain request (HTTP 403)",
    "hint": "Scrape.do opens pages like this one. Get a free Scrape.do token at https://dashboard.scrape.do/signup, then run: extractai token"
  }
}
```

| Status | `code` | What happened |
|---|---|---|
| 400 | `bad_request`, `bad_url` | something in the request is wrong. The message says what |
| 400 | `no_token` | rendering, countries and residential addresses need a Scrape.do token |
| 400 | `private_address` | the address is inside a private network. `extractai serve --allow-private` permits it |
| 401 | `unauthorized` | the API key is missing or wrong |
| 402 | `no_credits` | the Scrape.do token is wrong or has no credits left |
| 404 | `not_found` | the page does not exist |
| 409 | `model_not_installed` | the page type is not installed. The hint has the command that adds it |
| 413 | `too_large` | the request is larger than 30 MB, or the page larger than 25 MB |
| 415 | `not_html` | the address is a file, not a web page |
| 500 | `model_failed`, `model_stopped`, `read_failed` | the model did not start, stopped, or could not read this page. The message says why |
| 500 | `unexpected` | a mistake in extractAI. Please [report it](https://github.com/scrape-do/extractAI/issues) |
| 502 | `blocked` | the site refused. The hint says how else to open it |
| 502 | `fetch_failed` | the site could not be reached, or the connection broke |
| 503 | `busy` | the service is still downloading or loading models |
| 503 | `start_failed` | the service could not start. The message says why |
| 504 | `timeout` | the page took longer than two minutes |

Worth another try after a moment: `fetch_failed`, `busy` and `timeout`. The others give the same answer again. When a failed
page has cost Scrape.do credits, the error has them under `credits`.

## Other requests

| Request | What it returns |
|---|---|
| `GET /v1/types` | the page types, their fields, and which are installed |
| `GET /healthz` | 200 when every model is loaded, 503 while it is starting |

## Let other computers use it

By default only programs on the same computer can reach the service. To open it up, set a key first:

```bash
export EXTRACTAI_API_KEY="a long random text"
extractai serve --host 0.0.0.0
```

Callers then send `Authorization: Bearer <key>`. Without a key, everyone who can reach the port can use the service and
your Scrape.do credits. More in [Servers](recipes/servers.md).

## Speed

A processor reads one page at a time, because a single page already uses all of its cores. Other requests wait their turn, so
sending more than a few at once does not make it faster. An NVIDIA GPU reads a page about ten times faster, and pages of
different types at the same time.
