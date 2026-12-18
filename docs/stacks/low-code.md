# Low-code tools: n8n, Make, Zapier and other HTTP-node tools

> **Tested here:** the exact HTTP request these nodes send (method, headers, JSON body with the page's HTML), sent
> with curl to a local service (article model, CPU), with and without a token. **Not run here:** n8n, Make and Zapier
> themselves; the node settings follow their HTTP request docs
> ([n8n HTTP Request node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.httprequest/)).

Any tool with an "HTTP request" step can call extractAI: fetch a page in one step, send its HTML to `/v1/parse` in the
next, and map the answer's `data` fields to the following steps. The service must be reachable from where the tool
runs (a self-hosted n8n next to the service, or the service behind an HTTPS gateway for cloud tools).

## What this setup looks like

```
 trigger (schedule, webhook, sheet row) ──► HTTP Request: GET the page (response as text)
                                              ──► HTTP Request: POST {service}/v1/parse  {page_type, url, html}
                                              ──► map data.title, data.price ... ──► sheet, CRM, database, Slack
```

## Prerequisites

| Need | Detail |
|---|---|
| A running service, reachable from the tool | self-hosted tools: the service's internal address; cloud tools: an HTTPS gateway in front of it, with `SDOAI_API_TOKEN` set |
| The page's HTML | fetched by an earlier HTTP step, or by a scraping API step ([scraping-api.md](scraping-api.md)) |

## Steps

1. Add an HTTP step that fetches the page; set its response format to text (n8n: Response Format: Text).
2. Add a second HTTP step with the settings below.
3. Map the answer: `data.title`, `data.price` and so on; `metadata.fieldConfidence` holds each field's confidence.
4. Add a branch on confidence: values under 0.8 go to a review step instead of the target system.

## Glue code

The second step's settings (the same on n8n, Make, Zapier Webhooks, Power Automate):

| Setting | Value |
|---|---|
| Method | `POST` |
| URL | `https://<your gateway or service>/v1/parse` |
| Header | `Authorization: Bearer <SDOAI_API_TOKEN>` (a credential in the tool, not a plain field) |
| Body type | JSON |
| Body | `{"page_type": "news_article", "url": "<the page's address>", "html": "<the previous step's text>"}` |
| Timeout | 300 s: a call can wait behind others in the service's queue |
| Retry on fail | on: 3 tries, a few seconds apart (covers 503 while the model loads) |

n8n's JSON body with expressions (the previous node returned the page as `data`):

```
{{ JSON.stringify({ page_type: "news_article", url: $json.url, html: $json.data }) }}
```

The request the node sends, as curl:

```
curl -s -X POST http://127.0.0.1:8080/v1/parse -H "content-type: application/json" \
  -H "Authorization: Bearer $SDOAI_API_TOKEN" --data @request.json
```

## Configuration

| Setting | Where | What |
|---|---|---|
| `SDOAI_API_TOKEN` | the service | without it anyone who reaches the URL can parse; always set it when a cloud tool calls in |
| The credential | the tool | stores the Bearer token |
| Page type | the body | one of the page types the service at that URL serves |

## Scaling and cost

| Point | Detail |
|---|---|
| One item at a time | set the node to send items one by one (n8n: Batching, 1 item per batch) or a small batch per service process |
| Tool pricing | most tools bill per step or operation: parse only the pages whose fields you need |
| The model | 0.04-4.9 s a page on a CPU by page type, 14-279 ms on a GPU ([sizing](README.md#sizing)) |

## Failure handling

| Case | What to do |
|---|---|
| 503 while loading | the node's retry covers it |
| 401 | the credential's token differs from the service's `SDOAI_API_TOKEN` |
| 400 "unknown page_type" | the body's page type is not served there |
| 413 | the page is over 20 MB (`SDOAI_MAX_BODY_MB`) |
| Low confidence | branch on `metadata.fieldConfidence.<field>` < 0.8 |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

The node's output shows `data.title` filled and `metadata.model` naming the model, and a run with a wrong token stops
with 401.
