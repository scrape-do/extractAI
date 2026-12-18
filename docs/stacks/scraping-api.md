# A scraping API as the fetcher (Scrape.do or any HTTP API)

> **Tested here:** [examples/scraping_api.py](examples/scraping_api.py) against a local stand-in for the API (same
> query parameters: `token`, `url`, `render`), with the answers read by a local service (article model, CPU): a page,
> a 404 and a wrong token. **Not run here:** calls to the real API (they need a token), and the service fetching
> pages itself (`/v1/parse` without `html`, which needs `SCRAPE_DO_TOKEN` on the service).

The API fetches the page; extractAI reads the fields. Two ways to wire it: your code fetches and sends the HTML
(recommended), or the service fetches when the request carries no HTML.

## What this setup looks like

```
 A. your code fetches                                  B. the service fetches
 your code ── GET api.scrape.do/?token&url ──► page    your code ── POST /v1/parse {page_type, url} ──► service
     └── POST /v1/parse {page_type, url, html}                         └── GET api.scrape.do/?token&url
                     └──► service ──► fields                                └──► fields
```

| | A. your code fetches | B. the service fetches |
|---|---|---|
| Token lives in | your scraper | the service (`SCRAPE_DO_TOKEN`) |
| You keep the HTML | yes: store it, re-parse it later | no |
| Retries and status handling | yours | the service's, as [INTEGRATE.md section 4](../INTEGRATE.md#4-fetching-through-scrapedo) describes |
| Any other API | yes: replace `fetch_html()` | Scrape.do only |

## Prerequisites

| Need | Detail |
|---|---|
| An API token | Scrape.do: `SCRAPE_DO_TOKEN`; keep it in your secret store, never in code or logs |
| A running service | [single-server.md](single-server.md), [docker.md](docker.md) or the [5-minute check](README.md#the-5-minute-it-works-check) |
| The client | [scrape_ai_client.py](examples/scrape_ai_client.py) next to your code |

## Steps

1. Set `SCRAPE_DO_TOKEN` in the scraper's environment.
2. Fetch: `GET https://api.scrape.do/?token=<token>&url=<page>`; add `render=true` for pages built by script.
3. Send the HTML and the page's address: `ai.parse(html, url, page_type)`.
4. Store the record, and the HTML too if you may want to re-parse it with a newer model.
5. For way B instead: put `SCRAPE_DO_TOKEN` in the service's environment and call `ai.parse(None, url, page_type)`;
   the answer's `metadata.fetch` holds `ms`, `credits` and `level`.

## Glue code

[examples/scraping_api.py](examples/scraping_api.py):

```python
def fetch_html(url, render=False):
    q = {"token": os.environ["SCRAPE_DO_TOKEN"], "url": url}
    if render:
        q["render"] = "true"
    try:
        with urllib.request.urlopen(API + "?" + urllib.parse.urlencode(q), timeout=90) as r:
            return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as e:      # name the status only: the request URL carries the token
        raise FetchError(f"the API answered {e.code} for {url}") from None


def main(page_type, urls):
    for url in urls:
        try:
            answer = ai.parse(fetch_html(url), url, page_type)
            print(json.dumps(record(answer, url), ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"url": url, "error": str(e)}))
```

The batch CLI can fetch through the API too: `python scripts/serve.py parse news_article <urls...> --fetch scrapedo [--render]`
([USE.md section 6](../USE.md#6-parse-many-pages)).

## Configuration

| Variable | Where | What |
|---|---|---|
| `SCRAPE_DO_TOKEN` | your scraper (way A) or the service (way B) | the API token; the repo's code never prints it |
| `render=true` | the API call | render the page in a browser first |
| `AP_FETCH_TIMEOUT_S` | the service (way B) | seconds per fetch (default 90) |
| `SCRAPE_AI_URL` and the other client settings | your scraper | [client settings](README.md#three-ways-to-use-the-repo) |

## Scaling and cost

| Point | Detail |
|---|---|
| Two meters | API credits per page fetched (1 credit a call; see [INTEGRATE.md section 4](../INTEGRATE.md#4-fetching-through-scrapedo) for the service's own fetches), and the machine the models run on |
| Fetch once | keep the HTML your stack fetched: a re-parse with a new model costs no new credits |
| Different speeds | the API answers in parallel; one model process parses one page at a time: queue the fetched pages ([task-queues.md](task-queues.md), [streaming.md](streaming.md)) when fetching outruns parsing |

## Failure handling

| Case | What to do |
|---|---|
| The API answers 4xx or 5xx | an error record with the URL and the status only (the request URL holds the token); retry later by your own rules |
| An error page or an empty page | it parses to empty fields: check the body before sending (its length, an error page's wording); pages built by script need `render=true` |
| Way B: 502 from the service | the fetch failed (no token on the service, or the page stayed blocked): send the HTML yourself |
| The service is loading or busy | the client retries; 400 / 413 / 500 are not retried ([failure table](README.md#failure-handling-every-stack)) |
| Low confidence, wrong page type | `review` names it: keep such records apart |

## You know it works when

`SCRAPE_DO_TOKEN=... python docs/stacks/examples/scraping_api.py news_article <a public article URL>` prints one JSON
line with `data.title` filled, and an unknown address prints an error record that names the status but not the token.
